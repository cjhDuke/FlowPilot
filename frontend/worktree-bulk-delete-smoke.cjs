const {chromium} = require('playwright-core')
const {execFileSync, spawn} = require('node:child_process')
const {once} = require('node:events')
const {createInterface} = require('node:readline')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const assert = require('node:assert/strict')

const root = path.resolve(__dirname, '..')
const interactive = process.argv.includes('--interactive')
const noticeOnly = process.argv.includes('--notice')

function findPython() {
  const candidates = [
    process.env.FLOWPILOT_PYTHON,
    path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'),
    path.join(root, 'runtime/python.exe'),
  ].filter(Boolean)
  return candidates.find(candidate => fs.existsSync(candidate)) || 'python'
}

function createFixture() {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'flowpilot-worktree-batch-'))
  const repo = path.join(temp, 'demo-repo')
  fs.mkdirSync(repo)
  const git = (...args) => execFileSync('git', ['-C', repo, ...args], {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  git('init', '-b', 'main')
  if (noticeOnly) return {temp, repo}
  git('config', 'core.autocrlf', 'false')
  git('config', 'user.name', 'FlowPilot Smoke')
  git('config', 'user.email', 'smoke@example.invalid')
  fs.writeFileSync(path.join(repo, 'README.md'), '# Worktree batch delete fixture\n')
  git('add', '.')
  git('commit', '-m', 'fixture base')
  const branches = [
    'feature/one',
    'feature/two',
    'feature/three',
    'feature/four',
    'feature/five',
    'feature/six',
    'feature/seven',
    'feature/eight',
  ]
  for (const [index, branch] of branches.entries()) {
    git('worktree', 'add', '-b', branch, path.join(temp, `wt-${index + 1}`), 'main')
  }
  return {temp, repo, count: branches.length}
}

function layoutMetrics() {
  const confirm = document.querySelector('#gt-worktree-batch-confirm')
  const bar = document.querySelector('.gt-worktree-batchbar')
  const list = document.querySelector('.gt-worktree-list')
  const body = confirm?.querySelector('.gt-worktree-batch-confirm-body')
  const submit = confirm?.querySelector('button[type=submit]')
  const modalBody = confirm?.closest('.lg-modal-body')
  const modal = confirm?.closest('.lg-modal-card')
  const box = element => {
    if (!element) return null
    const rect = element.getBoundingClientRect()
    return {
      top: rect.top,
      bottom: rect.bottom,
      left: rect.left,
      right: rect.right,
      width: rect.width,
      height: rect.height,
    }
  }
  return {
    bar: box(bar),
    confirm: box(confirm),
    list: box(list),
    body: box(body),
    submit: box(submit),
    modalBody: box(modalBody),
    modal: box(modal),
    modalOverflow: modal ? modal.scrollWidth - modal.clientWidth : 0,
    bodyScrolls: body ? body.scrollHeight > body.clientHeight : false,
    viewport: {width: innerWidth, height: innerHeight},
  }
}

function assertNearby(metrics, label) {
  assert.ok(metrics.confirm && metrics.bar && metrics.list && metrics.submit, `${label}: 缺少布局节点`)
  assert.ok(metrics.confirm.top >= metrics.bar.bottom - 1,
    `${label}: 确认区不应压住顶部操作栏 ${JSON.stringify(metrics)}`)
  assert.ok(metrics.confirm.top - metrics.bar.bottom <= 16,
    `${label}: 确认区应与顶部操作栏紧邻 ${JSON.stringify(metrics)}`)
  assert.ok(metrics.confirm.bottom <= metrics.list.top + 1,
    `${label}: 确认区应位于工作树列表之前 ${JSON.stringify(metrics)}`)
  assert.ok(metrics.submit.bottom <= metrics.confirm.bottom + 1,
    `${label}: 确认按钮应位于确认区内 ${JSON.stringify(metrics)}`)
  assert.ok(metrics.submit.bottom <= metrics.viewport.height && metrics.submit.top >= 0,
    `${label}: 确认按钮应在视口内可见 ${JSON.stringify(metrics)}`)
  if (metrics.modalBody) {
    assert.ok(metrics.submit.bottom <= metrics.modalBody.bottom + 1,
      `${label}: 确认按钮不应被弹窗滚动区域裁掉 ${JSON.stringify(metrics)}`)
  }
  assert.ok(metrics.modalOverflow <= 1,
    `${label}: 工作树弹窗出现横向溢出 ${JSON.stringify(metrics)}`)
}

async function settleMotion(page) {
  await page.waitForFunction(() => !document.querySelector('.fp-reveal-sheet'))
}

async function checkDeleteNotice(page) {
  const job = {job_id: 'attempt-1', status: 'failed', path: 'demo-wt', error: 'WinError 32 文件占用'}
  await page.route('**/git/worktrees/delete/jobs*', route => route.fulfill({json: {items: [job]}}))
  const openTree = async () => {
    await page.locator('.main-nav').getByText('Git 树', {exact: true}).click()
    await page.locator('.git-refresh-btn').waitFor()
    await page.getByRole('button', {name: '工作树', exact: true}).waitFor()
  }
  const notice = page.locator('.git-notice').filter({hasText: job.error})
  await openTree()
  await notice.waitFor()
  if (interactive) {
    console.log('已模拟删除失败，刷新页面检查提示不再出现。关闭浏览器退出。')
    await page.waitForEvent('close', {timeout: 0})
    return
  }
  await notice.waitFor({state: 'hidden'})
  await Promise.all([
    page.waitForResponse(response => response.url().includes('/git/topology?')),
    page.locator('.git-refresh-btn').click(),
  ])
  await page.locator('.git-refresh-btn:not(.spinning)').waitFor()
  assert.equal(await notice.count(), 0)
  await page.reload()
  await openTree()
  await page.getByRole('button', {name: '工作树', exact: true}).click()
  await settleMotion(page)
  assert.equal(await notice.count(), 0)
  job.job_id = 'attempt-2'
  await page.reload()
  await openTree()
  await notice.waitFor()
  console.log('PASS: 同一次删除失败刷新不重播，新任务仍提示')
}

async function run() {
  const {temp, repo, count} = createFixture()
  const host = spawn(findPython(), [path.join(root, 'desktop', 'host.py')], {
    cwd: root,
    env: {
      ...process.env,
      FLOWPILOT_DB: path.join(temp, 'smoke.sqlite3'),
      FLOWPILOT_GITHUB_AUTO_SYNC: '0',
      FLOWPILOT_GITHUB_SYNC_INTERVAL: '0',
      FLOWPILOT_PREVIEW: '0',
      PYTHONDONTWRITEBYTECODE: '1',
    },
    stdio: ['pipe', 'pipe', 'pipe'],
  })
  host.stderr.pipe(process.stderr)
  const ended = once(host, 'close')
  let browser
  try {
    const lines = createInterface({input: host.stdout})
    const first = await Promise.race([
      lines[Symbol.asyncIterator]().next(),
      ended.then(() => { throw Error('FlowPilot 启动失败') }),
    ])
    const origin = new URL(first.value.trim()).origin
    assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)

    browser = await chromium.launch({channel: 'msedge', headless: !interactive})
    const context = await browser.newContext({viewport: {width: 1280, height: 900}})
    context.setDefaultTimeout(noticeOnly ? 60000 : 20000)
    const errors = []
    const external = []
    context.on('page', page => page.on('pageerror', error => errors.push(error.message)))
    await context.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin !== origin) {
        external.push(url.href)
        return route.abort()
      }
      return route.continue()
    })
    const page = await context.newPage()
    if (noticeOnly) page.on('pageerror', error => console.error(error.stack))
    await page.goto(origin)
    await page.getByRole('button', {name: '项目设置'}).click()
    await settleMotion(page)
    const projectDialog = page.locator('dialog[open]').filter({hasText: '项目设置'}).last()
    await projectDialog.locator('input[aria-label="项目路径"]:visible').fill(repo)
    await projectDialog.getByRole('button', {name: '保存项目', exact: true}).click()
    await settleMotion(page)
    await page.locator('.fp-project-name').filter({hasText: 'demo-repo'}).waitFor()

    if (noticeOnly) {
      await checkDeleteNotice(page)
      assert.deepEqual(errors, [])
      assert.deepEqual(external, [])
      return
    }

    await page.locator('.main-nav').getByText('Git 树', {exact: true}).click()
    await page.getByRole('button', {name: '工作树', exact: true}).waitFor()
    await page.getByRole('button', {name: '工作树', exact: true}).click()
    await settleMotion(page)
    const modal = page.locator('dialog[open]').filter({hasText: '工作树管理'}).last()
    await modal.getByLabel('选择全部可删除工作树').check()
    await modal.getByRole('button', {name: `批量删除所选（${count}）`, exact: true}).click()
    await modal.locator('#gt-worktree-batch-confirm').waitFor()

    const wide = await page.evaluate(layoutMetrics)
    assertNearby(wide, '宽屏')
    assert.equal(wide.bodyScrolls, true, '多个待删除工作树应在确认区内滚动')
    assert.equal(
      await modal.getByRole('button', {name: `确认删除 ${count} 个工作树`, exact: true}).isEnabled(),
      true,
    )
    if (process.env.FLOWPILOT_SHOTS) {
      fs.mkdirSync(process.env.FLOWPILOT_SHOTS, {recursive: true})
      await modal.screenshot({
        path: path.join(process.env.FLOWPILOT_SHOTS, 'worktree-batch-delete-wide.png'),
        animations: 'disabled',
      })
    }

    await page.setViewportSize({width: 390, height: 844})
    await page.waitForTimeout(150)
    assertNearby(await page.evaluate(layoutMetrics), '窄屏')
    if (process.env.FLOWPILOT_SHOTS) {
      await modal.screenshot({
        path: path.join(process.env.FLOWPILOT_SHOTS, 'worktree-batch-delete-narrow.png'),
        animations: 'disabled',
      })
    }

    if (interactive) {
      console.log('合成工作树管理页面已打开，关闭浏览器退出。')
      await page.waitForEvent('close', {timeout: 0})
    } else {
      await modal.getByRole('button', {name: '收起批量删除', exact: true}).click()
      await modal.locator('#gt-worktree-batch-confirm').waitFor({state: 'detached'})
      assert.equal(await modal.locator('.gt-worktree-list').count(), 1)
    }
    assert.deepEqual(errors, [])
    assert.deepEqual(external, [], '验收用例不得请求外部网络')
    console.log('PASS: 批量删除确认区紧邻顶部操作栏，宽屏与窄屏确认按钮均无需滚过工作树列表')
  } finally {
    await browser?.close()
    host.stdin.end()
    await ended.catch(() => {})
    if (!noticeOnly) fs.rmSync(temp, {recursive: true, force: true})
  }
}

run().catch(error => {
  console.error(error)
  process.exitCode = 1
})
