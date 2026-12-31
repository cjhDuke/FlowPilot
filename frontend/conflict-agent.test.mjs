import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'

import {
  createConflictAgent,
  conflictAgentConfigForm,
  conflictArchiveBlockedReason, conflictBulkDeleteBlocked, conflictDeleteBlockedReason, conflictBatchLive,
  conflictBatchStage, conflictBatchSteps,
  conflictBatchStatusLabel,
  conflictCandidateUrl,
  conflictCliDefaultModel,
  conflictCliOfficialProviderName,
  conflictCliSupportsThirdParty,
  conflictCliSwitchState,
  conflictInstructionPulls,
  conflictPathHint,
  conflictProviderChoices,
  conflictProviderMode,
  conflictProviderRequest,
  conflictSessionOrder,
  conflictSessionTargetId,
  conflictStageLabel,
  conflictStatusLabel,
  conflictPrDetailTarget,
  conflictPrMergeReady,
  conflictMergeOutcome,
  conflictRepoKey,
  conflictWorktreeState,
  conflictWorktreeDeleteConfirmation,
  prHeadLabel,
} from './dist/conflict-agent.js'
import {compactConflictEvents, conflictActive, conflictProgress, conflictLive, conflictWatching, conflictReviewable, conflictReviewQueue, conflictBatchRepresentatives, conflictBatchReviewQueue, conflictSubtaskGroups, conflictTaskTimeline, conflictTimeline, groupConflictTimeline, createConflictFeedback} from './dist/conflict-chat.js'

// Drive component callbacks with persistent hook slots, without a browser or network.
function batchPage(
  request,
  initialSessionId,
  projectRepo = 'D:/项目 A',
  sessionList = [],
  configResponse = {clis: [], providers: []},
  handleConfigRequest = false,
  indexOptions = {},
) {
  const slots = [], effects = []
  const removed = new Set()
  const refreshCalls = []
  const refresh = indexOptions.refresh || (async () => {})
  let index, tree
  const React = {
    createElement: (tag, props, ...children) => ({tag, props, children}),
    useState(initial) {
      const i = index++
      if (!(i in slots)) slots[i] = initial
      return [slots[i], value => { slots[i] = typeof value === 'function' ? value(slots[i]) : value }]
    },
    useRef(initial) { return React.useState({current: initial})[0] },
    useEffect(fn, deps) {
      const i = index++
      if (!slots[i] || deps.some((dep, k) => dep !== slots[i].deps[k])) {
        slots[i]?.cleanup?.()
        slots[i] = {deps}
        effects.push(() => { slots[i].cleanup = fn() })
      }
    },
  }
  const Page = createConflictAgent(React, {Button: 'button'}, 'select', async (path, options) => {
    if (path.endsWith('/config')) {
      if (!options?.method) return configResponse
      if (!handleConfigRequest) return {config: configResponse.config}
    }
    return request(path, options)
  })
  function walk(node) {
    if (Array.isArray(node)) return node.flatMap(walk)
    return node?.children ? [node, ...walk(node.children)] : []
  }
  function render() {
    index = 0
    tree = walk(Page({
      projectRepo, initialSessionId,
      sessionIndex: {
        sessions: sessionList.filter(session => !removed.has(session.id)),
        refresh: (...args) => { refreshCalls.push(args); return refresh(...args) },
        remove: ids => { for (const id of [].concat(ids)) removed.add(id) },
      },
    }))
    effects.splice(0).forEach(run => run())
  }
  return {
    project(repo) { projectRepo = repo },
    select(id) { initialSessionId = id },
    async draw() {
      render()
      await new Promise(resolve => setImmediate(resolve))
      render()
    },
    input: value => tree.find(n => n.tag === 'input' && (n.props.value === value || n.props.type === value)).props,
    choice: label => tree.find(n => n.tag === 'select' && n.props?.['aria-label'] === label)?.props,
    button: text => tree.find(n => n.tag === 'button' && n.children.includes(text))?.props,
    nodes: () => tree,
    text: () => tree.flatMap(n => n.children).filter(s => typeof s === 'string').join(' '),
    removed: () => [...removed],
    refreshCalls: () => refreshCalls.length,
    close: () => slots.forEach(slot => slot?.cleanup?.()),
  }
}

function findWithin(node, predicate) {
  if (Array.isArray(node)) {
    for (const item of node) {
      const matched = findWithin(item, predicate)
      if (matched) return matched
    }
    return undefined
  }
  if (!node || typeof node !== 'object') return undefined
  return predicate(node) ? node : findWithin(node.children, predicate)
}

test('冲突对话按任务汇总子 Agent 状态和实时事件', () => {
  const groups = conflictSubtaskGroups({
    messages: [{
      id: 'm1', role: 'system', content: '子任务开始',
      metadata: JSON.stringify({
        event: 'subtask_status', task_id: 'task-1', title: '核对调用方',
        task_type: 'code_research', task_title: '代码调研', status: 'running',
        executor_name: 'Codex',
      }),
    }],
    events: [{
      id: 'e1', kind: 'progress', title: '搜索代码', detail: '定位调用方',
      data: JSON.stringify({event: 'tool', actor: 'sub_agent', task_id: 'task-1'}),
    }],
  })

  assert.equal(groups.length, 1)
  assert.equal(groups[0].taskId, 'task-1')
  assert.equal(groups[0].status, 'running')
  assert.equal(groups[0].latest.metadata.title, '核对调用方')
  assert.equal(groups[0].events[0].title, '搜索代码')
})

test('两种模式无会话时直接选择，已有会话时从新建合并打开', async t => {
  const repo = 'D:/local'
  const sessions = []
  const page = batchPage(() => ({repo, worktrees: []}), '', repo, sessions)
  t.after(page.close)
  const switchMode = value => page.nodes().find(node =>
    node.props?.['aria-label'] === '合并模式').props.onValueChange(value)
  for (const [mode, action] of [['remote', '同步远端开放 PR'], ['local', '刷新工作树']]) {
    await page.draw()
    switchMode(mode)
    await page.draw()
    assert.equal(page.button('新建合并'), undefined)
    assert.equal(page.button('选择工作树'), undefined)
    assert.ok(page.button(action))
    for (const toggle of ['执行器配置']) {
      page.button(toggle).onClick()
      await page.draw()
      page.button(toggle).onClick()
      await page.draw()
      assert.ok(page.button(action))
    }
    sessions.push({id: mode, source_kind: mode === 'local' ? 'local_worktree' : 'github_pr',
      repo_root: repo, status: 'completed'})
    await page.draw()
    assert.equal(page.button(action), undefined)
    assert.equal(page.button('新建合并')['aria-expanded'], false)
    page.button('新建合并').onClick()
    await page.draw()
    assert.equal(page.button('新建合并')['aria-expanded'], true)
    assert.ok(page.button(action))
    page.button('新建合并').onClick()
    await page.draw()
    sessions.pop()
    await page.draw()
    assert.equal(page.button('新建合并'), undefined)
    assert.ok(page.button(action))
  }
})

test('本机选择固定源提交，按勾选顺序排队且不读取远端', async t => {
  const submitted = []
  const repo = 'D:/local'
  const worktrees = ['main', 'feat/a', 'feat/b'].map((branch, index) =>
    ({branch, head: String(index).repeat(40), path: repo + index}))
  const page = batchPage((path, options) => {
    if (path === '/conflict-agents/local/worktrees?repo=' + encodeURIComponent(repo)) return {repo, worktrees}
    if (path === '/conflict-agents/local') {
      submitted.push(JSON.parse(options.body))
      return {session_id: 'local-' + submitted.length}
    }
    assert.equal(path, '/conflict-agents/sessions/local-1')
    return {session: {source_kind: 'local_worktree', id: 'local-1', status: 'ready',
      local_head: worktrees[2].head, local_base: '', requirement_title: 'feat/b → main'}}
  }, '', repo, [], {config: {cli_id: 'codex'}, clis: [{id: 'codex'}]})
  t.after(page.close)
  await page.draw()
  page.nodes().find(node => node.props?.['aria-label'] === '合并模式').props.onValueChange('local')
  await page.draw()
  assert.equal(page.choice('合入目标').value, 'main')
  assert.equal(page.button('同步远端开放 PR'), undefined)
  for (const name of ['feat/b', 'feat/a']) {
    page.nodes().find(node => node.props?.['aria-label'] === '选择工作树 ' + name)
      .props.onChange({target: {checked: true}})
    await page.draw()
  }
  const pending = page.button('开始合并').onClick()
  await page.draw()
  assert.equal(submitted.length, 0)
  page.nodes().find(node => node.props?.open && node.props?.onConfirm).props.onConfirm()
  await pending
  await page.draw()
  assert.deepEqual(submitted, [worktrees[2], worktrees[1]].map(item =>
    ({repo, source: item.branch, source_sha: item.head, target: 'main', confirm: true})))
  assert.match(page.text(), /feat\/b → main/)
  assert.doesNotMatch(page.text(), /PR #/)
})

test('远端 PR 跟随项目切换，忽略旧请求并清空已选 PR', async t => {
  const calls = []
  let finish
  const page = batchPage(path => {
    calls.push(path)
    if (calls.length === 2) return new Promise(resolve => { finish = resolve })
    return {pulls: [{number: 4}], repository: {full_name: 'demo/A'}}
  }, '', '')
  t.after(page.close)
  await page.draw()
  assert.equal(page.button('同步远端开放 PR').disabled, true)
  await page.button('同步远端开放 PR').onClick()
  assert.deepEqual(calls, [])
  page.project('D:/项目 A')
  await page.draw()
  await page.button('同步远端开放 PR').onClick()
  await page.draw()
  assert.match(page.text(), /demo\/A/)
  assert.match(page.text(), /这里用于创建新批次.*左侧「当前批次」.*添加 PR/s)
  page.input('checkbox').onChange({target: {checked: true}})
  await page.draw()
  assert.equal(page.button('开始批量处理').disabled, false)
  const pending = page.button('同步远端开放 PR').onClick()
  page.project('D:/B')
  await page.draw()
  finish({pulls: [{number: 4}], repository: {full_name: 'demo/A'}})
  await pending
  await page.draw()
  assert.match(page.text(), /D:\/B/)
  assert.doesNotMatch(page.text(), /demo\/A/)
  assert.equal(page.button('开始批量处理').disabled, true)
  await page.button('同步远端开放 PR').onClick()
  assert.equal(calls.at(-1), '/conflict-agents/pulls?repo=D%3A%2FB')
})

test('远端 PR 中只显示历史独立工作树，不展示整批成员的旧路径', async t => {
  const page = batchPage(path => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: [
      {number: 8, title: '整批成员', conflict_session: {id: 'member', batch_agent_session_id: 'owner', worktree_path: 'D:/obsolete-member'}},
      {number: 9, title: '历史 PR', conflict_session: {id: 'legacy', worktree_path: 'D:/retained-legacy'}},
    ]}
    return {}
  }, '', 'D:/repo')
  t.after(page.close)
  await page.draw()
  await page.button('同步远端开放 PR').onClick()
  await page.draw()
  assert.doesNotMatch(page.text(), /obsolete-member/)
  assert.match(page.text(), /retained-legacy/)
})

test('连续创建批次只发送薄编排字段，顺序留给 Agent 决定', async t => {
  t.mock.timers.enable({apis: ['setTimeout']})
  const sent = []
  const page = batchPage((path, options) => {
    if (path === '/conflict-agents/pulls?repo=' + encodeURIComponent('D:/项目 A')) return {pulls: [{number: 4}]}
    assert.equal(path, '/conflict-agents/batches')
    sent.push(JSON.parse(options.body))
    return {}
  })
  await page.draw()
  await page.button('同步远端开放 PR').onClick()
  for (let attempt = 0; attempt < 2; attempt++) {
    await page.draw()
    assert.equal(page.nodes().some(node => node.props?.name === 'merge_mode'), false)
    assert.match(page.text(), /整批交付后，只需人工验收一次/)
    page.input('checkbox').onChange({target: {checked: true}})
    await page.draw()
    assert.equal(page.button('开始批量处理').disabled, false)
    await page.button('开始批量处理').onClick()
    assert.equal(sent.length, attempt + 1)
    assert.equal(sent.at(-1).repo, 'D:/项目 A')
    assert.deepEqual(sent.at(-1).pr_numbers, [4])
    assert.equal(sent.at(-1).watch_new_prs, false)
    for (const field of ['merge_mode', 'auto_cleanup_worktree', 'parallel_prepare', 'auto_merge_pr']) {
      assert.equal(Object.hasOwn(sent.at(-1), field), false)
    }
  }
  await page.draw()
  assert.equal(page.nodes().some(node => node.props?.name === 'merge_mode'), false)
    assert.match(page.text(), /整批交付后，只需人工验收一次/)
})

