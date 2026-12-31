import {createAgentReply} from './agent-reply.js'
import {
  appendTraceEvents,
  currentSubtaskStatus,
  groupSubagentEvents,
  groupSubtaskStatusMessages,
  subtaskProgressSummary,
  subtaskStatusLabel,
  subtaskTypeLabel,
  traceEventLabel,
  traceEventText,
} from './main-agents.js'
export const conflictRunning = status => status === 'queued' || status === 'running'
const readJson = value => {
  if (typeof value !== 'string') return value || {}
  try { return JSON.parse(value) } catch { return {} }
}
const normalizedMessages = messages => (messages || []).map(message => ({
  ...message,
  metadata: readJson(message.metadata),
}))
const normalizedEvents = events => (events || []).map(event => {
  const data = readJson(event.data)
  return {...event, data, actor: event.actor || data.actor || '', task_id: event.task_id || data.task_id || ''}
})

export function conflictSubtaskGroups(session = {}) {
  const messages = normalizedMessages(session.messages)
  const events = groupSubagentEvents(normalizedEvents(session.events))
  return groupSubtaskStatusMessages(messages).map(group => ({
    ...group,
    status: currentSubtaskStatus(null, [group.latest]),
    events: events.get(group.taskId) || [],
  }))
}

export function conflictProgress(session, now = Date.now()) {
  if (!conflictRunning(session.status)) return ''
  if (session.status === 'queued') return session.waiting_reason || '已进入执行队列'
  const live = session.live
  if (live) {
    const seconds = Math.max(0, Math.floor((now - Date.parse(live.updated)) / 1000))
    return [live.phase, live.activity, live.completed_commands > 0 && `已结束 ${live.completed_commands} 条命令`,
      !live.text && !live.activity && '等待 Agent 返回文字',
      seconds >= 30 && `已 ${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒没有新输出`,
    ].filter(Boolean).join(' · ')
  }
  const tests = session.triage?.tests || []
  const active = tests.filter(test => test.status === 'running' || test.comparison?.status === 'running')
  if (active.length) {
    const finished = tests.filter(test => !['running', 'pending'].includes(test.status)).length
    return `已完成 ${finished}/${tests.length} 项 · ` + active.map(test => {
      const comparing = test.comparison?.status === 'running'
      const run = comparing ? test.comparison : test
      return (comparing ? '对照 main ' : '正在验证 ') + test.file
        + (run.completed_cases ? `（已执行 ${run.completed_cases} 个用例）` : '')
    }).join('、')
  }
  const last = session.events.at(-1)
  return last?.title || '正在处理冲突'
}

export function conflictWatching(batch) {
  return Boolean(batch?.watch_new_prs)
    && ['watching', 'waiting_acceptance', 'failed'].includes(batch.status)
    && (!batch.agent_session_id || !batch.publish_state || batch.publish_state === 'pending')
}

export function conflictLive(session) {
  if (!session || session.archived) return false
  return conflictWatching(session.batch) || ['queued', 'running', 'awaiting_acceptance', 'failed', 'paused', 'cancelling']
    .includes(session.status)
    || ['processing', 'waiting_acceptance', 'failed', 'paused']
      .includes(session.batch?.status)
}

export function conflictReviewable(session) {
  const batch = session.batch
  return !batch?.agent_session_id && session.status === 'awaiting_acceptance'
    && !['merged', 'closed'].includes(session.pr_state)
    && (!batch || (batch.merge_mode !== 'auto' && batch.status === 'waiting_acceptance'
      && (!batch.current_session_id || batch.current_session_id === session.id)))
}

export function conflictReviewQueue(sessions) {
  return sessions.filter(session => !session.archived && conflictReviewable(session))
}

// Members of a single-Agent batch are evidence rows, not independent sessions.
export function conflictBatchRepresentatives(sessions) {
  const groups = new Map()
  const result = []
  for (const session of sessions) {
    const owner = session.batch?.agent_session_id
    if (!owner) { result.push(session); continue }
    if (!groups.has(owner)) {
      groups.set(owner, result.length)
      result.push(session)
    } else if (session.id === owner) {
      result[groups.get(owner)] = session
    }
  }
  return result
}

export function conflictBatchReviewQueue(sessions) {
  return conflictBatchRepresentatives(sessions.filter(session => !session.archived
    && session.batch?.agent_session_id && session.batch.status === 'waiting_acceptance'
    && (!session.batch.publish_state || session.batch.publish_state === 'pending')))
}

