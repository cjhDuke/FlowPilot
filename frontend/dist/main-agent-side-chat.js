export function createMainAgentSideChat(React, {Button, Modal, SegmentedControl}, request, AgentReply) {
  const h = React.createElement
  const {useEffect, useRef, useState} = React

  return function MainAgentSideChat({agent, apiReady, onClose}) {
    const [messages, setMessages] = useState([])
    const [draft, setDraft] = useState('')
    const [pending, setPending] = useState('')
    const [error, setError] = useState('')
    const active = useRef(null)
    const transcript = useRef(null)
    const canUseCodex = agent.harness_type === 'codex_app_server'
      && !agent.workspace_released && agent.workspace_exists !== false
    const [executor, setExecutor] = useState(() => canUseCodex && !apiReady ? 'codex' : 'api')
    const available = executor === 'api' || canUseCodex

    useEffect(() => () => active.current?.abort(), [])
    useEffect(() => {
      if (transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight
    }, [messages, pending, error])

    async function send(event) {
      event.preventDefault()
      const content = draft.trim()
      if (!available || !content || active.current) return
      const controller = new AbortController()
      active.current = controller
      setPending(content)
      setError('')
      try {
        const {reply} = await request(`/main-agents/${encodeURIComponent(agent.id)}/side-chat`, {
          method: 'POST',
          body: JSON.stringify({executor, content, history: messages.slice(-40)}),
          signal: controller.signal,
        })
        if (controller.signal.aborted) return
        setMessages([...messages, {role: 'user', content}, {role: 'assistant', content: reply}])
        setDraft('')
      } catch (err) {
        if (!controller.signal.aborted) setError(err.message)
      } finally {
        if (!controller.signal.aborted) {
          active.current = null
          setPending('')
        }
      }
    }

    return h(Modal, {
      open: true,
      title: '侧边聊天',
      className: 'ma-side-chat',
      onOpenChange: open => {
        if (!open) {
          active.current?.abort()
          onClose()
        }
      },
    },
      canUseCodex && h(SegmentedControl, {
        size: 'sm',
        items: [{value: 'api', label: '已选模型 API'}, {value: 'codex', label: 'Codex CLI'}],
        value: executor,
        disabled: Boolean(pending),
        'aria-label': '侧边聊天执行方式',
        onValueChange: value => {
          if (active.current) return
          setExecutor(value)
          setError('')
        },
      }),
      h('p', {className: 'ma-side-chat-note'},
        !available ? '绑定的工作树不可用。' : '临时对话，关闭后清空。'),
      h('div', {className: 'ma-messages ma-side-chat-transcript', role: 'log',
        'aria-label': '侧边聊天记录', ref: transcript},
        [...messages, ...(pending ? [{role: 'user', content: pending}] : [])].map((message, index) =>
          h('article', {className: `ma-message ma-message-${message.role}`, key: index},
            h('strong', null, message.role === 'user' ? '你' : '主 Agent'),
            message.role === 'assistant'
              ? h(AgentReply, {text: message.content})
              : h('div', {className: 'ma-side-chat-text'}, message.content))),
        pending && h('p', {role: 'status'}, '主 Agent 正在回复…'),
        error && h('div', {className: 'ma-notice error', role: 'alert'}, error)),
      h('form', {className: 'ma-composer', onSubmit: send},
        h('textarea', {
          rows: 3,
          value: draft,
          maxLength: 12000,
          disabled: !available || Boolean(pending),
          'aria-label': '侧边聊天消息',
          placeholder: '输入问题…（Enter 发送，Shift+Enter 换行）',
          onChange: event => setDraft(event.target.value),
          onKeyDown: event => {
            if (event.key !== 'Enter' || event.shiftKey || event.altKey
              || event.nativeEvent.isComposing || event.keyCode === 229) return
            event.preventDefault()
            event.currentTarget.form?.requestSubmit()
          },
        }),
        h('div', {className: 'ma-composer-actions'},
          h(Button, {type: 'submit', size: 'sm', variant: 'filled',
            disabled: !available || Boolean(pending) || !draft.trim()}, '发送'))))
  }
}
