import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {
  acceptAgentListResponse,
  beginAgentListRequest,
  canRestoreAgentSelection,
  clampListScroll,
  failedEvents,
  invalidateAgentListRequests,
  mergeAgentList,
  nextSelectionAfterListChange,
  orderMessagesChronologically,
  removeAgentById,
  restoreAgentAt,
  statusOf,
  updateAgentArchived,
} from './dist/main-agents.js'

test('同一次命令失败只统计一次，主子任务交错和重复执行互不干扰', () => {
  const command = {kind: 'command', data: {exit_code: 2}}
  const result = {kind: 'tool_result', data: {name: 'run_command', result: {ok: false, exit_code: 2}}}
  const child = {...command, task_id: 'child'}
  const retry = {...command}
  const failures = failedEvents([command, child, result, {...result, task_id: 'child'}, retry, result])
  assert.deepEqual([...failures], [command, child, retry])
  assert.equal(failedEvents([result]).size, 1)
  assert.equal(failedEvents([command, {...result, turn_message_id: 'next'}]).size, 2)
  assert.equal(failedEvents([{kind: 'error'}, {kind: 'tool_result', data: {result: {ok: false}}}]).size, 2)
})

test('主 Agent 消息按时间稳定排序，命令和输出保持发生顺序', () => {
  const messages = [
    {id: 'late', created: '2026-12-23T10:00:03+00:00'},
    {id: 'tie-a', created: '2026-12-23T10:00:02+00:00'},
    {id: 'first', created: '2026-12-23T10:00:01+00:00'},
    {id: 'tie-b', created: '2026-12-23T10:00:02+00:00'},
  ]
  assert.deepEqual(orderMessagesChronologically(messages).map(item => item.id), [
    'first', 'tie-a', 'tie-b', 'late',
  ])
})

test('会话页不再把执行过程和子 Agent 固定挂在底部', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/main-agents.css', import.meta.url), 'utf8')
  assert.match(source, /groupLogMessages\(orderedMessages, events\)\.map/)
  assert.match(source, /orderMessagesChronologically\(messages\)/)
  assert.match(source, /h\(TimelineEventLog/)
  assert.match(source, /event === 'subtask_status'/)
  assert.match(source, /h\(SubtaskStatusEvent/)
  assert.doesNotMatch(source, /h\(EventSummary/)
  assert.doesNotMatch(source, /className: 'ma-task-board'/)
  assert.doesNotMatch(source, /ma-chat-panel-tools/)
  assert.match(css, /\.ma-subtask-event/)
})

test('Codex 运行中的补充消息提示直接接入当前主对话', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  assert.match(source, /result\.delivery === 'steer'/)
  assert.match(source, /补充消息已提交，将直接接入当前对话/)
  assert.match(source, /selected\?\.harness_type === 'codex_app_server'/)
  assert.match(source, /输入补充消息，将直接接入当前主对话/)
  assert.match(source, /待接入消息/)
})

test('主 Agent 拆分 Commit 与 PR，并按真实差异生成提交和 PR 内容', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  assert.match(source, /commit-preview/)
  assert.match(source, /\/main-agents\/\$\{encodeURIComponent\(selectedId\)\}\/commit/)
  assert.match(source, /main-agents\/\$\{encodeURIComponent\(selectedId\)\}\/accept/)
  assert.match(source, /当前工作树未提交的改动/)
  assert.match(source, /confirm_main_worktree/)
  assert.match(source, /当前为仓库主工作树/)
  assert.match(source, /我已确认只提交本次需求相关改动/)
  assert.match(source, /结合最近对话与当前工作树未提交的改动生成 Commit 标题和说明/)
  assert.match(source, /临时只读分析，不写入原对话/)
  assert.match(source, /结合最近对话与当前分支相对/)
  assert.match(source, /背景、改动内容、兼容性说明与验证结果/)
  assert.match(source, /requirementStateOf\(selected\)/)
  assert.doesNotMatch(source, /验收通过/)
  assert.doesNotMatch(source, /\/submit-pr/)
  assert.doesNotMatch(source, /setAcceptedNotice/)
  assert.doesNotMatch(source, /交付与集成/)
  assert.doesNotMatch(source, /\/delivery/)
  assert.doesNotMatch(source, /\/integration/)
})