export function createConflictFeedback(React, {Button}, request) {
  const {createElement: h, useCallback, useEffect, useRef, useState} = React

  function useConflictSessions(open) {
    const [sessions, setSessions] = useState([])
    const [problem, setProblem] = useState('')
    const issued = useRef(0)
    const refresh = useCallback(async () => {
      const version = ++issued.current
      try {
        const result = await request('/conflict-agents/sessions?include_archived=1')
        if (version === issued.current) {
          setSessions(result.sessions)
          setProblem('')
        }
      } catch (error) {
        if (version === issued.current) setProblem(error.message)
      }
    }, [])
    const remove = useCallback(ids => {
      const drop = new Set((Array.isArray(ids) ? ids : [ids]).filter(Boolean))
      if (!drop.size) return
      issued.current += 1
      setSessions(current => {
        const next = current.filter(session => !drop.has(session.id))
        return next.length === current.length ? current : next
      })
    }, [])
    useEffect(() => {
      refresh()
    }, [open, refresh])
    const active = sessions.some(session => !session.archived
      && (conflictRunning(session.status) || session.batch?.status === 'processing'))
    const watching = sessions.some(session => !session.archived && conflictWatching(session.batch))
    const live = sessions.some(conflictLive)
    useEffect(() => {
      if (!live || (!open && !active && !watching)) return
      let timer
      let connected = true
      const poll = async () => {
        await refresh()
        if (connected) timer = setTimeout(poll, active ? 1500 : 3000)
      }
      timer = setTimeout(poll, active ? 1500 : 3000)
      return () => { connected = false; clearTimeout(timer) }
    }, [open, active, watching, live, refresh])
    return {sessions, refresh, remove, problem}
  }

  function ReviewNotice({sessions = [], onOpen, hidden = false}) {
    const pending = [...conflictBatchReviewQueue(sessions), ...conflictReviewQueue(sessions)]
    const first = pending[0]
    const issue = conflictBatchRepresentatives(sessions.filter(item => !item.archived))
      .find(item => item.batch && (item.batch.agent_session_id || item.batch.current_session_id === item.id)
        && ['paused', 'failed'].includes(item.batch.status))
    const items = []
    if (issue) items.push({
      key: `issue:${issue.id}:${issue.batch?.status || ''}`,
      tone: 'error',
      id: issue.batch.agent_session_id || issue.id,
      label: issue.batch.agent_session_id ? '冲突批次待处理 · 查看原因'
        : `PR #${issue.pr_number} 批次待处理 · 查看原因`,
    })
    if (first) items.push({
      key: `review:${pending.map(item => `${item.id}:${item.status}`).join('|')}`,
      tone: 'busy',
      id: first.batch?.agent_session_id || first.id,
      label: pending.length > 1 ? `${pending.length} 项冲突处理待验收 · 查看结果`
        : first.batch?.agent_session_id ? '冲突批次待整批验收 · 查看结果'
          : first.source_kind === 'local_worktree' ? `本机 ${first.requirement_title} 待验收 · 查看结果`
          : `PR #${first.delivery_pr_number || first.pr_number} 待验收 · 查看结果`,
    })
    const signature = items.map(item => item.key).join('|')
    const [dismissed, setDismissed] = useState(() => new Set())
    useEffect(() => {
      const active = new Set(items.map(item => item.key))
      setDismissed(current => {
        const next = new Set([...current].filter(key => active.has(key)))
        return next.size === current.size ? current : next
      })
    }, [signature])
    const visible = items.filter(item => !dismissed.has(item.key))
    if (hidden || !visible.length) return null
    return h('div', {className: 'fp-conflict-notices'},
      ...visible.map(item => h('div', {
        key: item.key,
        className: `fp-agent-notice ${item.tone}`,
        role: item.tone === 'error' ? 'alert' : 'status',
        'aria-live': item.tone === 'busy' ? 'polite' : undefined,
      },
        h('button', {
          type: 'button',
          className: 'fp-agent-notice-main',
          title: '打开冲突合并 Agent 查看',
          onClick: () => onOpen?.(item.id),
        },
          h('i', {'aria-hidden': true}),
          h('span', null, item.label)),
        h('button', {
          type: 'button',
          className: 'fp-agent-notice-close',
          'aria-label': '关闭提示',
          title: '关闭',
          onClick: () => setDismissed(current => new Set(current).add(item.key)),
        }, '×'))))
  }

  return {useConflictSessions, ReviewNotice}
}

