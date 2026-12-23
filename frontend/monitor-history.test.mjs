import assert from 'node:assert/strict'
import test from 'node:test'
import {history} from './dist/monitor-history.js'

const iso = ms => new Date(ms).toISOString()
const log = (ms, title, detail = '', kind = 'progress') => ({created: iso(ms), title, detail, kind})
const msg = (ms, role, metadata = {}, content = '') => ({created: iso(ms), role, metadata, content})
const intervals = result => result.spans.map(s => [s.start, s.end, s.tone])

test('并行子任务与旧状态消息按 ID 合并，保留回报和失败原因', () => {
  const status = (ms, task_id, status) => msg(ms, 'system', {event: 'subtask_status', task_id, status})
  const data = {
    context_packet: {tasks: [
      {id: 'b', title: '测试返工', created: iso(4), started: iso(5), status: 'running'},
      {id: 'a', title: '评审', created: iso(1), started: iso(2), finished: iso(7), status: 'failed', error: '超时'},
    ]},
    messages: [status(1, 'a', 'queued'), status(2, 'a', 'running'), status(3, 'c', 'queued')],
    events: [{...log(6, '进度', '正在评审'), task_id: 'a'}],
  }
  const before = structuredClone(data)
  const result = history('main', data, 10)
  assert.deepEqual(data, before)
  assert.deepEqual(intervals(result), [[1,2,'wait'], [2,7,'failed'], [3,10,'wait'], [4,5,'wait'], [5,10,'rework']])
  assert.deepEqual(result.events.map(e => e.time), [1,2,3,4,5,6,7])
  assert.equal(result.events.at(-2).taskId, 'a')
  assert.match(result.events.at(-1).label, /超时/)
  assert.equal(result.spans.at(-1).taskId, 'b')
})

test('主轮次按调用 ID 切出等待，进度消息不中断执行，验收与提交 PR 不算合并', () => {
  const tool = {tool: 'wait_tasks', call_id: 'x'}
  const result = history('main', {
    status: 'waiting', run_started: iso(6), run_finished: iso(14), local_accepted_at: iso(16),
    messages: [
      msg(1, 'user'), msg(4, 'system', {event: 'run_error', error: '失败'}),
      msg(5, 'user'), msg(7, 'assistant', {event: 'agent_message', phase: 'commentary'}, '检查中'),
      msg(8, 'tool', {...tool, event: 'tool_call'}), msg(11, 'tool', {...tool, event: 'tool_result'}),
      msg(13, 'assistant', {event: 'agent_message', delegated_task_ids: []}),
      msg(16, 'system', {event: 'local_accepted'}), msg(18, 'system', {event: 'accepted'}),
    ],
  }, 20)
  assert.deepEqual(intervals(result), [[1,4,'failed'], [6,8,'rework'], [8,11,'wait'], [11,14,'rework'], [14,16,'user']])
  assert.match(result.events.at(-1).label, /PR/)
})

test('运行和等待用户只在对应状态延续至 now', () => {
  const data = {run_started: iso(1), status: 'running'}
  assert.deepEqual(intervals(history('main', data, 20)), [[1,20,'running']])
  assert.deepEqual(intervals(history('main', {...data, status: 'waiting', run_finished: iso(6)}, 20)),
    [[1,6,'done'], [6,20,'user']])
})

test('乱序冲突记录覆盖排队、接管、阻塞、返工、验证、人工验收和合并', () => {
  const result = history('conflict', {
    status: 'merged_cleaned', worktree_deleted: 1, pr_state: 'merged',
    events: [
      log(1, '加入批量冲突处理队列'), log(2, '手动接管仓库锁'), log(3, '已加入执行队列'),
      log(4, '开始执行冲突合并'), log(5, '已识别冲突文件', 'a.js'),
      log(6, 'Agent 执行失败', '异常', 'error'), log(7, '开始执行冲突合并'),
      log(9, '测试计划'), log(10, '运行测试'), log(12, '提交并更新 PR'),
      log(14, '等待人工验收'), log(20, '人工验收通过，PR 已合并'),
    ].reverse(),
    messages: [msg(15, 'system', '{"event":"awaiting_acceptance"}', '冲突已解决')],
  }, 30)
  assert.deepEqual(intervals(result), [[1,3,'wait'], [3,4,'wait'], [4,6,'failed'], [5,14,'blocked'],
    [7,9,'rework'], [9,12,'done'], [12,14,'done'], [14,20,'user'], [20,20,'merged']])
  assert.match(result.events[1].label, /接管/)
  assert.match(result.events.at(-2).label, /冲突已解决/)
})

test('无冲突文件不阻塞，真实冲突和验收消息可独立计时', () => {
  const events = [log(1, '开始执行冲突合并'), log(2, '已识别冲突文件', '无冲突文件')]
  assert.deepEqual(intervals(history('conflict', {status: 'running', events}, 5)), [[1,5,'running']])
  events[1].detail = 'a.js'
  assert.deepEqual(intervals(history('conflict', {status: 'running', events}, 5)), [[1,5,'running'], [2,5,'blocked']])
  const messages = [msg(3, 'system', '{"event":"awaiting_acceptance"}', '等待验收')]
  assert.deepEqual(intervals(history('conflict', {status: 'awaiting_acceptance', messages}, 5)), [[3,5,'user']])
})

test('批次后续 PR 在 ready 状态等待前置合并，首条没有前置依赖', () => {
  const batch = {status: 'ready', events: [log(2, '加入批量冲突处理队列')]}
  const next = history('conflict', {...batch, batch_order: 2}, 9)
  assert.deepEqual(intervals(next), [[2,9,'wait']])
  assert.match(next.spans[0].label, /前置/)
  assert.doesNotMatch(history('conflict', {...batch, batch_order: 1}, 9).spans[0].label, /前置/)
})

test('没有时间依据时忽略无效日期、倒置区间、环境变动和无时间的合并状态', () => {
  for (const kind of ['main', 'conflict']) {
    assert.deepEqual(history(kind, {status: 'merged_cleaned', pr_state: 'merged', updated: iso(8),
      events: [{created: 'bad', title: '失败'}], messages: [{metadata: '{'}]}, 10), {events: [], spans: []})
  }
  assert.deepEqual(history('main', {run_started: iso(5), run_finished: iso(2)}, 10).spans, [])
})
