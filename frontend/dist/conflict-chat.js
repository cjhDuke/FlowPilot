import {createAgentReply} from './agent-reply.js'
import {
  currentSubtaskStatus,
  groupSubagentEvents,
  groupSubtaskStatusMessages,
  subtaskProgressSummary,
  subtaskStatusLabel,
  subtaskTypeLabel,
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

export function conflictLive(session) {
  if (!session || session.archived) return false
  return ['queued', 'running', 'awaiting_acceptance', 'failed', 'paused', 'cancelling']
    .includes(session.status)
    || ['processing', 'waiting_acceptance', 'failed', 'paused']
      .includes(session.batch?.status)
}

export function conflictReviewable(session) {
  const batch = session.batch
  return session.status === 'awaiting_acceptance'
    && !['merged', 'closed'].includes(session.pr_state)
    && (!batch || (batch.merge_mode !== 'auto' && batch.status === 'waiting_acceptance'
      && (!batch.current_session_id || batch.current_session_id === session.id)))
}

export function conflictReviewQueue(sessions) {
  return sessions.filter(session => !session.archived && conflictReviewable(session))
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
    useEffect(() => {
      refresh()
    }, [open, refresh])
    const active = sessions.some(session => conflictRunning(session.status) || session.batch?.status === 'processing')
    const live = sessions.some(conflictLive)
    useEffect(() => {
      if (!live || (!open && !active)) return
      let timer
      let connected = true
      const poll = async () => {
        await refresh()
        if (connected) timer = setTimeout(poll, active ? 1500 : 3000)
      }
      timer = setTimeout(poll, active ? 1500 : 3000)
      return () => { connected = false; clearTimeout(timer) }
    }, [open, active, live, refresh])
    return {sessions, refresh, problem}
  }

  function ReviewNotice({sessions = [], onOpen, hidden = false}) {
    const pending = conflictReviewQueue(sessions)
    const first = pending[0]
    const issue = sessions.find(item => !item.archived && item.batch?.current_session_id === item.id
      && ['paused', 'failed'].includes(item.batch.status))
    const items = []
    if (issue) items.push({
      key: `issue:${issue.id}:${issue.batch?.status || ''}`,
      tone: 'error',
      id: issue.id,
      label: `PR #${issue.pr_number} 批次待处理 · 查看原因`,
    })
    if (first) items.push({
      key: `review:${pending.map(item => `${item.id}:${item.status}`).join('|')}`,
      tone: 'busy',
      id: first.id,
      label: pending.length > 1 ? `${pending.length} 条冲突处理待验收 · 查看结果`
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
    if (event.kind !== 'command') continue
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

const activityKinds = new Set(['command', 'tool_call', 'tool_result', 'file_change', 'error'])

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
    if (activityKinds.has(event.kind)) {
      rows.push({id: 'action-' + event.id, created: event.created, event})
    } else if (event.kind === 'text' && event.detail?.trim() && data.stream !== 'stderr'
        && !data.raw_line && event.title !== 'CLI 输出') {
      if (data.assistant_message_id) {
        const ids = linked.get(data.assistant_message_id) || new Set()
        ids.add(event.id)
        linked.set(data.assistant_message_id, ids)
      }
      rows.push({id: 'text-' + event.id, created: event.created, role: 'assistant',
        content: event.detail, fromEvent: true})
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

export function createConflictChat(React, {Button}) {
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

  return function ConflictChat({
    session, draft, onDraft, onRun, onStop, busy, stopping, blocked, error,
  }) {
    const stream = useRef(null)
    const follow = useRef(true)
    const [expanded, setExpanded] = useState(false)
    const {messages, events} = session
    const readableMessages = normalizedMessages(messages)
    const subtaskGroups = conflictSubtaskGroups(session)
    const recentEvents = expanded ? events : compactConflictEvents(events).slice(-15)
    const pending = session.pending_messages || []
    const last = events.at(-1)
    const waiting = session.status === 'awaiting_acceptance'
    const history = []
    const visible = readableMessages.filter(message => {
      if (message.role !== 'system' || !message.metadata) return true
      const meta = message.metadata
      if (meta.event === 'subtask_status') return false
      if (meta.event !== 'pr_context_injected') return true
      history.push(message)
      return false
    })
    const running = conflictRunning(session.status)
    const live = running && session.live
    const timeline = conflictTimeline(visible, events, live)
    const progress = conflictProgress(session)
    const disabled = busy || stopping || (blocked && !running) || session.pr_state === 'merged'
      || session.status === 'merged_cleaned'
    const canSubmit = !disabled && (!running || Boolean(draft.trim()))
    useEffect(() => {
      if (follow.current) stream.current.scrollTop = stream.current.scrollHeight
    }, [messages.at(-1)?.id, pending.at(-1)?.id, last?.id, session.status, live?.updated])

    return h('section', {className: 'ma-panel ma-chat-panel ca-chat', 'aria-label': '冲突处理对话'},
      h('div', {className: 'ma-panel-head'}, h('strong', null, '冲突处理对话')),
      h('div', {className: 'ma-messages ca-thread', ref: stream, onScroll: event => {
        const el = event.currentTarget
        follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
      }},
      ...timeline.map(message => message.event
        ? h('details', {className: 'ca-action', key: message.id},
          h('summary', null, [timeLabel(message.created), kindLabels[message.event.kind],
            message.event.title, typeof eventData(message.event).command === 'string' && eventData(message.event).command].filter(Boolean).join(' · ')),
          message.event.detail && h('pre', null, eventDetail(message.event)))
        : message.role === 'system' && !eventData({data: message.metadata}).error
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
        : h('div', {className: 'ma-message-body'}, messageBody(message)))),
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
          return h('article', {
            key: 'subtask-' + group.key,
            className: `ma-subtask-event ma-task-${failed ? 'failed' : status}`,
          },
            h('div', {className: 'ma-subtask-event-main'},
              h('span', {className: 'ma-subtask-event-actor'}, '子 Agent'),
              h('strong', {title}, title),
              h('span', {className: 'ma-subtask-type', title: typeLabel}, typeLabel),
              h('span', {className: 'ma-task-status'}, subtaskStatusLabel(status)),
              executor && h('span', {className: 'ma-subtask-event-executor', title: executor}, executor)),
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
      (events.length > 0 || history.length > 0) && h('details', {className: 'ca-fold ca-chat-log'},
        h('summary', null, events.length ? `执行过程 · ${events.length} 条记录` : '系统消息'),
        history.map(item => h('p', {key: item.id}, timeLabel(item.created), ' · ', messageBody(item))),
        (expanded || events.length > recentEvents.length) && h(Button, {type: 'button', size: 'sm',
          onClick: () => setExpanded(value => !value),
        }, expanded ? '仅显示最近 15 条' : '展开全部记录'),
        ...recentEvents.map(event =>
          h('details', {key: event.id, className: 'ca-event'},
            h('summary', null, [timeLabel(event.created), kindLabels[event.kind], event.title]
              .filter(Boolean).join(' · ')),
            event.detail && h('pre', null, eventDetail(event)))))),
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