export function compactConflictEvents(events) {
  const started = new Map()
  const paired = new Set()
  for (const event of events) {
    if (!['command', 'command_call', 'command_result'].includes(event.kind)) continue
    const data = eventData(event)
    if (!data?.item_id || !data.command) continue
    const key = JSON.stringify([data.turn_id, data.item_id])
    if (data.phase === 'started') started.set(key, event)
    if (data.phase === 'completed') {
      const start = started.get(key)
      if (start?.detail && event.detail?.startsWith(start.detail)) paired.add(start)
      started.delete(key)
    }
  }
  return events.filter(event => !paired.has(event))
}

function eventData(event) {
  if (typeof event.data !== 'string') return event.data || {}
  try { return JSON.parse(event.data) || {} } catch { return {} }
}

export function conflictTimeline(messages, events, live) {
  const rows = [...messages]
  const linked = new Map()
  const seen = new Set()
  for (const event of compactConflictEvents(events)) {
    if (event.id && seen.has(event.id)) continue
    seen.add(event.id)
    const data = eventData(event)
    if (data.actor === 'sub_agent' || data.subagent) continue
    if (event.kind === 'text' && event.detail?.trim() && data.stream !== 'stderr'
        && !data.raw_line && event.title !== 'CLI 输出') {
      if (data.assistant_message_id) {
        const ids = linked.get(data.assistant_message_id) || new Set()
        ids.add(event.id)
        linked.set(data.assistant_message_id, ids)
      }
      rows.push({id: 'text-' + event.id, created: event.created, role: 'assistant',
        content: event.detail, fromEvent: true})
    } else if (event.kind !== 'text') {
      rows.push({id: 'action-' + event.id, created: event.created, event})
    }
  }
  // SQLite stores UTC timestamps with microseconds. Keep backend order for exact ties.
  rows.sort((a, b) => {
    const diff = Date.parse(a.created) - Date.parse(b.created)
    if (diff || Number.isNaN(diff)) return diff || 0
    return (a.created.match(/\.(\d+)/)?.[1] || '').padEnd(6, '0')
      .localeCompare((b.created.match(/\.(\d+)/)?.[1] || '').padEnd(6, '0'))
  })
  const result = []
  let fragments = []
  for (const row of rows) {
    if (row.fromEvent) fragments.push(row)
    if (row.role === 'assistant' && !row.fromEvent) {
      const meta = eventData({data: row.metadata})
      const ids = meta.stream_event_ids
      if (ids?.length && ids.every(id => linked.get(row.id)?.has(id))) {
        fragments = []
        continue
      }
      const final = (row.content || '').trim()
      const parts = fragments.map(item => item.content.trim())
      const repeated = parts.at(-1) === final || (parts.length > 1
        && parts.join('\n').replace(/\s+/g, ' ') === final.replace(/\s+/g, ' '))
      fragments = []
      if (repeated) continue
    }
    if (row.role === 'user') fragments = []
    result.push(row)
  }
  if (live?.text && !fragments.some(row => row.content.trim() === live.text.trim())) {
    result.push({id: 'live', role: 'assistant', content: live.text, live: true})
  }
  return result
}

export function groupConflictTimeline(rows) {
  const blocks = []
  for (const row of rows) {
    if (!row?.event) {
      blocks.push(row)
      continue
    }
    const previous = blocks.at(-1)
    if (previous?.process) {
      previous.events.push(row.event)
    } else {
      blocks.push({
        id: 'process-' + row.id,
        created: row.created,
        process: true,
        events: [row.event],
      })
    }
  }
  return blocks
}

export function conflictTaskTimeline(events = []) {
  return normalizedEvents(compactConflictEvents(events)).map(event => {
    if (event.kind === 'text') {
      const content = traceEventText(event).trim()
      return content && {
        id: 'child-text-' + (event.id || event.created),
        created: event.created,
        role: 'assistant',
        content,
      }
    }
    return {
      id: 'child-action-' + (event.id || event.created),
      created: event.created,
      event,
    }
  }).filter(Boolean)
}

