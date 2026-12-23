export const conflictRunning = status => status === 'queued' || status === 'running'

export function conflictReviewQueue(sessions) {
  return sessions.filter(session =>
    !session.archived && session.status === 'awaiting_acceptance' && session.pr_state !== 'merged')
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
      if (open) refresh()
    }, [open, refresh])
    const active = sessions.some(session => conflictRunning(session.status))
    useEffect(() => {
      if (!active) return
      let timer
      let live = true
      const poll = async () => {
        await refresh()
        if (live) timer = setTimeout(poll, 1500)
      }
      timer = setTimeout(poll, 1500)
      return () => { live = false; clearTimeout(timer) }
    }, [active, refresh])
    return {sessions, refresh, problem}
  }

  function ReviewNotice({sessions, onOpen}) {
    const pending = conflictReviewQueue(sessions)
    const first = pending[0]
    return h('div', {className: 'ca-review-notice', role: 'status'},
      first && h(Button, {
        type: 'button', variant: 'filled', onClick: () => onOpen(first.id),
      }, pending.length > 1 ? `${pending.length} 条冲突处理待验收 · 查看结果`
        : `PR #${first.delivery_pr_number || first.pr_number} 待验收 · 查看结果`))
  }

  return {useConflictSessions, ReviewNotice}
}

export function createConflictChat(React, {Button}) {
  const {createElement: h, useEffect, useRef, useState} = React
  const timeLabel = value => value && new Date(value).toLocaleTimeString('zh-CN', {hour12: false})
  const kindLabels = {
    tool_call: '工具', tool_result: '结果', command: '命令', file_change: '文件',
    thinking: '思考', error: '错误', result: '结果', text: '输出',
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
    const last = events.at(-1)
    const running = conflictRunning(session.status)
    const disabled = busy || running || blocked || session.pr_state === 'merged'
      || session.status === 'merged_cleaned'
    useEffect(() => {
      if (follow.current) stream.current.scrollTop = stream.current.scrollHeight
    }, [messages.at(-1)?.id, last?.id, session.status])

    return h('section', {className: 'ma-panel ma-chat-panel ca-chat', 'aria-label': '冲突处理对话'},
      h('div', {className: 'ma-panel-head'}, h('strong', null, '冲突处理对话')),
      h('div', {className: 'ma-messages ca-thread', ref: stream, onScroll: event => {
        const el = event.currentTarget
        follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
      }},
      ...messages.map(message => h('article', {
        key: message.id, className: 'ma-message ma-message-' + message.role,
      },
      h('div', {className: 'ma-message-head'},
        h('strong', null, message.role === 'user' ? '你'
          : message.role === 'assistant' ? '冲突合并 Agent' : '系统'),
        h('time', null, timeLabel(message.created))),
      h('div', {className: 'ma-message-body'}, messageBody(message)))),
      events.length > 0 && h('details', {className: 'ca-events ca-chat-log'},
        h('summary', null, `执行过程 · ${events.length} 条记录`),
        events.length > 15 && h(Button, {type: 'button', size: 'sm',
          onClick: () => setExpanded(value => !value),
        }, expanded ? '仅显示最近 15 条' : '展开全部记录'),
        ...(expanded ? events : events.slice(-15)).map(event =>
          h('details', {key: event.id, className: 'ca-event'},
            h('summary', null, [timeLabel(event.created), kindLabels[event.kind], event.title]
              .filter(Boolean).join(' · ')),
            event.detail && h('pre', null, event.detail))))),
      h('form', {className: 'ma-composer', onSubmit: event => {
        event.preventDefault()
        if (!disabled) onRun()
      }},
      running && h('div', {className: 'ma-thinking ma-live', role: 'status'},
        h('i', null), h('i', null), h('i', null),
        h('span', null, stopping ? '正在停止执行…'
          : session.status === 'queued' ? '已进入执行队列'
            : [session.cli_id, session.model, last?.title || '正在处理冲突'].filter(Boolean).join(' · '))),
      h('textarea', {
        rows: 2, value: draft, disabled, 'aria-label': '给冲突合并 Agent 补充说明',
        placeholder: '补充测试命令或合并要求（可选）',
        onChange: event => onDraft(event.target.value),
        onKeyDown: event => {
          if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !event.nativeEvent.isComposing) {
            event.preventDefault()
            event.currentTarget.form?.requestSubmit()
          }
        },
      }),
      error && h('p', {className: 'ca-error', role: 'alert'}, error),
      h('div', {className: 'ma-composer-foot'},
        h('span', null),
        h('div', {className: 'ma-composer-actions'},
          running
            ? h(Button, {type: 'button', disabled: stopping, onClick: onStop}, '停止执行')
            : h(Button, {type: 'submit', variant: 'filled', disabled},
                busy ? '正在发送…' : blocked ? '等待前一条验收并合并'
                  : session.status === 'awaiting_acceptance' ? '重新处理并测试'
                    : session.status === 'failed' || session.status === 'cancelled' ? '重新执行'
                      : '开始解决冲突')))))
  }
}
