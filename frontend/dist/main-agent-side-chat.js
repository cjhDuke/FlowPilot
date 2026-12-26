const EMPTY = Object.freeze({
  messages: [],
  draft: '',
  pending: '',
  error: '',
  loaded: false,
  loading: false,
})
const states = new Map()
const listeners = new Set()
const controllers = new Map()

function getState(agentId) {
  return states.get(agentId) || EMPTY
}

export function subscribeSideChats(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function updateState(agentId, patch) {
  const next = {...getState(agentId), ...patch}
  if (next.messages.length || next.draft || next.pending || next.error || next.loaded || next.loading) {
    states.set(agentId, next)
  } else {
    states.delete(agentId)
  }
  for (const listener of listeners) listener()
}

async function loadHistory(agentId, request) {
  const current = getState(agentId)
  if (current.loaded || current.loading) return
  updateState(agentId, {loading: true, error: ''})
  try {
    const data = await request(`/main-agents/${encodeURIComponent(agentId)}/side-chat`)
    const messages = (Array.isArray(data?.messages) ? data.messages : [])
      .filter(item => item && ['user', 'assistant'].includes(item.role) && String(item.content || '').trim())
      .map(item => ({role: item.role, content: String(item.content)}))
    updateState(agentId, {messages, loaded: true, loading: false, error: ''})
  } catch (err) {
    updateState(agentId, {loading: false, error: err?.message || String(err)})
  }
}

async function sendMessage(agentId, content, request) {
  const controller = new AbortController()
  controllers.set(agentId, controller)
  updateState(agentId, {pending: content, error: ''})
  try {
    const {reply} = await request(`/main-agents/${encodeURIComponent(agentId)}/side-chat`, {
      method: 'POST',
      body: JSON.stringify({content}),
      signal: controller.signal,
    })
    if (controller.signal.aborted) return
    const current = getState(agentId)
    updateState(agentId, {
      messages: [
        ...current.messages,
        {role: 'user', content},
        {role: 'assistant', content: String(reply || '')},
      ],
      draft: '',
      pending: '',
      error: '',
    })
  } catch (err) {
    if (!controller.signal.aborted) {
      updateState(agentId, {pending: '', error: err?.message || String(err)})
    }
  } finally {
    if (controllers.get(agentId) === controller) controllers.delete(agentId)
  }
}

function abortSideChat(agentId) {
  const active = controllers.get(agentId)
  if (!active) return
  active.abort()
  controllers.delete(agentId)
  updateState(agentId, {pending: '', loading: false, loaded: false})
}

export function createMainAgentSideChat(React, {Button}, request, AgentReply) {
  const h = React.createElement
  const {useEffect, useRef, useSyncExternalStore} = React

  return function MainAgentSideChat({agent, onClose, panelRef, exiting = false}) {
    const state = useSyncExternalStore(subscribeSideChats, () => getState(agent.id))
    const transcript = useRef(null)
    const available = agent.executor_kind === 'cli'
      && !agent.workspace_released && agent.workspace_exists !== false

    useEffect(() => {
      if (available) loadHistory(agent.id, request)
    }, [agent.id, available])

    useEffect(() => {
      if (transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight
    }, [state.messages, state.pending, state.error, state.loading])

    function close() {
      abortSideChat(agent.id)
      onClose()
    }

    function send(event) {
      event.preventDefault()
      const content = state.draft.trim()
      if (!available || !state.loaded || !content || state.pending || controllers.has(agent.id)) return
      sendMessage(agent.id, content, request)
    }

    const pending = state.pending ? [{role: 'user', content: state.pending}] : []
    return h('aside', {
      ref: panelRef,
      id: 'main-agent-side-chat',
      className: 'ma-side-chat-panel',
      style: exiting ? {pointerEvents: 'none'} : undefined,
      'aria-label': `侧边聊天：${agent.requirement_title || ''}`,
    },
      h('header', {className: 'ma-side-chat-head'},
        h('div', {className: 'ma-side-chat-title'},
          h('strong', null, '侧边聊天'),
          h('span', {title: agent.requirement_title}, agent.requirement_title)),
        h('button', {
          type: 'button',
          className: 'ma-side-chat-close',
          'aria-label': '收起侧边聊天',
          title: '收起侧边聊天',
          onClick: close,
        }, '×')),
      h('p', {className: 'ma-side-chat-note'},
        available
          ? `已继承创建时的主对话上下文；由${agent.executor_name || '当前 CLI'}只读查看工作区，不影响主对话。`
          : '当前主 Agent 未使用可用的 CLI 工作树，无法使用侧边聊天。'),
      h('div', {
        className: 'ma-messages ma-side-chat-transcript',
        role: 'log',
        'aria-label': '侧边聊天记录',
        ref: transcript,
      },
        state.loading && h('p', {role: 'status'}, '正在读取侧边聊天…'),
        !state.loading && state.loaded && !state.messages.length && !state.pending
          && h('div', {className: 'ma-side-chat-empty'},
            h('strong', null, '开始侧边聊天'),
            h('p', null, '这里会保留独立的侧边对话；切到其他主 Agent 会话后再回来仍可继续。')),
        [...state.messages, ...pending].map((message, index) =>
          h('article', {className: `ma-message ma-message-${message.role}`, key: index},
            h('strong', null, message.role === 'user' ? '你' : '主 Agent'),
            message.role === 'assistant'
              ? h(AgentReply, {text: message.content})
              : h('div', {className: 'ma-side-chat-text'}, message.content))),
        state.pending && h('p', {role: 'status'}, '主 Agent 正在回复…'),
        state.error && h('div', {className: 'ma-notice error', role: 'alert'},
          h('span', null, state.error),
          !state.loaded && h('button', {
            type: 'button',
            onClick: () => loadHistory(agent.id, request),
          }, '重试'))),
      h('form', {className: 'ma-composer', onSubmit: send},
        h('textarea', {
          rows: 3,
          value: state.draft,
          maxLength: 12000,
          disabled: !available || !state.loaded || Boolean(state.pending),
          'aria-label': '侧边聊天消息',
          placeholder: '输入问题…（Enter 发送，Shift+Enter 换行）',
          onChange: event => updateState(agent.id, {draft: event.target.value}),
          onKeyDown: event => {
            if (event.key !== 'Enter' || event.shiftKey || event.altKey
              || event.nativeEvent.isComposing || event.keyCode === 229) return
            event.preventDefault()
            event.currentTarget.form?.requestSubmit()
          },
        }),
        h('div', {className: 'ma-composer-actions'},
          h(Button, {
            type: 'submit',
            size: 'sm',
            variant: 'filled',
            disabled: !available || !state.loaded || Boolean(state.pending) || !state.draft.trim(),
          }, state.pending ? '回复中…' : '发送'))))
  }
}
