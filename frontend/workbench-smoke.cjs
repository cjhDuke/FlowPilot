const { chromium } = require('playwright-core')
const { spawn, execFileSync } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')

async function run() {
  const root = path.resolve(__dirname, '..')
  const temp = fs.mkdtempSync(path.join(root, '.workbench-smoke-'))
  const repo = path.join(temp, 'example-project-with-a-long-repository-name')
  fs.mkdirSync(repo)
  const git = (...args) => execFileSync('git', ['-C', repo, ...args], { encoding: 'utf8' })
  git('init', '-b', 'main')
  git('config', 'core.autocrlf', 'false')
  git('config', 'user.name', 'FlowPilot Smoke')
  git('config', 'user.email', 'smoke@example.invalid')
  fs.writeFileSync(path.join(repo, 'alpha.js'), 'export const alpha = 1\n')
  fs.writeFileSync(path.join(repo, 'beta.js'), 'export const beta = 2\n')
  fs.writeFileSync(path.join(repo, 'modules.test.cjs'), [
    "const {test}=require('node:test'), assert=require('node:assert/strict')",
    "test('distinct module values', async () => {",
    "  const {alpha}=await import('./alpha.js'), {beta}=await import('./beta.js')",
    "  assert.ok((alpha===1 && beta===2) || (alpha===10 && beta===21))",
    "})",
  ].join('\n'))
  git('add', '.')
  git('commit', '-m', 'offline smoke fixture')
  const python = process.env.FLOWPILOT_PYTHON || path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  const host = spawn(python, ['frontend/workbench-test-host.py'], { cwd: root, env: {
    ...process.env, FLOWPILOT_DB: path.join(temp, 'test.sqlite3'), FLOWPILOT_PREVIEW: '1',
    FLOWPILOT_CHANGES: "1",
  } })
  host.stderr.pipe(process.stderr)
  const ended = once(host, 'close')
  let browser
  try {
    const workbenchUrl = await Promise.race([once(host.stdout, 'data').then(([buf]) => buf.toString().trim()),
      ended.then(() => { throw Error('离线工作台启动失败') })])
    assert.equal(new URL(workbenchUrl).pathname, '/workbench/')
    const origin = new URL(workbenchUrl).origin
    browser = await chromium.launch({ channel: 'msedge' })
    const context = await browser.newContext({ viewport: { width: 1280, height: 850 } })
    context.setDefaultTimeout(35000)
    const errors = [], external = []
    context.on('page', p => p.on('pageerror', e => errors.push(e.message)))
    await context.route('**/*', route => {
      if (new URL(route.request().url()).origin !== origin) {
        external.push(route.request().url())
        return route.abort()
      }
      return route.continue()
    })
    const page = await context.newPage()
    await page.goto(origin + '/')
    const nav = page.locator('.main-nav')
    await nav.getByText('代码工作台').click()
    const frame = page.frameLocator('iframe[title="代码工作台"]')
    await frame.getByRole('heading', { name: '代码工作台' }).waitFor()
    const repoPath = frame.getByLabel('仓库路径')
    await repoPath.waitFor({ state: 'visible' })
    await repoPath.fill(repo)
    await frame.getByRole('button', { name: '绑定', exact: true }).click()
    await frame.getByRole('button', { name: /项目设置|仓库详情/ }).waitFor()

    const checkInset = async scope => {
      const inset = await scope.locator('.fp-code-card').evaluate(card => {
        const box = card.getBoundingClientRect()
        const add = card.querySelector('.repo-switcher > button:last-child').getBoundingClientRect()
        const choice = card.querySelector('.repo-switcher .fp-choice').getBoundingClientRect()
        return [box.right - add.right, add.left - choice.right]
      })
      assert.ok(inset[0] >= 10 && inset[1] >= 5, '项目按钮超出卡片或遮住项目名称 ' + inset)
    }
    if (process.env.FLOWPILOT_LAYOUT_SHOTS) {
      await page.waitForTimeout(500)
      await frame.locator('.fp-home').screenshot({path: path.join(root, 'docs', 'preview', 's3', 'workbench-wide.png')})
    }
    await checkInset(frame)
    await frame.getByRole('button',{name:'这个项目是做什么的？'}).click()
    assert.match(await frame.getByLabel('分析目标').inputValue(), /帮谁解决什么问题/)
    await frame.getByLabel('分析目标').fill('')
    await frame.getByRole('button', {name:/项目设置|仓库详情/}).click()
    const setup = frame.locator('.fp-checklist')
    await setup.getByRole('button', {name:/项目检查清单/}).click()
    await setup.getByRole('button', {name:'添加检查'}).click()
    await setup.getByLabel('检查名称').fill('模块回归')
    await setup.getByLabel('需求说明').fill('模块导出的值各自独立')
    await setup.getByLabel(/程序和参数/).fill('node\n--test')
    await setup.getByRole('button', { name: '保存配置' }).click()
    await setup.getByText(/已保存第 1 版/).waitFor()
    await frame.getByRole('button', { name: /收起设置|收起详情/ }).click()

    const phone = await context.newPage()
    await phone.setViewportSize({width:390,height:844})
    await phone.goto(origin + '/workbench/')
    await phone.getByRole('heading', { name: '代码工作台' }).waitFor()
    await phone.getByRole('button', { name: /项目设置|仓库详情/ }).waitFor()
    if (process.env.FLOWPILOT_LAYOUT_SHOTS) {
      await phone.waitForTimeout(500)
      await phone.locator('.fp-home').screenshot({path: path.join(root, 'docs', 'preview', 's3', 'workbench-narrow.png')})
    }
    await phone.getByRole('button', { name: /项目设置|仓库详情/ }).click()
    await phone.getByText('根目录：' + repo).waitFor()
    await checkInset(phone)
    const checklist = phone.locator('.fp-checklist')
    await checklist.getByRole('button', { name: /项目检查清单/ }).click()
    await checklist.getByLabel('检查名称').waitFor()
    await checklist.getByLabel('检查名称').fill('未保存的内容')
    await checklist.getByRole('button', { name: '重新载入' }).click()
    await checklist.locator('fieldset:not([disabled])').waitFor()
    assert.equal(await checklist.getByLabel('检查名称').inputValue(), '模块回归')
    await phone.mouse.move(1,1)
    await phone.waitForFunction(() => {
      const el = document.querySelector('.fp-checklist')
      return el && el.scrollWidth <= el.clientWidth + 1
    }, null, {timeout:3000}).catch(async err => {
      console.error(await checklist.evaluate(el => [el.clientWidth,el.scrollWidth,...[...el.querySelectorAll('*')]
        .filter(child => child.getBoundingClientRect().right > el.getBoundingClientRect().right)
        .map(child => child.className || child.tagName).slice(0,8)]))
      throw err
    })
    await checklist.getByRole('button', {name:'删除', exact:true}).click()
    await checklist.getByRole('button', {name:'保存配置'}).click()
    await checklist.getByText(/已保存第 2 版/).waitFor()
    await phone.getByRole('button', { name: /收起设置|收起详情/ }).click()
    await phone.close()

    // Whole-repository analysis, through the real API and simulated Codex execution.
    await frame.getByLabel('分析目标').fill('检查临时仓库中的两个模块')
    await frame.getByRole('button', { name: '预览并确认' }).click()
    await frame.getByText('确认本次发送范围').waitFor()
    assert.equal(await frame.getByText(/自主探索全仓/).count(), 1)
    assert.equal(await frame.getByRole('button', { name: '确认并开始分析' }).isDisabled(), true)
    await frame.getByLabel('我已核对发送范围，确认开始分析').check()
    await frame.getByRole('button', { name: '确认并开始分析' }).click()
    await frame.getByText('离线模拟分析报告：已检查 alpha.js 与 beta.js', { exact: true }).waitFor()
    await frame.getByText('alpha.js:1', { exact: true }).waitFor()
    assert.equal(await frame.locator('li').filter({hasText:'临时仓库中的源文件'}).count(), 2)

    // Codex edits a real isolated worktree; inspect both produced diff files.
    await frame.getByRole('button', { name: /按此分析去修改代码/ }).click()
    await frame.getByLabel('修改目标').fill('分别更新两个模块中的示例常量')
    await frame.getByRole('button', { name: '生成修改预览' }).click()
    await frame.getByText(/将在独立隔离的 Git 工作树/).waitFor()
    await frame.getByLabel(/我已确认修改目标，允许本机 Codex Agent/).check()
    await frame.getByRole('button', { name: '确认并开始修改' }).click()
    await frame.getByText('离线模拟修改已分别更新 alpha.js 与 beta.js。', { exact: true }).waitFor()
    await frame.getByText('已产出待审', { exact: true }).waitFor()
    await frame.locator('summary').filter({hasText:'alpha.js'}).click()
    await frame.locator('summary').filter({hasText:'beta.js'}).click()
    assert.equal(await frame.locator('.fp-patch').count(), 2)
    assert.equal(await frame.locator('.fp-patch').nth(0).getByText('+export const alpha = 10').count(), 1)
    assert.equal(await frame.locator('.fp-patch').nth(1).getByText('+export const beta = 20').count(), 1)
    await frame.getByRole('button', { name: '核对候选快照' }).click()
    await frame.getByText(/本次核对了 3 个文件/).waitFor({ timeout: 20000 })
    const review = frame.locator('.fp-review')
    const inline = review.locator('.fp-checklist')
    await inline.getByRole('button', { name: /项目检查清单/ }).click()
    await inline.getByRole('button', { name: 'Node 测试' }).click()
    assert.equal(await inline.getByLabel(/程序和参数/).inputValue(), 'node\n--test')
    await inline.getByLabel('检查名称').fill('模块回归')
    await inline.getByLabel('需求说明').fill('模块导出的值各自独立')
    await inline.getByRole('button', {name:'保存配置'}).click()
    await review.getByText('模块回归',{exact:true}).waitFor()
    async function evidence(name) {
      if (process.env.FLOWPILOT_S3_EVIDENCE !== '1') return
      const dir = path.join(root,'docs','preview','s3')
      fs.mkdirSync(dir,{recursive:true})
      await page.mouse.move(1,1)
      await review.locator('.fp-review-item').first().screenshot({path:path.join(dir, name+'.png'),animations:'disabled'})
    }
    const action = name => review.getByRole('button', {name, exact:true})
    const runChecks = async () => {
      await action('预览检查').click()
      await action('确认并运行此检查').click()
    }
    assert.ok(await action('接受并交付').isDisabled())
    await runChecks()
    await review.locator('.fp-review-title').getByText('失败', {exact:true}).first().waitFor({timeout:90000})
    assert.ok(await action('接受并交付').isDisabled())
    await evidence('failed')
    await review.getByLabel('退回修正反馈').fill('保留 alpha，修正 beta 导出为 21')
    await action('退回修正').click()
    const retry = frame.getByRole('button', { name:'确认并开始修改' })
    await retry.waitFor()
    assert.ok(await retry.isDisabled())
    await frame.getByLabel(/我已确认修改目标，允许本机 Codex Agent/).check()
    await retry.click()
    await frame.getByText('已产出待审', {exact:true}).waitFor()
    await runChecks()
    await review.locator('.fp-review-title').getByText('通过', {exact:true}).first().waitFor({timeout:90000})
    await evidence('passed')
    await action('接受并交付').click()
    await action('再次点击确认接受').click()
    await frame.getByText('已接受', {exact:true}).waitFor()
    const branch = git('branch', '--list', 'flowpilot/change-*').trim()
    assert.match(git('show', branch + ':beta.js'), /beta = 21/)
    assert.match(fs.readFileSync(path.join(repo,'beta.js'),'utf8'), /beta = 2\b/)
    await frame.getByRole('button', { name: '返回修改表单' }).click()

    // S6 parallel development through the real UI with offline planner and executor.
    await frame.getByRole('radio', { name: '并行开发', exact: true }).click()
    const parallel = frame.locator('.fp-parallel')
    await parallel.waitFor({ state: 'visible' })
    await frame.getByRole('heading', { name: '并行开发', exact: true }).waitFor()
    const createPlanButton = frame.getByRole('button', { name: '新建并行需求', exact: true })
    await createPlanButton.waitFor()
    assert.equal(errors.length, 0, '并行开发页面出现 pageerror: ' + errors.join('; '))

    await createPlanButton.click()
    await frame.getByLabel('需求目标').fill('分别更新 alpha 与 beta 模块')
    await frame.getByRole('combobox', { name: '规划工具', exact: true }).click()
    await frame.getByRole('option', { name: '离线规则', exact: true }).click()
    await frame.getByRole('combobox', { name: '默认执行器', exact: true }).click()
    await frame.getByRole('option', { name: '离线脚本', exact: true }).click()
    await frame.getByRole('button', { name: '生成并行方案', exact: true }).click()

    const wsCards = parallel.locator('.fp-ws-card')
    await wsCards.first().waitFor({ timeout: 20000 })
    await parallel.locator('.fp-pl-overview').waitFor({ state: 'visible' })
    assert.ok(await wsCards.count() >= 1, '方案详情应至少渲染 1 个工作流卡片')
    const parallelOverflow = await parallel.evaluate((el) => ({
      scrollWidth: el.scrollWidth,
      clientWidth: el.clientWidth,
    }))
    assert.ok(
      parallelOverflow.scrollWidth <= parallelOverflow.clientWidth + 2,
      '并行开发区域出现横向溢出: ' + JSON.stringify(parallelOverflow),
    )
    assert.equal(errors.length, 0, '并行方案生成后出现 pageerror: ' + errors.join('; '))

    // S7 workflow templates through the real UI + sidebar keep-alive verification.
    await frame.getByRole('radio', { name: '模板', exact: true }).click()
    const tplRoot = frame.locator('.fp-templates')
    await tplRoot.waitFor({ state: 'visible' })
    assert.ok(await tplRoot.locator('.fp-tpl-card').count() >= 5, '应渲染自动推荐与 4 套内置模板卡片')
    await tplRoot.locator('.fp-tpl-card').filter({ hasText: '发布准备' }).first().click()
    await frame.getByLabel('工作流目标').fill('准备本次离线发布检查与更新说明')
    await frame.getByRole('button', { name: '预览策略与方案', exact: true }).click()
    await tplRoot.locator('.fp-tpl-panel').waitFor({ state: 'visible', timeout: 20000 })
    await frame.getByLabel(/我已核对上述生效策略/).check()
    await frame.getByRole('button', { name: '确认并启动工作流', exact: true }).click()
    await tplRoot.locator('.fp-tpl-graph').waitFor({ state: 'visible', timeout: 20000 })
    const tplOverflow = await tplRoot.evaluate((el) => ({ scrollWidth: el.scrollWidth, clientWidth: el.clientWidth }))
    assert.ok(tplOverflow.scrollWidth <= tplOverflow.clientWidth + 2, '模板区域出现横向溢出: ' + JSON.stringify(tplOverflow))
    assert.equal(errors.length, 0, 'S7 模板页面出现 pageerror: ' + errors.join('; '))

    // Verify sidebar switch keep-alive does not unmount workbench iframe.
    await nav.getByText('新建任务').click()
    await page.locator('iframe[title="代码工作台"]').waitFor({ state: 'hidden' })
    await nav.getByText('代码工作台').click()
    await tplRoot.locator('.fp-tpl-graph').waitFor({ state: 'visible' })
    assert.equal(errors.length, 0, '切回代码工作台出现 pageerror: ' + errors.join('; '))

    // S8 maintenance, data-flow transparency & redacted diagnostics preview E2E.
    await frame.getByRole('button', { name: '维护与诊断', exact: true }).click()
    const maintRoot = frame.locator('.fp-maint')
    await maintRoot.waitFor({ state: 'visible', timeout: 15000 })
    await maintRoot.getByText('1. 版本与环境体检').waitFor({ state: 'visible', timeout: 15000 })
    await maintRoot.getByText('3. 权限与数据流透明说明').waitFor({ state: 'visible', timeout: 15000 })
    await maintRoot.getByRole('button', { name: '生成脱敏预览', exact: true }).click()
    const diagPre = maintRoot.locator('.fp-maint-pre')
    await diagPre.waitFor({ state: 'visible', timeout: 15000 })
    assert.ok((await diagPre.textContent()).includes('product_version'), '脱敏诊断预览应包含 product_version')
    const maintOverflow = await maintRoot.evaluate((el) => ({ scrollWidth: el.scrollWidth, clientWidth: el.clientWidth }))
    assert.ok(maintOverflow.scrollWidth <= maintOverflow.clientWidth + 2, '维护与诊断区域出现横向溢出: ' + JSON.stringify(maintOverflow))
    assert.equal(errors.length, 0, 'S8 维护与诊断页面出现 pageerror: ' + errors.join('; '))
    await maintRoot.getByRole('button', { name: '返回工作台', exact: true }).click()

    // Keep independent embedded/narrow viewport and demo detail regression coverage.
    await page.setViewportSize({ width: 390, height: 844 })
    await page.waitForTimeout(250)
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    await page.goto(origin + '/workbench/#18')
    await page.getByRole('button', { name: '模拟接受变更' }).waitFor()
    await page.getByRole('button', { name: '返回代码工作台' }).click()
    assert.equal(new URL(page.url()).hash, '#local')
    assert.deepEqual(errors, [])
    assert.deepEqual(external, [], '离线 smoke 不得请求外部服务')
    console.log('PASS: desktop sidebar, whole-repo analysis report, two-file diff, real Node failure/revision/pass/accept, branch check, S6 parallel offline plan, narrow layout, mock detail; no external requests')
  } finally {
    await browser?.close()
    host.stdin.end()
    await ended
    fs.rmSync(temp, { recursive: true, force: true })
  }
}
run().catch(error => { console.error(error); process.exitCode = 1 })
