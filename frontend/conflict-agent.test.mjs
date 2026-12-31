import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'

import {
  createConflictAgent,
  conflictAgentConfigForm,
  conflictBulkDeleteBlocked, conflictBatchLive,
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
  conflictStageLabel,
  conflictStatusLabel,
  conflictVerificationLabel,
  conflictPrDetailTarget,
  conflictPrMergeReady,
  conflictRepoKey,
  conflictWorktreeState,
  conflictWorktreeDeleteConfirmation,
  prHeadLabel,
} from './dist/conflict-agent.js'
import {createConflictTestTriage, conflictTestAutoOpen} from './dist/conflict-test-triage.js'
import {compactConflictEvents, conflictProgress, conflictLive, conflictWatching, conflictReviewable, conflictReviewQueue, conflictBatchRepresentatives, conflictBatchReviewQueue, conflictSubtaskGroups, conflictTaskTimeline, conflictTimeline, groupConflictTimeline, createConflictFeedback} from './dist/conflict-chat.js'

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
    for (const toggle of mode === 'local' ? ['执行器配置'] : ['执行器配置', '仓库锁']) {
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
  const pending = page.button('开始试合并').onClick()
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

test('连续创建批次均只允许整批人工验收，不能从创建入口授权远端自动合并', async t => {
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
    assert.match(page.text(), /整批在本地验证完成后，只需人工验收一次/)
    page.input('checkbox').onChange({target: {checked: true}})
    await page.draw()
    assert.equal(page.button('开始批量处理').disabled, false)
    await page.button('开始批量处理').onClick()
    assert.equal(sent.length, attempt + 1)
    assert.equal(sent.at(-1).merge_mode, 'manual')
    assert.equal(sent.at(-1).auto_cleanup_worktree, false)
    assert.equal(sent.at(-1).auto_publish, false)
    assert.equal(sent.at(-1).skip_verification, false)
    assert.equal(sent.at(-1).confirm_skip_verification, false)
    assert.equal(sent.at(-1).repo, 'D:/项目 A')
    assert.deepEqual(sent.at(-1).pr_numbers, [4])
    assert.equal(sent.at(-1).watch_new_prs, false)
    assert.equal(sent.at(-1).parallel_prepare, true)
    assert.doesNotMatch(page.text(), /并行准备 PR 工作树/)
  }
  await page.draw()
  assert.equal(page.nodes().some(node => node.props?.name === 'merge_mode'), false)
    assert.match(page.text(), /整批在本地验证完成后，只需人工验收一次/)
})

test('合并后直接发布需显式勾选，跳过验证需确认且不得自动发布', async t => {
  const sent = []
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: [{number: 4}]}
    assert.equal(path, '/conflict-agents/batches')
    sent.push(JSON.parse(options.body))
    return {}
  }, '', 'D:/项目 A')
  t.after(page.close)
  await page.draw()
  await page.button('同步远端开放 PR').onClick()
  const toggle = label => {
    const target = page.nodes().find(node => node.tag === 'label'
      && node.children?.includes(label))
    assert.ok(target, label)
    const input = findWithin(target, node => node.tag === 'input')
    input.props.onChange({target: {checked: true}})
  }
  const startAndConfirm = async expected => {
    const pending = page.button('开始批量处理').onClick()
    await page.draw()
    const dialog = page.nodes().find(node => node.props?.open && node.props?.onConfirm)
    assert.ok(dialog)
    assert.match(dialog.props.message, expected)
    dialog.props.onConfirm()
    await pending
    await page.draw()
  }

  page.input('checkbox').onChange({target: {checked: true}})
  toggle('合并后直接发布')
  await page.draw()
  assert.equal(page.button('开始批量处理').disabled, false)
  await page.button('开始批量处理').onClick()
  assert.equal(sent.at(-1).auto_publish, true)
  assert.equal(sent.at(-1).skip_verification, false)
  assert.equal(sent.at(-1).confirm_skip_verification, false)

  await page.button('同步远端开放 PR').onClick()
  await page.draw()
  page.input('checkbox').onChange({target: {checked: true}})
  toggle('跳过验证')
  await page.draw()
  const autoPublish = page.nodes().find(node => node.tag === 'label'
    && node.children?.includes('合并后直接发布'))
  assert.equal(findWithin(autoPublish, node => node.tag === 'input').props.disabled, true)
  await startAndConfirm(/跳过.*验证.*未验证.*不会自动发布/s)
  assert.equal(sent.at(-1).auto_publish, false)
  assert.equal(sent.at(-1).skip_verification, true)
  assert.equal(sent.at(-1).confirm_skip_verification, true)
})

test('验证状态文案区分快速验证、完整验证、失败与未验证', () => {
  assert.equal(conflictVerificationLabel('quick', 'quick_passed', 'passed'), '快速验证通过')
  assert.equal(conflictVerificationLabel('full', 'full_passed', 'passed'), '完整验证通过')
  assert.equal(conflictVerificationLabel('quick', 'failed', 'failed'), '验证失败')
  assert.equal(conflictVerificationLabel('skipped', 'unverified', 'unverified'), '未验证（跳过验证）')
  assert.equal(conflictVerificationLabel('quick', 'skipped', 'skipped'), '已跳过（无代码改动）')
  assert.equal(conflictVerificationLabel('quick', '', 'passed'), '快速验证通过')
})

test('当前批次可追加未开启持续发现的开放 PR 并保留原批次', async t => {
  const calls = []
  const batch = {
    id: 'batch/one', status: 'processing', current_session_id: 'one',
    merge_mode: 'manual',
  }
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: [{
      number: 8, title: '待追加', state: 'open', base: {ref: 'main'},
      head: {sha: 'head-8', ref: 'feature-8'},
    }]}
    if (path === '/conflict-agents/batches/batch%2Fone/pulls') {
      calls.push([path, JSON.parse(options.body)])
      return {
        batch, session_id: 'one', added: ['two'],
        sessions: [
          {id: 'one', pr_number: 7, batch},
          {id: 'two', pr_number: 8, batch},
        ],
      }
    }
    const id = path.split('/').at(-1)
    return {
      session: {
        id, pr_number: id === 'one' ? 7 : 8, status: 'ready', batch,
      },
      batch_summary: [
        {id: 'one', pr_number: 7, status: 'ready'},
        ...(calls.length ? [{id: 'two', pr_number: 8, status: 'ready'}] : []),
      ],
    }
  }, 'one', 'D:/项目 A', [{id: 'one', pr_number: 7, status: 'ready', batch}])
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
  assert.match(page.text(), /勾选开放 PR 后按编号升序追加到队尾/)
  assert.ok(page.nodes().some(node => node.tag === 'input'
    && node.props?.['aria-label'] === '选择 PR #8 加入当前批次'))
  page.input('checkbox').onChange({target: {checked: true}})
  await page.draw()
  await page.button('取消添加').onClick()
  await page.draw()
  await page.button('添加 PR').onClick()
  await page.draw()
  assert.equal(page.input('checkbox').checked, false)
  await page.draw()
  page.input('checkbox').onChange({target: {checked: true}})
  await page.draw()
  const pending = page.button('加入当前批次（1）').onClick()
  await pending
  await page.draw()
  assert.deepEqual(calls, [[
    '/conflict-agents/batches/batch%2Fone/pulls',
    {pr_numbers: [8], expected_heads: {8: 'head-8'}},
  ]])
  assert.match(page.text(), /已将 1 条 PR 加入当前批次/)
  assert.match(page.text(), /后续排队（1） · PR #8/)
})