test('主 Agent 会话可切换完全访问权限并明确提示风险', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/main-agents.css', import.meta.url), 'utf8')
  assert.match(source, /\/main-agents\/\$\{selectedId\}\/permissions/)
  assert.match(source, /当前会话权限/)
  assert.match(source, /完全访问/)
  assert.match(source, /完全访问将允许主 Agent 读取和修改当前 Worktree 以外的文件/)
  assert.match(source, /permissionModes = selected\?\.execution_modes/)
  assert.match(source, /ma-permission-choice mode-\$\{selected\.execution_mode/)
  assert.match(source, /完全访问可读写 Worktree 外的文件/)
  assert.match(css, /\.ma-composer-settings \.mode-full/)
})

test('主 Agent 页面提供 1–15 全局并发上限调节', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/main-agents.css', import.meta.url), 'utf8')
  assert.match(source, /Array\.from\(\{length: 15\}/)
  assert.match(source, /\/scheduler\/config/)
  assert.match(source, /method: 'PUT'/)
  assert.match(source, /onValueChange: updateConcurrencyLimit/)
  assert.match(source, /调度并发上限/)
  assert.match(source, /最高 15/)
  assert.match(source, /ma-concurrency-control/)
  assert.match(css, /\.ma-concurrency-control/)
})

test('提交 PR 后仍可继续 Commit 并重新打开完整 PR 预览', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  assert.match(source, /selected\.requirement_status !== 'done'/)
  assert.doesNotMatch(source, /!\['ready', 'done'\]\.includes\(selected\.requirement_status\)/)
  assert.match(source, /async function openAcceptance\(\)/)
  assert.match(source, /acceptance-preview/)
  assert.match(source, /generated_by/)
  assert.match(source, /重新读取最近对话与当前分支相对/)
  assert.match(source, /将更新现有 PR/)
})

test('PR 提交后显示待合并，后续新对话完成仍切回等待发送', () => {
  assert.deepEqual(statusOf({status: 'done', requirement_status: 'ready'}), {
    label: '待合并', tone: 'busy',
  })
  assert.deepEqual(statusOf({status: 'done', requirement_status: 'done'}), {
    label: '已完成', tone: 'ready',
  })
  assert.deepEqual(statusOf({status: 'waiting', requirement_status: 'ready'}), {
    label: '等待发送', tone: 'ready',
  })
})

test('主 Agent 标题栏可打开当前工作树，交付文件不再单列资源管理器按钮', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  const header = source.slice(source.indexOf("className:'ma-session-head'"), source.indexOf('selected.can_cleanup'))
  assert.match(header, /selected\.workspace_exists && h\(Button/)
  assert.match(header, /openDeliverable\(\{path: selected\.worktree_path\}, 'reveal'\)/)
  assert.doesNotMatch(source, /ma-deliverable-reveal|onReveal/)
  assert.match(source, /openDeliverable\(deliverableMenu\.item, 'reveal'\)/)
})

test('子任务路由将执行器和模型分开配置，并保留备选模型', () => {
  const source = readFileSync(new URL('./dist/main-agent-rules.js', import.meta.url), 'utf8')
  assert.match(source, /function routeExecutorLabel\(item\)/)
  assert.match(source, /function routeModelOptions\(item\)/)
  assert.match(source, /执行器与模型独立配置；模型不受主 Agent 当前模型限制/)
  assert.match(source, /models:\s*routeModelOptions\(preferredExecutor\)/)
  assert.match(source, /label: '备用模型'/)
  assert.match(source, /reasoning_effort: ref\.reasoning_effort \|\| ''/)
  assert.match(source, /onRemoveFallback\(index\)/)
})

test('会话归档与恢复只修改目标摘要，不夹带详情字段', () => {
  const items = [
    {id: 'a', archived: false, archived_at: '', title: 'A', last_message: {content: 'keep'}},
    {id: 'b', archived: true, archived_at: 'before', title: 'B'},
  ]
  const archived = updateAgentArchived(items, 'a', true, {
    archived_at: '2026-12-24T01:02:03Z',
    updated: '2026-12-24T01:02:03Z',
    messages: [{id: 'must-not-enter-summary'}],
  })
  assert.equal(archived[0].archived, true)
  assert.equal(archived[0].archived_at, '2026-12-24T01:02:03Z')
  assert.equal(archived[0].updated, '2026-12-24T01:02:03Z')
  assert.equal(archived[0].messages, undefined)
  assert.equal(archived[1], items[1])
  const restored = updateAgentArchived(archived, 'a', false)
  assert.equal(restored[0].archived, false)
  assert.equal(restored[0].archived_at, '')
})