test('当前批次可追加开放 PR，合并顺序仍由 Agent 决定', async t => {
  const calls = []
  const batch = {id: 'batch/one', agent_session_id: 'owner', status: 'processing'}
  const rows = [{id: 'pr-7', pr_number: 7, pr_title: '已有 PR', status: 'merged'}]
  const ownerSession = {
    id: 'owner', source_kind: 'batch', status: 'running', repo_root: 'D:/项目 A', batch,
  }
  const batchDetail = () => ({
    batch,
    agent_session_id: 'owner',
    agent_session: {id: 'owner', status: 'running', batch, messages: [], events: []},
    sessions: rows.map(row => ({...row, batch})),
    batch_summary: rows,
    verification: {status: 'resolving'},
    integration: {branch: batch.integration_branch || '', worktree_path: ''},
    publish: {status: 'pending', head: ''},
  })
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: [{
      number: 8, title: '待追加', state: 'open', base: {ref: 'main'},
      head: {sha: 'head-8', ref: 'feature-8'},
    }]}
    if (path === '/conflict-agents/batches/batch%2Fone/pulls' && options?.method === 'POST') {
      calls.push([path, JSON.parse(options.body)])
      rows.push({id: 'pr-8', pr_number: 8, pr_title: '待追加', status: 'pending'})
      return {batch, session_id: 'owner', added: ['pr-8']}
    }
    if (path === '/conflict-agents/batches/batch%2Fone') return batchDetail()
    if (path === '/conflict-agents/sessions/owner') {
      return {session: ownerSession, messages: [], events: [], batch_summary: rows}
    }
    return {}
  }, 'owner', 'D:/项目 A', [ownerSession])
  t.after(page.close)
  await page.draw()
  const sidebar = page.nodes().find(node => node.tag === 'aside')
  assert.ok(findWithin(sidebar, node => node.props?.className === 'ca-progress'))
  assert.equal(page.button('远端 PR'), undefined)
  assert.equal(page.button('新建合并'), undefined)
  assert.equal(page.button('开始批量处理'), undefined)
  assert.equal(page.nodes().some(node =>
    String(node.props?.className || '').includes('ca-pull-row')), false)
  await page.button('添加 PR').onClick()
  await page.draw()
  assert.equal(page.button('开始批量处理'), undefined)
  assert.equal(page.button('加入当前批次（0）').disabled, true)
  assert.match(page.text(), /勾选开放 PR 加入批次，由 Agent 决定合并顺序/)
  assert.ok(page.nodes().some(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 PR #8 加入当前批次'))
  page.input('checkbox').onChange({target: {checked: true}})
  await page.draw()
  await page.button('取消添加').onClick()
  await page.draw()
  await page.button('添加 PR').onClick()
  await page.draw()
  assert.equal(page.input('checkbox').checked, false)
  page.input('checkbox').onChange({target: {checked: true}})
  await page.draw()
  await page.button('加入当前批次（1）').onClick()
  await page.draw()
  assert.deepEqual(calls, [[
    '/conflict-agents/batches/batch%2Fone/pulls',
    {pr_numbers: [8], expected_heads: {8: 'head-8'}},
  ]])
  assert.match(page.text(), /已将 1 条 PR 加入当前批次 · 由 Agent 决定合并顺序/)
  assert.match(page.text(), /PR 合并清单（2）/)
  assert.match(page.text(), /PR #8/)
})

test('活动批次可直接从当前批次卡片添加 PR，并按规范化路径隐藏顶部列表', async t => {
  const calls = []
  const batch = {id: 'batch/one', agent_session_id: 'owner', status: 'processing'}
  const rows = [
    {id: 'pr-7', pr_number: 7, pr_title: '当前 PR', status: 'merged'},
    {id: 'pr-8', pr_number: 8, pr_title: '已在批次', status: 'pending'},
  ]
  const ownerSession = {
    id: 'owner', source_kind: 'batch', status: 'running', repo_root: 'D:\\项目 A', batch,
  }
  const batchDetail = () => ({
    batch,
    agent_session_id: 'owner',
    agent_session: {id: 'owner', status: 'running', batch, messages: [], events: []},
    sessions: rows.map(row => ({...row, batch})),
    batch_summary: rows,
    verification: {status: 'resolving'},
    publish: {status: 'pending', head: ''},
  })
  const page = batchPage((path, options) => {
    calls.push([path, options?.method || 'GET'])
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: [
      {number: 8, title: '已在批次', state: 'open', base: {ref: 'main'},
        head: {sha: 'head-8', ref: 'feature-8'}},
      {number: 9, title: '待追加', state: 'open', base: {ref: 'main'},
        head: {sha: 'head-9', ref: 'feature-9'}},
    ]}
    if (path === '/conflict-agents/batches/batch%2Fone/pulls' && options?.method === 'POST') {
      rows.push({id: 'pr-9', pr_number: 9, pr_title: '待追加', status: 'pending'})
      calls.push(['body', JSON.parse(options.body)])
      return {batch, session_id: 'owner', added: ['pr-9']}
    }
    if (path === '/conflict-agents/batches/batch%2Fone') return batchDetail()
    if (path === '/conflict-agents/sessions/owner') {
      return {session: ownerSession, messages: [], events: [], batch_summary: rows}
    }
    return {}
  }, '', 'D:/项目 A', [ownerSession])
  t.after(page.close)
  await page.draw()
  assert.equal(conflictRepoKey('D:\\项目 A\\'), conflictRepoKey('d:/项目 A'))
  assert.equal(page.button('远端 PR'), undefined)
  assert.equal(page.button('新建合并'), undefined)
  assert.equal(page.button('开始批量处理'), undefined)
  assert.equal(page.button('添加 PR').disabled, false)
  assert.equal(page.text().includes('远端开放 PR'), false)
  await page.button('添加 PR').onClick()
  await page.draw()
  assert.ok(calls.some(([path]) => path === '/conflict-agents/sessions/owner'))
  assert.ok(calls.some(([path]) => path === '/conflict-agents/batches/batch%2Fone'))
  assert.match(page.text(), /加入当前批次/)
  const inBatch = page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 PR #8 加入当前批次')
  const append = page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 PR #9 加入当前批次')
  assert.equal(inBatch.props.disabled, true)
  assert.equal(append.props.disabled, false)
  append.props.onChange({target: {checked: true}})
  await page.draw()
  await page.button('加入当前批次（1）').onClick()
  await page.draw()
  assert.deepEqual(calls.find(item => item[0] === 'body')[1], {
    pr_numbers: [9],
    expected_heads: {9: 'head-9'},
  })
  assert.match(page.text(), /已将 1 条 PR 加入当前批次 · 由 Agent 决定合并顺序/)
  assert.match(page.text(), /PR 合并清单（3）/)
  assert.match(page.text(), /PR #9/)
})

test('打开活动批次时清空顶部残留勾选，避免再次显示高亮', async t => {
  let sessionList = []
  const page = batchPage(path => {
    if (path.startsWith('/conflict-agents/pulls?')) {
      return {pulls: [{
        number: 4, title: '旧勾选', state: 'open', base: {ref: 'main'},
        head: {sha: 'head-4', ref: 'feature-4'},
      }]}
    }
    return {}
  }, '', 'D:/项目 A', sessionList)
  t.after(page.close)
  await page.draw()
  await page.button('同步远端开放 PR').onClick()
  await page.draw()
  page.input('checkbox').onChange({target: {checked: true}})
  await page.draw()
  assert.ok(page.nodes().some(node =>
    String(node.props?.className || '').includes('ca-pull-row selected')))
  const batch = {id: 'batch/one', agent_session_id: 'owner', status: 'processing'}
  sessionList.splice(0, sessionList.length, {
    id: 'owner', source_kind: 'batch', status: 'running',
    repo_root: 'D:\\项目 A', batch,
  })
  await page.draw()
  assert.equal(page.button('开始批量处理'), undefined)
  assert.equal(page.text().includes('旧勾选'), false)
  sessionList.splice(0, sessionList.length, {
    id: 'owner', source_kind: 'batch', status: 'completed',
    repo_root: 'D:\\项目 A', batch: {...batch, status: 'completed'},
  })
  await page.draw()
  await page.button('新建合并').onClick()
  await page.draw()
  assert.equal(page.button('开始批量处理').disabled, true)
  assert.equal(page.nodes().some(node =>
    String(node.props?.className || '').includes('ca-pull-row selected')), false)
})

test('右侧会话详情保留冲突文件、失败原因和工作树提示', async t => {
  const row = {
    id: 'one', pr_number: 9, status: 'failed',
    conflicts: ['frontend/dist/conflict-agent.js'],
    last_error: '测试失败：批量删除遗漏失败提示',
    cleanup_reason: '工作树包含待核对文件',
  }
  const session = {
    ...row,
    pr_title: '失败会话详情样例',
    worktree_path: 'D:/worktrees/pr-9',
    triage: {conflicts: row.conflicts},
  }
  const page = batchPage(() => ({
    session,
    batch_summary: [row],
  }), 'one', 'D:/项目 A', [{...row}])
  t.after(page.close)
  await page.draw()

  assert.ok(!page.text().includes('批次摘要'))
  assert.ok(!page.nodes().some(node => node.tag === 'summary'
    && String(node.children || '').includes('批次摘要')))
  const detail = page.nodes().find(node => node.props?.className === 'ca-detail')
  assert.ok(detail)
  const content = JSON.stringify(detail)
  assert.match(content, /处理阶段 ·/)
  assert.match(content, /frontend\/dist\/conflict-agent\.js/)
  assert.match(content, /测试失败：批量删除遗漏失败提示/)
  assert.match(content, /工作树包含待核对文件/)
})

test('可随时取消持续发现后续 PR 且保留已加入批次的 PR', async t => {
  t.mock.timers.enable({apis: ['setTimeout']})
  const calls = []
  let watching = true
  const batch = {id: 'batch/one', agent_session_id: 'owner', status: 'processing', watch_new_prs: 1}
  const owner = {id: 'owner', source_kind: 'batch', status: 'running', repo_root: 'D:/项目 A', batch}
  const detail = () => ({
    batch: {...batch, watch_new_prs: watching ? 1 : 0},
    agent_session_id: 'owner',
    agent_session: {id: 'owner', status: 'running', batch, messages: [], events: []},
    batch_summary: [{id: 'pr-7', pr_number: 7, pr_title: '已加入 PR', status: 'merged'}],
    verification: {status: 'resolving'},
    publish: {status: 'pending', head: ''},
  })
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    if (path === '/conflict-agents/batches/batch%2Fone/watch'
      && options?.method === 'DELETE') {
      calls.push([path, options.method])
      watching = false
      owner.batch = {...batch, watch_new_prs: 0}
      return {batch: owner.batch, session_id: 'owner'}
    }
    if (path === '/conflict-agents/batches/batch%2Fone') return detail()
    if (path === '/conflict-agents/sessions/owner') {
      return {session: owner, messages: [], events: []}
    }
    return {}
  }, 'owner', 'D:/项目 A', [owner])
  t.after(page.close)
  await page.draw()
  assert.ok(page.button('取消持续发现'))
  const pending = page.button('取消持续发现').onClick()
  await page.draw()
  const dialog = page.nodes().find(node => node.props?.open && node.props?.onConfirm)
  assert.match(dialog.props.message, /已经加入的 PR 会继续处理/)
  dialog.props.onConfirm()
  await pending
  await page.draw()
  assert.deepEqual(calls, [[
    '/conflict-agents/batches/batch%2Fone/watch', 'DELETE',
  ]])
  assert.equal(page.button('取消持续发现'), undefined)
  assert.match(page.text(), /已取消持续发现后续 PR/)
  assert.match(page.text(), /PR #7/)
})

test('统一复选框悬浮时不改变选中态外观', () => {
  const css = readFileSync(new URL('./dist/controls.css', import.meta.url), 'utf8')
  assert.doesNotMatch(css, /input\[type="checkbox"\][^{]*:hover/)
})

test('历史自动合并字段不再改变人工验收状态', () => {
  const batch = {status: 'waiting_acceptance', merge_mode: 'auto'}
  const session = {status: 'awaiting_acceptance', batch}
  assert.equal(conflictBatchStatusLabel('waiting_acceptance', batch, session), '待人工验收')
  assert.equal(conflictStageLabel(session), '人工验收')
  assert.equal(conflictReviewable(session), true)
})

test('同仓库后续 PR 显示等待中的占用 PR，不显示处理中', () => {
  const batch = {status: 'queued'}
  const waiting = {
    status: 'queued', batch,
    waiting_reason: '等待 PR #7 合并',
    waiting_for: {pr_number: 7, reason: '等待 PR #7 合并'},
  }
  assert.equal(
    conflictBatchStatusLabel('queued', batch, waiting),
    '等待中 · 等待 PR #7 合并',
  )
  assert.equal(
    conflictStageLabel(waiting),
    '等待中 · 等待 PR #7 合并',
  )
  assert.doesNotMatch(conflictBatchStatusLabel('queued', batch, waiting), /处理中/)
  const failed = {...waiting, status: 'failed', batch: {...batch, status: 'failed'}, waiting_reason: ''}
  assert.equal(conflictBatchStatusLabel('failed', failed.batch, failed), '失败')
  assert.equal(conflictStageLabel(failed), '失败待处理')
})

test('批次失败在顶部、详情和摘要中同时显示原因', async t => {
  const batch = {
    id: 'failed-batch', agent_session_id: 'owner', status: 'failed',
    last_error: '远端检查尚未通过',
  }
  const owner = {
    id: 'owner', source_kind: 'batch', status: 'failed', repo_root: 'D:/项目 A', batch,
  }
  const detail = {
    batch,
    agent_session_id: 'owner',
    agent_session: {id: 'owner', status: 'failed', batch, messages: [], events: []},
    batch_summary: [{pr_number: 8, status: 'failed', last_error: '远端检查尚未通过'}],
    verification: {status: 'resolving'},
    publish: {status: 'pending', head: ''},
  }
  const page = batchPage(path => {
    if (path === '/conflict-agents/batches/failed-batch') return detail
    if (path === '/conflict-agents/sessions/owner') {
      return {session: owner, messages: [], events: []}
    }
    return {}
  }, 'owner', 'D:/项目 A', [owner])
  t.after(page.close)
  await page.draw()
  assert.match(page.text(), /单 Agent 冲突批次 · 失败待处理/)
  assert.match(page.text(), /远端检查尚未通过/)
  assert.ok(page.button('从断点继续'))
  assert.equal(page.button('整批退回'), undefined)
})

test('旧 passed 批次不能直接验收，但可退回同一 Agent 重新交付', async t => {
  const {batch, owner, rows} = batchAgentFixture({
    batch: {
      status: 'waiting_acceptance', verification_status: 'passed',
      publish_state: 'pending',
    },
    verification: {status: 'passed', has_data: true},
  })
  const calls = []
  const prSession = {
    id: 'one', pr_number: 7, status: 'awaiting_acceptance',
    batch, agent_session_id: 'agent-1',
  }
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls')) return {pulls: []}
    if (path === '/conflict-agents/batches/batch%2Fb1/return'
        && options?.method === 'POST') {
      calls.push(JSON.parse(options.body))
      return owner
    }
    if (path === '/conflict-agents/sessions/one') {
      return {session: prSession, batch_summary: rows}
    }
    if (path === '/conflict-agents/batches/batch%2Fb1') return owner
    if (path === '/conflict-agents/sessions/agent-1') {
      return {
        session: {id: 'agent-1', status: 'awaiting_acceptance', batch},
        messages: [], events: [],
      }
    }
    return {}
  }, 'one', 'D:/项目 A', [{...prSession, batch_summary: rows}])
  t.after(page.close)
  await page.draw()

  assert.match(page.text(), /旧版验证待重新处理/)
  assert.match(page.text(), /旧固定门禁结果不再作为可验收依据/)
  const accept = page.button('整批验收通过并统一更新远端')
  assert.equal(accept.disabled, true)
  assert.equal(accept.title, '旧固定门禁结果不能直接验收，请退回后重新交付')
  const feedback = page.nodes().find(node =>
    node.props?.['aria-label'] === '整批退回说明')
  feedback.props.onChange({target: {value: '请按当前薄编排重新核对并交回'}})
  await page.draw()
  await page.button('整批退回').onClick()
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(calls, [{instruction: '请按当前薄编排重新核对并交回'}])
})

test('旧 passed 发布失败不提供可点击的继续发布入口', async t => {
  const {batch, owner, rows} = batchAgentFixture({
    batch: {
      status: 'failed', verification_status: 'passed',
      publish_state: 'failed',
    },
    verification: {status: 'passed', has_data: true},
    owner: {publish: {status: 'failed', error: '旧固定门禁候选不能继续发布'}},
  })
  const prSession = {
    id: 'one', pr_number: 7, status: 'merged',
    batch, agent_session_id: 'agent-1',
  }
  const page = batchPage(path => {
    if (path === '/conflict-agents/sessions/one') {
      return {session: prSession, batch_summary: rows}
    }
    if (path === '/conflict-agents/batches/batch%2Fb1') return owner
    if (path === '/conflict-agents/sessions/agent-1') {
      return {
        session: {id: 'agent-1', status: 'failed', batch},
        messages: [], events: [],
      }
    }
    return {}
  }, 'one', 'D:/项目 A', [{...prSession, batch_summary: rows}])
  t.after(page.close)
  await page.draw()

  const retry = page.button('从断点继续')
  assert.equal(retry.disabled, true)
  assert.match(retry.title, /旧固定门禁候选不能继续发布/)
  assert.equal(page.button('整批退回'), undefined)
  assert.equal(page.button('终止整批').disabled, false)
})

test('已合并 PR 可从工作树卡片手动清理', async t => {
  const calls = []
  const session = {
    id: 'one', source_kind: 'github_pr', pr_number: 8,
    status: 'merged', pr_state: 'merged',
    worktree_path: 'D:/worktrees/pr-8', worktree_exists: true,
    base_branch: 'main',
  }
  const page = batchPage((path, options) => {
    if (options) {
      calls.push([path, options.method])
      return {session, worktree_cleanup: {deleted: true}}
    }
    return {session}
  }, 'one', 'D:/项目 A', [session])
  t.after(page.close)
  await page.draw()
  const pending = page.button('清理 PR 工作树').onClick()
  await page.draw()
  const dialog = page.nodes().find(node => node.props?.open && node.props?.onConfirm)
  assert.match(dialog.props.message, /分支和提交将保留/)
  dialog.props.onConfirm()
  await pending
  await page.draw()
  assert.deepEqual(calls, [['/conflict-agents/sessions/one/complete', 'POST']])
})

