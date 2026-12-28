const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const root = path.resolve(__dirname, '..')
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'flowpilot-kanban-create-'))
  const database = path.join(temp, 'test.sqlite3')
  const attachment = path.join(temp, '验收附件.txt')
  fs.writeFileSync(attachment, '合成验收附件\n', 'utf8')
  const bundled = path.join(root, 'runtime', 'python.exe')
  const venv = path.join(
    root,
    '.venv',
    process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
  )
  const python = process.env.FLOWPILOT_PYTHON
    || [venv, bundled].find(candidate => fs.existsSync(candidate))
    || 'python'
  const server = spawn(python, [path.join(root, 'desktop', 'host.py')], {
    cwd: root,
    env: {
      ...process.env,
      FLOWPILOT_DB: database,
      FLOWPILOT_PREVIEW: '0',
      FLOWPILOT_GITHUB_AUTO_SYNC: '0',
      PYTHONDONTWRITEBYTECODE: '1',
    },
    stdio: ['pipe', 'pipe', 'pipe'],
  })
  server.stderr.pipe(process.stderr)
  const exited = once(server, 'close')
  let browser
  try {
    const url = await Promise.race([
      once(server.stdout, 'data').then(([buffer]) => buffer.toString().trim()),
      exited.then(() => { throw new Error('FlowPilot host exited before startup') }),
    ])
    const origin = new URL(url).origin
    const saved = await fetch(origin + '/api/kanban/settings', {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        repo: root,
        source: 'local',
        github_remote: 'upstream',
        init_git: false,
      }),
    })
    assert.equal(saved.status, 200, await saved.text())

    browser = await chromium.launch({ channel: 'msedge', headless: true })
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
    page.setDefaultTimeout(12000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    page.on('request', request => {
      if (/^https?:/.test(request.url()) && new URL(request.url()).origin !== origin) {
        errors.push('Unexpected external request: ' + request.url())
      }
    })
    await page.route(/\/api\/kanban(?:\/create-with-attachments)?(?:\?.*)?$/, async route => {
      const request = route.request()
      const pathname = new URL(request.url()).pathname
      const createPath = pathname === '/api/kanban'
        || pathname === '/api/kanban/create-with-attachments'
      if (request.method() === 'POST' && createPath) {
        await new Promise(resolve => setTimeout(resolve, 2000))
      }
      await route.continue()
    })

    await page.goto(url)
    await page.waitForSelector('.fp-shell')
    await page.locator('.main-nav').getByText('需求看板', { exact: true }).click()
    await page.getByRole('heading', { name: '需求看板' }).waitFor()

    async function openCreate(title) {
      await page.getByRole('button', { name: '新建需求', exact: true }).click()
      const modal = page.locator('dialog[open]').filter({ hasText: '新建需求' })
      await modal.waitFor()
      await modal.getByRole('textbox', { name: '需求标题' }).first().fill(title)
      return modal
    }

    const firstTitle = '验收：后台创建后切换页面'
    let modal = await openCreate(firstTitle)
    await modal.getByRole('button', { name: '保存', exact: true }).first().click()
    const firstBusy = page.locator('.fp-claim-notices .fp-agent-notice.busy')
      .filter({ hasText: `正在创建「${firstTitle}」` })
    await firstBusy.waitFor()
    const noticeBox = await firstBusy.boundingBox()
    assert.ok(
      noticeBox && noticeBox.x > 900 && noticeBox.y > 650,
      `通知未固定在右下角：${JSON.stringify(noticeBox)}`,
    )
    assert.match(await firstBusy.innerText(), /已用时 \d+ 秒/)
    await page.locator('dialog[open]').waitFor({ state: 'detached' })
    await firstBusy.getByRole('button', { name: '关闭提示' }).first().click()
    await page.locator('.fp-claim-notices .fp-agent-notice.busy')
      .filter({ hasText: `正在创建「${firstTitle}」` }).waitFor({ state: 'detached' })

    await page.locator('.main-nav').getByText('主 Agent', { exact: true }).click()
    await page.locator('.fp-claim-notices .fp-agent-notice.success')
      .filter({ hasText: `已创建「${firstTitle}」。` }).waitFor()
    await page.locator('.main-nav').getByText('需求看板', { exact: true }).click()
    await page.getByRole('heading', { name: '需求看板' }).waitFor()
    await page.getByText(firstTitle, { exact: true }).first().waitFor()

    const secondTitle = '验收：带附件后台创建'
    modal = await openCreate(secondTitle)
    await modal.locator('input[type=file]').first().setInputFiles(attachment)
    await modal.getByText('验收附件.txt', { exact: true }).first().waitFor()
    await modal.getByRole('button', { name: '保存', exact: true }).first().click()
    const secondBusy = page.locator('.fp-claim-notices .fp-agent-notice.busy')
      .filter({ hasText: `正在创建「${secondTitle}」` })
    await secondBusy.waitFor()
    assert.match(await secondBusy.innerText(), /正在上传附件并保存/)
    await page.locator('dialog[open]').waitFor({ state: 'detached' })
    await page.locator('.fp-claim-notices .fp-agent-notice.success')
      .filter({ hasText: `已创建「${secondTitle}」，已上传 1 个附件。` }).waitFor()
    await page.getByText(secondTitle, { exact: true }).first().waitFor()

    assert.deepEqual(errors, [])
    console.log('需求创建后台执行验收通过')
  } finally {
    if (browser) await browser.close().catch(() => {})
    server.stdin.end()
    if (server.exitCode === null) server.kill()
    await Promise.race([
      exited,
      new Promise(resolve => setTimeout(resolve, 3000)),
    ])
  }
}

main().catch(error => {
  console.error(error)
  process.exitCode = 1
})
