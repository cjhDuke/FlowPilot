const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { existsSync, mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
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

const agent = {
  id: 'synthetic-switch-session',
  requirement_title: '三栏切换稳定性合成用例',
  status: 'waiting',
  executor_kind: 'cli',
  executor_id: 'fixture-cli',
  branch: 'fixture/layout-switch',
  worktree_path: 'C:\\FlowPilotFixture\\layout-switch',
  workspace_exists: true,
  workspace_released: false,
  archived: false,
  requirement_status: 'doing',
  state_revision: 1,
  execution_modes: ['readonly', 'code'],
}

const routeFixture = {
  task_type: 'code_research',
  title: '代码调研',
  description: '只读定位实现、测试与证据。',
  permission: 'readonly',
  preferred_detail: null,
  fallback_details: [],
  hard_conditions: {
    worktree_access: true,
    source_differs: false,
    adaptive: true,
    min_aesthetic: null,
  },
  expected_output: '文件与证据',
  ratings: [],
}

const secondAgent = {
  ...agent,
  id: 'synthetic-switch-second',
  requirement_title: '左侧会话直达合成用例',
  branch: 'fixture/layout-switch-second',
}

async function mockMainAgentApi(page) {
  const detailRequests = []
  const sessions = new Map([[agent.id, agent], [secondAgent.id, secondAgent]])
  await page.route('**/api/workbench/**', async route => {
    const url = new URL(route.request().url())
    const path = url.pathname.replace(/^\/api\/workbench/, '')
    const json = body => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
    if (path === '/main-agents') return json({items: [agent, secondAgent]})
    if (path === '/main-agents/executors') {
      return json({
        api: [],
        cli: [{
          id: 'fixture-cli',
          kind: 'cli',
          name: 'Fixture CLI',
          available: true,
          execution_modes: ['readonly', 'code'],
          supports_reasoning_effort: false,
        }],
      })
    }
    if (/^\/main-agents\/[^/]+\/timeline$/.test(path)) {
      return json({messages: [], events: [], tasks: [], task_states: {}, cursor: '', more: false})
    }
    if (/^\/main-agents\/[^/]+\/attachments$/.test(path)) return json({attachments: []})
    if (/^\/main-agents\/[^/]+\/workspace\/cleanup$/.test(path)) return json({active: null, latest: null})
    const sessionMatch = path.match(/^\/main-agents\/([^/]+)$/)
    if (sessionMatch) {
      detailRequests.push(path)
      return json({session: sessions.get(decodeURIComponent(sessionMatch[1])) || agent})
    }
    if (path === '/conflict-agents/sessions') return json({sessions: []})
    if (path === '/overview') return json({})
    if (path === '/main-agent-rules') {
      return json({
        cli: [],
        api_profiles: [],
        candidates: {},
        routes: [routeFixture],
        tools: [],
        settings: {modules: [], max_unfinished_tasks: 16},
      })
    }
    if (path === '/scheduler/config') return json({max_concurrency: 4})
    return route.continue()
  })
  return {detailRequests}
}

async function layoutSnapshot(page) {
  return page.evaluate(() => {
    const rect = selector => {
      const box = document.querySelector(selector)?.getBoundingClientRect()
      if (!box) return null
      return {
        x: Math.round(box.x * 100) / 100,
        y: Math.round(box.y * 100) / 100,
        width: Math.round(box.width * 100) / 100,
        height: Math.round(box.height * 100) / 100,
      }
    }
    const headStyle = document.querySelector('.ma-session-head')
      ? getComputedStyle(document.querySelector('.ma-session-head'))
      : null
    return {
      view: document.querySelector('.ma-page')?.className || '',
      roster: rect('.ma-roster'),
      workspace: rect('.ma-workspace'),
      head: rect('.ma-session-head'),
      title: rect('.ma-session-title'),
      titleCount: document.querySelectorAll('.ma-view-collab .ma-session-title').length,
      headPaddingLeft: parseFloat(headStyle?.paddingLeft || '0'),
      headPaddingRight: parseFloat(headStyle?.paddingRight || '0'),
      tools: rect('.ma-session-tools'),
      switcher: rect('.ma-view-switch'),
      collabToolbar: rect('.cf-toolbar'),
      tabs: [...document.querySelectorAll('.ma-view-switch .lg-tab')].map(el => {
        const box = el.getBoundingClientRect()
        return {
          x: Math.round(box.x * 100) / 100,
          y: Math.round(box.y * 100) / 100,
          width: Math.round(box.width * 100) / 100,
          height: Math.round(box.height * 100) / 100,
        }
      }),
      thumb: rect('.ma-view-switch .lg-segmented-thumb'),
      node: rect('.ma-collab-stage .react-flow__node'),
    }
  })
}

function assertStable(baseline, current, label) {
  for (const key of ['head', 'tools', 'switcher']) {
    for (const edge of ['x', 'y', 'width', 'height']) {
      assert.ok(
        Math.abs(baseline[key][edge] - current[key][edge]) <= 1.5,
        `${label} 的 ${key}.${edge} 发生变化：${baseline[key][edge]} -> ${current[key][edge]}`,
      )
    }
  }
  for (const edge of ['y', 'width', 'height']) {
    assert.ok(
      Math.abs(baseline.thumb[edge] - current.thumb[edge]) <= 1.5,
      `${label} 的 thumb.${edge} 发生变化：${baseline.thumb[edge]} -> ${current.thumb[edge]}`,
    )
  }
  assert.equal(current.tabs.length, baseline.tabs.length, `${label} 的页签数量发生变化`)
  current.tabs.forEach((tab, index) => {
    for (const edge of ['x', 'y', 'width', 'height']) {
      assert.ok(
        Math.abs(baseline.tabs[index][edge] - tab[edge]) <= 1.5,
        `${label} 的第 ${index + 1} 个页签 ${edge} 发生变化`,
      )
    }
  })
}

function assertCollabStable(baseline, current, label) {
  for (const edge of ['x', 'width', 'height']) {
    assert.ok(
      Math.abs(baseline.switcher[edge] - current.switcher[edge]) <= 1.5,
      `${label} 的 switcher.${edge} 发生变化：${baseline.switcher[edge]} -> ${current.switcher[edge]}`,
    )
  }
  for (const edge of ['width', 'height']) {
    assert.ok(
      Math.abs(baseline.thumb[edge] - current.thumb[edge]) <= 1.5,
      `${label} 的 thumb.${edge} 发生变化：${baseline.thumb[edge]} -> ${current.thumb[edge]}`,
    )
  }
  assert.equal(current.tabs.length, baseline.tabs.length, `${label} 的页签数量发生变化`)
  current.tabs.forEach((tab, index) => {
    for (const edge of ['x', 'width', 'height']) {
      assert.ok(
        Math.abs(baseline.tabs[index][edge] - tab[edge]) <= 1.5,
        `${label} 的第 ${index + 1} 个页签 ${edge} 发生变化`,
      )
    }
  })
}

async function switchTo(page, label, view) {
  await page.locator('.ma-view-switch').getByRole('radio', {name: label}).click()
  await page.waitForFunction(expected => document.querySelector('.ma-page')?.classList.contains(expected), `ma-view-${view}`)
  if (view === 'collab') await page.locator('.cf-toolbar').waitFor()
  await page.waitForTimeout(450)
  return layoutSnapshot(page)
}

async function routeModalSnapshot(page) {
  return page.evaluate(() => {
    const modal = document.querySelector('.mar-route-modal:not(.fp-reveal-copy)')
    const backdrop = document.querySelector('.mar-route-modal-backdrop')
    const body = document.querySelector('.mar-route-modal-body')
    if (!modal || !backdrop || !body) return null
    const modalRect = modal.getBoundingClientRect()
    const backdropStyle = getComputedStyle(backdrop)
    return {
      modal: {
        x: modalRect.x,
        y: modalRect.y,
        width: modalRect.width,
        height: modalRect.height,
      },
      viewport: {width: innerWidth, height: innerHeight},
      display: getComputedStyle(modal).display,
      backdropAlignItems: backdropStyle.alignItems,
      backdropJustifyContent: backdropStyle.justifyContent,
      bodyOverflowY: getComputedStyle(body).overflowY,
      hasDrawer: Boolean(document.querySelector('.mar-route-drawer')),
    }
  })
}

async function checkRouteModal(page, width, height) {
  await page.setViewportSize({width, height})
  await page.waitForTimeout(300)
  await page.getByRole('radio', {name: '子任务路由'}).click()
  await page.getByRole('button', {name: '编辑路由'}).click()
  const modal = page.locator('.mar-route-modal:not(.fp-reveal-copy)')
  await modal.waitFor()
  await page.waitForTimeout(650)
  const snapshot = await routeModalSnapshot(page)
  assert.ok(snapshot, `${width}px 未渲染路由编辑弹窗`)
  assert.equal(snapshot.display, 'flex')
  assert.equal(snapshot.backdropAlignItems, 'center')
  assert.equal(snapshot.backdropJustifyContent, 'center')
  assert.equal(snapshot.hasDrawer, false)
  assert.equal(snapshot.bodyOverflowY, 'auto')
  assert.ok(snapshot.modal.x >= 0, `${width}px 弹窗超出左侧视口`)
  assert.ok(snapshot.modal.y >= 0, `${width}px 弹窗超出顶部视口`)
  assert.ok(snapshot.modal.x + snapshot.modal.width <= width, `${width}px 弹窗超出右侧视口`)
  assert.ok(snapshot.modal.y + snapshot.modal.height <= height, `${width}px 弹窗超出底部视口`)
  assert.ok(
    Math.abs(snapshot.modal.x + snapshot.modal.width / 2 - width / 2) <= 1.5,
    `${width}px 弹窗未水平居中`,
  )
  assert.ok(
    Math.abs(snapshot.modal.y + snapshot.modal.height / 2 - height / 2) <= 1.5,
    `${width}px 弹窗未垂直居中`,
  )
  await page.keyboard.press('Escape')
  await modal.waitFor({state: 'detached'})
}

async function checkSwitch() {
  const root = resolve(__dirname, '..')
  const dbDir = mkdtempSync(join(tmpdir(), 'flowpilot-layout-switch-'))
  const server = spawn(process.env.FLOWPILOT_PYTHON || resolve(root, '.venv/Scripts/python.exe'),
    ['desktop/host.py'], {
      cwd: root,
      env: {
        ...process.env,
        PYTHONDONTWRITEBYTECODE: '1',
        FLOWPILOT_DB: join(dbDir, 'layout-switch.db'),
      },
    })
  const exit = once(server, 'exit')
  server.stderr.pipe(process.stderr)
  let browser
  try {
    const url = await Promise.race([
      once(server.stdout, 'data').then(([data]) => data.toString().trim()),
      exit.then(() => { throw Error('服务启动失败') }),
    ])
    const edgePath = installedEdge()
    browser = await chromium.launch(edgePath ? { executablePath: edgePath } : { channel: 'msedge' })
    const page = await browser.newPage()
    page.setDefaultTimeout(8000)
    const api = await mockMainAgentApi(page)
    await page.goto(url)
    await page.getByText('主 Agent', { exact: true }).first().click()
    await page.locator('.ma-view-switch').waitFor()

    for (const width of [1280, 900, 390]) {
      await page.setViewportSize({width, height: 780})
      await page.waitForTimeout(700)
      const conversation = await layoutSnapshot(page)
      const collab = await switchTo(page, '协作工作台', 'collab')
      assertStable(conversation, collab, `${width}px 协作工作台`)
      assert.ok(collab.roster && collab.roster.width > 0 && collab.roster.height > 0, `${width}px 协作工作台应保留左侧会话列表`)
      assert.ok(Math.abs(collab.collabToolbar.x - collab.head.x - collab.headPaddingLeft) <= 0.75)
      assert.ok(
        Math.abs(
          collab.collabToolbar.x + collab.collabToolbar.width
          - (collab.head.x + collab.head.width - collab.headPaddingRight),
        ) <= 0.75,
      )
      const setup = await switchTo(page, '执行器设置', 'setup')
      assertStable(conversation, setup, `${width}px 执行器设置`)
      const back = await switchTo(page, '对话', 'conversation')
      assertStable(conversation, back, `${width}px 对话`)
    }
    assert.equal(api.detailRequests.length, 0, '协作工作台不应逐条请求主 Agent 详情')

    const pressed = page.locator('.ma-view-switch .lg-tab').nth(1)
    const before = await layoutSnapshot(page)
    const box = await pressed.boundingBox()
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
    await page.mouse.down()
    await page.waitForTimeout(120)
    const during = await page.evaluate(() => {
      const tab = document.querySelectorAll('.ma-view-switch .lg-tab')[1]
      const thumb = document.querySelector('.ma-view-switch .lg-segmented-thumb')
      const lens = document.querySelector('.ma-view-switch .lg-tab-lens')
      const thumbBox = thumb.getBoundingClientRect()
      return {
        tabTransform: getComputedStyle(tab).transform,
        thumbWidth: thumbBox.width,
        thumbHeight: thumbBox.height,
        thumbOpacity: getComputedStyle(thumb).opacity,
        lensOpacity: getComputedStyle(lens).opacity,
      }
    })
    await page.mouse.up()
    assert.equal(during.tabTransform, 'none')
    assert.ok(Math.abs(during.thumbWidth - before.thumb.width) <= 0.75)
    assert.ok(Math.abs(during.thumbHeight - before.thumb.height) <= 0.75)
    assert.equal(during.thumbOpacity, '1')
    assert.equal(during.lensOpacity, '0')

    await page.setViewportSize({width: 1280, height: 780})
    await page.waitForTimeout(700)
    await page.locator('.ma-view-switch').getByRole('radio', {name: '协作工作台'}).click()
    await page.waitForFunction(() => document.querySelector('.ma-page')?.classList.contains('ma-view-collab'))
    await page.locator('.cf-toolbar').waitFor()
    await page.waitForTimeout(600)
    const beforeLeave = await layoutSnapshot(page)
    await page.getByText('Git 树', {exact: true}).first().click()
    await page.waitForTimeout(500)
    await page.getByText('主 Agent', {exact: true}).first().click()
    await page.waitForFunction(() => document.querySelector('.ma-page')?.classList.contains('ma-view-collab'))
    await page.locator('.cf-toolbar').waitFor()
    await page.waitForTimeout(900)
    const returned = await layoutSnapshot(page)
    assert.ok(returned.view.includes('ma-view-collab'), '返回主 Agent 后应保持协作工作台视图')
    assert.ok(returned.roster && returned.roster.width > 100, '返回后应保留左侧会话列表')
    assertStable(beforeLeave, returned, '从其他页面返回协作工作台')
    assert.ok(
      returned.node
      && returned.node.x >= returned.workspace.x - 2
      && returned.node.x + returned.node.width <= returned.workspace.x + returned.workspace.width + 2
      && returned.node.y >= returned.workspace.y - 2
      && returned.node.y + returned.node.height <= returned.workspace.y + returned.workspace.height + 2,
      '返回协作工作台后画布应重新适配到可见区域',
    )
    await page.locator('.ma-agent-item')
      .filter({hasText: secondAgent.requirement_title})
      .locator('.ma-agent-open')
      .click()
    await page.waitForFunction(() => document.querySelector('.ma-page')?.classList.contains('ma-view-conversation'))
    await page.waitForTimeout(500)
    assert.equal(
      (await page.locator('.ma-session-title h2').textContent()).trim(),
      secondAgent.requirement_title,
      '点击左侧会话应进入对应对话',
    )
    await page.waitForTimeout(300)
    await page.getByText('Agent 规则', {exact: true}).first().click()
    const ruleTabs = page.locator('.mar-tabs-segmented')
    await ruleTabs.waitFor()
    const ruleBox = await ruleTabs.boundingBox()
    for (const label of ['子任务路由', '项目工具', '执行器']) {
      await ruleTabs.getByRole('radio', {name: label}).click()
      await page.waitForTimeout(450)
      const nextBox = await ruleTabs.boundingBox()
      for (const edge of ['x', 'y', 'width', 'height']) {
        assert.ok(Math.abs(ruleBox[edge] - nextBox[edge]) <= 0.75, `规则页签 ${edge} 发生变化`)
      }
    }
    const ruleTab = ruleTabs.locator('.lg-tab').nth(1)
    const ruleTabBox = await ruleTab.boundingBox()
    await page.mouse.move(ruleTabBox.x + ruleTabBox.width / 2, ruleTabBox.y + ruleTabBox.height / 2)
    await page.mouse.down()
    await page.waitForTimeout(120)
    const pressedRuleTab = await page.evaluate(() => {
      const tab = document.querySelectorAll('.mar-tabs-segmented .lg-tab')[1]
      const lens = document.querySelector('.mar-tabs-segmented .lg-tab-lens')
      return {transform: getComputedStyle(tab).transform, lensOpacity: getComputedStyle(lens).opacity}
    })
    await page.mouse.up()
    assert.equal(pressedRuleTab.transform, 'none')
    assert.equal(pressedRuleTab.lensOpacity, '0')
    await checkRouteModal(page, 1280, 780)
    await checkRouteModal(page, 390, 780)
    console.log('主 Agent 三栏切换位置、尺寸与按压形态保持稳定')
    console.log('子任务路由编辑弹窗在桌面与窄屏均居中显示，并可 Esc 关闭')
  } finally {
    await browser?.close()
    server.stdin.end()
    await exit
    rmSync(dbDir, {recursive: true, force: true})
  }
}

checkSwitch().catch(error => {
  console.error(error)
  process.exitCode = 1
})