test('未合并 PR 及旧 terminated 批次不提供清理入口', async () => {
  const cases = [
    {id: 'skipped', status: 'skipped', pr_state: 'open'},
    {
      id: 'terminated', status: 'ready', pr_state: 'open',
      batch: {id: 'legacy-batch', status: 'terminated'},
    },
  ]
  for (const item of cases) {
    const session = {
      source_kind: 'github_pr', pr_number: 8,
      worktree_path: 'D:/worktrees/pr-8', worktree_exists: true,
      base_branch: 'main', ...item,
    }
    const page = batchPage(() => ({session}), session.id, 'D:/项目 A', [session])
    try {
      await page.draw()
      assert.equal(page.button('清理 PR 工作树'), undefined)
    } finally {
      page.close()
    }
  }
})

test('冲突工作树删除提示只接受带一次性令牌的结构化确认', () => {
  const detail = {
    code: 'worktree_delete_confirmation_required',
    confirmation: {token: 'scope-token', message: '检测到未跟踪内容。'},
  }
  assert.equal(conflictWorktreeDeleteConfirmation(detail), detail)
  assert.equal(conflictWorktreeDeleteConfirmation({
    code: 'worktree_delete_confirmation_required', confirmation: {message: '缺少令牌'},
  }), null)
  assert.equal(conflictWorktreeDeleteConfirmation({message: '普通错误'}), null)
})

test('冲突工作树确认清理范围后携带令牌直接删除', async t => {
  const calls = []
  const confirmation = {
    code: 'worktree_delete_confirmation_required',
    message: '检测到未跟踪或忽略内容，继续后将一并清理。',
    requires_confirmation: true,
    confirmation: {
      token: 'scope-token',
      message: '检测到工作树中有未跟踪或忽略内容。继续后将一并清理：\n'
        + '- frontend/dist/workbench/\n'
        + '删除工作树后将无法通过 Git 恢复。',
    },
  }
  const session = {
    id: 'one', source_kind: 'github_pr', pr_number: 8,
    status: 'merged', pr_state: 'merged',
    worktree_path: 'D:/worktrees/pr-8', worktree_exists: true,
    batch: {id: 'done', status: 'completed'},
    base_branch: 'main',
  }
  const page = batchPage((path, options) => {
    if (options?.method === 'POST') {
      calls.push(JSON.parse(options.body))
      if (calls.length === 1) {
        return Promise.reject(Object.assign(new Error(confirmation.message), {
          status: 409, detail: confirmation,
        }))
      }
      return {session, worktree_cleanup: {deleted: true}}
    }
    return {session}
  }, 'one', 'D:/项目 A', [session])
  t.after(page.close)
  await page.draw()
  const pending = page.button('清理 PR 工作树').onClick()
  await page.draw()
  page.nodes().find(node => node.props?.open && node.props?.onConfirm).props.onConfirm()
  await new Promise(resolve => setImmediate(resolve))
  await page.draw()
  const scopeDialog = page.nodes().find(node =>
    node.props?.open && node.props?.title === '确认清理并删除工作树')
  assert.match(scopeDialog.props.message, /frontend\/dist\/workbench/)
  assert.match(scopeDialog.props.message, /无法通过 Git 恢复/)
  scopeDialog.props.onConfirm()
  await pending
  await page.draw()
  assert.deepEqual(calls, [
    {confirmation_token: ''},
    {confirmation_token: 'scope-token'},
  ])
})

test('删除批次对话只移除记录并保留工作树、分支和提交', async t => {
  const deletes = []
  const batch = {
    id: 'batch/delete', agent_session_id: 'owner',
    status: 'completed', integration_branch: 'flowpilot/integration/main',
  }
  const rows = [
    {id: 'member', pr_number: 8, pr_title: '八', status: 'merged', worktree_path: 'D:/wt/8'},
    {id: 'second', pr_number: 9, pr_title: '九', status: 'merged', worktree_path: 'D:/wt/9'},
  ]
  const member = {
    id: 'member', source_kind: 'github_pr', pr_number: 8, pr_title: '八',
    status: 'merged', pr_state: 'merged', worktree_path: 'D:/wt/8',
    worktree_exists: true, batch, base_branch: 'main',
  }
  const owner = {id: 'owner', status: 'ready', batch, archived: 0}
  const ownerDetail = {
    batch,
    agent_session_id: 'owner',
    agent_session: {id: 'owner', status: 'ready', batch, messages: [], events: []},
    sessions: rows.map(row => ({...row, batch})),
    batch_summary: rows,
    integration: {
      target_baseline: 'base-sha', branch: 'flowpilot/integration/main',
      worktree_path: 'D:/wt/integration',
    },
    publish: {status: 'published', head: 'published-sha'},
  }
  const page = batchPage((path, options) => {
    if (options?.method === 'DELETE') {
      deletes.push(path)
      return {deleted: true, session_id: 'owner', session_ids: ['owner', 'member', 'second']}
    }
    if (path === '/conflict-agents/sessions/member') return {session: member, batch_summary: rows}
    if (path === '/conflict-agents/sessions/owner') {
      return {session: owner, messages: [], events: []}
    }
    if (path === '/conflict-agents/batches/batch%2Fdelete') return ownerDetail
    if (path.startsWith('/conflict-agents/pulls')) return {pulls: []}
    return {}
  }, 'member', 'D:/项目 A', [
    member, {...member, id: 'second', pr_number: 9, pr_title: '九'},
  ])
  t.after(page.close)
  await page.draw()
  const pending = page.button('删除对话').onClick()
  await page.draw()
  const dialog = page.nodes().find(node => node.props?.open && node.props?.title === '删除对话')
  assert.ok(dialog)
  assert.match(dialog.props.message, /只删除对话记录、执行记录和会话条目/)
  assert.match(dialog.props.message, /源\/目标\/候选工作树、分支和提交都会保留/)
  dialog.props.onConfirm()
  await pending
  await page.draw()
  assert.deepEqual(deletes, ['/conflict-agents/sessions/owner?cleanup_worktree=false'])
  assert.deepEqual(new Set(page.removed()), new Set(['owner', 'member', 'second']))
  assert.match(page.text(), /对话记录已删除，工作树、分支和提交已保留/)
})

test('删除对话成功后不等列表刷新即移除会话并关闭详情', async t => {
  const deletes = []
  const session = {
    id: 'one', source_kind: 'github_pr', pr_number: 8, pr_title: '单条删除样例',
    status: 'ready', pr_state: 'open', worktree_path: 'D:/worktrees/pr-8',
    worktree_exists: true, base_branch: 'main',
  }
  const other = {
    id: 'two', source_kind: 'github_pr', pr_number: 9, pr_title: '保留会话',
    status: 'completed', pr_state: 'open', worktree_path: '', worktree_exists: false,
    base_branch: 'main',
  }
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls')) return {pulls: []}
    if (options?.method === 'DELETE') {
      deletes.push(path)
      return {deleted: true, session_id: 'one'}
    }
    return {session: path.includes('/sessions/two') ? other : session}
  }, 'one', 'D:/repo', [session, other], undefined, false, {
    refresh: () => new Promise(() => {}),
  })
  t.after(page.close)
  await page.draw()
  const rows = () => page.nodes().filter(node =>
    typeof node.props?.className === 'string'
    && node.props.className.includes('ca-session-main'))
  const titles = () => rows().map(row => row.children[0].children[0])
  assert.deepEqual(titles(), ['PR #8 · 单条删除样例', 'PR #9 · 保留会话'])
  assert.ok(page.nodes().some(node => node.props?.className === 'ca-detail'))

  const pending = page.button('删除对话').onClick()
  await page.draw()
  const dialog = page.nodes().find(node => node.props?.open && node.props?.title === '删除对话')
  assert.match(dialog.props.message, /只删除对话记录/)
  assert.match(dialog.props.message, /源\/目标\/候选工作树、分支和提交都会保留/)
  dialog.props.onConfirm()
  await pending
  await page.draw()

  assert.deepEqual(deletes, ['/conflict-agents/sessions/one?cleanup_worktree=false'])
  assert.deepEqual(page.removed(), ['one'])
  assert.deepEqual(titles(), ['PR #9 · 保留会话'])
  assert.equal(page.nodes().some(node => node.props?.className === 'ca-detail'), false)
  assert.match(page.text(), /对话记录已删除，工作树、分支和提交已保留/)
})

test('本机等待验收会话有残留执行轮次时仍可删除，归档保持禁用', async t => {
  const deletes = []
  const local = {
    id: 'local-one', source_kind: 'local_worktree', repo_root: 'D:/repo',
    requirement_title: 'feat/local → main',
    status: 'awaiting_acceptance', turn_claimed: 1, base_branch: 'main',
    local_source: 'feat/local', local_source_path: 'D:/repo-local',
    local_head: 'a'.repeat(40), local_target_path: 'D:/repo',
    local_base: 'b'.repeat(40), worktree_path: 'D:/wt/candidate',
    worktree_exists: true, local_candidate: 'c'.repeat(40),
    last_output: 'Agent 已交付本机候选',
  }
  const page = batchPage((path, options) => {
    if (options?.method === 'DELETE') {
      deletes.push(path)
      return {deleted: true}
    }
    return {session: local}
  }, 'local-one', 'D:/repo', [local])
  t.after(page.close)
  await page.draw()

  const archiveButton = page.button('归档对话')
  const deleteButton = page.button('删除对话')
  assert.equal(archiveButton.disabled, true)
  assert.match(archiveButton.title, /先验收或停止/)
  assert.equal(deleteButton.disabled, false)
  assert.equal(deleteButton.title, undefined)
  assert.match(page.text(), /删除对话可用；归档前请先验收或停止本机合并/)

  const pending = deleteButton.onClick()
  await page.draw()
  const dialog = page.nodes().find(node => node.props?.open && node.props?.title === '删除对话')
  assert.ok(dialog)
  dialog.props.onConfirm()
  await pending
  await page.draw()

  assert.deepEqual(deletes, ['/conflict-agents/sessions/local-one?cleanup_worktree=false'])
  assert.deepEqual(page.removed(), ['local-one'])
})

test('本机等待验收会话可参与批量删除并释放执行轮次', async t => {
  const deletes = []
  const local = {
    id: 'local-batch', source_kind: 'local_worktree', repo_root: 'D:/repo',
    requirement_title: 'feat/batch → main',
    status: 'awaiting_acceptance', turn_claimed: 1, base_branch: 'main',
    local_source: 'feat/batch', local_source_path: 'D:/repo-batch',
    local_head: 'a'.repeat(40), local_target_path: 'D:/repo',
    local_base: 'b'.repeat(40), worktree_path: 'D:/wt/candidate-batch',
    worktree_exists: true, local_candidate: 'c'.repeat(40),
  }
  const page = batchPage((path, options) => {
    if (options?.method === 'DELETE') {
      deletes.push(path)
      return {deleted: true}
    }
    return {session: local}
  }, 'local-batch', 'D:/repo', [local])
  t.after(page.close)
  await page.draw()

  const checkbox = page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 feat/batch → main')
  assert.equal(checkbox.props.disabled, false)
  checkbox.props.onChange({target: {checked: true}})
  await page.draw()
  const pending = page.button('批量删除（1）').onClick()
  await page.draw()
  const dialog = page.nodes().find(node =>
    node.props?.open && node.props?.confirmLabel === '删除 1 个会话')
  assert.ok(dialog)
  dialog.props.onConfirm()
  await pending
  await page.draw()

  assert.deepEqual(deletes, ['/conflict-agents/sessions/local-batch?cleanup_worktree=false'])
  assert.deepEqual(page.removed(), ['local-batch'])
})

test('一句话只预览当前项目开放的 main PR，保留指定顺序并拒绝不明确的范围', () => {
  const pulls = [8, 7, 9, 10].map(number => ({
    number, state: 'open', base: {ref: number === 9 ? 'dev' : 'main'}, head: {sha: String(number)}, draft: number === 10,
  }))
  const planned = instruction => conflictInstructionPulls(instruction, pulls).map(pull => pull.number)
  assert.deepEqual(planned('依次 merge PR 到 main 注意处理冲突'), [7, 8])
  assert.deepEqual(planned('合并所有远端PR'), [7, 8])
  assert.deepEqual(planned('合并远端所有 PR'), [7, 8])
  assert.throws(() => planned('合并所有远端PR到 dev'))
  assert.throws(() => planned('不要合并所有远端PR'))
  assert.deepEqual(planned('合并 PR 8、#7、#8 到 main'), [8, 7])
  for (const instruction of ['PR #9', '#10', '合并 PR #8、7', '除了 #7', '看一下有哪些 PR']) {
    assert.throws(() => planned(instruction))
  }
})

test('一句话发起先确认范围，取消不会提交，确认后只发送薄编排请求', async t => {
  t.mock.timers.enable({apis: ['setTimeout']})
  const sent = []
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls')) return {pulls: [
      {number: 7, state: 'open', base: {ref: 'main'}, head: {sha: 'head-7'}},
    ]}
    assert.equal(path, '/conflict-agents/batches')
    sent.push(JSON.parse(options.body))
    return {}
  })
  t.after(page.close)
  await page.draw()
  const instruction = '依次合并 PR 到 main，注意处理冲突'
  page.nodes().find(node => node.props?.['aria-label'] === '批次补充说明').props.onChange({target: {value: instruction}})
  await page.draw()
  for (const cancel of [true, false]) {
    const pending = page.button('预览处理范围').onClick()
    await page.draw()
    const dialog = page.nodes().find(node => node.props?.open && node.props?.onConfirm)
    assert.match(dialog.props.message, /main.*#7.*验收/s)
    assert.equal(sent.length, 0)
    if (cancel) dialog.props.onCancel()
    else dialog.props.onConfirm()
    await pending
    await page.draw()
  }
  assert.equal(Object.hasOwn(sent[0], 'merge_mode'), false)
  assert.deepEqual(sent[0].pr_numbers, [7])
  assert.deepEqual(sent[0].expected_heads, {7: 'head-7'})
  assert.equal(sent[0].instruction, instruction)
})

test('仅折叠已有结束记录的重复命令，保留未完成项、失败详情和原始事件', () => {
  const command = (item_id, phase, detail) => ({
    kind: 'command', detail, data: JSON.stringify({item_id, phase, command: 'git status'}),
  })
  const events = [command('a', 'started', 'git status'), command('b', 'started', 'git status'),
    command('a', 'completed', 'git status\n退出码 1')]
  assert.deepEqual(compactConflictEvents(events), events.slice(1))
  assert.equal(events.length, 3)
})

test('运行反馈只使用实时事件和 CLI 静默状态', () => {
  const session = {status: 'running', live: {phase: '排查并修复测试失败', updated: '2026-12-26T00:00:00Z'}}
  assert.match(conflictProgress(session, Date.parse('2026-12-26T00:05:01Z')), /排查并修复测试失败.*5 分 1 秒没有新输出/)
  session.live.completed_commands = 9
  assert.match(conflictProgress(session), /已结束 9 条命令/)
  session.status = 'cancelled'
  assert.equal(conflictProgress(session), '')
  assert.equal(conflictProgress({status: 'running', triage: {tests: [{file: 'legacy.py'}]}}), '正在处理冲突')
  assert.equal(conflictWorktreeState({cleanup_state: 'blocked', cleanup_reason: 'notes.txt'}).label, '清理受阻')
})