test('活动批次可直接从当前批次卡片添加 PR，并按规范化路径隐藏顶部列表', async t => {
  const batch = {
    id: 'batch/one', status: 'processing', current_session_id: 'one',
    merge_mode: 'manual',
  }
  const requests = []
  const page = batchPage((path, options) => {
    requests.push([path, options?.method || 'GET'])
    if (path.startsWith('/conflict-agents/pulls?')) {
      return {pulls: [
        {number: 8, title: '已在批次', state: 'open', base: {ref: 'main'},
          head: {sha: 'head-8', ref: 'feature-8'}},
        {number: 9, title: '待追加', state: 'open', base: {ref: 'main'},
          head: {sha: 'head-9', ref: 'feature-9'}},
      ]}
    }
    if (path === '/conflict-agents/batches/batch%2Fone/pulls'
      && options?.method === 'POST') {
      requests.push(['body', JSON.parse(options.body)])
      return {
        batch, session_id: 'one', added: ['nine'],
        sessions: [
          {id: 'one', pr_number: 7, batch},
          {id: 'nine', pr_number: 9, batch},
        ],
      }
    }
    if (path === '/conflict-agents/sessions/one') {
      const added = requests.some(item => item[0] === 'body')
      return {
        session: {
          id: 'one', pr_number: 7, status: 'running',
          repo_root: 'D:\\项目 A', batch,
        },
        batch_summary: [
          {id: 'one', pr_number: 7, status: 'running'},
          {id: 'eight', pr_number: 8, status: 'ready'},
          ...(added ? [{id: 'nine', pr_number: 9, status: 'ready'}] : []),
        ],
      }
    }
    return {}
  }, '', 'D:/项目 A', [{
    id: 'one', pr_number: 7, status: 'running',
    repo_root: 'D:\\项目 A', batch,
  }])
  t.after(page.close)
  await page.draw()
  assert.equal(conflictRepoKey('D:\\项目 A\\'), conflictRepoKey('d:/项目 A'))
  assert.equal(page.button('远端 PR'), undefined)
  assert.equal(page.button('新建合并'), undefined)
  assert.equal(page.button('开始批量处理'), undefined)
  assert.equal(page.button('添加 PR').disabled, false)
  assert.equal(page.text().includes('远端开放 PR'), false)
  const pending = page.button('添加 PR').onClick()
  await pending
  await page.draw()
  assert.ok(requests.some(([path]) => path === '/conflict-agents/sessions/one'))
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
  assert.deepEqual(requests.find(item => item[0] === 'body')[1], {
    pr_numbers: [9],
    expected_heads: {9: 'head-9'},
  })
  assert.match(page.text(), /已将 1 条 PR 加入当前批次 · 追加顺序 #9/)
  assert.match(page.text(), /后续排队（2） · PR #8 → PR #9/)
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
  const batch = {
    id: 'batch/one', status: 'processing', current_session_id: 'one',
    merge_mode: 'manual',
  }
  sessionList.splice(0, sessionList.length, {
    id: 'one', pr_number: 7, status: 'running',
    repo_root: 'D:\\项目 A', batch,
  })
  await page.draw()
  assert.equal(page.button('开始批量处理'), undefined)
  assert.equal(page.text().includes('旧勾选'), false)
  sessionList.splice(0, sessionList.length, {
    id: 'one', pr_number: 7, status: 'merged',
    repo_root: 'D:\\项目 A', batch: {...batch, status: 'completed', current_session_id: ''},
  })
  await page.draw()
  await page.button('新建合并').onClick()
  await page.draw()
  assert.equal(page.button('开始批量处理').disabled, true)
  assert.equal(page.nodes().some(node =>
    String(node.props?.className || '').includes('ca-pull-row selected')), false)
})

test('同批次 PR 可从各自会话详情移出并刷新当前详情', async t => {
  t.mock.timers.enable({apis: ['setTimeout']})
  const calls = []
  const batch = {
    id: 'batch/one', status: 'processing', current_session_id: 'one',
    merge_mode: 'manual',
  }
  let summary = [
    {id: 'one', pr_number: 7, status: 'ready', turn_claimed: 0},
    {id: 'two', pr_number: 8, status: 'ready', turn_claimed: 0},
  ]
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    if (path === '/conflict-agents/batches/batch%2Fone/pulls/8'
      && options?.method === 'DELETE') {
      calls.push([path, options.method])
      summary = [summary[0]]
      return {
        batch, session_id: 'one',
        removed: {session_id: 'two', pr_number: 8, already_removed: false},
        sessions: [{id: 'one', pr_number: 7, batch}],
      }
    }
    const sessionMatch = path.match(/^\/conflict-agents\/sessions\/([^/?]+)$/)
    const sessionId = sessionMatch ? decodeURIComponent(sessionMatch[1]) : 'two'
    return {
      session: {
        ...(summary.find(item => item.id === sessionId) || summary[0]),
        status: 'ready',
        batch,
      },
      batch_summary: summary,
    }
  }, 'two', 'D:/项目 A', [
    {id: 'one', pr_number: 7, batch},
    {id: 'two', pr_number: 8, batch},
  ])
  t.after(page.close)
  await page.draw()
  assert.ok(!page.text().includes('批次摘要'))
  const remove = page.nodes().find(node =>
    node.props?.['aria-label'] === '将 PR #8 移出批次')
  assert.ok(remove)
  const pending = remove.props.onClick()
  await page.draw()
  const dialog = page.nodes().find(node => node.props?.open && node.props?.onConfirm)
  assert.match(dialog.props.message, /PR #8.*保留.*持续发现/s)
  dialog.props.onConfirm()
  await pending
  await page.draw()
  assert.deepEqual(calls, [[
    '/conflict-agents/batches/batch%2Fone/pulls/8', 'DELETE',
  ]])
  assert.match(page.text(), /已将 PR #8 移出批次/)
  assert.ok(!page.nodes().some(node =>
    node.props?.['aria-label'] === '将 PR #8 移出批次'))
})

test('批次进度头部保留当前 PR 移出入口且不再渲染批次摘要', async t => {
  t.mock.timers.enable({apis: ['setTimeout']})
  const calls = []
  const batch = {
    id: 'batch/one', status: 'processing', current_session_id: 'one',
    merge_mode: 'manual',
  }
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    if (path === '/conflict-agents/batches/batch%2Fone/pulls/7'
      && options?.method === 'DELETE') {
      calls.push([path, options.method])
      return {
        batch: {...batch, current_session_id: ''},
        session_id: '',
        removed: {session_id: 'one', pr_number: 7, already_removed: false},
      }
    }
    return {
      session: {id: 'one', pr_number: 7, status: 'failed', batch},
      batch_summary: [{id: 'one', pr_number: 7, status: 'failed'}],
    }
  }, 'one', 'D:/项目 A', [{id: 'one', pr_number: 7, status: 'failed', batch}])
  t.after(page.close)
  await page.draw()
  assert.ok(!page.text().includes('批次摘要'))
  const header = page.nodes().find(node => node.props?.className === 'ca-progress-head')
  assert.ok(header)
  assert.ok(findWithin(header, node =>
    node.props?.['aria-label'] === '将 PR #7 移出批次'))
  const remove = page.nodes().find(node =>
    node.props?.['aria-label'] === '将 PR #7 移出批次')
  const pending = remove.props.onClick()
  await page.draw()
  const dialog = page.nodes().find(node => node.props?.open && node.props?.onConfirm)
  assert.match(dialog.props.message, /从列表收起.*已归档.*保留/s)
  dialog.props.onConfirm()
  await pending
  await page.draw()
  assert.deepEqual(calls, [[
    '/conflict-agents/batches/batch%2Fone/pulls/7', 'DELETE',
  ]])
  assert.match(page.text(), /已将 PR #7 移出批次并从列表收起/)
})

test('正在执行或持锁的批次 PR 禁用移出入口', async t => {
  const batch = {
    id: 'batch/one', status: 'processing', current_session_id: 'one',
    merge_mode: 'manual',
  }
  const cases = [
    {id: 'one', pr_number: 7, status: 'queued', turn_claimed: 1},
    {id: 'two', pr_number: 8, status: 'awaiting_acceptance', repo_lock_held: 1},
  ]
  for (const row of cases) {
    const session = {id: row.id, pr_number: row.pr_number, status: row.status, batch}
    const page = batchPage(() => ({
      session,
      batch_summary: [row],
    }), row.id, 'D:/项目 A', [session])
    await page.draw()
    const button = page.nodes().find(node =>
      node.props?.['aria-label'] === `将 PR #${row.pr_number} 移出批次`)
    assert.ok(button)
    assert.equal(button.props.disabled, true,
      `${row.id} 的移出入口应禁用：${button.props.title || button.props.disabled}`)
    assert.match(button.props.title, /正在处理|仓库锁/)
    page.close()
  }
})

test('右侧会话详情承接冲突文件、测试结果与失败原因', async t => {
  const batch = {
    id: 'batch/one', status: 'failed', current_session_id: 'one',
    merge_mode: 'manual', last_error: '批次暂停：请核对 PR #9',
  }
  const row = {
    id: 'one', pr_number: 9, status: 'failed',
    conflicts: ['frontend/dist/conflict-agent.js'],
    test_result: '2/3 项通过，1 项阻断提交',
    last_error: '测试失败：批量删除遗漏失败提示',
    cleanup_reason: '工作树包含待核对文件',
  }
  const session = {
    ...row,
    batch,
    pr_title: '失败会话详情样例',
    worktree_path: 'D:/worktrees/pr-9',
    triage: {
      status: 'failed',
      summary: '2/3 项通过，1 项阻断提交',
      conflicts: row.conflicts,
      tests: [{file: 'frontend/conflict-agent.test.mjs', status: 'failed'}],
    },
  }
  const page = batchPage(() => ({
    session,
    batch_summary: [row],
  }), 'one', 'D:/项目 A', [{...row, batch}])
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
  assert.match(content, /2\/3 项通过，1 项阻断提交/)
  assert.match(content, /测试失败：批量删除遗漏失败提示/)
  assert.match(content, /工作树包含待核对文件/)
})

test('可随时取消持续发现后续 PR 且保留已加入批次的 PR', async t => {
  t.mock.timers.enable({apis: ['setTimeout']})
  const calls = []
  let watching = true
  const batch = {
    id: 'batch/one', status: 'processing', current_session_id: 'one',
    merge_mode: 'manual', watch_new_prs: 1,
  }
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    if (path === '/conflict-agents/batches/batch%2Fone/watch'
      && options?.method === 'DELETE') {
      calls.push([path, options.method])
      watching = false
      return {batch: {...batch, watch_new_prs: 0}, session_id: 'one'}
    }
    return {
      session: {
        id: 'one', pr_number: 7, status: 'ready',
        batch: {...batch, watch_new_prs: watching ? 1 : 0},
      },
      batch_summary: [{id: 'one', pr_number: 7, status: 'ready'}],
    }
  }, 'one', 'D:/项目 A', [{id: 'one', pr_number: 7, batch}])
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

test('自动批次状态文案区分检查条件、合并和失败，人工验收保持原样', () => {
  const auto = {status: 'waiting_acceptance', merge_mode: 'auto'}
  const manual = {status: 'waiting_acceptance', merge_mode: 'manual'}
  const checking = {status: 'awaiting_acceptance', batch: auto}
  assert.equal(conflictBatchStatusLabel('waiting_acceptance', auto, checking), '检查自动合并条件')
  assert.equal(conflictBatchStatusLabel(
    'awaiting_acceptance', auto, {...checking, lock: {phase: '验收合并'}},
  ), '正在自动合并 PR')
  assert.equal(conflictBatchStatusLabel('failed', {...auto, status: 'failed'}, checking), '自动合并未完成')
  assert.equal(conflictBatchStatusLabel('awaiting_acceptance', manual, {
    ...checking, batch: manual,
  }), '待人工验收')
  assert.equal(conflictBatchStatusLabel(
    'awaiting_acceptance', manual, {...checking, batch: manual, lock: {phase: '验收合并'}}, true,
  ), '待人工验收')
  assert.equal(conflictStageLabel({...checking, lock: {phase: '验收合并'}}), '正在自动合并 PR')
  assert.equal(conflictStageLabel({
    status: 'failed', batch: {...auto, status: 'failed'},
  }), '自动合并未完成')
})

test('同仓库后续 PR 显示等待中的占用 PR，不显示处理中', () => {
  const batch = {status: 'queued', merge_mode: 'auto'}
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
  const failed = {...waiting, status: 'failed', batch: {...batch, status: 'failed'}}
  assert.equal(
    conflictBatchStatusLabel('failed', failed.batch, failed),
    '自动合并未完成',
  )
  assert.equal(conflictStageLabel(failed), '自动合并未完成')
})

test('自动合并失败在顶部、详情和摘要中同时显示原因', async t => {
  const batch = {
    id: 'auto-batch', status: 'failed', current_session_id: 'one',
    merge_mode: 'auto', last_error: '远端检查尚未通过',
  }
  const session = {
    id: 'one', pr_number: 8, status: 'failed', batch,
    last_error: '远端检查尚未通过',
  }
  const page = batchPage(() => ({
    session,
    batch_summary: [{
      pr_number: 8, status: 'failed', last_error: '远端检查尚未通过',
    }],
  }), 'one', 'D:/项目 A', [{...session, batch}])
  t.after(page.close)
  await page.draw()
  assert.ok((page.text().match(/自动合并未完成/g) || []).length >= 3)
  assert.match(page.text(), /远端检查尚未通过/)
  assert.ok(page.button('重试'))
})

test('未开启自动清理时已合并 PR 仍可从工作树卡片手动清理', async t => {
  const calls = []
  const batch = {
    id: 'done', status: 'completed', current_session_id: 'one',
    merge_mode: 'manual', auto_cleanup_worktree: false,
  }
  const session = {
    id: 'one', source_kind: 'github_pr', pr_number: 8,
    status: 'merged', pr_state: 'merged',
    worktree_path: 'D:/worktrees/pr-8', worktree_exists: true,
    batch, base_branch: 'main',
  }
  const page = batchPage((path, options) => {
    if (options) {
      calls.push([path, options.method])
      return {session, worktree_cleanup: {deleted: true}}
    }
    return {session, batch_summary: [{pr_number: 8, status: 'merged'}]}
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
    batch: {id: 'done', status: 'completed', merge_mode: 'manual'},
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
    {force: false, confirmation_token: ''},
    {force: false, confirmation_token: 'scope-token'},
  ])
})

test('删除冲突对话收到清理范围确认后直接删除会话和工作树', async t => {
  const deletes = []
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
    status: 'ready', pr_state: 'open',
    worktree_path: 'D:/worktrees/pr-8', worktree_exists: true,
    base_branch: 'main',
  }
  const page = batchPage((path, options) => {
    if (options?.method === 'DELETE') {
      deletes.push(path)
      if (deletes.length === 1) {
        return Promise.reject(Object.assign(new Error(confirmation.message), {
          status: 409, detail: confirmation,
        }))
      }
      return {deleted: true, session_id: 'one'}
    }
    return path.startsWith('/conflict-agents/pulls') ? {pulls: []} : {session}
  }, 'one', 'D:/项目 A', [session])
  t.after(page.close)
  await page.draw()
  const pending = page.button('删除对话').onClick()
  await page.draw()
  page.nodes().find(node => node.props?.open && node.props?.onConfirm).props.onConfirm()
  await new Promise(resolve => setImmediate(resolve))
  await page.draw()
  const scopeDialog = page.nodes().find(node =>
    node.props?.open && node.props?.title === '确认清理并删除工作树')
  assert.match(scopeDialog.props.message, /frontend\/dist\/workbench/)
  scopeDialog.props.onConfirm()
  await pending
  await page.draw()
  assert.deepEqual(deletes, [
    '/conflict-agents/sessions/one',
    '/conflict-agents/sessions/one?confirmation_token=scope-token',
  ])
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
  page.nodes().find(node => node.props?.open && node.props?.title === '删除对话')
    .props.onConfirm()
  await pending
  await page.draw()

  assert.deepEqual(deletes, ['/conflict-agents/sessions/one'])
  assert.deepEqual(page.removed(), ['one'])
  assert.deepEqual(titles(), ['PR #9 · 保留会话'])
  assert.equal(page.nodes().some(node => node.props?.className === 'ca-detail'), false)
  assert.match(page.text(), /对话已删除/)
})