test('删除当前会话选择相邻会话，失败按原位置恢复', () => {
  const before = [
    {id: 'a', archived: false},
    {id: 'b', archived: false},
    {id: 'c', archived: false},
  ]
  const after = removeAgentById(before, 'b')
  assert.equal(nextSelectionAfterListChange(before, after, 'b', false), 'c')
  assert.equal(nextSelectionAfterListChange(before, after, 'a', false), 'a')
  const restored = restoreAgentAt(after, 1, before[1])
  assert.deepEqual(restored.map(item => item.id), ['a', 'b', 'c'])
  const lastRemoved = removeAgentById(before, 'c')
  assert.equal(nextSelectionAfterListChange(before, lastRemoved, 'c', false), 'b')
  const only = [{id: 'only', archived: false}]
  assert.equal(nextSelectionAfterListChange(only, [], 'only', false), '')
})

test('归档当前会话后从已归档列表邻选，恢复后保持用户最新选择', () => {
  const before = [
    {id: 'a', archived: true},
    {id: 'b', archived: true},
    {id: 'c', archived: false},
  ]
  const after = updateAgentArchived(before, 'a', false)
  assert.equal(nextSelectionAfterListChange(before, after, 'a', true), 'b')
  const expected = {selectionRevision: 4, tab: true, selectedId: 'b'}
  assert.equal(canRestoreAgentSelection({...expected}, expected), true)
  assert.equal(canRestoreAgentSelection({...expected, selectedId: 'c'}, expected), false)
  assert.equal(canRestoreAgentSelection({...expected, tab: false}, expected), false)
  assert.equal(canRestoreAgentSelection({...expected, selectionRevision: 5}, expected), false)
})

test('静默列表合并保留现有顺序，新增会话追加且不覆盖页面状态', () => {
  const current = [
    {id: 'a', status: 'running', archived: false},
    {id: 'removed', status: 'waiting', archived: false},
  ]
  const incoming = [
    {id: 'new', status: 'waiting', archived: false},
    {id: 'a', status: 'done', archived: false},
  ]
  assert.deepEqual(
    mergeAgentList(current, incoming, true).map(item => [item.id, item.status]),
    [['a', 'done'], ['new', 'waiting']],
  )
})

test('列表旧响应和乱序响应不会覆盖更新后的列表', () => {
  const gate = {revision: 0, issued: 0, applied: 0}
  const oldRequest = beginAgentListRequest(gate)
  invalidateAgentListRequests(gate)
  const freshRequest = beginAgentListRequest(gate)
  assert.equal(acceptAgentListResponse(gate, oldRequest), false)
  assert.equal(acceptAgentListResponse(gate, freshRequest), true)

  const first = beginAgentListRequest(gate)
  const second = beginAgentListRequest(gate)
  assert.equal(acceptAgentListResponse(gate, second), true)
  assert.equal(acceptAgentListResponse(gate, first), false)
})

test('会话操作不再重载完整列表，滚动缓存会限制在有效范围', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  const actions = source.slice(
    source.indexOf('function switchArchiveView'),
    source.indexOf('async function cancelRun'),
  )
  assert.doesNotMatch(actions, /loadAgents\(/)
  assert.match(actions, /updateAgentArchived\(before, agent\.id, nextArchived\)/)
  assert.match(actions, /removeAgentById\(before, agent\.id\)/)
  assert.match(actions, /restoreAgentAt\(agentsRef\.current, index, previous\)/)
  assert.match(actions, /canRestoreAgentSelection\(/)
  assert.match(source, /scrollByTabRef/)
  assert.match(source, /selectedByTabRef/)
  assert.match(source, /pendingAgentActionsRef\.current\.size/)
  assert.equal(clampListScroll(360, 1000, 240), 360)
  assert.equal(clampListScroll(900, 1000, 240), 760)
  assert.equal(clampListScroll(-20, 1000, 240), 0)
})