test('冷启动即查询待验收结果，冲突页面可直达人工验收', async t => {
  const paths = []
  const {useConflictSessions} = createConflictFeedback({
    useState: value => [value, () => {}], useRef: current => ({current}),
    useCallback: fn => fn, useEffect: fn => fn(),
  }, {}, async path => { paths.push(path); return {sessions: []} })
  useConflictSessions(false)
  assert.ok(paths[0].includes('/conflict-agents/sessions'))
  const session = {id: 'one', status: 'awaiting_acceptance', pr_number: 9, source_kind: 'github_pr',
    last_output: '保留双方功能'}
  const page = batchPage(() => ({session}), '', 'repo', [session])
  t.after(page.close)
  await page.draw()
  await page.button('验收 PR #9').onClick()
  await page.draw()
  const text = page.text()
  assert.match(text, /保留双方功能/)
  assert.ok(page.button('验收通过并合并 PR'))
  assert.ok(text.indexOf('验收通过并合并 PR') < text.indexOf('Agent 交付摘要'))
  assert.ok(text.indexOf('退回修复并重跑') < text.indexOf('本 PR 工作树'))
})

test('本地移除会话会让删除前发出的旧列表刷新失效', async () => {
  const requests = []
  const slots = []
  let index = 0
  const React = {
    createElement: () => ({}),
    useState(initial) {
      const i = index++
      if (!(i in slots)) slots[i] = initial
      return [slots[i], value => { slots[i] = typeof value === 'function' ? value(slots[i]) : value }]
    },
    useRef(current) {
      const i = index++
      if (!(i in slots)) slots[i] = {current}
      return slots[i]
    },
    useCallback: fn => fn,
    useEffect: () => {},
  }
  const {useConflictSessions} = createConflictFeedback(React, {}, () => {
    const pending = Promise.withResolvers()
    requests.push(pending)
    return pending.promise
  })
  const read = () => { index = 0; return useConflictSessions(true) }
  const deleted = {id: 'one', status: 'ready'}
  const another = {id: 'two', status: 'ready'}
  let hook = read()
  assert.equal(typeof hook.remove, 'function')

  const initial = hook.refresh()
  requests[0].resolve({sessions: [deleted, another]})
  await initial
  hook = read()
  assert.deepEqual(hook.sessions.map(item => item.id), ['one', 'two'])

  const stale = hook.refresh()
  hook.remove(['one'])
  hook = read()
  assert.deepEqual(hook.sessions.map(item => item.id), ['two'])
  requests[1].resolve({sessions: [deleted, another]})
  await stale
  hook = read()
  assert.deepEqual(hook.sessions.map(item => item.id), ['two'])

  const fresh = hook.refresh()
  requests[2].resolve({sessions: [another]})
  await fresh
  hook = read()
  assert.deepEqual(hook.sessions.map(item => item.id), ['two'])
})

test('验收启动当前候选并带上说明退回修复', async t => {
  const calls = []
  const page = batchPage((path, options) => {
    if (options) {
      calls.push([path, JSON.parse(options.body)])
      return {message: '候选已启动', status: 'queued', events: []}
    }
    return {
      session: {id: 'one', status: 'awaiting_acceptance', pr_number: 9, last_output: '保留双方功能'},
      triage: {conflicts: ['core.py']},
    }
  }, 'one')
  t.after(page.close)
  await page.draw()
  assert.match(page.text(), /保留双方功能/)
  assert.match(page.text(), /core\.py/)
  await page.button('启动候选版本').onClick()
  await page.draw()
  assert.match(calls[0][0], /one\/launch$/)
  const feedback = page.nodes().find(n => n.props?.['aria-label'] === '退回修复说明')
  feedback.props.onChange({target: {value: '恢复搜索'}})
  await page.draw()
  await page.button('退回修复并重跑').onClick()
  assert.match(calls[1][0], /one\/run$/)
  assert.equal(calls[1][1].instruction, '恢复搜索')
})

test('候选入口只允许本机地址且失败状态清晰', () => {
  assert.equal(conflictCandidateUrl('http://127.0.0.1:8131'), 'http://127.0.0.1:8131/')
  assert.equal(conflictCandidateUrl('https://example.org'), '')
  assert.equal(conflictStageLabel({status: 'failed'}), '失败待处理')
})

test('旧轮询迟到时保留用户手动选择的会话', async t => {
  const delayed = Promise.withResolvers()
  let reads = 0
  const page = batchPage(path => {
    if (path.endsWith('/history')) return {session: {id: 'history', status: 'completed', pr_number: 9}}
    if (++reads === 1) return {session: {id: 'one', status: 'running', pr_number: 1}}
    return delayed.promise
  }, 'one')
  t.after(page.close)
  await page.draw()
  assert.equal(reads, 2)
  page.select('history')
  await page.draw()
  delayed.resolve({session: {id: 'one', status: 'completed'}})
  await page.draw()
  assert.equal(reads, 2)
  assert.match(page.text(), /PR #9/)
})

test('批次异常通知复用统一提示并可关闭，人工验收保持独立通知', () => {
  const session = {id: 's', status: 'awaiting_acceptance',
    batch: {agent_session_id: 's', status: 'processing'}}
  const {ReviewNotice} = createConflictFeedback({
    createElement: (tag, props, ...children) => ({tag, props, children}),
    useState: initial => [typeof initial === 'function' ? initial() : initial, () => {}],
    useEffect: () => {},
  }, {})
  session.batch.status = 'paused'
  const notice = ReviewNotice({sessions: [session], onOpen: id => id})
  assert.equal(notice.props.className, 'fp-conflict-notices')
  const alert = notice.children[0]
  assert.equal(alert.props.role, 'alert')
  assert.match(alert.props.className, /fp-agent-notice error/)
  assert.equal(alert.children[0].props.onClick(), 's')
  assert.match(alert.children[1].props.className, /fp-agent-notice-close/)
  assert.equal(alert.children[1].props['aria-label'], '关闭提示')

  const reviewSession = {id: 'r', status: 'awaiting_acceptance', source_kind: 'github_pr',
    pr_number: 9}
  const reviewNotice = ReviewNotice({sessions: [reviewSession], onOpen: () => 'r'})
  const review = reviewNotice.children[0]
  assert.match(review.props.className, /fp-agent-notice busy/)
  assert.equal(review.props.role, 'status')

  const source = readFileSync(new URL('./dist/conflict-chat.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/conflict-chat.css', import.meta.url), 'utf8')
  assert.match(source, /setDismissed\(current => new Set\(current\)\.add\(item\.key\)\)/)
  assert.doesNotMatch(css, /\.ca-review-notice/)
  assert.match(css, /\.fp-conflict-notices/)
})

test('review queue excludes archived sessions', () => {
  assert.deepEqual(conflictReviewQueue([
    {id: 'active', status: 'awaiting_acceptance', pr_state: 'open'},
    {id: 'archived', archived: 1, status: 'awaiting_acceptance', pr_state: 'open'},
  ]).map(session => session.id), ['active'])
})

test('单 Agent 批次的验收通知去重并指向整批会话，拒绝旧式逐 PR 合并', () => {
  const batch = {id: 'single', agent_session_id: 'owner', status: 'waiting_acceptance', publish_state: 'pending'}
  const first = {id: 'member', status: 'awaiting_acceptance', pr_number: 1, repo_root: 'D:/repo', batch}
  const second = {...first, id: 'member2', pr_number: 2}
  const owner = {...first, id: 'owner', pr_number: null}
  assert.equal(conflictReviewable(first), false)
  assert.equal(conflictPrMergeReady(first, {number: 1}), false)
  assert.deepEqual(conflictReviewQueue([first, second]), [])
  assert.deepEqual(conflictBatchReviewQueue([first, second, owner]).map(item => item.id), ['owner'])
  assert.deepEqual(conflictBatchRepresentatives([first, second]).map(item => item.id), ['member'])
  assert.equal(conflictBulkDeleteBlocked(second), true)
  const {ReviewNotice} = createConflictFeedback({
    createElement: (tag, props, ...children) => ({tag, props, children}),
    useState: initial => [typeof initial === 'function' ? initial() : initial, () => {}],
    useEffect: () => {},
  }, {})
  const notice = ReviewNotice({sessions: [first, second], onOpen: id => id})
  assert.equal(notice.children.length, 1)
  assert.equal(notice.children[0].children[0].props.onClick(), 'owner')
  assert.match(notice.children[0].children[0].children[1].children[0], /待整批验收/)
  batch.publish_state = 'publishing'
  assert.deepEqual(conflictBatchReviewQueue([first, second]), [])
})

test('持续发现空批次与待验收批次继续轮询，发布和终止后不再自动发现', () => {
  for (const status of ['watching', 'waiting_acceptance', 'failed']) {
    const batch = {agent_session_id: 'owner', status, watch_new_prs: 1, publish_state: 'pending'}
    assert.equal(conflictWatching(batch), true)
    assert.equal(conflictLive({id: 'owner', status: 'ready', batch}), true)
    assert.equal(conflictBatchLive({batch, publish: {status: 'pending'}}), true)
    assert.equal(conflictWatching({...batch, watch_new_prs: 0}), false)
    assert.equal(conflictWatching({...batch, publish_state: 'published'}), false)
  }
  for (const status of ['paused', 'terminated', 'completed']) {
    const batch = {agent_session_id: 'owner', status, watch_new_prs: 1, publish_state: 'pending'}
    assert.equal(conflictBatchLive({batch}), false)
  }
  for (const status of ['terminated', 'completed', 'cancelled']) {
    const session = {
      id: 'stale-member', status: 'queued',
      batch: {id: 'batch', agent_session_id: 'owner', status},
    }
    assert.equal(conflictLive(session), false)
    assert.equal(conflictActive(session), false)
  }
  assert.equal(conflictActive({
    id: 'member', status: 'ready',
    batch: {id: 'batch', agent_session_id: 'owner', status: 'processing'},
  }), true)
})

test('批次阶段按隔离合并、提交核对、人工验收与统一发布推进', () => {
  const mergedRows = [
    {pr_number: 1, lifecycle_label: '已在本地合入', merge_commit: 'merge-1'},
    {pr_number: 2, lifecycle_label: '已在本地合入', merge_commit: 'merge-2'},
  ]
  const merging = {
    batch: {status: 'processing', agent_session_id: 'owner'},
    batch_summary: [{pr_number: 1}],
    verification: {status: 'resolving', has_data: false},
  }
  assert.equal(conflictBatchStage(merging).key, 'merge')
  assert.match(conflictBatchStage(merging).detail, /由 Agent 安排测试和修复/)

  const gate = {
    batch: {status: 'processing', agent_session_id: 'owner'},
    batch_summary: mergedRows,
    verification: {status: 'testing', has_data: true},
  }
  assert.equal(conflictBatchStage(gate).key, 'review')
  assert.match(conflictBatchStage(gate).label, /正在复核合并结果/)
  assert.equal(conflictBatchStatusLabel('running', {
    agent_session_id: 'owner', status: 'processing', verification_status: 'testing',
  }), '整批处理中')
  assert.equal(conflictBatchSteps(gate).find(step => step.key === 'merge').state, 'done')
  assert.equal(conflictBatchSteps(gate).find(step => step.key === 'verification').state, 'active')

  const legacyPassed = {
    ...gate,
    batch: {status: 'waiting_acceptance', agent_session_id: 'owner'},
    verification: {status: 'passed', has_data: true},
    publish: {status: 'pending'},
  }
  assert.equal(conflictBatchStage(legacyPassed).key, 'review')
  assert.equal(conflictBatchStage(legacyPassed).label, '旧版验证待重新处理')
  assert.match(conflictBatchStage(legacyPassed).detail, /旧固定门禁.*重新核对/)
  assert.equal(conflictBatchSteps(legacyPassed).find(step => step.key === 'verification').state, 'pending')
  assert.equal(conflictBatchSteps(legacyPassed).find(step => step.key === 'acceptance').state, 'pending')

  const delivered = {...legacyPassed, verification: {status: 'agent_review', tests: []}}
  assert.equal(conflictBatchStage(delivered).key, 'acceptance')
  assert.match(conflictBatchStage(delivered).detail, /Agent 对话/)
  assert.equal(conflictBatchSteps(delivered).find(step => step.key === 'verification').state, 'done')
  assert.equal(conflictBatchSteps(delivered).find(step => step.key === 'acceptance').state, 'active')
  assert.equal(conflictBatchSteps(delivered)[1].label, '提交核对')
  assert.equal(conflictBatchSteps(delivered)[1].state, 'done')
  const publishing = {...delivered, publish: {status: 'publishing'}}
  assert.equal(conflictBatchStage(publishing).key, 'publishing')
  assert.match(conflictBatchStage(publishing).detail, /更新目标分支/)
  assert.equal(conflictBatchStatusLabel('awaiting_acceptance', {
    agent_session_id: 'owner', status: 'waiting_acceptance', publish_state: 'publishing',
  }), '已验收，正在发布')
  assert.equal(conflictBatchSteps(publishing).find(step => step.key === 'publish').state, 'active')

  const published = {
    ...publishing,
    batch: {status: 'completed', agent_session_id: 'owner'},
    publish: {status: 'published'},
  }
  assert.equal(conflictBatchStage(published).key, 'published')
  assert.equal(conflictBatchSteps(published).find(step => step.key === 'publish').state, 'done')

  const terminated = {...delivered, batch: {status: 'terminated', agent_session_id: 'owner'}}
  assert.equal(conflictBatchStage(terminated).key, 'terminated')
  assert.equal(conflictBatchStage(terminated).label, '批次已终止')
  const cancelled = {...delivered, batch: {status: 'cancelled', agent_session_id: 'owner'}}
  assert.equal(conflictBatchStage(cancelled).key, 'cancelled')
  assert.equal(conflictBatchStage(cancelled).label, '批次已取消')
  assert.doesNotMatch(conflictBatchStage(cancelled).detail, /等待开始/)
})

test('remote PR batch exposes the manual acceptance gate', () => {
  assert.equal(conflictStatusLabel('awaiting_acceptance'), '待人工验收')
  assert.equal(conflictStatusLabel('queued'), '排队中')
})

test('remote PR labels keep the fork repository beside its branch', () => {
  assert.equal(
    prHeadLabel({
      head: {repo: 'other/fork', ref: 'feature/fix'},
      base: {ref: 'main'},
    }),
    'other/fork:feature/fix → main',
  )
})

test('conflict PR detail target prefers the delivery pull and ignores issue numbers', () => {
  assert.deepEqual(conflictPrDetailTarget({
    pr_number: 4, pr_url: 'https://github.com/acme/demo/pull/4',
    repo_root: 'D:/repo',
  }), {number: 4, repo: 'D:/repo'})
  assert.deepEqual(conflictPrDetailTarget({
    pr_number: 4, pr_url: 'https://github.com/acme/demo/pull/4',
    delivery_pr_number: 9, delivery_pr_url: 'https://github.com/acme/demo/pull/9',
    repo_root: 'D:/repo',
  }), {number: 9, repo: 'D:/repo'})
  assert.equal(conflictPrDetailTarget({pr_number: 4, pr_url: ''}), null)
  assert.equal(conflictPrDetailTarget(null), null)
})

test('closed pull requests are no longer reviewable for merge', () => {
  assert.equal(conflictReviewable({
    id: 'closed', status: 'awaiting_acceptance', pr_state: 'closed',
  }), false)
})

test('冲突 PR 合并结果正确解包后端 result，避免 undefined 与错误警告', () => {
  const outcome = conflictMergeOutcome({
    merge: {
      merged: true, number: 4, method: 'merge',
      worktree_cleanup: {deleted: false, reason: 'retained'},
      result: {
        merged: true, number: 4,
        message: 'Pull Request #4 已合并。',
        local_sync: {status: 'synced', message: '已快进本地 main。'},
      },
    },
  })
  assert.equal(outcome.message, 'Pull Request #4 已合并。')
  assert.deepEqual(outcome.local_sync, {status: 'synced', message: '已快进本地 main。'})
  assert.equal(outcome.worktree_cleanup.reason, 'retained')
  assert.equal(conflictMergeOutcome({}).message, 'Pull Request 已合并。')
})

test('PR modal merge is bound to the selected reviewable conflict session', () => {
  const session = {
    id: 'ready', status: 'awaiting_acceptance', pr_state: 'open',
    pr_number: 4, pr_url: 'https://github.com/acme/demo/pull/4',
  }
  assert.equal(conflictPrMergeReady(session, {number: 4}), true)
  assert.equal(conflictPrMergeReady(session, {number: 5}), false)
  assert.equal(conflictPrMergeReady({...session, status: 'running'}, {number: 4}), false)
  assert.equal(conflictPrMergeReady({...session, pr_state: 'closed'}, {number: 4}), false)
})

test('conflict agent UI uses PR batches and explicit acceptance before merge', () => {
  const source = readFileSync(
    new URL('./dist/conflict-agent.js', import.meta.url),
    'utf8',
  )
  assert.match(source, /\/conflict-agents\/batches/)
  assert.match(source, /\/accept/)
  assert.match(source, /验收通过并合并 PR/)
  assert.match(source, /createGitHubPR/)
  assert.match(source, /查看 PR 详情/)
  assert.match(source, /PR 详情与处理/)
  assert.match(source, /mergeFromPrDetail/)
  assert.match(source, /mergeOnly: true/)
  const conflictMergeHandler = source.slice(
    source.indexOf('const mergeFromPrDetail'),
    source.indexOf('const handlePrChanged'),
  )
  assert.match(conflictMergeHandler, /body: JSON\.stringify\(\{method: 'merge'\}\)/)
  assert.match(conflictMergeHandler, /return conflictMergeOutcome\(value\)/)
  assert.doesNotMatch(conflictMergeHandler, /\b(?:squash|rebase)\b/)
  assert.doesNotMatch(source, /测试推送后自动合并 PR 到主分支/)
  assert.match(source, /归档对话/)
  assert.match(source, /恢复对话/)
  assert.match(source, /删除对话/)
  for (const removed of ['/repo-lock', '/lock/release', '/lock/takeover', '仓库锁', 'force_release_lock=true']) {
    assert.equal(source.includes(removed), false, `旧锁入口仍存在：${removed}`)
  }
})

test('会话排序按 PR 编号升序并稳定保留非 PR 会话', () => {
  const ordered = conflictSessionOrder([
    {id: 'req-a', requirement_title: '需求 A'},
    {id: 'pr-12-a', pr_number: 12},
    {id: 'req-b', requirement_title: '需求 B'},
    {id: 'pr-3', pr_number: 3},
    {id: 'pr-12-b', pr_number: 12},
  ])
  assert.deepEqual(ordered.map(session => session.id), [
    'pr-3', 'pr-12-a', 'pr-12-b', 'req-a', 'req-b',
  ])
  assert.equal(conflictBulkDeleteBlocked({status: 'running'}), true)
  assert.equal(conflictBulkDeleteBlocked({status: 'queued'}), true)
  assert.equal(conflictBulkDeleteBlocked({status: 'cancelling'}), true)
  for (const status of ['awaiting_acceptance', 'ready', 'failed']) {
    const local = {id: 'local', source_kind: 'local_worktree', status, turn_claimed: 1}
    assert.equal(conflictDeleteBlockedReason(local), '')
    assert.equal(conflictBulkDeleteBlocked(local), false)
    assert.match(conflictArchiveBlockedReason(local), /本机候选仍占用执行轮次/)
  }
  assert.equal(conflictBulkDeleteBlocked({
    id: 'queued-local', source_kind: 'local_worktree', status: 'queued', turn_claimed: 1,
  }), true)
  assert.equal(conflictBulkDeleteBlocked({
    id: 'running-local', source_kind: 'local_worktree', status: 'running', turn_claimed: 1,
  }), true)
  assert.equal(conflictBulkDeleteBlocked({status: 'ready'}), false)
  for (const status of ['processing', 'paused', 'failed', 'waiting_acceptance']) {
    const owner = {id: 'owner', status: 'ready', batch: {agent_session_id: 'owner', status}}
    assert.equal(conflictBulkDeleteBlocked(owner), true)
    assert.ok(conflictDeleteBlockedReason(owner))
    assert.ok(conflictArchiveBlockedReason(owner))
  }
  for (const status of ['terminated', 'completed', 'cancelled']) {
    const owner = {id: 'owner', status: 'ready', batch: {agent_session_id: 'owner', status}}
    assert.equal(conflictBulkDeleteBlocked(owner), false)
    assert.equal(conflictDeleteBlockedReason(owner), '')
    assert.equal(conflictSessionTargetId(owner), 'owner')
  }
  for (const status of ['terminated', 'completed', 'cancelled']) {
    const owner = {id: 'owner', status: 'ready', batch: {agent_session_id: 'owner', status}}
    assert.equal(conflictArchiveBlockedReason(owner), '')
  }
  const cancelledOwner = {
    id: 'owner', status: 'ready', batch: {agent_session_id: 'owner', status: 'cancelled'},
  }
  assert.match(conflictArchiveBlockedReason({
    ...cancelledOwner,
    source_kind: 'local_worktree', turn_claimed: 1,
    batch: {agent_session_id: 'owner', status: 'completed'},
  }), /本机候选仍占用执行轮次/)
  assert.equal(conflictSessionTargetId({
    id: 'member', batch: {agent_session_id: 'owner', status: 'completed'},
  }), 'owner')
})

test('同批次会话按实际队列位置排序并保留跨批次槽位', () => {
  const batchA = {id: 'batch-a', agent_session_id: 'a1', status: 'processing'}
  const batchB = {id: 'batch-b', agent_session_id: 'b1', status: 'processing'}
  const ordered = conflictSessionOrder([
    {id: 'a2', pr_number: 3, batch: batchA, batch_position: 3},
    {id: 'b1', pr_number: 5, batch: batchB, batch_position: 1},
    {id: 'a1', pr_number: 7, batch: batchA, batch_position: 1},
    {id: 'b2', pr_number: 8, batch: batchB, batch_position: 2},
    {id: 'a3', pr_number: 9, batch: batchA, batch_position: 2},
  ])
  assert.deepEqual(ordered.map(session => session.id), ['a1', 'b1', 'a3', 'b2', 'a2'])
})

test('详情只保留 PR 工作树折叠，并可独立展开收起', async t => {
  const session = {
    id: 'one', pr_number: 4, pr_title: '并发修改', status: 'ready',
  }
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    if (path === '/conflict-agents/sessions/one' && !options) return {session}
    return {session}
  }, 'one', 'D:/repo', [session])
  t.after(page.close)
  await page.draw()

  const details = id => page.nodes().find(node =>
    node.tag === 'details' && node.props?.id === id)
  const summary = id => findWithin(details(id), node => node.tag === 'summary')

  assert.equal(page.nodes().some(node =>
    node.props && 'report' in node.props && 'onOpenChange' in node.props), false)
  assert.equal(details('ca-info-pr').props.open, false)
  assert.equal(details('ca-info-lock'), undefined)

  summary('ca-info-pr').props.onClick({preventDefault() {}})
  await page.draw()
  assert.equal(details('ca-info-pr').props.open, true)

  summary('ca-info-pr').props.onClick({preventDefault() {}})
  await page.draw()
  assert.equal(details('ca-info-pr').props.open, false)
})

