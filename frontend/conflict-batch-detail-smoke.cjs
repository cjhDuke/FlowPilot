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
    page.on('pageerror', error => errors.push(error.stack || error.message))

    const origin = 'https://flowpilot.test'
    const dist = path.join(__dirname, 'dist')
    const endpoint = '/api/workbench/conflict-agents'
    const batch = {
      id: 'batch/demo',
      agent_session_id: 'agent-batch',
      status: 'waiting_acceptance',
      merge_mode: 'manual',
      integration_base: 'b'.repeat(40),
      integration_branch: 'flowpilot/conflict-batch-demo-main',
      integration_worktree_path: 'D:/FlowPilot/data/worktrees/batch-demo',
      verification_status: 'passed',
      publish_state: 'pending',
      last_error: '',
    }
    const rows = [
      {
        id: 'pr-305',
        pr_number: 305,
        pr_title: '修复搜索冲突',
        lifecycle_label: '已在本地合入',
        merge_commit: 'c'.repeat(40),
        merge_parents: ['b'.repeat(40), 'd'.repeat(40)],
        changed_files: ['src/search.ts', 'tests/search.test.ts'],
        conflict_files: ['src/search.ts'],
        conflict_resolved: true,
        verification_summary: '固定门禁通过',
        verified_tree: 'e'.repeat(40),
        integration_evidence: {status: 'merged'},
      },
      {
        id: 'pr-306',
        pr_number: 306,
        pr_title: '补齐键盘导航',
        lifecycle_label: '已在本地合入',
        merge_commit: 'f'.repeat(40),
        merge_parents: ['c'.repeat(40), '9'.repeat(40)],
        changed_files: ['src/navigation.ts'],
        conflict_files: [],
        conflict_resolved: false,
        verification_summary: '固定门禁通过',
        verified_tree: 'e'.repeat(40),
        integration_evidence: {status: 'merged'},
      },
    ]
    const verification = {
      status: 'passed',
      has_data: true,
      summary: '完整固定门禁通过：pytest 与前端测试均通过。',
      base: 'b'.repeat(40),
      head: 'a'.repeat(40),
      tree: 'e'.repeat(40),
      completed_cases: 42,
      planned_cases: 42,
      remaining_count: 0,
      total: 2,
      tests: [
        {file: 'backend/tests', status: 'passed', exit_code: 0, exit_kind: 'success', reason: '通过',
          completed_cases: 30, total_cases: 30, cases: [], remaining_cases: []},
        {file: 'frontend/*.test.mjs', status: 'passed', exit_code: 0, exit_kind: 'success', reason: '通过',
          completed_cases: 12, total_cases: 12, cases: [], remaining_cases: []},
      ],
      remaining_cases: [],
      exit_codes: [
        {file: 'backend/tests', exit_code: 0, exit_kind: 'success', reason: '通过'},
        {file: 'frontend/*.test.mjs', exit_code: 0, exit_kind: 'success', reason: '通过'},
      ],
    }
    const owner = {
      batch,
      agent_session_id: 'agent-batch',
      batch_summary: rows,
      verification,
      integration: {
        target_baseline: batch.integration_base,
        branch: batch.integration_branch,
        worktree_path: batch.integration_worktree_path,
      },
      publish: {status: 'pending', head: ''},
    }
    const sessions = rows.map((row, index) => ({
      id: row.id,
      repo_root: 'D:/repo',
      source_kind: 'github_pr',
      pr_number: row.pr_number,
      pr_title: row.pr_title,
      status: 'awaiting_acceptance',
      batch,
      batch_position: index + 1,
      batch_total: rows.length,
      cli_id: 'codex',
      base_branch: 'main',
    }))
    const messages = []
    const events = []
    for (let index = 0; index < 12; index += 1) {
      const minute = String(index).padStart(2, '0')
      messages.push({
        id: 'message-' + index,
        role: index % 4 === 0 ? 'user' : 'assistant',
        content: index % 4 === 0
          ? `补充要求 ${index}：保留搜索入口并核对键盘导航。`
          : `处理记录 ${index}：已核对当前合并树，继续整理冲突与验证结果。`,
        created: `2026-12-25T00:${minute}:00Z`,
      })
      if (index % 3 === 1) {
        events.push({
          id: 'event-' + index,
          kind: 'command',
          title: `检查合并步骤 ${index}`,
          detail: `git log --oneline -${index + 1}`,
          created: `2026-12-25T00:${minute}:30Z`,
        })
      }
    }
    const agentSession = {
      id: 'agent-batch',
      status: 'awaiting_acceptance',
      batch,
      messages,
      events,
    }
    const tools = {
      read: {label: 'read', params: [], inputs: [0, 1], output: 'text'},
    }
    const routes = {
      '/api/tools': () => tools,
      '/api/workbench/session': () => ({token: 'test'}),
      '/api/kanban/settings': () => ({repo: 'D:/repo'}),
      [endpoint + '/config']: () => ({
        config: {cli_id: 'codex'},
        clis: [{id: 'codex', name: 'Codex'}],
        providers: [{id: 'official', name: '官方', mode: 'official'}],
      }),
      [endpoint + '/sessions']: () => ({sessions}),
      [endpoint + '/pulls']: () => ({pulls: []}),
      [endpoint + '/local/worktrees']: () => ({repo: 'D:/repo', worktrees: []}),
      [endpoint + '/sessions/pr-305']: () => ({
        session: sessions[0],
        messages: [],
        events: [],
        batch_summary: rows,
      }),
      [endpoint + '/sessions/agent-batch']: () => ({
        session: {
          id: 'agent-batch',
          status: 'awaiting_acceptance',
          batch,
          messages: [],
          events: [],
        },
        messages,
        events,
      }),
      [endpoint + '/batches/batch%2Fdemo']: () => owner,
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
      if (handler) return route.fulfill({json: handler()})
      if (url.pathname === '/api/git/topology') {
        return route.fulfill({status: 404, json: {detail: '合成仓库'}})
      }
      if (url.pathname.startsWith('/api/')) return route.fulfill({json: []})
      const file = path.join(dist, url.pathname === '/' ? 'index.html' : url.pathname.slice(1))
      if (!(await stat(file).catch(() => null))?.isFile()) return route.fulfill({status: 404})
      return route.fulfill({path: file, contentType: types[path.extname(file)]})
    })

    await page.goto(origin)
    await page.locator('.main-nav').waitFor()
    await page.waitForTimeout(250)
    await page.locator('.main-nav').getByText('冲突合并', {exact: true}).click()
    await page.getByRole('heading', {name: '冲突合并 Agent'}).waitFor()
    await page.locator('.ca-session-main').first().click()
    await page.locator('.ca-batch-steps').waitFor()

    assert.equal(await page.locator('.ca-batch-step').count(), 4)
    assert.match(await page.locator('.ca-batch-step.is-active').innerText(), /人工验收/)
    assert.equal(await page.locator('.ca-batch-step.is-done').count(), 2)
    const detailText = await page.locator('.ca-batch-detail').innerText()
    assert.match(detailText, /PR 合并清单（2）/)
    assert.match(detailText, /固定门禁（验收前最后一步）/)
    assert.match(detailText, /固定门禁已通过；验收前不会更新远端/)
    assert.doesNotMatch(detailText, /PR 处理结果|退出记录：\s*暂无/)

    const layout = await page.evaluate(() => {
      const workspace = document.querySelector('.ca-workspace').getBoundingClientRect()
      const shell = document.querySelector('.ca-batch-chat-shell').getBoundingClientRect()
      const thread = document.querySelector('.ca-batch-chat-shell .ca-thread')
      const current = document.querySelector('.ca-batch-chat-shell .ca-process-current')
      return {
        workspaceWidth: workspace.width,
        shellWidth: shell.width,
        shellTop: shell.top,
        workspaceBottom: workspace.bottom,
        overflowY: getComputedStyle(thread).overflowY,
        scrollable: thread.scrollHeight > thread.clientHeight + 20,
        currentVisible: Boolean(current && current.getBoundingClientRect().height > 0),
      }
    })
    assert.ok(Math.abs(layout.shellWidth - layout.workspaceWidth) <= 2,
      '批次对话应与工作区同宽 · ' + JSON.stringify(layout))
    assert.ok(layout.shellTop >= layout.workspaceBottom - 1, '批次对话应位于批次详情工作区之后')
    assert.equal(layout.overflowY, 'auto')
    assert.equal(layout.scrollable, true, '批次对话应可滚动查看长执行链')
    assert.equal(layout.currentVisible, true, '最近执行过程应默认展开')

    const thread = page.locator('.ca-batch-chat-shell .ca-thread')
    await thread.evaluate(element => {
      element.scrollTop = 0
      element.dispatchEvent(new Event('scroll'))
    })
    const jump = page.getByRole('button', {name: '回到最新 ↓'})
    await jump.waitFor()
    await jump.click()
    await page.waitForFunction(() => {
      const element = document.querySelector('.ca-batch-chat-shell .ca-thread')
      return element.scrollHeight - element.scrollTop - element.clientHeight < 40
    })

    await page.setViewportSize({width: 390, height: 844})
    await page.waitForTimeout(350)
    const overflow = await page.locator('.ca-page').evaluate(element => {
      const right = element.getBoundingClientRect().right
      const offenders = [...element.querySelectorAll('*')]
        .filter(node => node.getBoundingClientRect().right > right + 1)
        .slice(0, 8)
        .map(node => `${node.tagName.toLowerCase()}.${node.className}`)
      const root = element.querySelector('.ca-root')
      return {
        wide: element.scrollWidth > element.clientWidth + 1,
        clientWidth: element.clientWidth,
        scrollWidth: element.scrollWidth,
        rootWidth: root?.getBoundingClientRect().width,
        offenders,
      }
    })
    assert.equal(overflow.wide, false, '窄屏不应出现横向溢出 · ' + JSON.stringify(overflow))
    assert.equal(await page.locator('.ca-batch-steps').evaluate(element =>
      getComputedStyle(element).gridTemplateColumns.split(' ').length), 1)
    assert.deepEqual(errors, [])
    console.log('批次流程分阶段、固定门禁与全宽可滚动对话通过')
  } finally {
    await browser.close()
  }
}

check().catch(error => {
  console.error(error)
  process.exitCode = 1
})
