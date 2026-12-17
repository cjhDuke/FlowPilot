let sessionToken = ''

async function ensureToken(force = false) {
  if (sessionToken && !force) return sessionToken
  const response = await fetch('/api/workbench/session', {credentials: 'same-origin'})
  if (!response.ok) throw new Error('无法连接本地代码工作台。')
  const data = await response.json()
  sessionToken = String(data.token || '')
  if (!sessionToken) throw new Error('工作台会话中没有可用令牌。')
  return sessionToken
}

export async function request(path, options = {}, retry = true) {
  const token = await ensureToken(false)
  const headers = new Headers(options.headers || {})
  headers.set('X-Workbench-Token', token)
  if (options.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  const response = await fetch('/api/workbench' + path, {
    credentials: 'same-origin',
    ...options,
    headers,
  })
  if (response.status === 403 && retry) {
    sessionToken = ''
    await ensureToken(true)
    return request(path, options, false)
  }
  let data = null
  try { data = await response.json() } catch {}
  if (!response.ok) {
    const message = data?.detail
    throw new Error(typeof message === 'string' ? message : `请求失败（${response.status}）`)
  }
  return data
}

const STATUS = {
  needs_selection: {label: '待选择执行器', tone: 'setup'},
  waiting: {label: '等待发送', tone: 'ready'},
  queued: {label: '排队中', tone: 'busy'},
  running: {label: '执行中', tone: 'busy'},
  error: {label: '执行失败', tone: 'error'},
  done: {label: '已完成', tone: 'ready'},
  failed: {label: '失败', tone: 'error'},
}

function statusOf(agent) {
  return STATUS[agent?.status] || {label: agent?.status || '未知', tone: 'idle'}
}

function leafName(value) {
  return String(value || '').replace(/[\\/]+$/, '').split(/[\\/]/).filter(Boolean).at(-1) || '未命名'
}

function formatTime(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('zh-CN', {month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'})
}

function executorSummary(agent) {
  if (!agent?.executor_kind) return '尚未选择'
  const kind = agent.executor_kind === 'api' ? 'API' : 'CLI'
  const model = agent.model ? ` · ${agent.model}` : ''
  return `${kind} · ${agent.executor_name || agent.executor_id}${model}`
}

export function createMainAgents(React, glass, Choice) {
  const h = React.createElement
  const {useCallback, useEffect, useMemo, useRef, useState} = React
  const {Button, SegmentedControl} = glass

  function StatusBadge({agent}) {
    const state = statusOf(agent)
    return h('span', {className: `ma-status ma-status-${state.tone}`},
      h('i', null), state.label)
  }

  function AgentListItem({agent, active, onSelect}) {
    return h('button', {
      type: 'button',
      className: `ma-agent-item${active ? ' active' : ''}`,
      onClick: () => onSelect(agent.id),
    },
      h('div', {className: 'ma-agent-item-top'},
        h('span', {className: 'ma-agent-orb'}, h('i', null), h('i', null)),
        h('div', {className: 'ma-agent-item-title'},
          h('strong', null, agent.requirement_title),
          h('small', null, agent.requirement_id.slice(0, 8))),
        h(StatusBadge, {agent})),
      h('p', {className: 'ma-agent-executor'}, executorSummary(agent)),
      h('div', {className: 'ma-agent-meta'},
        h('span', {title: agent.branch}, '⑂ ', agent.branch),
        h('span', {title: agent.worktree_path}, '▱ ', leafName(agent.worktree_path))),
      agent.last_message?.content && h('p', {className: 'ma-agent-preview'},
        agent.last_message.content.replace(/\s+/g, ' ').slice(0, 76)))
  }

  function QuickExecutor({item, active, disabled, busy, onChoose}) {
    const isApi = item.kind === 'api'
    const choose = value => {
      if (disabled || busy) return
      if (active && (!isApi || value === item.currentModel)) return
      onChoose(item, value)
    }
    return h('div', {
      className: `ma-quick-executor${active ? ' active' : ''}${!item.available ? ' unavailable' : ''}`,
    },
      h('button', {
        type: 'button',
        className: 'ma-quick-main',
        disabled: disabled || busy || !item.available || active,
        onClick: () => choose(item.selected_model || item.models?.[0] || ''),
        title: item.reason || item.name,
      },
        h('span', {className: `ma-kind-pill ma-kind-${item.kind}`}, isApi ? 'API' : 'CLI'),
        h('strong', null, item.name),
        h('span', {className: 'ma-quick-state'}, active ? '当前' : item.available ? '选择' : item.reason)),
      isApi
        ? h('div', {className: 'ma-quick-models'},
            (item.models || []).length
              ? item.models.map(model => h('button', {
                  key: model,
                  type: 'button',
                  className: `ma-model-chip${active && item.currentModel === model ? ' selected' : ''}`,
                  disabled: disabled || busy || !item.available,
                  onClick: () => choose(model),
                  title: active && item.currentModel === model ? '当前主 Agent 模型' : `使用 ${model}`,
                }, model))
              : h('span', {className: 'ma-card-hint'}, '未配置模型'))
        : null)
  }

  function RouteMessage({message}) {
    const route = message.metadata?.route || {}
    const selected = route.selected || null
    const fallbacks = route.fallbacks || []
    return h('article', {className: `ma-route-event${selected ? '' : ' empty'}`},
      h('div', {className: 'ma-route-event-head'},
        h('div', null,
          h('span', null, 'ROUTING DECISION'),
          h('strong', null, '本次路由')),
        h('span', {className: 'ma-route-source'},
          route.selection_source === 'explicit' ? '用户指定'
            : route.selection_source === 'preferred' ? '路由首选'
              : route.selection_source === 'fallback' ? '路由备选'
                : route.selection_source === 'score' ? '评分兜底' : '无匹配')),
      h('div', {className: 'ma-route-grid'},
        h('div', null, h('span', null, '任务类型'), h('strong', null, route.task_title || route.task_type || '未指定')),
        h('div', null, h('span', null, '工作方式'), h('strong', null, route.work_method || '—')),
        h('div', null, h('span', null, '选用执行器'), h('strong', null, selected?.name || '没有符合规则的执行器')),
        h('div', null, h('span', null, '来源'), h('strong', null, selected?.source || '—')),
        h('div', {className: 'wide'}, h('span', null, '选择原因'), h('p', null, route.reason || '—')),
        h('div', {className: 'wide'}, h('span', null, '备用执行器'),
          fallbacks.length
            ? h('div', {className: 'ma-route-fallbacks'},
                ...fallbacks.map(item => h('span', {key: `${item.kind}:${item.id}`}, item.name)))
            : h('p', null, '无')),
        (route.skipped || []).length > 0 && h('div', {className: 'wide ma-route-skipped'},
          h('span', null, '未采用'),
          h('p', null, route.skipped.map(item => `${item.name}：${item.reason}`).join('；'))),
        h('div', {className: 'wide'}, h('span', null, '允许范围'), h('p', null, route.allowed_scope || '—')),
        h('div', {className: 'wide'}, h('span', null, '预期产物'), h('p', null, route.expected_output || '—'))),
      h('div', {className: 'ma-route-delegate-warning'},
        h('strong', null, '尚未自动派发'),
        h('span', null, route.delegate_status || '当前会话仍由页面选中的主 Agent 执行器处理。')))
  }

  return function MainAgents({
    initialAgentId = '',
    onOpenAgentRules,
    view: controlledView,
    onViewChange,
    initialView = 'setup',
  } = {}) {
    const [agents, setAgents] = useState([])
    const [selectedId, setSelectedId] = useState('')
    const [detail, setDetail] = useState(null)
    const [executors, setExecutors] = useState({api: [], cli: []})
    const [loading, setLoading] = useState(true)
    const [detailLoading, setDetailLoading] = useState(false)
    const [error, setError] = useState('')
    const [notice, setNotice] = useState('')
    const [draft, setDraft] = useState('')
    const [sending, setSending] = useState(false)
    const [selectionBusy, setSelectionBusy] = useState('')
    const [syncing, setSyncing] = useState(false)
    const [localView, setLocalView] = useState(initialView)
    const view = controlledView || localView
    const changeView = next => {
      if (onViewChange) onViewChange(next)
      else setLocalView(next)
    }
    const selectedRef = useRef('')
    selectedRef.current = selectedId

    const loadExecutors = useCallback(async () => {
      const data = await request('/main-agents/executors')
      setExecutors({
        api: Array.isArray(data?.api) ? data.api : [],
        cli: Array.isArray(data?.cli) ? data.cli : [],
      })
    }, [])

    const loadAgents = useCallback(async (preferredId = '', silent = false) => {
      if (!silent) setLoading(true)
      try {
        const data = await request('/main-agents')
        const items = Array.isArray(data?.items) ? data.items : []
        setAgents(items)
        const wanted = preferredId || selectedRef.current
        if (wanted && items.some(item => item.id === wanted)) {
          if (wanted !== selectedRef.current) setSelectedId(wanted)
        } else if (items.length && (!selectedRef.current || !items.some(item => item.id === selectedRef.current))) {
          setSelectedId(items[0].id)
        } else if (!items.length) {
          setSelectedId('')
          setDetail(null)
        }
        setError('')
      } catch (problem) {
        if (!silent) setError(problem.message || String(problem))
      } finally {
        if (!silent) setLoading(false)
      }
    }, [])

    const loadDetail = useCallback(async (agentId, silent = false) => {
      if (!agentId) return
      if (!silent) setDetailLoading(true)
      try {
        const data = await request('/main-agents/' + encodeURIComponent(agentId))
        if (selectedRef.current === agentId) setDetail(data)
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        if (!silent) setDetailLoading(false)
      }
    }, [])

    useEffect(() => {
      let active = true
      Promise.all([loadExecutors(), loadAgents(initialAgentId)]).catch(problem => {
        if (active) setError(problem.message || String(problem))
      })
      return () => { active = false }
    }, [initialAgentId, loadAgents, loadExecutors])

    useEffect(() => {
      if (!selectedId) return
      loadDetail(selectedId)
      const timer = setInterval(() => loadDetail(selectedId, true), 2500)
      return () => clearInterval(timer)
    }, [selectedId, loadDetail])

    useEffect(() => {
      const timer = setInterval(() => {
        loadAgents('', true)
        loadExecutors().catch(() => {})
      }, 3500)
      return () => clearInterval(timer)
    }, [loadAgents, loadExecutors])

    const activeAgents = useMemo(
      () => agents.filter(agent => ['queued', 'running'].includes(agent.status)).length,
      [agents],
    )

    async function syncRequirements() {
      setSyncing(true)
      setError('')
      try {
        const data = await request('/main-agents/sync', {method: 'POST'})
        const items = Array.isArray(data?.items) ? data.items : []
        const errors = Array.isArray(data?.errors) ? data.errors : []
        setNotice(`已同步 ${items.length} 条已领取需求${errors.length ? `，${errors.length} 条需要处理` : ''}`)
        await loadAgents(items[0]?.id || '')
        if (errors.length) setError(errors.map(item => item.error).join('；'))
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setSyncing(false)
      }
    }

    async function chooseExecutor(item, model) {
      if (!selectedId) return
      const key = `${item.kind}:${item.id}:${model || ''}`
      setSelectionBusy(key)
      setError('')
      try {
        await request(`/main-agents/${selectedId}/executor`, {
          method: 'PUT',
          body: JSON.stringify({kind: item.kind, executor_id: item.id, model: model || ''}),
        })
        setNotice(`主 Agent 已切换为 ${item.kind === 'api' ? 'API' : 'CLI'} · ${item.name}${model ? ` · ${model}` : ''}`)
        await Promise.all([loadDetail(selectedId), loadAgents(selectedId, true)])
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setSelectionBusy('')
      }
    }

    async function sendMessage(event) {
      event.preventDefault()
      const content = draft.trim()
      if (!content || !selectedId || sending) return
      setSending(true)
      setError('')
      try {
        await request(`/main-agents/${selectedId}/messages`, {
          method: 'POST',
          body: JSON.stringify({content}),
        })
        setDraft('')
        setNotice('消息已发给主 Agent，正在后台执行。')
        await Promise.all([loadDetail(selectedId), loadAgents(selectedId, true)])
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setSending(false)
      }
    }

    const selected = detail || agents.find(agent => agent.id === selectedId)
    const busy = ['queued', 'running'].includes(selected?.status)
    const packet = detail?.context_packet || selected?.context_packet || {}
    const requirement = packet.requirement || {}
    const workspace = packet.workspace || {}
    const messages = detail?.messages || []
    const tasks = Array.isArray(packet.tasks) ? packet.tasks : []
    const apiCards = executors.api || []
    const cliCards = executors.cli || []

    return h('section', {className: `ma-page ma-view-${view}`},
      h('aside', {className: 'ma-roster'},
        h('div', {className: 'ma-roster-head'},
          h('div', null,
            h('span', {className: 'ma-eyebrow'}, 'MAIN AGENT'),
            h('h1', null, '主 Agent'),
            h('p', null, `${agents.length} 个会话${activeAgents ? ` · ${activeAgents} 个执行中` : ''}`)),
          h(Button, {
            type: 'button',
            size: 'sm',
            onClick: syncRequirements,
            disabled: syncing,
          }, syncing ? '同步中…' : '同步需求')),
        h('div', {className: 'ma-roster-tip'},
          h('span', null, '①'), ' 领取需求后会绑定分支和 Worktree；选择主 Agent 后即可发送任务。'),
        h('div', {className: 'ma-agent-list'},
          loading
            ? h('div', {className: 'ma-empty'}, '正在读取主 Agent…')
            : agents.length
              ? agents.map(agent => h(AgentListItem, {
                  key: agent.id,
                  agent,
                  active: agent.id === selectedId,
                  onSelect: setSelectedId,
                }))
              : h('div', {className: 'ma-empty'},
                  h('strong', null, '还没有主 Agent'),
                  h('p', null, '到“协作开发 → 需求看板”领取需求，系统会在这里自动创建会话。'),
                  h(Button, {type: 'button', size: 'sm', onClick: syncRequirements}, '同步已领取需求')))),

      h('main', {className: 'ma-workspace'},
        h('div', {className: 'ma-viewbar'},
          h('div', null,
            h('span', {className: 'ma-eyebrow'}, 'MAIN AGENT WORKSPACE'),
            h('strong', null, view === 'conversation' ? '主 Agent 对话' : '主 Agent 配置')),
          h(SegmentedControl, {
            className: 'ma-view-switch',
            size: 'md',
            items: [
              {value: 'setup', label: '配置'},
              {value: 'conversation', label: '主 Agent 对话'},
            ],
            value: view,
            onValueChange: changeView,
            'aria-label': '主 Agent 页面',
          })),
        error && h('div', {className: 'ma-notice error', role: 'alert'},
          h('span', null, error),
          h('button', {type: 'button', onClick: () => setError('')}, '×')),
        notice && h('div', {className: 'ma-notice success', role: 'status'},
          h('span', null, notice),
          h('button', {type: 'button', onClick: () => setNotice('')}, '×')),
        !selected
          ? h('div', {className: 'ma-welcome'},
              h('div', {className: 'ma-welcome-mark'}, 'M'),
              h('h2', null, '一个 Worktree，一个主 Agent'),
              h('p', null, '领取需求后，需求说明、分支和 Worktree 会一起打包。主 Agent 在执行中自行拆解任务，按子任务类型自动派发子 Agent，并整合结果。'),
              h('div', {className: 'ma-flow-steps'},
                h('span', null, '领取需求'), h('i', null, '→'), h('span', null, '选择主 Agent'),
                h('i', null, '→'), h('span', null, '发送任务')))
          : h(React.Fragment, null,
              h('header', {className: 'ma-detail-head'},
                h('div', null,
                  h('span', {className: 'ma-eyebrow'}, `REQUIREMENT ${selected.requirement_id.slice(0, 8).toUpperCase()}`),
                  h('h2', null, selected.requirement_title),
                  h('div', {className: 'ma-binding-row'},
                    h('span', {className: 'ma-binding branch', title: selected.branch}, '分支 ', h('strong', null, selected.branch)),
                    h('span', {className: 'ma-binding path', title: selected.worktree_path}, 'Worktree ', h('strong', null, leafName(selected.worktree_path))),
                    h('span', {className: 'ma-binding commit', title: selected.base_commit}, '基准 ', h('code', null, selected.base_commit.slice(0, 8))))),
                h('div', {className: 'ma-head-state'},
                  h(StatusBadge, {agent: selected}),
                  h('small', null, executorSummary(selected)))),
              detailLoading && !detail && h('div', {className: 'ma-loading'}, '正在加载已打包的上下文…'),

              h('details', {className: 'ma-panel ma-context-panel'},
                h('summary', {className: 'ma-panel-head ma-context-summary'},
                  h('div', null,
                    h('span', {className: 'ma-panel-index'}, '01'),
                    h('h3', null, '上下文包'),
                    h('p', null, '发送第一条消息时自动注入；后续每次执行都会刷新子任务路由、执行器能力、任务进展和工作记忆。')),
                  h('span', {className: 'ma-context-summary-side'},
                    h('span', {className: 'ma-packed'}, '● 自动注入'),
                    h('span', {className: 'ma-context-chevron', 'aria-hidden': true}, '⌄'))),
                h('div', {className: 'ma-context-grid'},
                  h('article', {className: 'ma-context-card'},
                    h('span', null, '需求'),
                    h('strong', null, requirement.title || selected.requirement_title),
                    h('p', null, requirement.detail || '以需求卡片中的说明和验收条件为准。'),
                    h('div', {className: 'ma-context-tags'},
                      h('span', null, requirement.priority || 'medium'),
                      ...(requirement.tags || []).slice(0, 4).map(tag => h('span', {key: tag}, tag)))),
                  h('article', {className: 'ma-context-card'},
                    h('span', null, '工作区'),
                    h('strong', null, leafName(workspace.worktree_path || selected.worktree_path)),
                    h('code', null, workspace.worktree_path || selected.worktree_path),
                    h('p', {className: 'ma-context-branch'}, '分支 ', workspace.branch || selected.branch)),
                  h('article', {className: 'ma-context-card'},
                    h('span', null, '协调边界'),
                    h('strong', null, '主 Agent 拆解、派发并整合结果'),
                    h('p', null, '子任务类型只用于给子 Agent 选执行器，不是给整条需求贴标签；未明确要求时不提交、不推送、不合并。'),
                    h('p', {className: 'ma-context-branch'}, '已注入 ',
                      (packet.available_executors || []).length, ' 个执行器能力')))), 

              h('section', {className: 'ma-panel ma-executor-panel'},
                h('div', {className: 'ma-panel-head'},
                  h('div', null,
                    h('span', {className: 'ma-panel-index'}, '02'),
                    h('h3', null, '为这个会话选择主执行器'),
                    h('p', null, '这里只选择主 Agent 自己使用的模型或 CLI。子 Agent 由主 Agent 在执行中按子任务类型从“任务路由”自动派发，不需要用户预先选择。')),
                  h('div', {className: 'ma-picker-tools'},
                    h('span', {className: 'ma-current-executor'}, executorSummary(selected)),
                    onOpenAgentRules && h(Button, {
                      type: 'button',
                      size: 'sm',
                      onClick: onOpenAgentRules,
                    }, '查看调用规则'))),
                h('div', {className: 'ma-quick-groups'},
                  h('div', {className: 'ma-quick-group'},
                    h('div', {className: 'ma-group-label'},
                      h('span', null, '模型 API'),
                      h('small', null, '推理与判断')),
                    h('div', {className: 'ma-quick-list'},
                      apiCards.length
                        ? apiCards.map(item => h(QuickExecutor, {
                            key: item.id,
                            item: {...item, currentModel: selected.executor_kind === 'api' && selected.executor_id === item.id ? selected.model : ''},
                            active: selected.executor_kind === 'api' && selected.executor_id === item.id,
                            disabled: busy || !!selectionBusy,
                            busy: selectionBusy === `api:${item.id}:${selected.model || ''}`,
                            onChoose: chooseExecutor,
                          }))
                        : h('div', {className: 'ma-card-empty'}, '尚未把 API 加入规则表'))),
                  h('div', {className: 'ma-quick-group'},
                    h('div', {className: 'ma-group-label'},
                      h('span', null, 'Harness CLI'),
                      h('small', null, '在 Worktree 中执行')),
                    h('div', {className: 'ma-quick-list'},
                      cliCards.length
                        ? cliCards.map(item => h(QuickExecutor, {
                            key: item.id,
                            item,
                            active: selected.executor_kind === 'cli' && selected.executor_id === item.id,
                            disabled: busy || !!selectionBusy,
                            busy: selectionBusy === `cli:${item.id}:${item.selected_model || ''}`,
                            onChoose: chooseExecutor,
                          }))
                        : h('div', {className: 'ma-card-empty'}, '尚未把 CLI 加入规则表'))))),

              h('section', {className: 'ma-conversation-entry'},
                h('div', null,
                  h('span', {className: 'ma-panel-index'}, '03'),
                  h('h3', null, '主 Agent 会话'),
                  h('p', null, '左侧会话列表不变，右侧会切换成完整的大对话界面，可查看执行过程并继续发送消息。')),
                h(Button, {
                  type: 'button',
                  variant: 'filled',
                  disabled: !selected.executor_kind,
                  onClick: () => changeView('conversation'),
                }, '进入主 Agent 会话')),

              h('section', {className: 'ma-panel ma-chat-panel'},
                h('div', {className: 'ma-panel-head'},
                  h('div', null,
                    h('span', {className: 'ma-panel-index'}, '03'),
                    h('h3', null, '主 Agent 会话'),
                    h('p', null, '会话不会自动开始；选择执行器后保持等待，只有你发送消息才会调用模型或 CLI。')),
                  h('div', {className: 'ma-chat-panel-tools'},
                    h('span', {className: 'ma-message-count'}, messages.length, ' 条消息'),
                    view === 'conversation'
                      && h(Button, {type: 'button', size: 'sm', onClick: () => changeView('setup')}, '执行器配置'))),
                h('div', {className: 'ma-messages'},
                  !messages.length && h('div', {className: 'ma-ready-card'},
                    h('span', {className: 'ma-ready-icon'}, '✓'),
                    h('div', null,
                      h('strong', null, selected.executor_kind ? '主 Agent 已准备好，等待你发送' : '请先选择这个主 Agent 的执行方式'),
                      h('p', null, selected.executor_kind
                        ? `当前使用 ${executorSummary(selected)}。发送后主 Agent 会在执行中判断是否拆分任务，按子任务类型派发给子 Agent，并跟踪进度、整合结果。`
                        : '可以从上面的模型 API 或 CLI Harness 中选择，不会自动启动任务。'))),
                  messages.map(message => message.metadata?.event === 'route'
                    ? h(RouteMessage, {key: message.id, message})
                    : h('article', {
                        key: message.id,
                        className: `ma-message ma-message-${message.role}`,
                      },
                        h('div', {className: 'ma-message-head'},
                          h('strong', null, message.role === 'user' ? '你' : message.role === 'assistant' ? '主 Agent' : '系统'),
                          h('span', null, formatTime(message.created))),
                        h('div', {className: 'ma-message-body'}, message.content))),
                  busy && h('div', {className: 'ma-thinking'},
                    h('i', null), h('i', null), h('i', null),
                    h('span', null, selected.status === 'queued' ? '已进入执行队列…' : '主 Agent 正在推进，可能正在派发或等待子 Agent…')),
                  tasks.length > 0 && h('section', {className: 'ma-task-board'},
                    h('div', {className: 'ma-task-head'},
                      h('strong', null, '子 Agent 任务'),
                      h('span', null, `${tasks.length} 个 · 由主 Agent 自动派发`)),
                    tasks.map(task => h('article', {key: task.id, className: `ma-task ma-task-${task.status}`},
                      h('div', {className: 'ma-task-row'},
                        h('strong', null, task.title),
                        h('span', {className: 'ma-task-status'}, statusOf(task).label),
                        h('span', {className: 'ma-task-executor'}, task.executor_name || task.executor_id)),
                      (task.result || task.error) && h('details', {className: 'ma-task-detail'},
                        h('summary', null, task.error ? '查看失败原因' : '查看子任务结果'),
                        h('pre', null, task.error || task.result))))),
                ),
                h('form', {className: 'ma-composer', onSubmit: sendMessage},
                  h('textarea', {
                    value: draft,
                    rows: 3,
                    maxLength: 12000,
                    disabled: busy || !selected.executor_kind,
                    onChange: event => setDraft(event.target.value),
                    onKeyDown: event => {
                      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
                        event.currentTarget.form?.requestSubmit()
                      }
                    },
                    placeholder: !selected.executor_kind
                      ? '请先选择 API 模型或 CLI Harness…'
                      : busy
                        ? '主 Agent 正在执行上一条消息…'
                        : '描述你的目标或问题，主 Agent 会自行判断如何推进并按需派发子 Agent…',
                    'aria-label': '给主 Agent 发送消息',
                  }),
                  h('div', {className: 'ma-composer-foot'},
                    h('span', null, 'Ctrl / ⌘ + Enter 发送 · 不自动提交 Git'),
                    h(Button, {
                      type: 'submit',
                      variant: 'filled',
                      disabled: busy || !selected.executor_kind || !draft.trim() || sending,
                    }, sending ? '发送中…' : busy ? '执行中…' : '发送给主 Agent')))))))
  }
}
