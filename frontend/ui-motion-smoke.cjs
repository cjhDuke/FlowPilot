const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { existsSync } = require('node:fs')
const { join, parse, resolve } = require('node:path')
const assert = require('node:assert/strict')
const { chromium } = require('playwright-core')

function installedEdge() {
  if (process.platform !== 'win32') return ''
  const drive = parse(process.env.SystemRoot || process.env.WINDIR || 'C:\\Windows').root
  return [
    join(drive, 'Program Files (x86)', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    join(drive, 'Program Files', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    process.env.LOCALAPPDATA && join(process.env.LOCALAPPDATA, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
  ].find(path => path && existsSync(path)) || ''
}

function runSeed(python, root, database) {
  return new Promise((resolveSeed, rejectSeed) => {
    const seed = spawn(
      python,
      ['-B', '-X', 'utf8', resolve(root, 'scripts/ui_motion_samples.py'), '--seed', database],
      { cwd: root, stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } },
    )
    let output = ''
    seed.stdout.on('data', chunk => { output += chunk.toString() })
    seed.stderr.on('data', chunk => { output += chunk.toString() })
    seed.on('error', rejectSeed)
    seed.on('exit', code => {
      if (code === 0) resolveSeed(output.trim())
      else rejectSeed(Error(`合成样例播种失败（${code}）：${output.trim()}`))
    })
  })
}

async function sampleModal(page, label) {
  const started = Date.now()
  const samples = []
  while (Date.now() - started < 1600) {
    const frame = await page.evaluate(() => {
      const card = document.querySelector('dialog[open] .lg-modal-card:not(.fp-reveal-copy)')
      const dialog = card?.closest('dialog')
      if (!card) return null
      const style = getComputedStyle(card)
      return {
        transform: style.transform,
        opacity: style.opacity,
        revealing: dialog?.hasAttribute('data-fp-revealing') || false,
        landed: dialog?.hasAttribute('data-fp-reveal-landed') || false,
      }
    })
    if (frame) samples.push({ t: Date.now() - started, ...frame })
    if (
      frame
      && frame.landed
      && !frame.revealing
      && Date.now() - started >= 600
    ) break
    await page.waitForTimeout(16)
  }
  assert.ok(samples.length > 10, `${label}: 未采到弹窗样式帧`)
  const parsed = samples.map(item => {
    const match = /matrix\(([^)]+)\)/.exec(item.transform)
    const values = match ? match[1].split(',').map(Number) : null
    return {
      ...item,
      scaleX: values ? Math.hypot(values[0], values[1]) : 1,
      scaleY: values ? Math.hypot(values[2], values[3]) : 1,
    }
  })
  const peakIndex = parsed.reduce(
    (best, item, index) => item.scaleY > parsed[best].scaleY ? index : best,
    0,
  )
  const maxTailScaleX = parsed[peakIndex].scaleX
  const maxTailScaleY = parsed[peakIndex].scaleY
  let previousScaleY = maxTailScaleY
  for (const item of parsed.slice(peakIndex + 1)) {
    assert.ok(
      item.scaleY <= previousScaleY + 0.002,
      `${label}: 收尾出现反向放大 ${previousScaleY} -> ${item.scaleY}`,
    )
    previousScaleY = Math.min(previousScaleY, item.scaleY)
  }
  const last = parsed.at(-1)
  assert.ok(maxTailScaleY <= 1.041, `${label}: 展开峰值过大 ${maxTailScaleY}`)
  assert.ok(maxTailScaleX <= 1.021, `${label}: 展开峰值过大 ${maxTailScaleX}`)
  assert.equal(last.revealing, false, `${label}: 动画未结束`)
  assert.equal(last.landed, true, `${label}: 未落位`)
  assert.ok(Math.abs(last.scaleX - 1) < 1e-3 && Math.abs(last.scaleY - 1) < 1e-3, `${label}: 最终仍变形`)
  assert.ok(Number(last.opacity) > 0.99, `${label}: 最终透明 ${last.opacity}`)
  return { frames: parsed.length, maxTailScaleX, maxTailScaleY }
}

async function main() {
  const root = resolve(__dirname, '..')
  const python = process.env.FLOWPILOT_PYTHON || resolve(root, '.venv/Scripts/python.exe')
  const database = resolve(root, 'data/worktrees/ui-motion-smoke.sqlite3')
  const seeded = await runSeed(python, root, database)
  assert.match(seeded, /已写入 5 条合成需求/)

  const server = spawn(python, ['desktop/host.py'], {
    cwd: root,
    stdio: ['pipe', 'pipe', 'pipe'],
    env: {
      ...process.env,
      PYTHONDONTWRITEBYTECODE: '1',
      FLOWPILOT_DB: database,
      FLOWPILOT_GITHUB_AUTO_SYNC: '0',
    },
  })
  const exit = once(server, 'exit')
  server.stderr.on('data', chunk => process.stderr.write(chunk))
  let browser
  try {
    const url = await new Promise((resolveUrl, rejectUrl) => {
      let buffer = ''
      const onData = chunk => {
        buffer += chunk.toString()
        const lines = buffer.split(/\r?\n/)
        buffer = lines.pop() || ''
        const found = lines.map(line => line.trim())
          .find(line => /^http:\/\/127\.0\.0\.1:\d+\//.test(line))
        if (found) {
          server.stdout.off('data', onData)
          resolveUrl(found)
        }
      }
      server.stdout.on('data', onData)
      exit.then(() => rejectUrl(Error('服务启动失败')))
    })
    const edge = installedEdge()
    browser = await chromium.launch(edge ? { executablePath: edge } : { channel: 'msedge' })
    const page = await browser.newPage({ viewport: { width: 1360, height: 860 } })
    page.setDefaultTimeout(12000)
    const consoleErrors = []
    const apiLog = []
    page.on('pageerror', error => consoleErrors.push(String(error)))
    page.on('console', message => {
      if (message.type() === 'error') consoleErrors.push(message.text())
    })
    page.on('request', request => {
      const target = request.url()
      if (target.includes('/api/workbench/')) {
        const parsed = new URL(target)
        apiLog.push(parsed.pathname + parsed.search)
      }
    })
    let delayMainList = true
    let preloadResolved = false
    let resolvePreload
    const preloadReady = new Promise(resolveReady => { resolvePreload = resolveReady })
    page.on('response', response => {
      if (!preloadResolved && response.url().includes('/api/git/topology')) {
        preloadResolved = true
        resolvePreload()
      }
    })
    await page.route(/\/api\/workbench\/main-agents\?(?:[^#]*&)?include_tasks=true/, async route => {
      if (delayMainList) await new Promise(resolveDelay => setTimeout(resolveDelay, 900))
      await route.continue()
    })
    await page.goto(url)

    await page.getByText('需求看板', { exact: true }).first().click()
    await page.locator('.kanban-view').waitFor()
    await page.getByText('合成样例 · 待领取：验证领取弹窗展开').waitFor()
    const navPress = await page.evaluate(() => {
      const nav = document.querySelector('.main-nav [data-lg-sidebar-row][data-active]')
      return nav?.getAnimations?.().map(animation => animation.id) || []
    })
    assert.equal(navPress.includes('fp-press'), false, '导航仍触发按压回弹')

    await page.getByRole('button', { name: /新建需求/ }).first().click()
    await page.locator('dialog[open] .lg-modal-card:not(.fp-reveal-copy)').waitFor()
    const createModal = await sampleModal(page, '新建需求弹窗')
    await page.keyboard.press('Escape')
    await page.waitForFunction(() => !document.querySelector('dialog[open]'))

    await page.locator('.kanban-card').first().getByRole('button', { name: '领取', exact: true }).click()
    await page.locator('dialog[open] .lg-modal-card:not(.fp-reveal-copy)').waitFor()
    const claimModal = await sampleModal(page, '领取弹窗')
    await page.keyboard.press('Escape')
    await page.waitForFunction(() => !document.querySelector('dialog[open]'))

    await page.getByText('主 Agent', { exact: true }).first().click()
    await page.locator('.ma-view-switch').waitFor()
    await page.locator('.ma-view-switch').getByRole('radio', { name: '协作工作台' }).click()
    await page.locator('.ma-collab-loading-card, .cf-loading-card, .cf-root').first().waitFor()
    const loadingSeen = await page.evaluate(() =>
      Boolean(document.querySelector('.ma-collab-loading-card, .cf-loading-card')))
    await page.locator('.react-flow__node').first().waitFor()
    const collab = await page.evaluate(() => {
      const toolbar = document.querySelector('.cf-toolbar')?.getBoundingClientRect()
      const head = document.querySelector('.ma-session-head')
      const headStyle = head ? getComputedStyle(head) : null
      const headRect = head?.getBoundingClientRect()
      return {
        hasTitle: Boolean(document.querySelector('.ma-view-collab .ma-session-title')),
        nodes: document.querySelectorAll('.react-flow__node').length,
        toolbarLeft: toolbar ? Math.round(toolbar.left * 10) / 10 : null,
        toolbarRight: toolbar ? Math.round(toolbar.right * 10) / 10 : null,
        headLeft: headRect ? Math.round(headRect.left * 10) / 10 : null,
        headRight: headRect ? Math.round(headRect.right * 10) / 10 : null,
        headPadLeft: headStyle ? parseFloat(headStyle.paddingLeft) : null,
        headPadRight: headStyle ? parseFloat(headStyle.paddingRight) : null,
      }
    })
    assert.equal(loadingSeen, true, '协作工作台首次加载未展示加载提示')
    assert.equal(collab.hasTitle, false, '协作视图仍显示需求标题')
    assert.ok(collab.nodes >= 4, `协作图节点不足：${collab.nodes}`)
    assert.ok(
      Math.abs(collab.toolbarLeft - (collab.headLeft + collab.headPadLeft)) <= 1.5,
      `工具栏左缘未对齐：${collab.toolbarLeft} vs ${collab.headLeft + collab.headPadLeft}`,
    )
    assert.ok(
      Math.abs(collab.toolbarRight - (collab.headRight - collab.headPadRight)) <= 1.5,
      `工具栏右缘未对齐：${collab.toolbarRight} vs ${collab.headRight - collab.headPadRight}`,
    )
    await page.waitForTimeout(1600)
    await page.locator('.ma-view-switch').getByRole('radio', { name: '执行器设置' }).click()
    await page.waitForTimeout(150)
    await page.locator('.ma-view-switch').getByRole('radio', { name: '协作工作台' }).click()
    await page.locator('.cf-root').waitFor()
    const cachedImmediate = await page.evaluate(() => document.querySelectorAll('.react-flow__node').length)
    assert.ok(cachedImmediate >= 4, '协作缓存复入未立即显示图')
    await page.locator('.cf-sync-chip').waitFor({ timeout: 5000 })
    delayMainList = false
    const detailRequests = apiLog.filter(item =>
      /^\/api\/workbench\/main-agents\/ui-sample-agent-\d+$/.test(item))
    const listRequests = apiLog.filter(item =>
      item.startsWith('/api/workbench/main-agents?view=all&include_tasks=true'))
    assert.ok(listRequests.length >= 1, '未使用 include_tasks 列表接口')
    assert.equal(detailRequests.length, 0, `仍存在主 Agent 详情 N+1 请求：${detailRequests.join(', ')}`)

    await Promise.race([
      preloadReady,
      new Promise((_, reject) => setTimeout(
        () => reject(Error('等待 Git 拓扑预加载超时')), 20000,
      )),
    ])
    const gitStart = Date.now()
    await page.getByText('Git 树', { exact: true }).first().click()
    await page.locator('.git-view').waitFor()
    const gitViewMs = Date.now() - gitStart
    await page.locator('.gt-dot[data-sha]').first().waitFor()
    const gitElapsed = Date.now() - gitStart
    await page.locator('.gt-dot[data-sha]').first().hover()
    await page.locator('.gt-preview').waitFor()
    const gitCheck = await page.evaluate(() => ({
      dots: document.querySelectorAll('.gt-dot[data-sha]').length,
      preview: document.querySelector('.gt-preview strong')?.textContent || '',
    }))
    console.log('Git 树耗时', {
      viewMs: gitViewMs,
      dotsMs: gitElapsed,
      requests: apiLog.filter(item => item.includes('/git/')),
    })
    assert.ok(gitCheck.dots >= 3, 'Git 树提交节点不足')
    assert.ok(gitCheck.preview, '悬停提交节点未显示预览')
    assert.ok(gitViewMs < 1000, `Git 树页面切换过慢：${gitViewMs}ms`)
    assert.ok(gitElapsed < 1500, `Git 树预加载未生效：${gitElapsed}ms`)

    const kanbanStart = Date.now()
    await page.getByText('需求看板', { exact: true }).first().click()
    await page.locator('.kanban-view').waitFor()
    await page.getByText('合成样例 · 待领取：验证领取弹窗展开').waitFor()
    const kanbanElapsed = Date.now() - kanbanStart
    assert.ok(kanbanElapsed < 1500, `看板复入过慢：${kanbanElapsed}ms`)

    assert.deepEqual(consoleErrors, [], `页面错误：${consoleErrors.join(' | ')}`)
    console.log('UI 动效与协作工作台验收通过', JSON.stringify({
      createModal,
      claimModal,
      collab,
      gitElapsed,
      gitDots: gitCheck.dots,
      kanbanElapsed,
      listRequests: listRequests.length,
      detailRequests: detailRequests.length,
    }))
  } finally {
    if (browser) await browser.close().catch(() => {})
    try { server.stdin.end() } catch {}
    await Promise.race([
      exit,
      new Promise(resolveWait => setTimeout(resolveWait, 2500)),
    ])
    if (server.exitCode === null) server.kill()
  }
}

main().catch(error => {
  console.error(error)
  process.exitCode = 1
})
