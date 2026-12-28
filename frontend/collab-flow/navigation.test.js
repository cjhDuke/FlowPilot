import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { join, parse } from 'node:path'
import { chromium } from 'playwright-core'

function installedEdge() {
  if (process.platform !== 'win32') return ''
  const drive = parse(process.env.SystemRoot || process.env.WINDIR || 'C:\\Windows').root
  return [
    join(drive, 'Program Files (x86)', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    join(drive, 'Program Files', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    process.env.LOCALAPPDATA && join(process.env.LOCALAPPDATA, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
  ].find(path => path && existsSync(path)) || ''
}

test('协作工作台聚焦、对话与返回保留原总览', async t => {
  const edgePath = installedEdge()
  const browser = await chromium.launch(edgePath ? { executablePath: edgePath } : { channel: 'msedge' })
  t.after(() => browser.close())
  const page = await browser.newPage({ viewport: { width: 1100, height: 800 } })
  page.setDefaultTimeout(4500)
  const errors = []
  page.on('pageerror', error => { errors.push(error.message); t.diagnostic(error.stack) })
  await page.route('**/*', route => {
    const file = new URL(route.request().url()).pathname.slice(1)
    if (!file) return route.fulfill({ contentType: 'text/html', body:
      '<!doctype html><link rel="stylesheet" href="/collab-flow.css"><body style="margin:0;height:100vh"><div id="root" style="height:100%"></div>' })
    if (!['collab-flow.js', 'collab-flow.css', 'sheet-motion.js'].includes(file)) return route.abort()
    return route.fulfill({ path: join(import.meta.dirname, '../dist', file) })
  })
  await page.goto('https://workbench.test/')
  await page.evaluate(async () => {
    const { mountCollabFlow } = await import('/collab-flow.js')
    mountCollabFlow(document.querySelector('#root'), {
      mainAgents: [
        {
          id: 'a',
          title: '需求分析板块改进'.repeat(8),
          status: 'running',
          context_packet: { task_states: { s: { id: 's', title: '检查', status: 'queued' } } },
        },
        { id: 'b', title: '已完成需求', status: 'done' },
        { id: 'c', title: '排队中的需求', status: 'queued' },
      ],
      onOpenMainAgent: (...args) => { window.conversation = args },
      onOpenSubAgent: (...args) => { window.subConversation = args },
    })
  })
  const button = name => page.getByRole('button', { name, exact: true })
  const card = page.locator('.fw-main-agent-node .fw-node-title').first()
  const back = button('返回活跃总览')
  const summary = await page.locator('.cf-summary-text').textContent()
  assert.match(summary, /执行中 1/)
  assert.match(summary, /排队中 1/)
  await button('仅活跃').click()
  await button('展开子 Agent').click()
  await page.waitForTimeout(500)
  const initial = await card.boundingBox()
  await page.mouse.move(initial.x + 20, initial.y + 10)
  await page.mouse.down()
  await page.mouse.move(initial.x + 80, initial.y + 10, { steps: 8 })
  await page.mouse.up()
  const moved = await card.boundingBox()
  assert.ok(moved.x > initial.x + 45)
  await card.click()
  await back.waitFor()
  assert.equal(await page.locator('.cf-expand-toggle').count(), 0)
  await page.locator('.cf-conversation').click()
  assert.deepEqual(await page.evaluate(() => window.conversation), ['a', true])
  await page.waitForTimeout(450)
  await back.click()
  await page.waitForTimeout(400)
  assert.equal(await button('仅活跃').getAttribute('aria-pressed'), 'true')
  assert.equal(await button('收起子 Agent').getAttribute('aria-pressed'), 'true')
  assert.ok(Math.abs((await card.boundingBox()).x - moved.x) < 2)
  await card.click()
  await back.waitFor()
  await page.locator('.fw-sub-agent-node').click()
  const drawer = page.locator('.cf-drawer')
  await drawer.waitFor()
  assert.equal(await drawer.getByRole('button', { name: '时间线', exact: true }).count(), 0)
  assert.match(await drawer.textContent(), /执行过程、结果与工作区事实请在对应会话中查看/)
  await drawer.getByRole('button', { name: '进入子会话', exact: true }).click()
  assert.deepEqual(await page.evaluate(() => window.subConversation), ['a', 's'])
  await page.keyboard.press('Escape')
  await drawer.waitFor({ state: 'hidden' })
  assert.ok(await back.isVisible())
  await page.setViewportSize({ width: 320, height: 650 })
  const action = await page.locator('.cf-conversation').boundingBox()
  assert.ok(action.x + action.width <= 320)
  assert.ok(Math.abs(action.y - (await back.boundingBox()).y) < 2)
  await button('更多操作').click()
  await page.keyboard.press('Escape')
  assert.equal(await button('更多操作').getAttribute('aria-expanded'), 'false')
  assert.ok(await back.isVisible())
  await page.keyboard.press('Escape')
  await button('收起子 Agent').waitFor()
  assert.deepEqual(errors, [])
})