export function createConflictChat(React, {Button}, request = null) {
  const {createElement: h, useEffect, useRef, useState} = React
  const AgentReply = createAgentReply(React)
  function reply(text) {
    if (!text?.includes('<<<FLOWPILOT_TEST_PLAN>>>')) return h(AgentReply, {text})
    return text.split(/<<<FLOWPILOT_TEST_PLAN>>>([\s\S]*?)(?:<<<END_FLOWPILOT_TEST_PLAN>>>|$)/g)
      .map((part, key) => key % 2
        ? h('details', {key, className: 'ca-plan-json'},
          h('summary', null, '选测清单 · 查看原始 JSON'), h('pre', null, part.trim()))
        : part.trim() && h(AgentReply, {key, text: part.trim()}))
  }
  const timeLabel = value => value && new Date(value).toLocaleTimeString('zh-CN', {hour12: false})
  const kindLabels = {
    tool_call: '工具', tool_result: '结果', command: '命令', file_change: '文件',
    thinking: '思考', error: '错误', result: '结果', text: '输出',
  }

  function eventDetail(event) {
    const data = eventData(event)
    if (data?.stream !== 'stderr' || !data.raw) return event.detail
    if (!data.truncated) return data.raw
    return [data.raw, '…（日志已截断，以下为末尾诊断）', event.detail].join('\n')
  }

  function messageBody(message) {
    if (message.role === 'system' && message.metadata) {
      const meta = typeof message.metadata === 'string' ? JSON.parse(message.metadata) : message.metadata
      if (meta.event === 'pr_context_injected') {
        const context = JSON.parse(message.content)
        return `已载入 PR 上下文 · ${context.head} → ${context.base} · ${context.title}`
      }
    }
    return message.content
  }

  function ConflictTaskTrace({
    sessionId, taskId, initialTask, initialEvents = [], onClose,
  }) {
    const [task, setTask] = useState(initialTask || {id: taskId})
    const [events, setEvents] = useState(Array.isArray(initialEvents) ? initialEvents : [])
    const [problem, setProblem] = useState('')
    const [attempt, setAttempt] = useState(0)
    const [loading, setLoading] = useState(Boolean(request))
    const stream = useRef(null)
    const follow = useRef(true)

    useEffect(() => {
      if (typeof request !== 'function') {
        setLoading(false)
        return
      }
      let active = true
      let timer
      setProblem('')
      setLoading(true)
      async function sync() {
        try {
          const data = await request(
            `/conflict-agents/sessions/${encodeURIComponent(sessionId)}/tasks/${encodeURIComponent(taskId)}`,
            {cache: 'no-store'},
          )
          if (!active) return
          setLoading(false)
          setTask(current => data.task || current)
          setEvents(current => appendTraceEvents(current, Array.isArray(data.events) ? data.events : []))
          if (['queued', 'running'].includes(data.task?.status)) timer = setTimeout(sync, 1200)
        } catch (error) {
          if (!active) return
          setLoading(false)
          setProblem(error?.message || String(error))
        }
      }
      sync()
      return () => {
        active = false
        clearTimeout(timer)
      }
    }, [sessionId, taskId, attempt])

    const status = task.status || initialTask?.status || ''
    const failed = ['failed', 'error', 'timeout'].includes(status)
    const statusTone = failed ? 'failed' : status
    const running = ['queued', 'running'].includes(status)
    const typeLabel = subtaskTypeLabel(task)
    const executor = task.executor_name || task.executor_id
      || initialTask?.executor_name || initialTask?.executor_id || ''
    const rows = conflictTaskTimeline(events)
    const blocks = groupConflictTimeline(rows)
    const last = events.at(-1)
    const resultText = String(task.error || task.result || '').trim()
    const lastText = [...blocks].reverse().find(block => !block.process)?.content?.trim() || ''
    const repeatedResult = resultText && lastText && (
      lastText === resultText || lastText.startsWith(resultText)
    )
    const progressText = last
      ? [traceEventLabel(last), traceEventText(last).replace(/\s+/g, ' ').trim().slice(0, 120)]
        .filter(Boolean).join(' · ')
      : status === 'queued' ? '已接收任务，等待执行' : '已开始处理，等待第一条执行记录'
    const message = (role, title, at, ...children) => h('article', {
      className: 'ma-message ma-message-' + role,
    },
    h('div', {className: 'ma-message-head'},
      h('strong', null, title),
      at && h('time', null, timeLabel(at))),
    ...children)

    useEffect(() => {
      const element = stream.current
      if (follow.current && element) element.scrollTop = element.scrollHeight
    }, [events.length, task.status])

    return h('section', {
      className: `ma-panel ma-chat-panel ca-chat ca-child-chat ma-child-thread ma-task-${statusTone}`,
      'aria-label': '子 Agent 详情',
    },
    h('div', {className: 'ma-panel-head ca-child-head'},
      h(Button, {type: 'button', size: 'sm', className: 'ca-child-back', onClick: onClose},
        '← 返回冲突对话'),
      h('div', {className: 'ca-child-title'},
        h('strong', null, task.title || initialTask?.title || '子 Agent'),
        typeLabel && h('span', {className: 'ma-subtask-type', title: typeLabel}, typeLabel)),
      h('span', {className: 'ma-task-status'}, subtaskStatusLabel(status))),
    h('div', {className: 'ma-child-meta'},
      h('strong', null, '子 Agent'),
      [executor, task.model || task.effective_model,
        task.permission ? (task.permission === 'readonly' ? '只读' : '可修改') : '']
        .filter(Boolean).join(' · ') || '正在读取任务信息'),
    h('div', {
      className: 'ma-messages ca-thread',
      ref: stream,
      onScroll: event => {
        const element = event.currentTarget
        follow.current = element.scrollHeight - element.scrollTop - element.clientHeight < 40
      },
    },
    message('user', '冲突合并 Agent · 派发任务', task.created || initialTask?.created,
      h('div', {className: 'ma-message-body'}, task.instruction || initialTask?.instruction || '未记录任务说明'),
      (task.scope || initialTask?.scope) && h('details', null,
        h('summary', null, '查看任务范围'),
        h('p', null, task.scope || initialTask?.scope))),
    message('assistant', '子 Agent · 执行过程', task.started || task.created || initialTask?.created,
      h('div', {className: 'ca-child-sync', role: 'status', 'aria-live': 'polite'},
        problem ? '同步已暂停'
          : loading && events.length === 0 ? '正在同步执行过程…'
            : running ? `${progressText || '正在处理'} · 自动更新` : subtaskStatusLabel(status)),
      problem && h('div', {className: 'ca-child-problem', role: 'alert'},
        h('span', null, problem),
        h(Button, {type: 'button', size: 'sm', onClick: () => setAttempt(value => value + 1)}, '重试'))),
    !loading && rows.length === 0 && h('p', {className: 'ca-child-empty'},
      status === 'queued' ? '已接收任务，等待执行。'
        : '执行开始后，工具调用、命令和输出会同步显示在这里。'),
    ...blocks.map(block => block.process
      ? h('details', {className: 'ca-process ca-fold ca-child-process', key: block.id},
        h('summary', null, [timeLabel(block.created), `执行过程 · ${block.events.length} 条记录`]
          .filter(Boolean).join(' · ')),
        ...block.events.map(event => h('details', {
          className: 'ca-action', key: 'child-action-' + event.id,
        },
        h('summary', null, [timeLabel(event.created), traceEventLabel(event), event.title]
          .filter(Boolean).join(' · ')),
        traceEventText(event) && h('pre', null, traceEventText(event)))))
      : message('assistant', '子 Agent', block.created,
        h('div', {className: 'ma-message-body'}, reply(block.content)))),
    resultText && !repeatedResult && message('assistant',
      failed ? '子 Agent · 执行失败' : '子 Agent · 返回结果',
      task.finished || task.updated || task.created,
      h('div', {className: 'ma-message-body'}, reply(resultText)))))
  }

  return function ConflictChat({
    session, draft, onDraft, onRun, onStop, busy, stopping, blocked, error,
    title = '冲突处理对话', hint = '',
  }) {
    const stream = useRef(null)
    const follow = useRef(true)
    const [openTask, setOpenTask] = useState(null)
    const [following, setFollowing] = useState(true)
    const {messages, events} = session
    const readableMessages = normalizedMessages(messages)
    const subtaskGroups = conflictSubtaskGroups(session)
    const pending = session.pending_messages || []
    const last = events.at(-1)
    const waiting = session.status === 'awaiting_acceptance'
    const visible = readableMessages.filter(message => message.metadata?.event !== 'subtask_status')
    const running = conflictRunning(session.status)
    const live = running && session.live
    const timeline = conflictTimeline(visible, events, live)
    const timelineBlocks = groupConflictTimeline(timeline)
    const latestProcessId = [...timelineBlocks].reverse().find(block => block.process)?.id || ''
    const progress = conflictProgress(session)
    const disabled = busy || stopping || (blocked && !running) || session.pr_state === 'merged'
      || session.status === 'merged_cleaned'
    const canSubmit = !disabled && (!running || Boolean(draft.trim()))
    const chatHint = hint || (running ? '执行过程实时更新，可滚动查看' : '查看合并、固定门禁与返工过程')
    const syncFollowing = element => {
      const atBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 40
      follow.current = atBottom
      setFollowing(atBottom)
    }
    const scrollToLatest = () => {
      if (!stream.current) return
      stream.current.scrollTop = stream.current.scrollHeight
      follow.current = true
      setFollowing(true)
    }
    useEffect(() => {
      if (follow.current && stream.current) stream.current.scrollTop = stream.current.scrollHeight
    }, [messages.at(-1)?.id, pending.at(-1)?.id, last?.id, session.status, live?.updated])

    if (openTask) {
      return h(ConflictTaskTrace, {
        key: `${session.id}:${openTask.id}`,
        sessionId: session.id,
        taskId: openTask.id,
        initialTask: openTask.task,
        initialEvents: openTask.events,
        onClose: () => setOpenTask(null),
      })
    }

    return h('section', {className: 'ma-panel ma-chat-panel ca-chat', 'aria-label': '冲突处理对话'},
      h('div', {className: 'ma-panel-head'},
        h('div', {className: 'ca-chat-head'},
          h('strong', null, title),
          h('span', null, chatHint))),
      h('div', {
        className: 'ma-messages ca-thread', ref: stream, tabIndex: 0,
        'aria-label': '冲突处理对话与执行过程',
        onScroll: event => syncFollowing(event.currentTarget),
      },
      ...timelineBlocks.map(message => {
        if (message.process) {
          const processTitle = [timeLabel(message.created), `执行过程 · ${message.events.length} 条记录`]
            .filter(Boolean).join(' · ')
          const actions = message.events.map(event => h('details', {
            className: 'ca-action', key: 'action-' + event.id,
          },
            h('summary', null, [timeLabel(event.created), kindLabels[event.kind], event.title,
              typeof eventData(event).command === 'string' && eventData(event).command]
              .filter(Boolean).join(' · ')),
            event.detail && h('pre', null, eventDetail(event))))
          return message.id === latestProcessId
            ? h('section', {className: 'ca-process ca-process-current', key: message.id},
                h('strong', {className: 'ca-process-head'}, processTitle),
                ...actions)
            : h('details', {className: 'ca-process ca-fold', key: message.id},
                h('summary', null, processTitle),
                ...actions)
        }
        return message.role === 'system' && !eventData({data: message.metadata}).error
          ? h('details', {key: message.id, className: 'ca-action'},
            h('summary', null, '系统 · ', timeLabel(message.created), ' ', message.content?.slice(0, 54),
              message.content?.length > 54 && '…'),
            h('pre', null, messageBody(message)))
          : h('article', {
        'aria-live': message.live ? 'polite' : undefined,
        key: message.id, className: 'ma-message ma-message-' + message.role,
      },
      h('div', {className: 'ma-message-head'},
        h('strong', null, message.role === 'user' ? '你'
          : message.live ? '冲突合并 Agent · 处理中'
          : message.role === 'assistant' ? '冲突合并 Agent' : '系统'),
        h('time', null, timeLabel(message.created))),
      message.role === 'assistant'
        ? reply(message.content)
        : h('div', {className: 'ma-message-body'}, messageBody(message)))
      }),
      subtaskGroups.length > 0 && h('div', {className: 'ca-subtasks', 'aria-label': '子 Agent 状态'},
        ...subtaskGroups.map(group => {
          const meta = group.latest?.metadata || {}
          const status = group.status
          const title = meta.title || '子任务'
          const typeLabel = subtaskTypeLabel({task_type: meta.task_type, task_title: meta.task_title})
          const executor = meta.executor_name || meta.executor_id || ''
          const taskEvents = group.events
          const progress = subtaskProgressSummary(status, taskEvents)
          const failed = ['failed', 'error', 'timeout'].includes(status)
          const taskId = meta.task_id || group.taskId
          const taskBody = [
            h('span', {className: 'ma-subtask-event-actor'}, '子 Agent'),
            h('strong', {title}, title),
            h('span', {className: 'ma-subtask-type', title: typeLabel}, typeLabel),
            h('span', {className: 'ma-task-status'}, subtaskStatusLabel(status)),
            executor && h('span', {className: 'ma-subtask-event-executor', title: executor}, executor),
            taskId && h('span', {className: 'ma-trace-link'}, '查看详情 ›'),
          ]
          return h('article', {
            key: 'subtask-' + group.key,
            className: `ma-subtask-event ma-task-${failed ? 'failed' : status}`,
          },
            taskId
              ? h('button', {
                  type: 'button',
                  className: 'ma-subtask-event-main',
                  'aria-label': `查看子 Agent 详情：${title}`,
                  onClick: () => setOpenTask({
                    id: taskId,
                    task: {
                      id: taskId, title, task_type: meta.task_type, task_title: meta.task_title,
                      status, executor_kind: meta.executor_kind, executor_id: meta.executor_id,
                      executor_name: executor, created: group.latest?.created || '',
                    },
                    events: taskEvents,
                  }),
                }, ...taskBody)
              : h('div', {className: 'ma-subtask-event-main'}, ...taskBody),
            progress && h('div', {className: 'ma-subtask-progress', role: 'status', 'aria-live': 'polite'},
              h('span', null, status === 'queued' ? '任务进度' : '实时进度'),
              h('p', {title: progress}, progress)),
            meta.error && h('p', {className: 'ca-subtask-error'}, meta.error))
        })),
      ...pending.map(message => h('article', {
        key: 'pending-' + message.id, className: 'ma-message ma-message-user ca-pending-message',
      },
      h('div', {className: 'ma-message-head'},
        h('strong', null, '你 · 待生效'),
        h('time', null, timeLabel(message.created))),
      h('div', {className: 'ma-message-body'}, message.content))),
      pending.length > 0 && h('p', {className: 'ca-notice', role: 'status'},
        `有 ${pending.length} 条补充消息，将在当前步骤的安全点生效。`),
      ),
      !following && h('div', {className: 'ca-thread-jump'},
        h('button', {type: 'button', onClick: scrollToLatest}, '回到最新 ↓')),
      error && h('p', {className: 'ca-error', role: 'alert'}, error),
      session.pr_state !== 'merged' && session.status !== 'merged_cleaned' &&
      h(waiting ? 'details' : 'div', {className: waiting ? 'ca-fold ca-retry' : 'ca-input'},
      waiting && h('summary', null, '补充说明并重新处理'),
      h('form', {className: 'ma-composer', onSubmit: event => {
        event.preventDefault()
        if (canSubmit) onRun()
      }},
      running && h('div', {className: 'ma-thinking ma-live', role: 'status'},
        h('i', null), h('i', null), h('i', null),
        h('span', null, stopping ? '正在停止执行…'
          : [session.cli_id, session.model, progress].filter(Boolean).join(' · '))),
      h('textarea', {
        rows: 2, value: draft, disabled, 'aria-label': '给冲突合并 Agent 补充说明',
        placeholder: running
          ? '输入运行中补充消息，将在当前步骤安全点生效（Enter 发送，Shift+Enter 换行）'
          : '补充测试命令或合并要求（可选，Enter 发送，Shift+Enter 换行）',
        onChange: event => onDraft(event.target.value),
        onKeyDown: event => {
          if (event.key !== 'Enter' || event.shiftKey || event.altKey
            || event.nativeEvent.isComposing || event.keyCode === 229) return
          event.preventDefault()
          event.currentTarget.form?.requestSubmit()
        },
      }),
      h('div', {className: 'ma-composer-foot'},
        h('span', null),
        h('div', {className: 'ma-composer-actions'},
          running
            ? [
                h(Button, {
                  key: 'send', type: 'submit', variant: 'filled',
                  disabled: !canSubmit,
                }, busy ? '发送中…' : '发送补充消息'),
                onStop && h(Button, {
                  key: 'stop', type: 'button', disabled: stopping, onClick: onStop,
                }, stopping ? '正在停止…' : '停止执行'),
              ]
            : h(Button, {type: 'submit', variant: 'filled', disabled},
                busy ? '正在发送…' : blocked ? '由批次控制'
                  : session.status === 'awaiting_acceptance' ? '重新处理并测试'
                    : session.status === 'failed' || session.status === 'cancelled' ? '重新执行'
                      : '开始解决冲突'))))))
  }
}
