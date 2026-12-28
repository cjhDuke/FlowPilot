const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')

const SECRETS = [
  'sk-demo-1234567890abcdef',
  'ghp_demo1234567890abcdef',
  'DemoUser',
  'BEGIN PRIVATE KEY',
]

function waitForUrl(server) {
  return new Promise((resolve, reject) => {
    let buffer = ''
    const timer = setTimeout(() => {
      cleanup()
      reject(new Error('FlowPilot host did not print a local URL in time'))
    }, 20000)
    const onData = chunk => {
      buffer += chunk.toString()
      const match = buffer.match(/https?:\/\/127\.0\.0\.1:\d+\//)
      if (!match) return
      cleanup()
      resolve(match[0])
    }
    const onExit = () => {
      cleanup()
      reject(new Error('FlowPilot host exited before startup'))
    }
    function cleanup() {
      clearTimeout(timer)
      server.stdout.off('data', onData)
      server.off('exit', onExit)
    }
    server.stdout.on('data', onData)
    server.once('exit', onExit)
  })
}

async function stopServer(server, exitPromise) {
  server.stdin.end()
  await Promise.race([
    exitPromise.catch(() => {}),
    new Promise(resolve => setTimeout(resolve, 5000)),
  ])
  if (server.exitCode === null) server.kill()
}

async function run() {
  const root = path.resolve(__dirname, '..')
  const python = process.env.FLOWPILOT_PYTHON
    || path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  const database = path.join(root, 'data', 'worktrees', 'log-export-demo.sqlite3')
  fs.mkdirSync(path.dirname(database), {recursive: true})

  const server = spawn(python, [path.join(root, 'desktop', 'host.py')], {
    cwd: root,
    env: {
      ...process.env,
      FLOWPILOT_DB: database,
      FLOWPILOT_LOG_SAMPLES: '1',
      FLOWPILOT_PREVIEW: '0',
      PYTHONDONTWRITEBYTECODE: '1',
    },
    stdio: ['pipe', 'pipe', 'pipe'],
  })
  server.stderr.pipe(process.stderr)
  const exitPromise = once(server, 'exit')
  let browser

  try {
    const url = await waitForUrl(server)
    browser = await chromium.launch({channel: 'msedge', headless: true})
    const context = await browser.newContext({
      viewport: {width: 1440, height: 900},
      acceptDownloads: true,
    })
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    page.on('console', message => {
      if (message.type() === 'error') errors.push(message.text())
    })
    page.on('request', request => {
      if (/^https?:/.test(request.url()) && new URL(request.url()).origin !== new URL(url).origin) {
        errors.push('External request: ' + request.url())
      }
    })
    page.setDefaultTimeout(12000)

    await page.goto(url, {waitUntil: 'domcontentloaded'})
    const entry = page.locator('.main-nav .fp-log-export-key')
    await entry.waitFor()
    assert.equal(await entry.isVisible(), true)
    await entry.click()

    const rows = page.locator('dialog[open] .log-export-module')
    await rows.first().waitFor()
    assert.equal(await rows.count(), 6)
    assert.equal(
      await page.locator('dialog[open] .log-export-module input[type=checkbox]:checked').count(),
      6,
    )

    const modalText = await page.locator('dialog[open]').innerText()
    for (const secret of SECRETS) assert.equal(modalText.includes(secret), false)

    await rows.nth(3).locator('input[type=checkbox]').uncheck()
    const buttons = page.locator('dialog[open] .lg-modal-footer button')
    await buttons.nth(1).click()
    const preview = page.locator('dialog[open] .log-export-preview')
    await preview.waitFor()
    const previewText = await preview.innerText()
    assert.match(previewText, /已选模块\s*5 个/)
    assert.match(previewText, /包含条数\s*10 条/)
    assert.match(previewText, /自动脱敏\s*[1-9]\d* 次/)

    const previewCode = await page.locator('dialog[open] .log-export-preview-code').innerText()
    assert.ok(previewCode.includes('[REDACTED_SECRET]'))
    assert.ok(previewCode.includes('<USER>'))
    assert.ok(previewCode.includes('[REDACTED_PRIVATE_KEY]'))

    const downloadPromise = page.waitForEvent('download')
    await buttons.nth(2).click()
    const download = await downloadPromise
    const downloaded = fs.readFileSync(await download.path(), 'utf8')
    const payload = JSON.parse(downloaded)
    assert.equal(payload.format, 'flowpilot-masked-logs-v1')
    assert.deepEqual(
      payload.modules.map(module => module.id),
      ['main_agent', 'conflict', 'changes', 'parallel', 'workflow'],
    )
    for (const secret of SECRETS) assert.equal(downloaded.includes(secret), false)
    assert.equal(download.suggestedFilename().startsWith('flowpilot-masked-logs-'), true)

    await page.keyboard.press('Escape')
    await page.waitForTimeout(450)
    await page.setViewportSize({width: 390, height: 844})
    await page.reload({waitUntil: 'domcontentloaded'})
    const mobileEntry = page.locator('.mobile-nav .fp-log-export-key')
    await mobileEntry.waitFor()
    assert.equal(await mobileEntry.isVisible(), true)
    await mobileEntry.click()
    await page.locator('dialog[open] .log-export-module').first().waitFor()
    await page.waitForTimeout(600)
    const layout = await page.evaluate(() => {
      const dialog = document.querySelector('dialog[open]')
      const rect = dialog?.getBoundingClientRect()
      return {
        overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
        dialogWidth: rect ? Math.round(rect.width) : 0,
      }
    })
    assert.equal(layout.overflow, false)
    assert.ok(layout.dialogWidth > 0 && layout.dialogWidth <= 390)
    assert.deepEqual(errors, [])
    console.log('PASS: masked log export modules, preview, download, redaction and mobile layout')
  } finally {
    await browser?.close().catch(() => {})
    await stopServer(server, exitPromise)
  }
}

run().catch(error => {
  console.error(error)
  process.exitCode = 1
})