test('左侧会话按 PR 编号排序并保持已归档区可展开可用', async t => {
  const sessions = [
    {id: 'req-a', requirement_title: '需求 A', status: 'ready'},
    {id: 'pr-9', pr_number: 9, pr_title: '九', status: 'ready'},
    {id: 'archived-1', pr_number: 1, pr_title: '归档一', status: 'ready', archived: 1},
    {id: 'pr-2', pr_number: 2, pr_title: '二', status: 'ready'},
    {id: 'req-b', requirement_title: '需求 B', status: 'ready'},
  ]
  const page = batchPage(path => path.startsWith('/conflict-agents/pulls?')
    ? {pulls: []} : {}, '', 'D:/repo', sessions)
  t.after(page.close)
  await page.draw()
  const rows = () => page.nodes().filter(node =>
    typeof node.props?.className === 'string'
    && node.props.className.includes('ca-session-main'))
  const titles = () => rows().map(row => row.children[0].children[0])
  assert.deepEqual(titles(), ['PR #2 · 二', 'PR #9 · 九', '需求 A', '需求 B'])
  assert.equal(titles().includes('PR #1 · 归档一'), false)

  page.nodes().find(node => node.tag === 'button'
    && node.props?.className === 'ca-archive-toggle').props.onClick()
  await page.draw()
  assert.match(page.text(), /收起已归档（1）/)
  assert.ok(titles().includes('PR #1 · 归档一'))
  const archivedCheck = page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 PR #1 · 归档一')
  assert.equal(archivedCheck.props.disabled, false)
})

test('批量删除跳过运行中会话并汇总成功、失败与阻塞', async t => {
  t.mock.timers.enable({apis: ['setTimeout']})
  const confirmation = {
    code: 'worktree_delete_confirmation_required',
    message: '检测到未跟踪或忽略内容，继续后将一并清理。',
    requires_confirmation: true,
    confirmation: {
      token: 'scope-token',
      message: '检测到工作树中有未跟踪或忽略内容。',
    },
  }
  const sessions = [
    {
      id: 'five', pr_number: 11, pr_title: '清理异常', source_kind: 'github_pr',
      status: 'failed', worktree_path: 'D:/wt/11', worktree_exists: true, repo_root: 'D:/repo',
    },
    {
      id: 'four', pr_number: 10, pr_title: '未跟踪内容', source_kind: 'github_pr',
      status: 'failed', worktree_path: 'D:/wt/10', worktree_exists: true, repo_root: 'D:/repo',
    },
    {
      id: 'two', pr_number: 7, pr_title: '运行中', source_kind: 'github_pr',
      status: 'running', worktree_path: 'D:/wt/7', worktree_exists: true, repo_root: 'D:/repo',
    },
    {
      id: 'three', pr_number: 9, pr_title: '需求会话', source_kind: 'requirement',
      status: 'failed', worktree_path: 'D:/req/9', worktree_exists: true, repo_root: 'D:/repo',
    },
    {
      id: 'one', pr_number: 3, pr_title: '普通 PR', source_kind: 'github_pr',
      status: 'ready', worktree_path: 'D:/wt/3', worktree_exists: true,
      repo_root: 'D:/repo',
    },
  ]
  const deletes = []
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    if (options?.method === 'DELETE') {
      deletes.push(path)
      if (path.includes('/sessions/five?')) {
        return Promise.reject(Object.assign(new Error('工作树清理服务异常'), {status: 500}))
      }
      if (path.includes('/sessions/four?')) {
        return Promise.reject(Object.assign(new Error(confirmation.message), {
          status: 409, detail: confirmation,
        }))
      }
      return {deleted: true}
    }
    return {session: sessions.find(item => item.id === 'one')}
  }, 'one', 'D:/repo', sessions)
  t.after(page.close)
  await page.draw()

  const rows = () => page.nodes().filter(node =>
    typeof node.props?.className === 'string'
    && node.props.className.includes('ca-session-main'))
  assert.deepEqual(rows().map(row => row.children[0].children[0]), [
    'PR #7 · 运行中', 'PR #3 · 普通 PR', 'PR #9 · 需求会话',
    'PR #10 · 未跟踪内容', 'PR #11 · 清理异常',
  ])
  const runningCheck = page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 PR #7 · 运行中')
  assert.equal(runningCheck.props.disabled, true)

  page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '全选可管理会话')
    .props.onChange({target: {checked: true}})
  await page.draw()
  const pending = page.button('批量删除（4）').onClick()
  await page.draw()
  const dialog = page.nodes().find(node =>
    node.props?.open && node.props?.confirmLabel === '删除 4 个会话')
  assert.ok(dialog)
  assert.match(dialog.props.message, /仅删除对话记录、执行记录和会话条目/)
  assert.match(dialog.props.message, /源\/目标\/候选工作树、分支和提交全部保留/)
  assert.doesNotMatch(dialog.props.message, /仓库锁/)
  dialog.props.onConfirm()
  await pending
  await page.draw()

  assert.deepEqual(deletes, [
    '/conflict-agents/sessions/one?cleanup_worktree=false',
    '/conflict-agents/sessions/three?cleanup_worktree=false',
    '/conflict-agents/sessions/four?cleanup_worktree=false',
    '/conflict-agents/sessions/five?cleanup_worktree=false',
  ])
  assert.match(page.text(), /批量删除结果：成功 2 · 失败 1 · 阻塞 1/)
  assert.match(page.text(), /当前删除只移除对话记录/)
  assert.match(page.text(), /工作树清理服务异常/)
})

test('批量删除逐条移除会话并立即关闭当前详情，不等待慢刷新', async t => {
  const slowDelete = Promise.withResolvers()
  const deletes = []
  const one = {
    id: 'one', pr_number: 3, pr_title: '成功一', source_kind: 'github_pr',
    status: 'ready', worktree_path: 'D:/wt/3', worktree_exists: true, repo_root: 'D:/repo',
  }
  const two = {
    id: 'two', pr_number: 4, pr_title: '阻塞项', source_kind: 'github_pr',
    status: 'failed', worktree_path: 'D:/wt/4', worktree_exists: true, repo_root: 'D:/repo',
  }
  const three = {
    id: 'three', pr_number: 5, pr_title: '运行中', source_kind: 'github_pr',
    status: 'running', worktree_path: 'D:/wt/5', worktree_exists: true, repo_root: 'D:/repo',
  }
  const four = {
    id: 'four', pr_number: 6, pr_title: '慢删除', source_kind: 'github_pr',
    status: 'failed', worktree_path: 'D:/wt/6', worktree_exists: true, repo_root: 'D:/repo',
  }
  const sessions = [one, two, three, four]
  const confirmation = {
    code: 'worktree_delete_confirmation_required',
    message: '检测到未跟踪或忽略内容，需确认清理。',
    requires_confirmation: true,
    confirmation: {token: 'scope-token', message: '需确认清理范围。'},
  }
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls')) return new Promise(() => {})
    if (options?.method === 'DELETE') {
      deletes.push(path)
      if (path.includes('/sessions/two?')) {
        return Promise.reject(Object.assign(new Error(confirmation.message), {
          status: 409, detail: confirmation,
        }))
      }
      if (path.includes('/sessions/four?')) return slowDelete.promise
      return {deleted: true}
    }
    return {session: sessions.find(item => path.includes(`/sessions/${item.id}`)) || one}
  }, 'one', 'D:/repo', sessions, undefined, false, {
    refresh: () => new Promise(() => {}),
  })
  t.after(page.close)
  await page.draw()
  const rows = () => page.nodes().filter(node =>
    typeof node.props?.className === 'string'
    && node.props.className.includes('ca-session-main'))
  const titles = () => rows().map(row => row.children[0].children[0])
  assert.ok(page.nodes().some(node => node.props?.className === 'ca-detail'))

  page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '全选可管理会话')
    .props.onChange({target: {checked: true}})
  await page.draw()
  const pending = page.button('批量删除（3）').onClick()
  await page.draw()
  page.nodes().find(node => node.props?.open && node.props?.confirmLabel === '删除 3 个会话')
    .props.onConfirm()
  await new Promise(resolve => setImmediate(resolve))
  await page.draw()

  assert.deepEqual(page.removed(), ['one'])
  assert.equal(titles().includes('PR #3 · 成功一'), false)
  assert.equal(page.nodes().some(node => node.props?.className === 'ca-detail'), false)
  assert.ok(page.button('批量删除中…'))
  assert.ok(titles().includes('PR #4 · 阻塞项'))
  assert.ok(titles().includes('PR #6 · 慢删除'))

  slowDelete.resolve({deleted: true})
  await pending
  await page.draw()

  assert.deepEqual(page.removed(), ['one', 'four'])
  assert.deepEqual(titles(), ['PR #5 · 运行中', 'PR #4 · 阻塞项'])
  assert.match(page.text(), /批量删除结果：成功 2 · 失败 0 · 阻塞 1/)
  assert.equal(page.button('批量删除中…'), undefined)
  assert.equal(page.nodes().some(node => node.props?.className === 'ca-detail'), false)
  assert.equal(page.refreshCalls(), 1)
  assert.deepEqual(deletes, [
    '/conflict-agents/sessions/one?cleanup_worktree=false',
    '/conflict-agents/sessions/two?cleanup_worktree=false',
    '/conflict-agents/sessions/four?cleanup_worktree=false',
  ])
})

