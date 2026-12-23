function timestamp(value) {
  if (Number.isFinite(value)) return value
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT/.test(value)) return
  const ms = Date.parse(value)
  if (Number.isFinite(ms)) return ms
}

function metadata(value) {
  if (typeof value !== 'string') return value || {}
  try { return JSON.parse(value) || {} } catch { return {} }
}

function records(rows) {
  return (Array.isArray(rows) ? rows : []).filter(Boolean).map(row => ({
    ...row, time: timestamp(row.created), meta: metadata(row.metadata),
  })).sort((a, b) => (a.time ?? Infinity) - (b.time ?? Infinity))
}

export function history(kind, data, now = Date.now()) {
  const events = [], spans = []
  const event = (time, label, taskId) => {
    if (Number.isFinite(time) && label) events.push({time, label, ...(taskId && {taskId})})
  }
  const span = (start, end, label, tone, taskId) => {
    if (Number.isFinite(start) && Number.isFinite(end) && start <= end)
      spans.push({start, end, label, tone, ...(taskId && {taskId})})
  }
  const messages = records(data?.messages)
  const logs = records(data?.events).filter(row => row.time != null)
  for (const row of logs) {
    const title = row.title || (row.kind === 'error' ? '执行错误' : '进度回报')
    event(row.time, [title, row.detail].filter(Boolean).join(' · '), row.task_id)
  }
  if (kind === 'main' && data) {
    tasks(data, messages, event, span, now)
    mainTurns(data, messages, event, span, now)
  }
  if (kind === 'conflict' && data) conflict(data, logs, messages, event, span, now)
  return {events: events.sort((a, b) => a.time - b.time), spans: spans.sort((a, b) => a.start - b.start)}
}

function tasks(data, messages, event, span, now) {
  // 详情仅保留最近 20 个任务，较早的任务仍有状态消息。
  const byId = new Map()
  for (const {meta, created} of messages) {
    if (meta.event !== 'subtask_status' || !meta.task_id) continue
    const task = byId.get(meta.task_id) || {id: meta.task_id}
    const field = {queued: 'created', running: 'started', failed: 'finished', done: 'finished'}[meta.status]
    if (field) task[field] = created
    byId.set(task.id, Object.assign(task, meta))
  }
  for (const task of data.context_packet?.tasks || []) {
    if (!task?.id) continue
    const prior = byId.get(task.id)
    const merged = {...prior, ...task}
    for (const field of ['created', 'started', 'finished']) {
      if (timestamp(task[field]) == null) merged[field] = prior?.[field]
    }
    byId.set(task.id, merged)
  }
  for (const task of byId.values()) {
    const {id, status, title = ''} = task
    const created = timestamp(task.created), start = timestamp(task.started), end = timestamp(task.finished)
    const failed = status === 'failed'
    const rework = /返工|重试/.test(title)
    const phase = rework ? '子任务返工' : '子 Agent 执行'
    event(created, '派发子任务 · ' + title, id)
    event(start, phase + ' · ' + title, id)
    event(end, (failed ? '子任务失败' : '子任务完成') + ' · ' + (task.error || title), id)
    span(created, start ?? end ?? (status === 'queued' ? now : undefined), '等待执行', 'wait', id)
    span(start, end ?? (status === 'running' ? now : undefined),
      failed ? phase + '失败' : phase, failed ? 'failed' : rework ? 'rework' : end == null ? 'running' : 'done', id)
  }
}

