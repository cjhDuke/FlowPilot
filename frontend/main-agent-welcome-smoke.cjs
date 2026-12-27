const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { existsSync } = require('node:fs')
const { join, parse, resolve } = require('node:path')
const assert = require('node:assert/strict')

function installedEdge() {
  if (process.platform !== 'win32') return ''
  const drive = parse(process.env.SystemRoot || process.env.WINDIR || 'C:\\Windows').root
  return [
    join(drive, 'Program Files (x86)', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    join(drive, 'Program Files', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    process.env.LOCALAPPDATA && join(process.env.LOCALAPPDATA, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
  ].find(path => path && existsSync(path)) || ''
}

async function checkWelcome() {
  const root = resolve(__dirname, '..')
  const server = spawn(process.env.FLOWPILOT_PYTHON || resolve(root, '.venv/Scripts/python.exe'),
    ['desktop/host.py'], { cwd: root, env: {
      ...process.env, PYTHONDONTWRITEBYTECODE: '1',
      FLOWPILOT_DB: resolve(root, 'data/worktrees', 'welcome-' + Date.now() + '.db')
    } })
  const exit = once(server, 'exit')
  server.stderr.pipe(process.stderr)
  let browser
  try {
    const url = await Promise.race([
      once(server.stdout, 'data').then(([data]) => data.toString().trim()),
      exit.then(() => { throw Error('服务启动失败') })
    ])
    const edgePath = installedEdge()
    browser = await chromium.launch(edgePath ? { executablePath: edgePath } : { channel: 'msedge' })
    const page = await browser.newPage()
    page.setDefaultTimeout(8000)
    await page.goto(url)
    await page.getByText('主 Agent', { exact: true }).first().click()
    const tabs = page.locator('.ma-roster-segmented')
    await tabs.getByText('已归档 0').first().click()
    await page.getByText('暂无归档会话', { exact: true }).waitFor()
    await tabs.getByText('会话 0', { exact: true }).first().click()
    await page.locator('.ma-welcome-actions').getByText('打开需求看板').first().waitFor()
    for (const width of [1420, 900, 375]) {
      await page.setViewportSize({ width, height: 780 })
      await tabs.waitFor({ state: width > 740 ? 'visible' : 'hidden' })
      await page.waitForFunction(() => {
        const rect = s => document.querySelector(s).getBoundingClientRect()
        const card = rect('.ma-welcome')
        const area = rect('.ma-workspace')
        return Math.abs(card.x + card.width / 2 - area.x - area.width / 2) < 3 &&
          card.bottom - rect('.ma-welcome-actions').bottom >= 20 &&
          rect('.ma-welcome-mark').top - card.top >= 20 && card.bottom <= innerHeight
      })
      assert.ok(await page.locator('.ma-welcome').evaluate(el => el.scrollWidth <= el.clientWidth))
    }
    console.log('主 Agent 空会话布局和归档切换通过')
  } finally {
    await browser?.close()
    server.stdin.end()
    await exit
  }
}

checkWelcome().catch(error => { console.error(error); process.exitCode = 1 })