test('批量删除执行前再次跳过已变为运行中的会话', async t => {
  const session = {
    id: 'race', pr_number: 12, pr_title: '状态变化', source_kind: 'github_pr',
    status: 'ready', worktree_path: 'D:/wt/12', worktree_exists: true,
  }
  const deletes = []
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    if (options?.method === 'DELETE') {
      deletes.push(path)
      return {deleted: true}
    }
    return {session}
  }, 'race', 'D:/repo', [session])
  t.after(page.close)
  await page.draw()
  page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 PR #12 · 状态变化')
    .props.onChange({target: {checked: true}})
  await page.draw()
  session.status = 'running'
  await page.button('批量删除（1）').onClick()
  await page.draw()
  assert.deepEqual(deletes, [])
  assert.match(page.text(), /批量删除结果：成功 0 · 失败 0 · 阻塞 1/)
  assert.match(page.text(), /会话正在执行，结束后再归档或删除对话/)
})

test('批次作为一个会话参与批量删除，活动批次禁用并说明原因', async t => {
  const doneBatch = {
    id: 'done', agent_session_id: 'done-owner', status: 'completed',
    integration_branch: 'flowpilot/integration/done',
  }
  const activeBatch = {
    id: 'active', agent_session_id: 'active-owner', status: 'processing',
    integration_branch: 'flowpilot/integration/active',
  }
  const sessions = [
    {id: 'done-member', pr_number: 1, pr_title: '完成一', status: 'merged',
      source_kind: 'github_pr', repo_root: 'D:/repo', batch: doneBatch},
    {id: 'active-member', pr_number: 3, pr_title: '处理中', status: 'running',
      source_kind: 'github_pr', repo_root: 'D:/repo', batch: activeBatch},
  ]
  const deletes = []
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls')) return {pulls: []}
    if (options?.method === 'DELETE') {
      deletes.push(path)
      return {deleted: true}
    }
    return {}
  }, '', 'D:/repo', sessions)
  t.after(page.close)
  await page.draw()

  const titles = page.nodes().filter(node =>
    typeof node.props?.className === 'string'
      && node.props.className.includes('ca-session-main'))
    .map(row => row.children[0].children[0])
  assert.deepEqual(new Set(titles), new Set(['批次 · #1', '批次 · #3']))
  const doneCheck = page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 批次 · #1')
  const activeCheck = page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 批次 · #3')
  assert.equal(doneCheck.props.disabled, false)
  assert.equal(activeCheck.props.disabled, true)
  assert.match(page.text(), /批次正在处理，请先终止批次/)

  doneCheck.props.onChange({target: {checked: true}})
  await page.draw()
  const pending = page.button('批量删除（1）').onClick()
  await page.draw()
  const dialog = page.nodes().find(node =>
    node.props?.open && node.props?.confirmLabel === '删除 1 个会话')
  assert.match(dialog.props.message, /仅删除对话记录/)
  dialog.props.onConfirm()
  await pending
  await page.draw()

  assert.deepEqual(deletes, ['/conflict-agents/sessions/done-owner?cleanup_worktree=false'])
  assert.deepEqual(new Set(page.removed()), new Set(['done-owner', 'done-member']))
  assert.match(page.text(), /批量删除结果：成功 1 · 失败 0 · 阻塞 0/)
})

import {createConflictChat} from './dist/conflict-chat.js'

test('conflict log expands stderr and keeps diagnostics after truncation', () => {
  const logs = []
  const Chat = createConflictChat({
    createElement(tag, props, ...children) {
      if (tag === 'details' && props.className === 'ca-action') {
        logs.push(children.at(-1))
      }
      return {tag, children}
    },
    useEffect() {}, useRef: () => ({}), useState: value => [value],
  }, {Button: 'button'})
  const events = [false, true].map(truncated => ({
    title: 'CLI 日志', detail: '末尾诊断',
    data: JSON.stringify({stream: 'stderr', raw: '首行\n第二行', truncated}),
  }))
  Chat({session: {messages: [], events}})
  assert.equal(logs[0].children[0], '首行\n第二行')
  assert.match(logs[1].children[0], /^首行\n第二行\n.*已截断.*\n末尾诊断$/)
})

test('冲突助手复用安全的 Markdown 渲染，用户输入保持原文', () => {
  const h = (tag, props, ...children) =>
    typeof tag === 'function' ? tag(props) : {tag, children}
  const Chat = createConflictChat({
    createElement: h, useEffect() {}, useRef: () => ({}), useState: value => [value],
  }, {Button: 'button'})
  const content = '**修复** `price` <img>\n|文件|结果|\n|---|---|\n|price.py|通过|'
  const result = JSON.stringify(Chat({session: {events: [], messages: [
    {role:'assistant', content}, {role:'user', content:'**原文**'},
  ]}}))
  for (const tag of ['strong', 'code', 'table']) assert.ok(result.includes('"tag":"' + tag + '"'))
  assert.ok(result.includes('**原文**') && !result.includes('**修复**'))
  assert.ok(!result.includes('"tag":"img"'))
})

test('运行中补充消息输入与停止执行并存，并展示待生效消息', () => {
  const h = (tag, props, ...children) => ({
    tag, props: props || {}, children: children.flat(Infinity),
  })
  const Chat = createConflictChat({
    createElement: h, useEffect() {}, useRef: () => ({current: {}}),
    useState: value => [value, () => {}],
  }, {Button: 'button'})
  const tree = Chat({
    session: {
      status: 'running', pr_state: 'open', messages: [], events: [],
      pending_messages: [{id: 'p1', content: '补充要求', created: '2026-12-25T00:00:00Z'}],
    },
    draft: '继续补充', onDraft() {}, onRun() {}, onStop() {}, blocked: true,
  })
  function walk(node) {
    if (Array.isArray(node)) return node.flatMap(walk)
    if (!node || typeof node !== 'object') return []
    return [node, ...walk(node.children)]
  }
  const nodes = walk(tree)
  const textarea = nodes.find(node => node.tag === 'textarea')
  const send = nodes.find(node => node.tag === 'button' && node.children.includes('发送补充消息'))
  const stop = nodes.find(node => node.tag === 'button' && node.children.includes('停止执行'))
  assert.equal(textarea.props.disabled, false)
  assert.equal(send.props.disabled, false)
  assert.ok(stop)
  const text = nodes.flatMap(node => node.children).filter(value => typeof value === 'string').join(' ')
  assert.match(text, /你 · 待生效/)
  assert.match(text, /有 1 条补充消息/)
  assert.match(text, /补充要求/)
})

test('运行中询问进度直接展示状态，不提示补充消息排队', async t => {
  const page = batchPage((path, options) => {
    if (path.endsWith('/sessions/one/run') && options) {
      return {status: 'running', progress_reply: '当前状态为执行中。最近记录为「测试计划」。'}
    }
    if (path.endsWith('/sessions/one')) return {session: {
      id: 'one', status: 'running', pr_number: 4, messages: [], events: [], pending_messages: [],
    }}
    return {}
  }, 'one')
  t.after(page.close)
  await page.draw()
  const chat = () => page.nodes().find(node => typeof node.tag === 'function' && node.props.onRun && node.props.onDraft)
  chat().props.onDraft('还在进行吗？')
  await page.draw()
  await chat().props.onRun()
  await page.draw()
  assert.match(page.text(), /最近记录为「测试计划」/)
  assert.doesNotMatch(page.text(), /补充消息已提交/)
})

test('运行中会话可提交补充消息并更新待生效列表', async t => {
  let sent = null
  const page = batchPage((path, options) => {
    const pending = sent ? [{id: 'pending-1', content: sent.instruction, created: '2026-12-25T00:00:00Z'}] : []
    const session = {
      id: 'one', status: 'running', pr_number: 4, messages: [], events: [],
      pending_messages: pending,
    }
    if (path.endsWith('/sessions/one/run') && options) {
      sent = JSON.parse(options.body)
      return {
        session_id: 'one', status: 'running', events: [], followup: true,
        pending_messages: [{id: 'pending-1', content: sent.instruction, created: '2026-12-25T00:00:00Z'}],
      }
    }
    if (path.endsWith('/sessions/one')) return {session}
    return {}
  }, 'one')
  t.after(page.close)
  await page.draw()
  const chat = () => page.nodes().find(node => typeof node.tag === 'function' && node.props.onRun && node.props.onDraft)
  assert.equal(chat().props.session.status, 'running')
  chat().props.onDraft('补充验收条件')
  await page.draw()
  await chat().props.onRun()
  await new Promise(resolve => setImmediate(resolve))
  await page.draw()
  assert.equal(sent.instruction, '补充验收条件')
  assert.equal(chat().props.session.pending_messages[0].content, '补充验收条件')
})

test('工作树路径与状态辅助函数区分共享集成树和单个 PR 树', () => {
  assert.equal(
    conflictPathHint('D:/FlowPilot/backend/data/worktrees/conflict-208'),
    '…/worktrees/conflict-208',
  )
  assert.equal(conflictPathHint('D:/wt'), 'D:/wt')
  assert.equal(conflictWorktreeState({
    worktree_path: 'D:/wt/pr-208', worktree_exists: true,
  }).label, '可用')
  assert.equal(conflictWorktreeState({
    worktree_path: 'D:/wt/pr-208', worktree_exists: false,
  }).label, '缺失')
  assert.equal(conflictWorktreeState({
    worktree_path: '', worktree_deleted: false,
  }).label, '待创建')
  assert.equal(conflictWorktreeState({
    worktree_path: 'D:/wt/pr-208', worktree_deleted: true,
  }).label, '已清理')
})

test('冲突详情只展示 Agent 隔离的候选工作树', async t => {
  const session = {
    id: 'one', pr_number: 208, pr_title: '分离分支标签与提交节点交互',
    context_mode: 'manual_resume',
    pr_head_ref: 'fix/git-tree-branch-actions', base_branch: 'main',
    source_kind: 'github_pr', status: 'running',
    worktree_path: 'D:/FlowPilot/data/worktrees/conflict-208',
    worktree_exists: true,
  }
  const otherSession = {
    id: 'two', pr_number: 209, pr_title: '保留另一条 PR 工作树',
    status: 'pending', worktree_path: 'D:/FlowPilot/data/worktrees/conflict-209',
    worktree_exists: true,
  }
  const page = batchPage(path => {
    return {
      session,
      batch_summary: [
        {pr_number: 208, status: 'running', worktree_path: session.worktree_path},
        {
          pr_number: 209, status: 'pending',
          worktree_path: 'D:/FlowPilot/data/worktrees/conflict-209',
          lifecycle_state: 'abandoned', worktree_deleted: true,
        },
      ],
    }
  }, 'one', 'D:/repo', [session, otherSession])
  t.after(page.close)
  await page.draw()
  const nodes = page.nodes()
  const treeMap = nodes.find(node => node.props?.className === 'ca-tree-map')
  assert.match(page.text(), /沿用原会话/)
  assert.ok(treeMap, '详情应包含固定可见的工作树位置区')
  const nodeText = node => typeof node === 'string' ? node
    : Array.isArray(node) ? node.map(nodeText).join(' ')
      : node?.children ? node.children.map(nodeText).join(' ') : ''
  const treeText = nodeText(treeMap)
  for (const value of [
    '本 PR 工作树', session.worktree_path,
  ]) assert.ok(treeText.includes(value), value)
  assert.doesNotMatch(treeText, /统一合并工作树|批次共享/)

  const sidebarTrees = nodes.filter(node =>
    typeof node.props?.className === 'string'
      && node.props.className.includes('ca-session-worktree'),
  ).map(nodeText)
  assert.ok(sidebarTrees.some(text => text.includes('conflict-208')))
  assert.ok(sidebarTrees.some(text => text.includes('conflict-209')))
})


test('已合并和待人工验收状态清晰稳定', () => {
  const batch = {status: 'processing'}
  const session = {batch, status: 'merged_cleaned', pr_state: 'merged'}
  assert.equal(conflictBatchStatusLabel(session.status, batch, session), '已合并')
  assert.equal(conflictStageLabel(session), '已合并，工作树已清理')
  assert.equal(conflictBatchStatusLabel('completed', {...batch, status: 'failed'},
    {...session, status: 'completed'}), '已合并')
  const waiting = {...session, status: 'awaiting_acceptance', pr_state: 'open'}
  assert.equal(conflictBatchStatusLabel(waiting.status, batch, waiting), '待人工验收')
  assert.equal(conflictStageLabel(waiting), '人工验收')
})

test('冲突对话按微秒穿插模型正文与命令，去掉重复的最终消息并保留下一轮相同回复', () => {
  const at = n => '2026-01-01T00:00:00.00000' + n + 'Z'
  const messages = [
    {role: 'user', content: '检查', created: at(1)},
    {role: 'assistant', content: '完成', created: at(5)},
    {role: 'user', content: '再检查', created: at(6)},
    {role: 'assistant', content: '完成', created: at(7)},
  ]
  const events = [
    {id: '1', kind: 'text', detail: '先核对', created: at(2)},
    {id: '2', kind: 'command', title: '运行测试', created: at(3)},
    {id: '3', kind: 'text', detail: '完成', created: at(4)},
    {id: '4', kind: 'text', detail: '错误流', data: '{"stream":"stderr"}', created: at(4)},
  ]
  const rows = conflictTimeline(messages, events)
  assert.deepEqual(rows.map(row => row.content || row.event.title),
    ['检查', '先核对', '运行测试', '完成', '再检查', '完成'])
  assert.equal(conflictTimeline([], events, {text: '完成'}).length, 3)
})