function mainTurns(data, messages, event, span, now) {
  const start = timestamp(data.run_started), finish = timestamp(data.run_finished)
  const accepted = timestamp(data.local_accepted_at)
  const waits = [], calls = new Map(), turns = []
  let request, waiting, retry = false
  function closeWait(time) {
    span(waiting, time, '等待用户', 'user')
    waiting = undefined
  }
  for (const {role, content, meta, time} of messages) {
    if (time == null || meta.event === 'subtask_status') continue
    const type = meta.event
    if (role === 'tool') {
      if (meta.tool === 'wait_tasks' && meta.call_id) {
        if (type === 'tool_call') calls.set(meta.call_id, time)
        if (type === 'tool_result' && calls.has(meta.call_id)) {
          waits.push([calls.get(meta.call_id), time])
          calls.delete(meta.call_id)
        }
      }
      const action = meta.tool || meta.command
      if (action) event(time, (type?.endsWith('_result') ?
        (meta.success === false || Number(meta.exit_code) > 0 ? '执行失败' : '执行结束') : '开始执行') + ' · ' + action)
      continue
    }
    if (role === 'user' && type !== 'steered') {
      closeWait(accepted >= waiting && accepted <= time ? accepted : time)
      request = {start: time, retry: retry || /返工|重试/.test(content)}
      retry = false
    }
    const failed = type === 'run_error'
    const final = role === 'assistant' && (type !== 'agent_message' ||
      meta.phase === 'final_answer' || meta.delegated_task_ids != null)
    if (final || failed || type === 'cancelled') {
      const elapsed = meta.elapsed_ms
      const from = request?.start ?? (Number.isFinite(elapsed) && elapsed >= 0 ? time - elapsed : undefined)
      turns.push({start: from, end: time, failed, retry: request?.retry})
      request = undefined
      retry = failed
      waiting = final ? (time >= start && finish >= time ? finish : time) : undefined
    }
    if (type === 'accepted' || type === 'local_accepted') closeWait(time)
    const prefix = role === 'user' ? '用户指令' : role === 'assistant' ? '主 Agent 回报' : ''
    event(time, [prefix, content || meta.error || ({accepted: 'PR 已提交', local_accepted: '本地验收通过', run_error: '执行失败'})[type]].filter(Boolean).join(' · '), meta.task_id)
  }
  if (accepted != null && !messages.some(m => m.meta.event === 'local_accepted' && m.time === accepted))
    event(accepted, '本地验收通过')

  // run_started/run_finished 是最新一轮的权威边界，避免重复绘制消息推导的轮次。
  const active = data.status === 'running'
  const last = turns.at(-1)
  if (start != null || (active && request)) {
    const from = start ?? request.start
    const same = last && last.end >= from && !request && !active
    if (same) turns.pop()
    const end = finish ?? (active ? now : same ? last.end : undefined)
    const failed = data.status === 'error' || ['failed', 'timeout'].includes(data.run_status) || (same && last.failed)
    turns.push({start: from, end, failed, retry: same ? last.retry : request?.retry ?? retry})
    event(from, '主 Agent 开始执行')
    event(finish, failed ? '主 Agent 执行失败' : data.run_status === 'cancelled' ? '主 Agent 已取消' : '主 Agent 执行结束')
    if (active) for (const time of calls.values()) if (time >= from) waits.push([time, now])
  }
  if (data.status === 'waiting' && finish != null && finish >= (start ?? finish) &&
      !messages.some(m => m.time >= finish && ['accepted', 'local_accepted'].includes(m.meta.event))) waiting = finish
  if (accepted >= waiting) closeWait(accepted)
  else if (data.status === 'waiting' && !['ready', 'done'].includes(data.requirement_status)) closeWait(now)

  for (const turn of turns) {
    let cursor = turn.start
    const label = turn.retry ? '主 Agent 返工' : '主 Agent 执行'
    const tone = turn.failed ? 'failed' : turn.retry ? 'rework' : active && turn === turns.at(-1) ? 'running' : 'done'
    for (const [a, b] of waits) {
      if (!(cursor <= a && b <= turn.end)) continue
      if (cursor < a) span(cursor, a, label, tone)
      span(a, b, '等待前置子任务', 'wait')
      cursor = b
    }
    if (cursor !== turn.end || cursor === turn.start) span(cursor, turn.end, label, tone)
  }
}

function conflict(data, logs, messages, event, span, now) {
  event(timestamp(data.created), '创建冲突会话')
  for (const {time, role, content, meta} of messages) {
    if (content) event(time, (role === 'user' ? '用户指令 · ' : '冲突处理反馈 · ') + content)
    if (meta.event === 'awaiting_acceptance' || meta.event === 'local_completed')
      logs.push({time, title: meta.event === 'awaiting_acceptance' ? '等待人工验收' : '本地处理完成', fallback: true})
  }
  let phase, blocked, retry = false
  function close(end, failed = false, ongoing = false) {
    if (phase) span(phase.start, end, phase.label, failed ? 'failed' :
      phase.tone === 'running' && !ongoing ? 'done' : phase.tone)
    phase = undefined
  }
  function begin(start, label, tone) {
    close(start)
    phase = {start, label, tone}
  }
  for (const {time, title, detail, kind, fallback} of logs.sort((a, b) => a.time - b.time)) {
    if (time == null) continue
    if (title === '加入批量冲突处理队列') {
      const order = Number(detail?.match(/第\s*(\d+)\//)?.[1] ?? data.batch_order)
      begin(time, order > 1 ? '等待前置 PR 合并' : '等待批量处理', 'wait')
    }
    else if (title === '已加入执行队列') begin(time, '等待冲突处理', 'wait')
    else if (title === '开始执行冲突合并') {
      begin(time, retry ? '冲突返工' : '冲突处理', retry ? 'rework' : 'running')
      retry = false
    } else if (title === '已识别冲突文件') {
      if (detail === '无冲突文件') {
        span(blocked, time, '冲突阻塞合并', 'blocked')
        blocked = undefined
      } else if (detail) blocked ??= time
    }
    else if (['测试计划', '运行测试', '对照目标分支'].includes(title)) {
      if (phase?.label !== '集成验证') begin(time, '集成验证', 'running')
    } else if (title === '提交并更新 PR') begin(time, '提交并更新 PR', 'running')
    else if (['等待人工验收', '无需解决冲突', '本地处理完成'].includes(title)) {
      if (fallback && phase?.tone === 'user') continue
      span(blocked, time, '冲突阻塞合并', 'blocked')
      blocked = undefined
      close(time)
      if (title !== '本地处理完成') begin(time, '等待人工验收', 'user')
    } else if (['人工验收通过，PR 已合并', '已核实 PR 合入 main'].includes(title)) {
      close(time)
      span(blocked, time, '冲突阻塞合并', 'blocked')
      blocked = undefined
      span(time, time, '确认合并', 'merged')
    } else if (kind === 'error' && /执行失败|执行中断|检查失败|验收基线失效/.test(title)) {
      close(time, true)
      retry = true
    } else if (title === '已取消执行') close(time)
  }
  const merged = data.pr_state === 'merged' || data.status === 'merged_cleaned'
  if (merged) return
  if (['running', 'queued', 'failed', 'error'].includes(data.status)) span(blocked, now, '冲突阻塞合并', 'blocked')
  const ongoing = phase?.tone === 'user' ? data.status === 'awaiting_acceptance' :
    ['running', 'queued'].includes(data.status) || (data.status === 'ready' && phase?.tone === 'wait')
  if (ongoing) close(now, false, true)
}
