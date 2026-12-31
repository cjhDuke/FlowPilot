const assert = require('node:assert/strict')
const {stat} = require('node:fs/promises')
const path = require('node:path')
const {chromium} = require('playwright-core')

async function check() {
  const browser = await chromium.launch({channel: 'msedge', headless: true})
  try {
    const page = await browser.newPage({viewport: {width: 1280, height: 900}})
    page.setDefaultTimeout(7000)
    const errors = []
    page.on('pageerror', error => {
      errors.push(error.message)
      console.error(error.message)
    })
    page.on('console', message => {
      if (message.type() === 'error') console.error(message.text())
    })
    const origin = 'https://flowpilot.test'
    const dist = path.join(__dirname, 'dist')
    const endpoint = '/api/workbench/conflict-agents'
    const session = {
      id: 'conflict-57', pr_number: 57, pr_title: '冲突回归', pr_state: 'open',
      pr_url: origin + '/pull/57', branch: 'feat/demo', status: 'ready', cli_id: 'codex',
      source_kind: 'github_pr', pr_head_ref: 'feat/demo', base_branch: 'main',
      worktree_path: 'D:/FlowPilot/data/worktrees/conflict-57', worktree_exists: true,
      integration: {
        branch: 'flowpilot/integration/main', base_branch: 'main',
        worktree_path: 'D:/FlowPilot/data/worktrees/integration-main',
        head_sha: 'abcdef1234567890',
      },
    }
    const messages = []
    const events = []
    messages.push({
      id: 'subtask-status-1', role: 'system', content: '子任务“核对调用方”正在执行',
      metadata: JSON.stringify({
        event: 'subtask_status', task_id: 'task-1', title: '核对调用方',
        task_type: 'code_research', status: 'running', executor_name: 'Codex',
      }),
      created: '2026-12-25T00:00:00Z',
    })
    events.push({
      id: 'subtask-event-1', kind: 'progress', title: '搜索调用方', detail: '读取入口',
      data: JSON.stringify({actor: 'sub_agent', task_id: 'task-1'}),
      created: '2026-12-25T00:00:01Z',
    })
    const tools = Object.fromEntries(
      'read section join report extract prioritize aggregate summarize identify risk acceptance review'
        .split(' ').map(key => [key, {label: key, params: [], inputs: [0, 1], output: 'text'}]),
    )
    let submissions = 0
    let accepts = 0
    const routes = {
      '/api/tools': () => tools,
      '/api/workbench/session': () => ({token: 'test'}),
      [endpoint + '/config']: () => ({
        config: {cli_id: 'codex'},
        clis: [{id: 'codex', name: 'Codex'}],
        providers: [{id: 'official', name: '官方', mode: 'official'}],
      }),
      [endpoint + '/sessions']: () => ({sessions: [session]}),
      [endpoint + '/pulls']: () => ({pulls: []}),
      [endpoint + '/sessions/conflict-57']: () => ({session, messages, events}),
      [endpoint + '/sessions/conflict-57/tasks/task-1']: () => ({
        task: {
          id: 'task-1', title: '核对调用方', task_type: 'code_research',
          task_title: '代码调研', status: 'done', instruction: '只读检查冲突相关调用方',
          scope: 'backend/search.py 与前端搜索入口', permission: 'readonly',
          executor_name: 'Codex', model: 'gpt-5-codex',
          result: '调用方均已核对，未发现额外回归。',
          created: '2026-12-25T00:00:00Z', started: '2026-12-25T00:00:01Z',
          finished: '2026-12-25T00:00:04Z',
        },
        events: [
          {id: 'child-command-1', kind: 'command', title: '运行定向测试',
            detail: 'pytest -q backend/tests/test_conflict_subagents.py',
            data: {command: 'pytest -q backend/tests/test_conflict_subagents.py'},
            created: '2026-12-25T00:00:02Z'},
          {id: 'child-text-1', kind: 'text', title: '核对结果', detail: '调用方均已核对',
            data: {text: '调用方均已核对'}, created: '2026-12-25T00:00:03Z'},
        ],
        more: false,
      }),
      [endpoint + '/sessions/conflict-57/run']: request => {
        assert.equal(request.postDataJSON().instruction, '先跑冲突回归')
        submissions++
        session.status = 'running'
        messages.push({id: 'message-1', role: 'user', content: '先跑冲突回归'})
        events.push({id: 'event-1', kind: 'command', title: '正在运行回归', detail: 'pytest -q'})
        return {status: 'queued', events}
      },
      [endpoint + '/sessions/conflict-57/accept']: () => {
        accepts++
        session.status = 'completed'
        session.pr_state = 'merged'
        return {session, messages, events, merge: {number: 57}}
      },
    }
    const types = {
      '.html': 'text/html; charset=utf-8',
      '.js': 'text/javascript; charset=utf-8',
      '.css': 'text/css; charset=utf-8',
    }
    await page.route('**/*', async route => {
      const url = new URL(route.request().url())
      if (url.origin !== origin) return route.abort()
      const handler = routes[url.pathname]
      if (handler) return route.fulfill({json: handler(route.request())})
      if (url.pathname.startsWith('/api/')) return route.fulfill({json: []})
      const file = path.join(dist, url.pathname === '/' ? 'index.html' : url.pathname.slice(1))
      if (!(await stat(file).catch(() => null))?.isFile()) return route.fulfill({status: 404})
      return route.fulfill({path: file, contentType: types[path.extname(file)]})
    })

    await page.goto(origin)
    try {
      await page.getByText('冲突合并', {exact: true}).first().click()
    } catch (error) {
      console.error('页面内容', await page.locator('body').innerText())
      throw error
    }
    await page.getByRole('heading', {name: '冲突合并 Agent'}).waitFor()
    await page.getByRole('button', {name: /PR #57 · 冲突回归/}).click()
    await page.getByText('统一合并工作树', {exact: true}).waitFor()
    await page.getByText(/本 PR 工作树/).waitFor()
    const treeMap = page.locator('.ca-tree-map')
    assert.ok(await treeMap.getByText('D:/FlowPilot/data/worktrees/integration-main', {exact: true}).isVisible())
    assert.ok(await treeMap.getByText('D:/FlowPilot/data/worktrees/conflict-57', {exact: true}).isVisible())
    const initialLayout = await page.evaluate(() => {
      const textarea = document.querySelector('.ca-chat .ma-composer textarea')
      const placeholder = getComputedStyle(textarea, '::placeholder')
      const tops = selector => [...document.querySelectorAll(selector)]
        .map(element => element.getBoundingClientRect().top)
      const heights = selector => [...document.querySelectorAll(selector)]
        .map(element => element.getBoundingClientRect().height)
      const spread = values => Math.max(...values) - Math.min(...values)
      return {
        textareaBorder: getComputedStyle(textarea).borderTopWidth,
        textareaShadow: getComputedStyle(textarea).boxShadow,
        placeholderColor: placeholder.color,
        placeholderOpacity: Number(placeholder.opacity),
        infoCards: [...document.querySelectorAll('.ca-info > details > summary')]
          .map(el => el.getBoundingClientRect().toJSON()),
        infoMaxHeight: Math.max(...heights('.ca-info > details > summary')),
        cardSpread: spread(tops('.ca-tree-card')),
      }
    })
    assert.equal(initialLayout.textareaBorder, '0px')
    assert.equal(initialLayout.textareaShadow, 'none')
    assert.notEqual(initialLayout.placeholderColor, 'rgb(30, 35, 44)')
    assert.ok(initialLayout.placeholderOpacity <= .8)
    const [prCard, lockCard] = initialLayout.infoCards
    assert.ok(lockCard.top >= prCard.bottom, '信息区折叠面板应纵向排列且互不遮挡')
    assert.ok(Math.abs(prCard.left - lockCard.left) < 2 && Math.abs(prCard.width - lockCard.width) < 2)
    assert.ok(initialLayout.infoMaxHeight <= 42, '折叠标题与状态文字应保持单行对齐')
    assert.ok(initialLayout.cardSpread < 2)

    await page.getByRole('button', {name: '查看子 Agent 详情：核对调用方'}).click()
    const childDetail = page.getByRole('region', {name: '子 Agent 详情'})
    await childDetail.getByText('只读检查冲突相关调用方', {exact: true}).waitFor()
    const childProcess = childDetail.locator('.ca-child-process')
    await childProcess.locator(':scope > summary').click()
    const childCommand = childProcess.locator('.ca-action').filter({hasText: '运行定向测试'})
    await childCommand.locator(':scope > summary').click()
    await childCommand.getByText('$ pytest -q backend/tests/test_conflict_subagents.py', {exact: true}).waitFor()
    await childDetail.getByText('调用方均已核对，未发现额外回归。', {exact: true}).waitFor()
    await page.setViewportSize({width: 390, height: 844})
    await page.waitForTimeout(100)
    assert.equal(await page.locator('.ca-page').evaluate(element =>
      element.scrollWidth > element.clientWidth + 1), false, '窄屏子 Agent 详情不应出现横向溢出')
    await page.setViewportSize({width: 1280, height: 900})
    await page.getByRole('button', {name: '← 返回冲突对话'}).click()
    await page.getByRole('textbox', {name: '给冲突合并 Agent 补充说明'}).waitFor()
    assert.equal(await childDetail.count(), 0)

    const composer = page.getByRole('textbox', {name: '给冲突合并 Agent 补充说明'})
    await composer.fill('先跑冲突回归')
    await composer.press('Control+Enter')
    await page.getByText('先跑冲突回归', {exact: true}).waitFor()
    await page.getByText(/Codex.*正在运行回归/i).waitFor()
    const processFold = page.locator('.ca-thread .ca-process').filter({hasText: /执行过程/}).first()
    await processFold.locator('summary').first().click()
    const runningAction = processFold.locator('.ca-action').filter({hasText: /正在运行回归/})
    await runningAction.locator('summary').click()
    await runningAction.getByText('pytest -q', {exact: true}).waitFor()
    assert.equal(submissions, 1)
    session.live = {text: '正在核对两个分支的搜索逻辑', phase: '分析并处理冲突', updated: new Date().toISOString()}
    await page.getByText('正在核对两个分支的搜索逻辑', {exact: true}).waitFor()
    session.context_mode = 'manual_resume'
    session.context_summary = '用户要求：先跑冲突回归'
    session.triage = {
      status: 'failed', tests: [{file: 'search', status: 'passed'}, {file: 'notice', status: 'blocked'}],
      recovery: {round: 1, prior_rounds: 2, limit: 8, stalled: 1, elapsed: 38, minutes: 90,
        strategy: '核对交互断言', fixed: ['search'], blocking: ['notice'],
        history: [{attempt: 2, round: 2, changed: true, files: ['search.js'], result: '修复搜索'}]},
    }
    await page.getByText(/最近对话.*沿用原会话/).waitFor()
    await page.getByText(/复测通过 1 项.*仍阻断 1 项.*此前已排查 2 轮/).waitFor()
    await page.getByText('查看历史修复记录').click()
    await page.getByText('search.js', {exact: true}).waitFor()
    await page.locator('#ca-info-pr > summary').click()
    assert.equal(await page.locator('.ca-info > details[open]').count(), 1)
    assert.equal(await page.locator('#ca-info-tests').getAttribute('open'), null)

    await page.setViewportSize({width: 390, height: 844})
    await page.waitForTimeout(100)
    const narrowOverflow = await page.evaluate(() => {
      const pageElement = document.querySelector('.ca-page')
      return pageElement.scrollWidth > pageElement.clientWidth + 1
    })
    assert.equal(narrowOverflow, false, '窄屏不应出现横向溢出')
    await page.setViewportSize({width: 1280, height: 900})

    const abnormalReason = 'pytest 进程异常终止，退出码 -1。已保留 251 个已通过用例，自动续跑后仍异常终止。'
    const interruptedReason = '验证因服务关闭中断，已保存断点，重启后可继续。'
    session.status = 'failed'
    session.triage = {
      status: 'manual',
      summary: '1 项测试进程异常终止，已保留已通过用例。1 项阻断，0 项既有相关失败，0 项既有无关失败。',
      planned: 2,
      selection_source: 'fixed_gate',
      selection_scope: 'full',
      selection_summary: '固定交付门禁：执行项目完整测试套件（合成验收样例）。',
      tests: [
        {
          file: 'pytest', status: 'blocked', required: true, abnormal_exit: true,
          exit_code: -1, blocked_kind: 'terminated', baseline: 'not_run',
          timeout: 1200, elapsed_seconds: 733, completed_cases: 251,
          selection_reason: '固定交付门禁：执行项目完整测试套件',
          reason: abnormalReason,
          passed_cases: ['backend/tests/test_conflict_checks.py::test_abnormal_exit'],
          attempts: [
            {
              status: 'blocked', abnormal_exit: true, exit_code: -1, timeout: 575,
              elapsed_seconds: 733, completed_cases: 251,
              reason: 'pytest 进程异常终止，退出码 -1。',
              output: '251 passed, 1 terminated before summary\n(no FAILED lines)',
            },
            {
              status: 'blocked', abnormal_exit: true, exit_code: -1, timeout: 575,
              elapsed_seconds: 418, completed_cases: 0,
              reason: 'pytest 进程异常终止，退出码 -1。',
              output: '续跑后进程再次异常终止（合成样例）',
            },
          ],
          failures: [],
        },
        {
          file: 'frontend/conflict-agent.test.mjs', status: 'blocked', required: true,
          interrupted: true, blocked_kind: 'interrupted', baseline: 'not_run',
          timeout: 575, elapsed_seconds: 96, completed_cases: 42,
          selection_reason: '固定交付门禁：执行项目完整测试套件',
          reason: interruptedReason,
          attempts: [{
            status: 'blocked', interrupted: true, timeout: 575,
            elapsed_seconds: 96, completed_cases: 42, reason: interruptedReason,
            output: '服务关闭，保留已通过用例并保存断点（合成样例）',
          }],
          failures: [],
        },
      ],
    }
    await page.locator('.fp-brand').click()
    await page.getByRole('heading', {name: '冲突合并 Agent'}).waitFor({state: 'detached'})
    await page.getByText('冲突合并', {exact: true}).first().click()
    await page.getByRole('button', {name: /PR #57 · 冲突回归/}).click()
    const triagePanel = page.locator('#ca-info-tests')
    await triagePanel.getByText('进程异常终止，可续跑', {exact: true}).waitFor()
    await triagePanel.getByText('已中断，可续跑', {exact: true}).waitFor()
    await triagePanel.getByText(/基线 未运行/).first().waitFor()
    await triagePanel.getByText(/pytest 进程异常终止，退出码 -1/).first().waitFor()
    await triagePanel.getByText('尝试记录（2）').click()
    await triagePanel.getByText('第 1 次 · 进程异常终止').waitFor()
    const triageText = await triagePanel.innerText()
    assert.ok(!triageText.includes('undefined'), '验证结果不应显示 undefined')

    session.status = 'awaiting_acceptance'
    session.triage = {status: 'passed', tests: [{file: 'search', status: 'passed'}, {file: 'notice', status: 'passed'}]}
    delete session.live
    messages.push({id: 'message-2', role: 'assistant', content: '已解决冲突，回归通过'})
    messages.push({id: 'message-3', role: 'assistant', content: '<<<FLOWPILOT_TEST_PLAN>>>{"summary":"核对两个调用方"}<<<END_FLOWPILOT_TEST_PLAN>>>'})
    await page.locator('.fp-brand').click()
    await page.getByRole('heading', {name: '冲突合并 Agent'}).waitFor({state: 'detached'})
    assert.equal(accepts, 0)
    const notice = page.getByRole('button', {name: 'PR #57 待验收 · 查看结果'})
    await notice.click()
    await page.getByText('已解决冲突，回归通过', {exact: true}).waitFor()
    assert.equal(await page.getByText('正在核对两个分支的搜索逻辑').count(), 0)
    assert.equal(await page.getByRole('link', {name: '查看 PR #57'}).getAttribute('href'), session.pr_url)
    const plan = page.locator('.ca-plan-json')
    await plan.waitFor()
    assert.equal(await plan.locator('pre').isVisible(), false)
    await plan.locator('summary').click()
    assert.equal(await plan.locator('pre').isVisible(), true)
    await page.getByRole('button', {name: '验收通过并合并 PR'}).click()
    await page.getByRole('button', {name: '确认合并', exact: true}).click()
    await notice.waitFor({state: 'detached'})
    await page.getByText('PR 已合并。', {exact: true}).waitFor()
    assert.equal(accepts, 1)
    assert.deepEqual(errors, [])
    console.log('冲突处理对话、后台提醒和人工验收通过')
  } finally {
    await browser.close()
  }
}

check().catch(error => { console.error(error); process.exitCode = 1 })