test('冲突对话把运行事件并入主时间线，不再保留底部执行过程面板', () => {
  const events = [
    {id: 'usage-1', kind: 'result', title: 'Token 统计', detail: '输入 120 · 输出 36', created: '2026-01-01T00:00:01Z'},
    {id: 'command-1', kind: 'command', title: '运行回归', detail: 'pytest -q', created: '2026-01-01T00:00:02Z'},
  ]
  const rows = conflictTimeline([], events)
  assert.deepEqual(rows.map(row => row.event?.title), ['Token 统计', '运行回归'])
  const blocks = groupConflictTimeline(rows)
  assert.equal(blocks.length, 1)
  assert.equal(blocks[0].process, true)
  assert.equal(blocks[0].events.length, 2)
  const interleaved = groupConflictTimeline(conflictTimeline([
    {id: 'u1', role: 'user', content: '检查', created: '2026-01-01T00:00:00.500Z'},
    {id: 'a1', role: 'assistant', content: '先说明', created: '2026-01-01T00:00:01.500Z'},
    {id: 'a2', role: 'assistant', content: '后说明', created: '2026-01-01T00:00:02.500Z'},
  ], events))
  assert.deepEqual(interleaved.map(block => block.process ? 'process' : block.content),
    ['检查', 'process', '先说明', 'process', '后说明'])

  const h = (tag, props, ...children) => ({tag, props: props || {}, children: children.flat(Infinity)})
  const Chat = createConflictChat({
    createElement: h, useEffect() {}, useRef: () => ({current: {}}), useState: value => [value],
  }, {Button: 'button'})
  const tree = Chat({
    session: {status: 'running', pr_state: 'open', messages: [], events},
    draft: '', onDraft() {}, onRun() {}, onStop() {},
  })
  function walk(node) {
    if (Array.isArray(node)) return node.flatMap(walk)
    if (!node || typeof node !== 'object') return []
    return [node, ...walk(node.children)]
  }
  const nodes = walk(tree)
  assert.equal(nodes.some(node => String(node.props?.className || '').includes('ca-chat-log')), false)
  assert.equal(nodes.some(node => node.tag === 'details' && node.props?.className === 'ca-action'), true)
  assert.equal(nodes.some(node => String(node.props?.className || '').includes('ca-process-current')), true)
  const text = nodes.flatMap(node => node.children).filter(value => typeof value === 'string').join(' ')
  assert.match(text, /执行过程 · 2 条记录/)
  assert.match(text, /执行过程实时更新，可滚动查看/)
  assert.match(text, /Token 统计/)
  assert.match(text, /运行回归/)
})

test('子 Agent 详情按文字与折叠执行过程穿插排列', () => {
  const events = [
    {id: 'text-1', kind: 'text', detail: '先核对调用方', created: '2026-01-01T00:00:01Z'},
    {id: 'command-1', kind: 'command', title: '运行定向测试', detail: 'pytest -q', created: '2026-01-01T00:00:02Z'},
    {id: 'command-2', kind: 'command', title: '查看差异', detail: 'git diff', created: '2026-01-01T00:00:03Z'},
    {id: 'text-2', kind: 'text', detail: '确认没有回归', created: '2026-01-01T00:00:04Z'},
  ]
  const blocks = groupConflictTimeline(conflictTaskTimeline(events))
  assert.deepEqual(blocks.map(block => block.process ? 'process' : block.content),
    ['先核对调用方', 'process', '确认没有回归'])
  assert.equal(blocks[1].events.length, 2)
})

test('冲突子 Agent 状态卡片可以进入详情并返回原对话', () => {
  const slots = []
  let index = 0
  let tree
  const React = {
    createElement: (tag, props, ...children) => ({tag, props: props || {}, children: children.flat(Infinity)}),
    useState(initial) {
      const slot = index++
      if (!(slot in slots)) slots[slot] = initial
      return [slots[slot], value => {
        slots[slot] = typeof value === 'function' ? value(slots[slot]) : value
      }]
    },
    useRef(initial) {
      const slot = index++
      if (!(slot in slots)) slots[slot] = {current: initial}
      return slots[slot]
    },
    useEffect() {},
  }
  const Chat = createConflictChat(React, {Button: 'button'})
  const props = {
    session: {
      id: 'conflict-1', status: 'running', pr_state: 'open', events: [{
        id: 'child-event', kind: 'progress', title: '搜索调用方', detail: '读取入口',
        data: JSON.stringify({actor: 'sub_agent', task_id: 'task-1'}),
      }],
      messages: [{
        id: 'child-status', role: 'system', content: '子任务正在执行',
        metadata: JSON.stringify({
          event: 'subtask_status', task_id: 'task-1', title: '核对调用方',
          task_type: 'code_research', status: 'running', executor_name: 'Codex',
        }),
      }],
    },
    draft: '', onDraft() {}, onRun() {}, onStop() {},
  }
  const render = () => {
    index = 0
    tree = Chat(props)
  }
  function walk(node) {
    if (Array.isArray(node)) return node.flatMap(walk)
    if (!node || typeof node !== 'object') return []
    return [node, ...walk(node.children)]
  }
  render()
  const trigger = walk(tree).find(node =>
    node.tag === 'button' && node.props['aria-label'] === '查看子 Agent 详情：核对调用方')
  assert.ok(trigger)
  trigger.props.onClick()
  render()
  assert.equal(typeof tree.tag, 'function')
  assert.equal(tree.props.taskId, 'task-1')
  assert.equal(tree.props.sessionId, 'conflict-1')
  tree.props.onClose()
  render()
  assert.equal(tree.props['aria-label'], '冲突处理对话')
})

test('CLI 能力字段兼容旧配置并约束官方与第三方供应商', () => {
  assert.equal(conflictCliSupportsThirdParty({id: 'legacy'}), true)
  assert.equal(conflictCliSupportsThirdParty({id: 'official-only', supports_third_party_api: false}), false)
  assert.equal(conflictCliDefaultModel({id: 'dsh', default_model: 'deepseek-flash'}), 'deepseek-flash')
  assert.equal(conflictCliDefaultModel({id: 'missing'}), '')
  assert.equal(conflictCliDefaultModel({id: 'generic', default_model: 'generic-model'}), 'generic-model')
  assert.equal(conflictCliOfficialProviderName({id: 'missing'}), '')
  assert.equal(
    conflictCliOfficialProviderName({id: 'generic', official_provider_name: '企业官方登录'}),
    '企业官方登录',
  )
  assert.equal(conflictProviderMode({provider_mode: 'third_party'}), 'third_party')
  assert.equal(conflictProviderMode({mode: 'third_party'}), 'third_party')
  assert.equal(conflictProviderMode({provider_mode: 'official'}, 'third_party'), 'official')

  const providers = [
    {id: 'official', name: '官方默认', mode: 'official'},
    {id: 'custom', name: '自定义', provider_mode: 'third_party'},
  ]
  const officialOnly = {
    id: 'official-only', supports_third_party_api: false, official_provider_name: '仅官方',
  }
  assert.deepEqual(conflictProviderChoices(providers, officialOnly).map(item => item.id), ['official'])
  assert.equal(conflictProviderChoices(providers, officialOnly)[0].name, '仅官方')
  assert.equal(conflictProviderChoices(providers, {supports_third_party_api: true}).length, 2)
  const scoped = [...providers, {id: 'rule:cli-b@local', cli_id: 'cli-b', mode: 'third_party'}]
  assert.equal(conflictProviderChoices(scoped, {id: 'cli-a'}).length, 2)
  assert.equal(conflictProviderChoices(scoped, {id: 'cli-b'}).length, 3)
  assert.deepEqual(
    conflictProviderRequest(officialOnly, providers[1]),
    {provider_mode: 'official', provider_id: 'official'},
  )
  assert.deepEqual(
    conflictProviderRequest({supports_third_party_api: true}, providers[1]),
    {provider_mode: 'third_party', provider_id: 'custom'},
  )
})

test('配置加载保留同 CLI 自定义模型并清理错配或不受支持的选项', () => {
  const providers = [
    {id: 'official', name: '官方默认', mode: 'official'},
    {id: 'custom', name: '自定义', provider_mode: 'third_party'},
  ]
  const custom = conflictAgentConfigForm({
    config: {
      cli_id: 'cli-a', provider_id: 'custom', provider_mode: 'third_party',
      model: 'user-custom-model', reasoning_effort: 'high', api_base_url: 'https://api.example.test/v1',
    },
    clis: [{
      id: 'cli-a', default_model: 'cli-a-default', supports_third_party_api: true,
      reasoning_efforts: ['high'], models: ['known-model'],
    }],
    providers,
  })
  assert.deepEqual(custom, {
    cli: 'cli-a', provider: 'custom', providerMode: 'third_party',
    model: 'user-custom-model', effort: 'high', baseUrl: 'https://api.example.test/v1',
  })

  const reset = conflictAgentConfigForm({
    config: {
      cli_id: 'removed-cli', provider_id: 'custom', provider_mode: 'third_party',
      model: 'stale-model', reasoning_effort: 'max', api_base_url: 'https://stale.example.test',
    },
    clis: [{
      id: 'official-only', default_model: 'official-model', official_provider_name: '仅官方',
      supports_third_party_api: false, reasoning_efforts: ['low'], models: ['official-model'],
    }],
    providers,
  })
  assert.deepEqual(reset, {
    cli: 'official-only', provider: 'official', providerMode: 'official',
    model: 'official-model', effort: '', baseUrl: '',
  })
  assert.deepEqual(
    conflictCliSwitchState({id: 'target', default_model: 'target-model'}, providers),
    {provider: 'official', providerMode: 'official', model: 'target-model', effort: ''},
  )
})

test('加载官方专用 CLI 时清除第三方残留，保存不提交地址与密钥', async t => {
  const saved = []
  const configResponse = {
    config: {
      cli_id: 'previous-cli', provider_id: 'custom', provider_mode: 'third_party',
      model: 'stale-model', reasoning_effort: 'max', api_base_url: 'https://stale.example.test',
      auto_test: true, auto_commit_push: true,
    },
    clis: [{
      id: 'official-only', name: '仅官方 CLI', default_model: 'official-model',
      official_provider_name: '企业官方登录', supports_third_party_api: false,
      reasoning_efforts: ['low'], models: ['official-model'],
    }],
    providers: [
      {id: 'official', name: '官方默认', mode: 'official'},
      {id: 'custom', name: '自定义第三方', provider_mode: 'third_party'},
    ],
  }
  const page = batchPage((path, options) => {
    if (path === '/conflict-agents/config' && options?.method === 'PUT') {
      saved.push(JSON.parse(options.body))
      return {config: configResponse.config}
    }
    return {}
  }, '', 'D:/项目 A', [], configResponse, true)
  t.after(page.close)
  await page.draw()
  await page.button('执行器配置').onClick()
  await page.draw()

  assert.equal(page.choice('模型').value, 'official-model')
  assert.equal(page.choice('思考强度').value, '')
  assert.deepEqual(page.choice('供应商').items.map(item => item.value), ['official'])
  assert.equal(page.choice('供应商').value, 'official')
  assert.equal(page.choice('供应商').items[0].label, '企业官方登录')
  assert.equal(page.nodes().some(node => node.props?.placeholder === 'Base URL'), false)
  await page.button('保存配置').onClick()

  assert.equal(saved.length, 1)
  assert.equal(saved[0].provider_mode, 'official')
  assert.equal(saved[0].provider_id, 'official')
  assert.equal(saved[0].model, 'official-model')
  assert.equal(saved[0].reasoning_effort, '')
  assert.equal('api_base_url' in saved[0], false)
  assert.equal('api_key' in saved[0], false)
  assert.equal('clear_api_key' in saved[0], false)
})

test('切换 CLI 不带走旧模型和思考强度，遇到官方专用 CLI 时回到官方供应商', async t => {
  const providers = [
    {id: 'official', name: '官方默认', mode: 'official'},
    {id: 'custom', name: '自定义第三方', provider_mode: 'third_party'},
  ]
  const configResponse = {
    config: {
      cli_id: 'cli-a', provider_id: 'custom', provider_mode: 'third_party',
      model: 'shared-old-model', reasoning_effort: 'high', api_base_url: 'https://api.example.test',
    },
    clis: [
      {id: 'cli-a', name: 'CLI A', default_model: 'a-default',
        supports_third_party_api: true, reasoning_efforts: ['high'], models: ['shared-old-model']},
      {id: 'cli-b', name: 'CLI B', default_model: 'b-default',
        supports_third_party_api: true, reasoning_efforts: ['high'], models: ['shared-old-model']},
      {id: 'cli-c', name: 'CLI C', default_model: 'c-default', official_provider_name: 'CLI C 官方',
        supports_third_party_api: false, reasoning_efforts: ['high'], models: ['shared-old-model']},
    ],
    providers,
  }
  const page = batchPage(() => ({}), '', '', [], configResponse)
  t.after(page.close)
  await page.draw()
  await page.button('执行器配置').onClick()
  await page.draw()
  assert.equal(page.choice('模型').value, 'shared-old-model')
  assert.equal(page.choice('思考强度').value, 'high')
  assert.equal(page.choice('供应商').value, 'custom')

  page.choice('本地 CLI').onValueChange('cli-b')
  await page.draw()
  assert.equal(page.choice('模型').value, 'b-default')
  assert.equal(page.choice('思考强度').value, '')
  assert.equal(page.choice('供应商').value, 'official')

  page.choice('本地 CLI').onValueChange('cli-c')
  await page.draw()
  assert.equal(page.choice('模型').value, 'c-default')
  assert.equal(page.choice('思考强度').value, '')
  assert.deepEqual(page.choice('供应商').items.map(item => item.value), ['official'])
  assert.equal(page.choice('供应商').value, 'official')
  assert.equal(page.choice('供应商').items[0].label, 'CLI C 官方')
  assert.equal(page.nodes().some(node => node.props?.placeholder === 'Base URL'), false)
})

test('保存与创建批次使用一致的 provider_mode 和 provider_id', async t => {
  const sent = []
  const configResponse = {
    config: {
      cli_id: 'cli-a', provider_id: 'custom', provider_mode: 'third_party', model: 'a-default',
      auto_test: true, auto_commit_push: true,
    },
    clis: [{
      id: 'cli-a', name: 'CLI A', default_model: 'a-default',
      supports_third_party_api: true, reasoning_efforts: ['high'], models: ['a-default'],
    }],
    providers: [
      {id: 'official', name: '官方默认', mode: 'official'},
      {id: 'custom', name: '自定义第三方', provider_mode: 'third_party'},
    ],
  }
  const page = batchPage((path, options) => {
    if (path === '/conflict-agents/config' && options?.method === 'PUT') {
      sent.push(JSON.parse(options.body))
      return {config: configResponse.config}
    }
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: [{
      number: 4, state: 'open', base: {ref: 'main'}, head: {sha: 'head-4', ref: 'feature-4'},
    }]}
    if (path === '/conflict-agents/batches' && options?.method === 'POST') {
      sent.push(JSON.parse(options.body))
      return {}
    }
    return {}
  }, '', 'D:/项目 A', [], configResponse, true)
  t.after(page.close)
  await page.draw()
  await page.button('同步远端开放 PR').onClick()
  await page.draw()
  page.input('checkbox').onChange({target: {checked: true}})
  await page.draw()
  await page.button('开始批量处理').onClick()

  assert.equal(sent.length, 2)
  for (const body of sent) {
    assert.equal(body.provider_mode, 'third_party')
    assert.equal(body.provider_id, 'custom')
  }
})

