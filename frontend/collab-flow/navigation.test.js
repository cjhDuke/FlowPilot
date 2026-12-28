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

test('协作工作台复选框筛选、空态与聚焦拖拽保持', async t => {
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
  const checkbox = label => page.getByRole('checkbox', { name: `按状态筛选：${label}` })
  const mainCards = page.locator('.fw-main-agent-node')
  const card = page.locator('.fw-main-agent-node .fw-node-title').first()
  const back = page.locator('.cf-back')
  const runningFilter = checkbox('执行中')
  const queuedFilter = checkbox('排队中')
  const doneFilter = checkbox('已完成')

  await doneFilter.waitFor()
  assert.equal(await runningFilter.isChecked(), true)
  assert.equal(await queuedFilter.isChecked(), true)
  assert.equal(await doneFilter.isChecked(), true)
  assert.match(await runningFilter.locator('..').innerText(), /执行中\s*1/)
  assert.match(await queuedFilter.locator('..').innerText(), /排队中\s*1/)
  assert.match(await doneFilter.locator('..').innerText(), /已完成\s*1/)
  const summary = await page.locator('.cf-summary-text').textContent()
  assert.match(summary, /执行中 1/)
  assert.match(summary, /排队中 1/)
  assert.equal(await mainCards.count(), 3)

  await doneFilter.uncheck()
  await queuedFilter.uncheck()
  await page.waitForTimeout(500)
  assert.equal(await mainCards.count(), 1)
  await button('展开子 Agent').click()
  await page.waitForTimeout(500)
  assert.equal(await mainCards.count(), 1)
  assert.equal(await page.locator('.fw-sub-agent-node').count(), 1)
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
  assert.equal(await checkbox('已完成').isChecked(), false)
  assert.equal(await checkbox('排队中').isChecked(), false)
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

  const filterLayout = await page.evaluate(() => {
    const rect = element => {
      const box = element.getBoundingClientRect()
      return { left: box.left, right: box.right, top: box.top, bottom: box.bottom }
    }
    const checks = [...document.querySelectorAll('.cf-status-check')]
    return {
      viewport: window.innerWidth,
      scrollWidth: document.documentElement.scrollWidth,
      toolbar: rect(document.querySelector('.cf-toolbar')),
      left: rect(document.querySelector('.cf-top-left')),
      right: rect(document.querySelector('.cf-top-right')),
      checks: checks.map(element => ({
        ...rect(element),
        overflow: element.scrollWidth - element.clientWidth,
      })),
    }
  })
  assert.ok(filterLayout.scrollWidth <= filterLayout.viewport)
  assert.ok(filterLayout.toolbar.left >= 0 && filterLayout.toolbar.right <= filterLayout.viewport + 1)
  assert.equal(filterLayout.checks.length, 8)
  assert.ok(filterLayout.checks.every(box =>
    box.left >= 0 && box.right <= filterLayout.viewport + 1 && box.overflow <= 1))
  const pillsSeparate = filterLayout.left.right <= filterLayout.right.left + 1
    || filterLayout.right.right <= filterLayout.left.left + 1
    || filterLayout.left.bottom <= filterLayout.right.top + 1
    || filterLayout.right.bottom <= filterLayout.left.top + 1
  assert.ok(pillsSeparate)

  await checkbox('执行中').uncheck()
  await page.locator('.cf-empty-card').waitFor()
  assert.equal(await page.locator('.cf-empty-title').textContent(), '当前筛选条件下暂无对话')
  assert.equal(await mainCards.count(), 0)
  await button('显示全部状态').click()
  await page.waitForTimeout(500)
  assert.equal(await checkbox('执行中').isChecked(), true)
  assert.equal(await checkbox('排队中').isChecked(), true)
  assert.equal(await checkbox('已完成').isChecked(), true)
  assert.equal(await mainCards.count(), 3)
  assert.equal(await page.locator('.fw-sub-agent-node').count(), 1)
  assert.deepEqual(errors, [])
})
