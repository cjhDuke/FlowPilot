const { chromium } = require('playwright-core')
const { spawn, execFileSync } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')

async function run() {
  const root = path.resolve(__dirname, '..')
  const temp = fs.mkdtempSync(path.join(root, '.workbench-smoke-'))
  const repo = path.join(temp, 'repo')
  fs.mkdirSync(repo)
  const git = (...args) => execFileSync('git', ['-C', repo, ...args], { encoding: 'utf8' })
  git('init', '-b', 'main')
  git('config', 'core.autocrlf', 'false')
  git('config', 'user.name', 'FlowPilot Smoke')
  git('config', 'user.email', 'smoke@example.invalid')
  fs.writeFileSync(path.join(repo, 'alpha.js'), 'export const alpha = 1\n')
  fs.writeFileSync(path.join(repo, 'beta.js'), 'export const beta = 2\n')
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
    context.setDefaultTimeout(8000)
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
    await frame.getByRole('button', { name: '仓库详情' }).waitFor()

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
    await frame.getByRole('button', { name: '返回修改表单' }).click()

    // Keep independent embedded/narrow viewport and demo detail regression coverage.
    await page.setViewportSize({ width: 390, height: 844 })
    await page.waitForTimeout(250)
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    await page.goto(origin + '/workbench/')
    await page.getByRole('heading', { name: '代码工作台' }).waitFor()
    await page.getByRole('button', { name: '仓库详情' }).click()
    await page.getByText('根目录：' + repo).waitFor()
    await page.getByRole('button', { name: '收起详情' }).click()
    await page.goto(origin + '/workbench/#18')
    await page.getByRole('button', { name: '模拟接受变更' }).waitFor()
    await page.getByRole('button', { name: '返回代码工作台' }).click()
    assert.equal(new URL(page.url()).hash, '#local')
    assert.deepEqual(errors, [])
    assert.deepEqual(external, [], '离线 smoke 不得请求外部服务')
    console.log('PASS: desktop sidebar, whole-repo analysis report, isolated two-file diff/review/return, narrow layout, mock detail; no external requests')
  } finally {
    await browser?.close()
    host.stdin.end()
    await ended
    fs.rmSync(temp, { recursive: true, force: true })
  }
}
run().catch(error => { console.error(error); process.exitCode = 1 })