test('运行冲突处理使用与保存一致的 provider_mode 和 provider_id', async t => {
  const runs = []
  const configResponse = {
    config: {
      cli_id: 'cli-a', provider_id: 'custom', provider_mode: 'third_party', model: 'a-default',
    },
    clis: [{
      id: 'cli-a', name: 'CLI A', default_model: 'a-default',
      supports_third_party_api: true, reasoning_efforts: ['high'], models: ['a-default'],
    }],
    providers: [
      {id: 'official', name: '官方默认', mode: 'official'},
      {id: 'custom', name: '自定义第三方', provider_mode: 'third_party'},
    ],
  }
  const page = batchPage((path, options) => {
    if (path === '/conflict-agents/sessions/one') {
      return {session: {
        id: 'one', pr_number: 4, status: 'ready', batch_summary: [], events: [], messages: [],
      }}
    }
    if (path === '/conflict-agents/sessions/one/run' && options?.method === 'POST') {
      runs.push(JSON.parse(options.body))
      return {status: 'running', events: [], pending_messages: []}
    }
    return {}
  }, 'one', '', [{id: 'one', pr_number: 4, status: 'ready'}], configResponse)
  t.after(page.close)
  await page.draw()
  const chat = page.nodes().find(node => node.props?.onRun && node.props?.onDraft)
  await chat.props.onRun()

  assert.equal(runs.length, 1)
  assert.equal(runs[0].provider_mode, 'third_party')
  assert.equal(runs[0].provider_id, 'custom')
})

test('冲突合并初始界面移除需求看板入口并居中呈现空状态', () => {
  const source = readFileSync(new URL('./dist/conflict-agent.js', import.meta.url), 'utf8')
  const shell = readFileSync(new URL('./dist/shell.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/conflict-chat.css', import.meta.url), 'utf8')
  const pageStart = shell.indexOf("page===9 && h('div',{className:'ca-page'}")
  const conflictShell = shell.slice(pageStart, shell.indexOf('page===10', pageStart))

  assert.ok(pageStart >= 0)
  assert.doesNotMatch(source, /onOpenKanban|打开需求看板/)
  assert.doesNotMatch(conflictShell, /onOpenKanban/)
  assert.match(source, /className: 'ca-welcome' \+ \(sessions\.length \? '' : ' is-empty'\)/)
  assert.match(source, /!detail && h\('div', \{[\s\S]*先点击右上角「执行器配置」选择本机 CLI/)
  assert.match(css, /\.ca-welcome\.is-empty\s*\{[^}]*display:\s*grid;[^}]*justify-items:\s*center;[^}]*justify-content:\s*center;[^}]*align-content:\s*center;[^}]*width:\s*min\(100%,\s*720px\);[^}]*margin-inline:\s*auto;/s)
  assert.match(css, /\.ca-welcome\.is-empty > div\s*\{[^}]*display:\s*grid;[^}]*justify-items:\s*center;[^}]*width:\s*100%;[^}]*text-align:\s*center;/s)
  assert.match(css, /\.ca-welcome\.is-empty p\s*\{[^}]*margin-top:\s*8px;[^}]*line-height:\s*1\.65;/s)
})

test('冲突界面不再保留无 DOM 或被覆盖的旧样式', () => {
  const chatCss = readFileSync(new URL('./dist/conflict-chat.css', import.meta.url), 'utf8')
  const mainCss = readFileSync(new URL('./dist/main-agents.css', import.meta.url), 'utf8')

  assert.doesNotMatch(chatCss, /\.ca-fold > summary span/)
  assert.doesNotMatch(chatCss, /\.ca-fold \.ca-actions/)
  assert.doesNotMatch(chatCss, /\.ca-fold input:not/)
  assert.doesNotMatch(chatCss, /\.ca-root \.ca-progress > \.ca-fold/)
  assert.doesNotMatch(mainCss, /\.ca-pulls-tools input/)
  assert.doesNotMatch(mainCss, /\.ca-pull-row\{[^}]*cursor:pointer/)
  assert.doesNotMatch(mainCss, /\.ca-pull-badge\{grid-column:2/)
  assert.match(mainCss, /@media\(max-width:740px\)\{\.ca-pulls-tools\{width:100%\}\}/)
  assert.match(mainCss, /\.ca-pull-row\{display:grid;grid-template-columns:auto minmax\(0,1fr\) auto/)
  assert.match(mainCss, /\.ca-pull-row\{grid-template-columns:minmax\(0,1fr\) auto;cursor:default\}/)
})

function batchAgentFixture(overrides = {}) {
  const batch = {
    id: 'batch/b1', agent_session_id: 'agent-1', status: 'waiting_acceptance',
    integration_base: 'base-sha',
    integration_branch: 'flowpilot/conflict-batch-b1-main',
    integration_worktree_path: 'D:/wt/b1', last_error: '',
    ...(overrides.batch || {}),
  }
  const rows = overrides.rows || [
    {
      id: 'one', pr_number: 7, pr_title: 'PR 7', status: 'merged',
      lifecycle_label: '已合并', changed_files: ['a.py'], conflict_files: ['b.py'],
      conflict_resolved: true, merge_commit: 'merge7',
      merge_parents: ['base-sha', 'head7'],
      verified_tree: 'tree7',
    },
    {
      id: 'two', pr_number: 8, pr_title: 'PR 8', status: 'pending',
      changed_files: [], conflict_files: [], merge_commit: '',
    },
  ]
  const owner = {
    batch, agent_session_id: 'agent-1',
    agent_session: {id: 'agent-1', batch, status: 'awaiting_acceptance'},
    sessions: rows.map(row => ({
      id: row.id, pr_number: row.pr_number, batch, agent_session_id: 'agent-1',
    })),
    batch_summary: rows,
    verification: overrides.verification || {
      status: 'agent_review', has_data: true, summary: '提交关系与工作树已核对',
      base: 'base-sha', head: 'head-sha', tree: 'tree-sha',
    },
    integration: {
      target_baseline: 'base-sha', branch: 'flowpilot/conflict-batch-b1-main',
      worktree_path: 'D:/wt/b1',
    },
    publish: {status: 'pending', head: ''},
    ...(overrides.owner || {}),
  }
  return {batch, rows, owner}
}

test('单 Agent 批次详情只展示精简编排和提交快照', async t => {
  const {batch, owner, rows} = batchAgentFixture()
  const requests = []
  const prSession = {
    id: 'one', pr_number: 7, status: 'queued', worktree_path: 'D:/old-pr-7',
    batch, agent_session_id: 'agent-1',
  }
  const otherMember = {id: 'two', pr_number: 8, status: 'ready', worktree_path: 'D:/old-pr-8', batch}
  const page = batchPage((path) => {
    requests.push(path)
    if (path === '/conflict-agents/sessions/one') {
      return {session: prSession, batch_summary: rows}
    }
    if (path === '/conflict-agents/batches/batch%2Fb1') return owner
    if (path === '/conflict-agents/sessions/agent-1') {
      return {
        session: {id: 'agent-1', status: 'awaiting_acceptance', batch},
        messages: [{id: 'm1', role: 'assistant', content: '已完成批次处理'}],
        events: [],
      }
    }
    return {}
  }, 'one', 'D:/项目 A', [{...prSession, batch_summary: rows}, otherMember])
  t.after(page.close)
  await page.draw()
  const text = page.text()
  assert.ok(requests.includes('/conflict-agents/batches/batch%2Fb1'))
  assert.match(text, /单 Agent 冲突批次 · 待整批验收/)
  assert.match(text, /目标基线：base-sha/)
  assert.equal((text.match(/D:\/wt\/b1/g) || []).length, 1)
  assert.match(text, /批次集成工作树：D:\/wt\/b1/)
  assert.doesNotMatch(text, /本 PR 工作树|PR 工作树|D:\/old-pr-[78]|验收 PR #/)
  const batchCheck = page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 批次 · #7、#8')
  assert.equal(batchCheck.props.disabled, true)
  assert.equal(page.nodes().find(node =>
    node.props?.['aria-label'] === '全选可管理会话').props.disabled, true)
  assert.equal(page.nodes().filter(node => node.props?.className?.startsWith('ca-session-main')).length, 1)
  assert.match(text, /改动 1 个文件/)
  assert.match(text, /冲突 1 个文件/)
  assert.match(text, /merge merge7/)
  assert.match(text, /统一发布/)
  assert.match(text, /PR 合并清单（2）/)
  assert.doesNotMatch(text, /测试清单|已完成 3 个用例|退出码 1|undefined/)
  const chat = page.nodes().find(node => node.props?.title === '批次执行过程与对话')
  assert.equal(chat.props.session.messages[0].content, '已完成批次处理')
  const deleteButton = page.button('删除对话')
  assert.equal(deleteButton.disabled, true)
  assert.match(deleteButton.title, /批次尚未结束/)
  assert.ok(page.button('整批验收通过并统一更新远端'))
  assert.ok(page.button('整批退回'))
})

test('终态批次 owner 可归档和恢复，成员不会拆成重复会话', async t => {
  const {batch, owner, rows} = batchAgentFixture({
    batch: {status: 'completed'},
    owner: {publish: {status: 'published', head: 'published-sha'}},
  })
  owner.archived = 0
  const calls = []
  const prSession = {
    id: 'one', pr_number: 7, status: 'merged',
    batch, agent_session_id: 'agent-1',
  }
  const otherMember = {id: 'two', pr_number: 8, status: 'merged', batch}
  const page = batchPage((path, options) => {
    if (path === '/conflict-agents/sessions/agent-1/archive' && options?.method === 'POST') {
      calls.push(path)
      return {session: {...owner, id: 'agent-1', archived: 1}}
    }
    if (path === '/conflict-agents/sessions/agent-1/restore' && options?.method === 'POST') {
      calls.push(path)
      return {session: {...owner, id: 'agent-1', archived: 0}}
    }
    if (path === '/conflict-agents/sessions/one') return {session: prSession, batch_summary: rows}
    if (path === '/conflict-agents/batches/batch%2Fb1') return owner
    if (path === '/conflict-agents/sessions/agent-1') {
      return {session: {...owner, id: 'agent-1'}, messages: [], events: []}
    }
    return {}
  }, 'one', 'D:/项目 A', [prSession, otherMember])
  t.after(page.close)
  await page.draw()

  assert.equal(page.nodes().filter(node => node.props?.className?.startsWith('ca-session-main')).length, 1)
  const archiveButton = page.button('归档对话')
  assert.equal(archiveButton.disabled, false)
  await archiveButton.onClick()
  await page.draw()
  assert.deepEqual(calls, ['/conflict-agents/sessions/agent-1/archive'])
  assert.ok(page.button('恢复对话'))
  assert.match(page.text(), /已归档 · 共 2 个 PR/)

  await page.button('恢复对话').onClick()
  await page.draw()
  assert.deepEqual(calls, [
    '/conflict-agents/sessions/agent-1/archive',
    '/conflict-agents/sessions/agent-1/restore',
  ])
  assert.ok(page.button('归档对话'))
})

test('已取消批次 owner 可归档和删除并显示取消状态', async t => {
  const {batch, owner, rows} = batchAgentFixture({
    batch: {status: 'cancelled'},
    owner: {publish: {status: 'pending', head: ''}},
  })
  owner.archived = 0
  owner.agent_session.status = 'cancelled'
  const deletes = []
  const prSession = {
    id: 'one', pr_number: 7, status: 'cancelled',
    batch, agent_session_id: 'agent-1',
  }
  const otherMember = {id: 'two', pr_number: 8, status: 'cancelled', batch}
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls')) return {pulls: []}
    if (options?.method === 'DELETE') {
      deletes.push(path)
      return {deleted: true, session_ids: ['agent-1', 'one', 'two']}
    }
    if (path === '/conflict-agents/sessions/one') return {session: prSession, batch_summary: rows}
    if (path === '/conflict-agents/batches/batch%2Fb1') return owner
    if (path === '/conflict-agents/sessions/agent-1') {
      return {session: {...owner, id: 'agent-1', status: 'cancelled'}, messages: [], events: []}
    }
    return {}
  }, 'one', 'D:/项目 A', [prSession, otherMember])
  t.after(page.close)
  await page.draw()

  const archiveButton = page.button('归档对话')
  const deleteButton = page.button('删除对话')
  assert.equal(archiveButton.disabled, false)
  assert.equal(archiveButton.title, undefined)
  assert.equal(deleteButton.disabled, false)
  assert.match(page.text(), /批次已取消.*隔离工作树和已有记录已保留/s)
  assert.doesNotMatch(page.text(), /等待开始批次处理/)
  assert.equal(page.button('添加 PR'), undefined)
  assert.equal(page.button('终止整批'), undefined)

  const pending = deleteButton.onClick()
  await page.draw()
  const dialog = page.nodes().find(node => node.props?.open && node.props?.title === '删除对话')
  assert.ok(dialog)
  dialog.props.onConfirm()
  await pending
  await page.draw()

  assert.deepEqual(deletes, ['/conflict-agents/sessions/agent-1?cleanup_worktree=false'])
  assert.deepEqual(new Set(page.removed()), new Set(['agent-1', 'one', 'two']))
})

test('整批验收和整批退回调用批次级接口', async t => {
  const {batch, owner} = batchAgentFixture()
  owner.verification = {status: 'agent_review', tests: []}
  owner.batch_summary = owner.batch_summary.map(row => ({
    ...row, verification_summary: '已核对合并提交', merge_commit: 'merge' + row.pr_number,
  }))
  const calls = []
  const prSession = {
    id: 'one', pr_number: 7, status: 'queued', batch, agent_session_id: 'agent-1',
  }
  const page = batchPage((path, options) => {
    if (path === '/conflict-agents/sessions/one') {
      return {session: prSession, batch_summary: owner.batch_summary}
    }
    if (path === '/conflict-agents/batches/batch%2Fb1') return owner
    if (path === '/conflict-agents/sessions/agent-1') {
      return {
        session: {id: 'agent-1', status: 'awaiting_acceptance', batch},
        messages: [], events: [],
      }
    }
    if (path === '/conflict-agents/batches/batch%2Fb1/accept' && options?.method === 'POST') {
      calls.push(['accept', JSON.parse(options.body)])
      return owner
    }
    if (path === '/conflict-agents/batches/batch%2Fb1/return' && options?.method === 'POST') {
      calls.push(['return', JSON.parse(options.body)])
      return owner
    }
    if (path === '/conflict-agents/batches/batch%2Fb1/retry' && options?.method === 'POST') {
      calls.push(['retry', JSON.parse(options.body)])
      return {...owner, session_id: 'agent-1'}
    }
    return {}
  }, 'one', 'D:/项目 A', [{...prSession, batch_summary: owner.batch_summary}])
  t.after(page.close)
  await page.draw()
  page.button('整批验收通过并统一更新远端').onClick()
  await new Promise(resolve => setImmediate(resolve))
  await page.draw()
  const acceptDialog = page.nodes().find(node =>
    node.props?.open && node.props?.title === '整批验收通过并统一更新远端')
  assert.ok(acceptDialog)
  acceptDialog.props.onConfirm()
  await new Promise(resolve => setImmediate(resolve))
  await page.draw()
  assert.equal(calls[0][0], 'accept')

  const feedback = page.nodes().find(n => n.props?.['aria-label'] === '整批退回说明')
  assert.ok(feedback)
  feedback.props.onChange({target: {value: '请补充回归测试'}})
  await page.draw()
  await page.button('整批退回').onClick()
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(calls[1][0], 'return')
  assert.equal(calls[1][1].instruction, '请补充回归测试')
})