test('一句话只预览当前项目开放的 main PR，保留指定顺序并拒绝不明确的范围', () => {
  const pulls = [8, 7, 9, 10].map(number => ({
    number, state: 'open', base: {ref: number === 9 ? 'dev' : 'main'}, head: {sha: String(number)}, draft: number === 10,
  }))
  const planned = instruction => conflictInstructionPulls(instruction, pulls).map(pull => pull.number)
  assert.deepEqual(planned('依次 merge PR 到 main 注意处理冲突'), [7, 8])
  assert.deepEqual(planned('合并 PR 8、#7、#8 到 main'), [8, 7])
  for (const instruction of ['PR #9', '#10', '合并 PR #8、7', '除了 #7', '看一下有哪些 PR']) {
    assert.throws(() => planned(instruction))
  }
})

test('一句话发起先确认范围，模式由控件决定，取消不会提交', async t => {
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
  assert.equal(sent[0].merge_mode, 'manual')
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

test('运行反馈区分 CLI 静默、测试基线对照和已结束状态', () => {
  const session = {status: 'running', live: {phase: '排查并修复测试失败', updated: '2026-12-26T00:00:00Z'}}
  assert.match(conflictProgress(session, Date.parse('2026-12-26T00:05:01Z')), /排查并修复测试失败.*5 分 1 秒没有新输出/)
  session.live.completed_commands = 9
  assert.match(conflictProgress(session), /已结束 9 条命令/)
  session.status = 'cancelled'
  assert.equal(conflictProgress(session), '')
  const tests = [{status: 'failed', file: 'case.py', comparison: {status: 'running', completed_cases: 3}}]
  assert.match(conflictProgress({status: 'running', triage: {tests}}), /对照 main case.py.*3 个用例/)
  assert.equal(conflictWorktreeState({cleanup_state: 'blocked', cleanup_reason: 'notes.txt'}).label, '清理受阻')
})

test('批次控制按状态开放，保留错误和摘要，重试后切换到返回会话', async t => {
  let status = 'failed'
  const calls = []
  const page = batchPage((path, options) => {
    const batch = {id: 'a/b', status, current_session_id: status === 'completed' ? 'two' : 'one', merge_mode: 'auto'}
    if (options) {
      calls.push([path, options.method])
      status = 'completed'
      return {batch: {...batch, status}, session_id: 'two'}
    }
    const id = path.split('/').at(-1)
    return {session: {id, batch, pr_number: id === 'one' ? 4 : 5, status, last_error: '缺少有效测试'},
      batch_summary: [{pr_number: 4, conflicts: ['a.py'], status: 'failed', test_result: '无法验证', last_error: '缺少有效测试'}]}
  }, 'one')
  t.after(page.close)
  await page.draw()
  for (const value of ['缺少有效测试', 'a.py', '无法验证', '批次待人工处理']) assert.ok(page.text().includes(value))
  assert.ok(page.button('跳过') && page.button('终止批次') && !page.button('暂停'))
  await page.button('重试').onClick()
  await page.draw()
  assert.deepEqual(calls, [['/conflict-agents/batches/a%2Fb/retry', 'POST']])
  assert.match(page.text(), /PR #5/)
  assert.ok(!page.button('跳过') && !page.button('终止批次'))
})

test('已终止批次提供恢复入口并重新排队当前 PR', async t => {
  let status = 'terminated'
  const calls = []
  const page = batchPage((path, options) => {
    const batch = {id: 'a/b', status, current_session_id: 'one', merge_mode: 'auto'}
    if (options) {
      calls.push([path, options.method])
      status = 'processing'
      return {batch: {...batch, status}, session_id: 'one'}
    }
    return {
      session: {id: 'one', pr_number: 4, status, batch},
      batch_summary: [{pr_number: 4, status, last_error: ''}],
    }
  }, 'one')
  t.after(page.close)
  await page.draw()
  assert.ok(page.button('恢复'))
  assert.ok(!page.button('终止批次'))
  await page.button('恢复').onClick()
  await page.draw()
  assert.deepEqual(calls, [['/conflict-agents/batches/a%2Fb/resume', 'POST']])
  assert.ok(page.button('暂停') && !page.button('恢复'))
})

test('单条完成后继续跟踪批次，自动切换到暂停的 PR', async t => {
  let reads = 0
  const page = batchPage(path => {
    const id = path.split('/').at(-1)
    const batch = {id: 'b', status: id === 'one' ? 'processing' : 'paused',
      current_session_id: ++reads === 1 ? 'one' : 'two', merge_mode: 'auto'}
    return {session: {id, batch, status: 'completed', pr_number: id === 'one' ? 1 : 2}}
  }, 'one')
  t.after(page.close)
  await page.draw()
  assert.ok(page.button('暂停') && !page.button('跳过'))
  await page.draw()
  assert.match(page.text(), /PR #2/)
  assert.ok(page.button('恢复') && page.button('跳过'))
})

test('冷启动即查询待验收结果，冲突页面可直达当前手动验收', async t => {
  const paths = []
  const {useConflictSessions} = createConflictFeedback({
    useState: value => [value, () => {}], useRef: current => ({current}),
    useCallback: fn => fn, useEffect: fn => fn(),
  }, {}, async path => { paths.push(path); return {sessions: []} })
  useConflictSessions(false)
  assert.ok(paths[0].includes('/conflict-agents/sessions'))
  const session = {id: 'one', status: 'awaiting_acceptance', pr_number: 9, source_kind: 'github_pr',
    last_output: '保留双方功能\n<<<FLOWPILOT_TEST_PLAN>>>{"checks":[]}<<<END_FLOWPILOT_TEST_PLAN>>>',
    batch: {id: 'b', merge_mode: 'manual', status: 'waiting_acceptance', current_session_id: 'one'}}
  const page = batchPage(() => ({session, triage: {
    status: 'skipped', selection_source: 'rule_skip', summary: '仅文档改动，按规则跳过功能测试。',
  }}), '', 'repo', [session])
  t.after(page.close)
  await page.draw()
  await page.button('验收 PR #9').onClick()
  await page.draw()
  const text = page.text()
  assert.match(text, /仅文档改动/)
  assert.match(text, /保留双方功能/)
  assert.doesNotMatch(text, /FLOWPILOT_TEST_PLAN|尚未生成|先运行处理/)
  assert.ok(page.button('验收通过并合并 PR'))
  assert.ok(text.indexOf('验收通过并合并 PR') < text.indexOf('冲突处理摘要'))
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

test('自动等待远端检查时不显示正在合并', () => {
  const session = {status: 'awaiting_acceptance', repo_lock_phase: '验收合并',
    batch: {merge_mode: 'auto', status: 'processing'}, events: [{title: '等待 GitHub CI'}]}
  assert.equal(conflictStageLabel(session), '等待 GitHub 检查')
  assert.equal(conflictBatchStatusLabel('processing', session.batch, session), '等待 GitHub 检查')
})

test('验收启动当前候选并带上说明退回修复', async t => {
  const calls = []
  const page = batchPage((path, options) => {
    if (options) {
      calls.push([path, JSON.parse(options.body)])
      return {message: '候选已启动', status: 'queued', events: []}
    }
    return {session: {id: 'one', status: 'awaiting_acceptance', pr_number: 9, last_output: '保留双方功能',
      batch: {id: 'b', merge_mode: 'manual', status: 'waiting_acceptance', current_session_id: 'one'}},
      triage: {conflicts: ['core.py'], tests: [{file: 'test_core.py', status: 'passed'}]}}
  }, 'one')
  t.after(page.close)
  await page.draw()
  assert.match(page.text(), /保留双方功能/)
  assert.match(page.text(), /test_core.py/)
  assert.ok(page.button('跳过此 PR'))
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

test('候选入口限本机，失败状态优先于旧测试进度', () => {
  assert.equal(conflictCandidateUrl('http://127.0.0.1:8131'), 'http://127.0.0.1:8131/')
  assert.equal(conflictCandidateUrl('https://example.org'), '')
  assert.equal(conflictStageLabel({status: 'failed', triage: {status: 'testing'}}), '失败待处理')
})

test('旧轮询迟到时保留用户手动选择的会话', async t => {
  const delayed = Promise.withResolvers()
  let reads = 0
  const page = batchPage(path => {
    if (path.endsWith('/history')) return {session: {id: 'history', status: 'completed', pr_number: 9}}
    if (++reads === 1) return {session: {id: 'one', status: 'running', pr_number: 1,
      batch: {status: 'processing', current_session_id: 'one'}}}
    return delayed.promise
  }, 'one')
  t.after(page.close)
  await page.draw()
  assert.equal(reads, 2)
  page.select('history')
  await page.draw()
  delayed.resolve({session: {id: 'one', status: 'completed', batch: {current_session_id: 'two'}}})
  await page.draw()
  assert.equal(reads, 2)
  assert.match(page.text(), /PR #9/)
})

test('自动合并不弹人工验收，批次异常通知复用统一提示并可关闭', () => {
  const session = {id: 's', status: 'awaiting_acceptance',
    batch: {current_session_id: 's', merge_mode: 'auto', status: 'processing'}}
  assert.deepEqual(conflictReviewQueue([session]), [])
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
    pr_number: 9, batch: {current_session_id: 'r', merge_mode: 'manual', status: 'waiting_acceptance'}}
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
  const batch = {id: 'single', agent_session_id: 'owner', status: 'waiting_acceptance', publish_state: 'pending',
    current_session_id: 'member', merge_mode: 'manual'}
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
})

test('批次阶段明确区分隔离合并、固定门禁、人工验收与统一发布', () => {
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
  assert.match(conflictBatchStage(merging).detail, /全部合入后再统一运行固定门禁/)

  const gate = {
    batch: {status: 'processing', agent_session_id: 'owner'},
    batch_summary: mergedRows,
    verification: {status: 'testing', has_data: true},
  }
  assert.equal(conflictBatchStage(gate).key, 'verification')
  assert.match(conflictBatchStage(gate).label, /正在运行固定门禁/)
  assert.match(conflictBatchStage(gate).detail, /通过后才进入验收/)
  assert.equal(conflictBatchStatusLabel('running', {
    agent_session_id: 'owner', status: 'processing', verification_status: 'testing',
  }), '固定门禁验证中')
  assert.equal(conflictBatchSteps(gate).find(step => step.key === 'merge').state, 'done')
  assert.equal(conflictBatchSteps(gate).find(step => step.key === 'verification').state, 'active')

  const accepting = {
    ...gate,
    batch: {status: 'waiting_acceptance', agent_session_id: 'owner'},
    verification: {status: 'passed', has_data: true},
    publish: {status: 'pending'},
  }
  assert.equal(conflictBatchStage(accepting).key, 'acceptance')
  assert.match(conflictBatchStage(accepting).detail, /验收通过前不会更新远端/)
  assert.equal(conflictBatchSteps(accepting).find(step => step.key === 'verification').state, 'done')
  assert.equal(conflictBatchSteps(accepting).find(step => step.key === 'acceptance').state, 'active')

  const publishing = {...accepting, publish: {status: 'publishing'}}
  assert.equal(conflictBatchStage(publishing).key, 'publishing')
  assert.match(conflictBatchStage(publishing).detail, /不重复运行 pytest/)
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
  assert.doesNotMatch(source, /测试推送后自动合并 PR 到主分支/)
  assert.match(source, /归档对话/)
  assert.match(source, /恢复对话/)
  assert.match(source, /删除对话/)
  assert.match(source, /force_release_lock=true/)
})

test('unresolved failures offer follow-up actions without duplicating tracked cards', () => {
  const h = (tag, props, ...children) => ({tag, props, children})
  const Button = Symbol('Button')
  const Triage = createConflictTestTriage({createElement: h}, Button)
  const clicked = []
  const result = Triage({
    report: {status: 'failed', base: '1234567890abcdef', conflicts: [], planned: 1, tests: [{
      file: 'test_sample.py', status: 'failed', failures: [
        {id: 'new', kind: 'new', case: 'regression'},
        {id: 'old', kind: 'unrelated', case: 'existing'},
        {id: 'saved', kind: 'unrelated', case: 'tracked', requirement_id: 'card'},
      ],
    }]},
    onFollowup: id => clicked.push(id),
  })
  function walk(node) {
    if (Array.isArray(node)) return node.flatMap(walk)
    if (!node || typeof node !== 'object') return []
    return [node, ...walk(node.children)]
  }
  const nodes = walk(result)
  const actions = nodes.filter(node => node.tag === Button)
  assert.equal(actions.length, 2)
  actions.forEach(action => action.props.onClick())
  assert.deepEqual(clicked, ['new', 'old'])
  assert.ok(nodes.some(node => node.children.includes('已转需求待办')))
})

test('重试显示本轮复测进展，保留跨轮次记录并先展示最新改动', () => {
  const Triage = createConflictTestTriage({createElement: (tag, props, ...children) =>
    ({tag, props, children: children.flat()})}, 'button')
  const report = {status: 'failed', recovery: {
    round: 1, limit: 8, prior_rounds: 3, blocking: ['a'], fixed: ['b', 'c'],
    history: [{round: 3, result: '旧排查'}, {round: 1, attempt: 4, changed: true, files: ['fix.js'], result: '新排查'}],
  }}
  const text = JSON.stringify(Triage({report, disabled: true}))
  assert.match(text, /复测通过 2 项 · 仍阻断 1 项.*此前已排查 3 轮/)
  assert.match(text, /第 4 次.*fix.js.*新排查.*旧排查/)
  assert.equal(report.recovery.history[0].round, 3)
  report.status = 'testing'
  assert.doesNotMatch(JSON.stringify(Triage({report})), /复测通过 2 项/)
})

test('pending comparisons stay incomplete and long selection notes fold above baseline logs', () => {
  const Triage = createConflictTestTriage({createElement: (tag, props, ...children) =>
    ({tag, props, children: children.flat()})}, 'button')
  const summary = '选测依据'.repeat(60)
  const result = Triage({report: {
    status: 'testing', selection_scope: 'integration', selection_summary: summary,
    tests: [
      {file: 'one', status: 'failed', comparison: {status: 'pending'}},
      {file: 'two', status: 'blocked', comparison: {status: 'failed', output: 'baseline log'}},
    ],
  }})
  const details = result.children.find(item => item?.tag === 'details'
    && item.props?.className === 'ca-selection-scope')
  assert.ok(details && !details.props.open)
  assert.ok(JSON.stringify(details).includes(summary))
  assert.match(JSON.stringify(result), /1\/2 项完成/)
  assert.match(JSON.stringify(result), /等待对照基线/)
  assert.match(JSON.stringify(result), /查看基线输出.*baseline log/)
})

test('test triage shows selection reasons, live progress, timeouts and retained attempts', () => {
  const h = (tag, props, ...children) => ({
    tag, props,
    children: children.flatMap(child => Array.isArray(child) ? child : [child]),
  })
  const Triage = createConflictTestTriage({createElement: h}, 'button')
  const report = {
    status: 'testing', test_concurrency_limit: 4,
    planned: 4,
    selection_scope: 'conflict_modules',
    selection_summary: '依据真实依赖选择 core 与 widget 测试',
    selection_limitations: ['未覆盖浏览器交互'],
    tests: [
      {
        file: 'frontend/a.test.mjs', status: 'running', selection_reason: '直接改动测试文件',
        timeout: 120, elapsed_seconds: 73.4, completed_cases: 8, attempt: 2, cached: false,
        cases: [
          {id: 'frontend/a.test.mjs::同步状态', name: '同步状态', status: 'running', reason: '直接改动'},
        ],
        attempts: [
          {
            status: 'blocked', timed_out: true, timeout: 120, elapsed_seconds: 120,
            completed_cases: 11, output: '第一次尝试的最后输出',
          },
        ],
      },
      {
        file: 'backend/test_b.py', status: 'passed', selection_reason: '后端源码名称匹配',
        timeout: 600, elapsed_seconds: 55, completed_cases: 42, attempt: 1, cached: true,
      },
      {
        file: 'backend/test_c.py', status: 'blocked', timed_out: true,
        selection_reason: '前端测试内容引用', reason: '放宽预算后仍超时，需人工确认。',
        timeout: 1200, elapsed_seconds: 2400, completed_cases: 100, attempt: 2, cached: false,
        output: '最后一次尝试的尾部输出',
        attempts: [
          {
            status: 'blocked', timed_out: true, timeout: 1200, elapsed_seconds: 1200,
            completed_cases: 50, output: '第一次尝试的尾部输出',
          },
          {
            status: 'blocked', timed_out: true, timeout: 2400, elapsed_seconds: 2400,
            completed_cases: 100, output: '第二次尝试的尾部输出',
          },
        ],
      },
      {file: 'backend/test_d.py', status: 'pending', selection_reason: '等待空闲槽位'},
    ],
  }
  const result = Triage({report, disabled: false, onFollowup() {}})
  function textContent(node) {
    if (typeof node === 'string') return node
    if (Array.isArray(node)) return node.map(textContent).join(' ')
    if (!node || typeof node !== 'object') return ''
    return textContent(node.children)
  }
  const text = textContent(result)
  assert.equal(result.props.open, true)
  const groups = result.children.filter(node => node?.props?.className === 'ca-event ca-test-group')
  assert.equal(groups.length, 4)
  assert.deepEqual(groups.map(node => !!node.props.open), [false, false, true, false])
  const bar = result.children.flatMap(node => node?.children || []).find(node => node?.tag === 'progress')
  assert.equal(bar.props.value, 2)
  assert.equal(bar.props.max, 4)
  for (const value of [
    '当前文件：frontend/a.test.mjs', '2/4 项完成', '已用 73.4 秒', '已完成 8 个用例',
    '测试配置上限 4 · 运行 1 · 排队 1 · 尝试 5 次',
    '验证范围：冲突模块及相关功能 · 依据真实依赖选择 core 与 widget 测试',
    '未覆盖浏览器交互',
    '选测原因：直接改动测试文件', '第 2 次尝试', '时限 120 秒', '已复用',
    '必跑用例清单', '同步状态', '选择原因：直接改动',
    '选测原因：后端源码名称匹配', '复用已通过结果',
    '选测原因：前端测试内容引用', '超时，需人工确认', '时限 1200 秒',
    '第 2 次尝试', '尝试记录（2）', '第一次尝试的尾部输出',
    '第二次尝试的尾部输出', '查看最后输出', '最后一次尝试的尾部输出',
    '选测原因：等待空闲槽位',
  ]) assert.ok(text.includes(value), value)
})

test('test triage distinguishes rule skip, agent selection, selection failure and user full', () => {
  const h = (tag, props, ...children) => ({
    tag, props,
    children: children.flatMap(child => Array.isArray(child) ? child : [child]),
  })
  const Triage = createConflictTestTriage({createElement: h}, 'button')
  const text = report => {
    const walk = node => {
      if (typeof node === 'string') return node
      if (Array.isArray(node)) return node.map(walk).join(' ')
      if (!node || typeof node !== 'object') return ''
      return walk(node.children)
    }
    return walk(Triage({report, disabled: false, onFollowup() {}}))
  }
  const repairing = text({
    status: 'failed', recovery: {round: 3, limit: 8, minutes: 90, elapsed: 62,
      cause: '浏览器未定位', history: [{round: 2, result: '已检查依赖'}]},
    tests: [{file: 'smoke', status: 'blocked', blocked_kind: 'environment', exit_code: 1}],
  })
  for (const part of ['第 3/8 轮', '已检查依赖', '浏览器未定位', '验证环境受阻', '退出码 1']) {
    assert.ok(repairing.includes(part), part)
  }
  assert.ok(!repairing.includes('连续无进展'))
  const skipped = text({
    status: 'skipped', summary: '仅文档改动，按规则跳过功能测试。',
    selection_source: 'rule_skip',
    selection_skip_reason: '仅文档改动，按规则跳过功能测试。',
  })
  assert.ok(skipped.includes('按规则跳过功能测试'))
  assert.ok(skipped.includes('仅文档改动，按规则跳过功能测试。'))
  assert.ok(!skipped.includes('尚未收到 Agent 具体清单'))

  const agent = text({
    status: 'passed', planned: 1, tests: [{file: 'test_core.py', status: 'passed'}],
    selection_source: 'agent', selection_scope: 'affected_modules',
    selection_summary: 'core.py 改动由 test_core.py::test_value 覆盖',
  })
  assert.ok(agent.includes('Agent 选测 · 验证范围：受影响模块'))
  assert.ok(agent.includes('core.py 改动由 test_core.py::test_value 覆盖'))

  const failed = text({
    status: 'failed', summary: '选测清单未通过规则校验',
    selection_source: 'selection_failed',
    selection_error: '选测清单未覆盖规则要求的改动或冲突路径：core.py',
  })
  assert.ok(failed.includes('选测失败：选测清单未覆盖规则要求的改动或冲突路径：core.py'))
  assert.ok(!failed.includes('尚未收到 Agent 具体清单'))
  assert.ok(failed.includes('本轮测试尚未启动'))
  assert.ok(!failed.includes('验证进度：0/0'))

  const userFull = text({
    status: 'passed', planned: 1, tests: [{file: 'pytest', status: 'passed'}],
    selection_source: 'user_full', selection_scope: 'full',
    selection_summary: '用户明确要求执行全量测试，运行 pytest 与 npm test',
  })
  assert.ok(userFull.includes('用户要求全量 · 验证范围：全量验证'))
  assert.ok(userFull.includes('用户明确要求执行全量测试'))
})

test('test triage shows abnormal termination, exit code and concrete baseline state', () => {
  const h = (tag, props, ...children) => ({
    tag, props,
    children: children.flatMap(child => Array.isArray(child) ? child : [child]),
  })
  const Triage = createConflictTestTriage({createElement: h}, 'button')
  const reason = 'pytest 进程异常终止，退出码 -1。已保留 251 个已通过用例，自动续跑后仍异常终止。'
  const report = {
    status: 'manual',
    planned: 2,
    summary: '1 项测试进程异常终止，已保留已通过用例。',
    selection_source: 'fixed_gate',
    selection_scope: 'full',
    tests: [
      {
        file: 'pytest', status: 'blocked', abnormal_exit: true, exit_code: -1,
        baseline: 'not_run', timeout: 1200, elapsed_seconds: 400,
        completed_cases: 251, passed_cases: ['backend/tests/test_a.py::test_a'],
        reason,
        attempts: [{
          status: 'blocked', abnormal_exit: true, exit_code: -1,
          timeout: 575, elapsed_seconds: 400, completed_cases: 251,
          reason: 'pytest 进程异常终止，退出码 -1。', output: '最后输出',
        }],
      },
      {
        file: 'frontend/conflict-agent.test.mjs', status: 'blocked', interrupted: true,
        blocked_kind: 'interrupted', baseline: 'not_run', timeout: 575,
        elapsed_seconds: 96, completed_cases: 42,
        reason: '验证因服务关闭中断，已保存断点，重启后可继续。',
        attempts: [{
          status: 'blocked', interrupted: true, timeout: 575, elapsed_seconds: 96,
          completed_cases: 42,
          reason: '验证因服务关闭中断，已保存断点，重启后可继续。',
          output: '断点输出',
        }],
      },
    ],
  }
  const walk = node => {
    if (typeof node === 'string') return node
    if (Array.isArray(node)) return node.map(walk).join(' ')
    if (!node || typeof node !== 'object') return ''
    return walk(node.children)
  }
  const text = walk(Triage({report, disabled: false, onFollowup() {}}))

  for (const part of [
    '进程异常终止，可续跑', '基线 未运行', '退出码 -1',
    'pytest 进程异常终止，退出码 -1', '已保留 251 个已通过用例',
    '第 1 次 · 进程异常终止', '最后输出',
    '已中断，可续跑', '验证因服务关闭中断，已保存断点，重启后可继续。',
    '第 1 次 · 已中断，可续跑', '断点输出',
  ]) assert.ok(text.includes(part), part)
  assert.ok(!text.includes('undefined'))
  assert.ok(!text.includes('基线 undefined'))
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
  assert.equal(conflictBulkDeleteBlocked({
    id: 'current', status: 'ready',
    batch: {status: 'processing', current_session_id: 'current'},
  }), true)
  assert.equal(conflictBulkDeleteBlocked({status: 'ready'}), false)
})

test('同批次会话按实际队列位置排序并保留跨批次槽位', () => {
  const batchA = {id: 'batch-a', status: 'processing', current_session_id: 'a1'}
  const batchB = {id: 'batch-b', status: 'processing', current_session_id: 'b1'}
  const ordered = conflictSessionOrder([
    {id: 'a2', pr_number: 3, batch: batchA, batch_position: 3},
    {id: 'b1', pr_number: 5, batch: batchB, batch_position: 1},
    {id: 'a1', pr_number: 7, batch: batchA, batch_position: 1},
    {id: 'b2', pr_number: 8, batch: batchB, batch_position: 2},
    {id: 'a3', pr_number: 9, batch: batchA, batch_position: 2, batch_priority: 1},
  ])
  assert.deepEqual(ordered.map(session => session.id), ['a1', 'b1', 'a3', 'b2', 'a2'])
})

test('历史批次保留排队进度，但不提供手动插队入口', async t => {
  const batch = {id: 'batch/next', status: 'paused', current_session_id: 'current', merge_mode: 'manual'}
  const current = {
    id: 'current', pr_number: 301, pr_title: '当前样例', status: 'ready',
    pr_state: 'open', repo_root: 'D:/repo', batch,
    batch_position: 1, batch_total: 2, batch_priority: 0,
  }
  const pending = {
    id: 'target', pr_number: 304, pr_title: '候选 PR', status: 'ready',
    pr_state: 'open', repo_root: 'D:/repo', batch,
    batch_position: 2, batch_total: 2, batch_priority: 1,
  }
  const calls = []
  const page = batchPage((path, options) => {
    if (path.endsWith('/priority')) calls.push([path, options])
    if (path === '/conflict-agents/sessions/current') {
      return {session: current, batch_summary: [current, pending]}
    }
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    return {session: current, batch_summary: []}
  }, 'current', 'D:/repo', [current, pending])
  t.after(page.close)
  await page.draw()
  assert.ok(!page.button('设为下一个'))
  assert.match(page.text(), /后续排队（1） · PR #304/)
  assert.doesNotMatch(page.text(), /PR #304（下一个）/)
  assert.ok(!page.nodes().some(node => node.props?.className === 'ca-session-next'))
  assert.deepEqual(calls, [])
})

test('提交前测试仅在运行或需要关注时自动展开', () => {
  assert.equal(conflictTestAutoOpen(null), false)
  assert.equal(conflictTestAutoOpen({status: 'passed', tests: [{status: 'passed'}]}), false)
  assert.equal(conflictTestAutoOpen({
    status: 'running', tests: [{file: 'a.test.mjs', status: 'running'}],
  }), true)
  assert.equal(conflictTestAutoOpen({status: 'failed', tests: []}), true)
  assert.equal(conflictTestAutoOpen({
    status: 'passed', tests: [{file: 'a.test.mjs', status: 'passed', comparison: {status: 'running'}}],
  }), true)
})

test('三块详情信息互斥展开并能自动打开异常面板', async t => {
  const session = {
    id: 'one', pr_number: 4, pr_title: '并发修改', status: 'ready',
    triage: {status: 'running', planned: 1, tests: [{file: 'a.test.mjs', status: 'running'}]},
    lock: {lost: false, phase: '冲突处理'},
  }
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    if (path === '/conflict-agents/sessions/one' && !options) return {session}
    return {session}
  }, 'one', 'D:/repo', [session])
  t.after(page.close)
  await page.draw()

  const triage = () => page.nodes().find(node =>
    node.props && 'report' in node.props && 'onOpenChange' in node.props)
  const details = id => page.nodes().find(node =>
    node.tag === 'details' && node.props?.id === id)
  const summary = id => findWithin(details(id), node => node.tag === 'summary')

  assert.equal(triage().props.open, true)
  assert.equal(details('ca-info-pr').props.open, false)
  assert.equal(details('ca-info-lock').props.open, false)

  summary('ca-info-pr').props.onClick({preventDefault() {}})
  await page.draw()
  assert.equal(triage().props.open, false)
  assert.equal(details('ca-info-pr').props.open, true)
  assert.equal(details('ca-info-lock').props.open, false)

  summary('ca-info-lock').props.onClick({preventDefault() {}})
  await page.draw()
  assert.equal(triage().props.open, false)
  assert.equal(details('ca-info-pr').props.open, false)
  assert.equal(details('ca-info-lock').props.open, true)

  const lostSession = {
    ...session,
    triage: {status: 'failed', tests: [{file: 'a.test.mjs', status: 'failed'}]},
    lock: {lost: true, phase: '冲突处理'},
  }
  const lostPage = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    if (path === '/conflict-agents/sessions/lost' && !options) return {session: lostSession}
    return {session: lostSession}
  }, 'lost', 'D:/repo', [lostSession])
  t.after(lostPage.close)
  await lostPage.draw()
  const lostTriage = lostPage.nodes().find(node =>
    node.props && 'report' in node.props && 'onOpenChange' in node.props)
  const lostLock = lostPage.nodes().find(node =>
    node.tag === 'details' && node.props?.id === 'ca-info-lock')
  assert.equal(lostTriage.props.open, false)
  assert.equal(lostLock.props.open, true)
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
      id: 'one', pr_number: 3, pr_title: '持锁 PR', source_kind: 'github_pr',
      status: 'ready', worktree_path: 'D:/wt/3', worktree_exists: true,
      repo_lock_held: true, repo_root: 'D:/repo',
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
    'PR #7 · 运行中', 'PR #3 · 持锁 PR', 'PR #9 · 需求会话',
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
    node.props?.open && node.props?.confirmLabel === '删除 4 条会话')
  assert.ok(dialog)
  assert.match(dialog.props.message, /PR 工作树.*3 条会请求清理/s)
  assert.match(dialog.props.message, /未跟踪或忽略内容会阻塞/)
  assert.match(dialog.props.message, /仓库锁：1 条会话仍关联远端仓库锁/)
  assert.match(dialog.props.message, /需求工作树：1 条需求会话会保留需求工作树/)
  dialog.props.onConfirm()
  await pending
  await page.draw()

  assert.deepEqual(deletes, [
    '/conflict-agents/sessions/one?cleanup_worktree=true&force_release_lock=true',
    '/conflict-agents/sessions/three?cleanup_worktree=true',
    '/conflict-agents/sessions/four?cleanup_worktree=true',
    '/conflict-agents/sessions/five?cleanup_worktree=true',
  ])
  assert.match(page.text(), /批量删除结果：成功 2 · 失败 1 · 阻塞 1/)
  assert.match(page.text(), /需在单会话中确认清理范围/)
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
  page.nodes().find(node => node.props?.open && node.props?.confirmLabel === '删除 3 条会话')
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
    '/conflict-agents/sessions/one?cleanup_worktree=true',
    '/conflict-agents/sessions/two?cleanup_worktree=true',
    '/conflict-agents/sessions/four?cleanup_worktree=true',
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
  assert.match(page.text(), /会话正在运行，已跳过/)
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

test('批次运行中可提交补充消息并更新待生效列表', async t => {
  let sent = null
  const page = batchPage((path, options) => {
    const pending = sent ? [{id: 'pending-1', content: sent.instruction, created: '2026-12-25T00:00:00Z'}] : []
    const session = {
      id: 'one', status: 'running', pr_number: 4, messages: [], events: [],
      pending_messages: pending,
      batch: {id: 'b', status: 'processing', current_session_id: 'one', merge_mode: 'manual'},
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

test('仓库锁面板可释放持锁会话已删除的失联锁', async t => {
  const sent = []
  let currentLock = {
    oid: 'abc123', session_id: 'deleted-session', pr: 208, phase: '验收合并',
    lost: true, session_exists: false,
    acquired: '2020-01-01T00:00:00+00:00', renewed: '2020-01-01T00:00:00+00:00',
  }
  const page = batchPage((path, options) => {
    if (path.startsWith('/conflict-agents/repo-lock?')) {
      return {repo: 'D:/repo', repository: 'owner/repo', lock: currentLock}
    }
    if (path === '/conflict-agents/repo-lock/release' && options) {
      sent.push(JSON.parse(options.body))
      currentLock = null
      return {released: true, repo: 'D:/repo', repository: 'owner/repo', lock: null}
    }
    if (path.startsWith('/conflict-agents/pulls?')) return {pulls: []}
    return {}
  }, '', 'D:/repo', [])
  t.after(page.close)
  await page.draw()
  await page.button('仓库锁').onClick()
  await page.draw()
  assert.match(page.text(), /本机已找不到对应会话/)
  page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '仓库锁操作者')
    .props.onChange({target: {value: '管理员'}})
  page.nodes().find(node => node.tag === 'input'
    && node.props?.['aria-label'] === '仓库锁释放原因')
    .props.onChange({target: {value: '清理已删除会话的失联锁'}})
  await page.draw()
  const pending = page.button('手动释放失联锁').onClick()
  await page.draw()
  page.nodes().find(node => node.props?.confirmLabel === '释放').props.onConfirm()
  await pending
  await page.draw()
  assert.deepEqual(sent, [{
    repo: 'D:/repo', oid: 'abc123', actor: '管理员',
    reason: '清理已删除会话的失联锁', confirm: true,
  }])
  assert.match(page.text(), /没有冲突处理锁/)
})

test('冲突详情持续展示统一工作树和每个 PR 工作树位置', async t => {
  const integration = {
    repo_root: 'D:/repo',
    branch: 'flowpilot/integration/main',
    base_branch: 'main',
    worktree_path: 'D:/FlowPilot/data/worktrees/integration-main',
    head_sha: 'abcdef1234567890',
  }
  const session = {
    id: 'one', pr_number: 208, pr_title: '分离分支标签与提交节点交互',
    context_mode: 'manual_resume',
    pr_head_ref: 'fix/git-tree-branch-actions', base_branch: 'main',
    source_kind: 'github_pr', status: 'running',
    worktree_path: 'D:/FlowPilot/data/worktrees/conflict-208',
    worktree_exists: true, integration,
    batch: {id: 'batch', status: 'processing', current_session_id: 'one', merge_mode: 'manual'},
    batch_total: 2, batch_position: 1,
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
    '统一合并工作树', integration.worktree_path,
    'flowpilot/integration/main', 'HEAD abcdef123456',
    '本 PR 工作树', session.worktree_path,
  ]) assert.ok(treeText.includes(value), value)

  const sidebarTrees = nodes.filter(node =>
    typeof node.props?.className === 'string'
      && node.props.className.includes('ca-session-worktree'),
  ).map(nodeText)
  assert.ok(sidebarTrees.some(text => text.includes('conflict-208')))
  assert.ok(sidebarTrees.some(text => text.includes('conflict-209')))
})


test('只折叠助手的选测清单，保留前后正文和用户输入', () => {
  const h = (tag, props, ...children) =>
    typeof tag === 'function' ? tag(props) : {tag, props, children}
  const Chat = createConflictChat({
    createElement: h, useEffect() {}, useRef: () => ({}), useState: value => [value],
  }, {Button: 'button'})
  const content = '分析完成<<<FLOWPILOT_TEST_PLAN>>>{}<<<END_FLOWPILOT_TEST_PLAN>>>继续验证'
  const result = JSON.stringify(Chat({session: {events: [], messages: [
    {role:'assistant', content}, {role:'user', content},
  ]}}))
  assert.equal(result.split('<<<FLOWPILOT_TEST_PLAN>>>').length, 2)
  assert.ok(result.includes('ca-plan-json') && result.includes('查看原始 JSON'))
  assert.equal(result.split('继续验证').length, 3)
})


test('历史验收阶段不能覆盖已合并、已清理和未持锁状态', () => {
  const batch = {merge_mode: 'auto', status: 'processing'}
  const session = {batch, repo_lock_held: 0, repo_lock_phase: '验收合并', status: 'merged_cleaned', pr_state: 'merged'}
  assert.equal(conflictBatchStatusLabel(session.status, batch, session), '已合并')
  assert.equal(conflictStageLabel(session), '已合并，工作树已清理')
  assert.equal(conflictBatchStatusLabel('completed', {...batch, status: 'failed'},
    {...session, status: 'completed'}), '已合并')
  const waiting = {...session, status: 'awaiting_acceptance', pr_state: 'open'}
  assert.equal(conflictBatchStatusLabel(waiting.status, batch, waiting), '检查自动合并条件')
  assert.equal(conflictStageLabel({...waiting, repo_lock_held: 1}), '正在自动合并 PR')
})

test('批次纯暂停消息使用批次控制，不启动新的 Agent 轮次', async t => {
  const posts = []
  const batch = {id: 'b', status: 'processing', current_session_id: 'one', merge_mode: 'auto', watch_new_prs: 0}
  const page = batchPage((path, options) => {
    if (options?.method === 'POST') {
      posts.push(path)
      return {batch: {...batch, status: 'paused'}}
    }
    if (path.endsWith('/sessions/one')) return {session: {
      id: 'one', status: 'running', pr_number: 4, batch, pending_messages: [],
    }}
    return {}
  }, 'one')
  t.after(page.close)
  await page.draw()
  const chat = () => page.nodes().find(node => node.props?.onRun && node.props?.onDraft)
  chat().props.onDraft('暂停批次')
  await page.draw()
  await chat().props.onRun()
  assert.deepEqual(posts, ['/conflict-agents/batches/b/pause'])
})

test('等待实际 CI 时展示可续查入口', async t => {
  const page = batchPage(path => path.endsWith('/sessions/one') ? {
    session: {id: 'one', status: 'failed', pr_number: 4,
      batch: {id: 'b', status: 'failed', current_session_id: 'one', merge_mode: 'auto'}},
    triage: {status: 'passed', waiting_ci: true},
  } : {}, 'one')
  t.after(page.close)
  await page.draw()
  assert.match(page.text(), /继续核对 CI/)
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

function batchAgentFixture(overrides = {}) {
  const batch = {
    id: 'batch/b1', agent_session_id: 'agent-1', status: 'waiting_acceptance',
    merge_mode: 'manual', integration_base: 'base-sha',
    integration_branch: 'flowpilot/conflict-batch-b1-main',
    integration_worktree_path: 'D:/wt/b1', last_error: '',
    ...(overrides.batch || {}),
  }
  const rows = overrides.rows || [
    {
      id: 'one', pr_number: 7, pr_title: 'PR 7', status: 'merged',
      lifecycle_label: '已合并', changed_files: ['a.py'], conflict_files: ['b.py'],
      conflict_resolved: true, merge_commit: 'merge7',
      merge_parents: ['base-sha', 'head7'], verification_summary: '固定门禁通过',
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
    sessions: rows.map(row => ({id: row.id, pr_number: row.pr_number, batch: {...batch, current_session_id: row.id}})),
    batch_summary: rows,
    verification: overrides.verification || {
      status: 'passed', has_data: true, summary: '固定门禁通过',
      base: 'base-sha', head: 'head-sha', tree: 'tree-sha',
      completed_cases: 3, planned_cases: 3, remaining_count: 1, total: 1,
      tests: [{
        file: 'pytest', status: 'failed', reason: '断言失败',
        exit_code: 1, exit_kind: 'assertion_or_test_failure', timed_out: false,
        completed_cases: 2, cases: [
          {id: 'suite::pytest', name: '全量套件：pytest', status: 'failed', required: true},
        ], remaining_cases: ['suite::pytest'],
      }],
      remaining_cases: [{file: 'pytest', case: 'suite::pytest', status: 'failed', reason: '断言失败'}],
      exit_codes: [{
        file: 'pytest', exit_code: 1,
        exit_kind: 'assertion_or_test_failure', reason: '断言失败',
      }],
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

test('单 Agent 批次详情按流程阶段展示合并证据与固定门禁', async t => {
  const {batch, owner, rows} = batchAgentFixture()
  const requests = []
  const prSession = {id: 'one', pr_number: 7, status: 'queued', worktree_path: 'D:/old-pr-7', batch: {...batch, current_session_id: 'one'}}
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
  assert.ok(!page.nodes().some(node => node.props?.['aria-label'] === '全选可管理会话'))
  assert.equal(page.nodes().filter(node => node.props?.className?.startsWith('ca-session-main')).length, 1)
  assert.match(text, /改动文件：a\.py/)
  assert.match(text, /冲突文件：b\.py/)
  assert.match(text, /merge commit：merge7/)
  assert.match(text, /提交关系：base-sha ← head7/)
  assert.match(text, /已完成 3 个用例 · 计划 3 · 剩余 1 项/)
  assert.match(text, /退出码 1 · assertion_or_test_failure · 断言失败/)
  assert.match(text, /统一发布/)
  assert.match(text, /固定门禁（验收前最后一步）/)
  assert.match(text, /查看合并与验证证据/)
  assert.match(text, /PR 合并清单（2）/)
  assert.doesNotMatch(text, /PR 处理结果/)
  assert.doesNotMatch(text, /退出记录：\s*暂无/)
  assert.doesNotMatch(text, /undefined/)
  assert.ok(page.button('整批验收通过并统一更新远端'))
  assert.ok(page.button('整批退回'))
})

test('整批验收和整批退回调用批次级接口', async t => {
  const {batch, owner} = batchAgentFixture()
  const calls = []
  const prSession = {id: 'one', pr_number: 7, status: 'queued', batch: {...batch, current_session_id: 'one'}}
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
