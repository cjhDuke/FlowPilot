import {createConflictAgent} from './conflict-agent.js'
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
  cancelled: {label: '已取消', tone: 'idle'},
  timeout: {label: '已超时', tone: 'error'},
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
  return [kind, agent.executor_name || agent.executor_id, agent.model, agent.reasoning_effort ? `思考:${agent.reasoning_effort}` : ''].filter(Boolean).join(' · ')
}

const RUN_STATUS = {
  idle: {label: '未运行', tone: 'idle'},
  queued: {label: '排队中', tone: 'busy'},
  starting: {label: '启动中', tone: 'busy'},
  running: {label: '运行中', tone: 'busy'},
  cancelling: {label: '取消中', tone: 'busy'},
  completed: {label: '已完成', tone: 'ready'},
  cancelled: {label: '已取消', tone: 'idle'},
  timeout: {label: '已超时', tone: 'error'},
  failed: {label: '失败', tone: 'error'},
}

function runStatusOf(agent) {
  return RUN_STATUS[agent?.run_status] || {label: agent?.run_status || '未运行', tone: 'idle'}
}

function harnessLabel(agent) {
  if (agent?.harness_type === 'codex_app_server') return 'Codex App Server 结构化会话'
  if (agent?.harness_type === 'api_tools') return 'API 工具调用'
  if (agent?.harness_type === 'cli_oneshot') return 'CLI 一次性执行'
  return agent?.executor_kind ? '尚未启动' : '尚未选择'
}

function modeLabel(agent) {
  return agent?.execution_mode === 'readonly' ? '只读' : '可在 Worktree 读写'
}

// 同一次 run_command 先记录退出码，再记录工具结果。按轮次和子任务配对，保留两条原始日志。
export function failedEvents(events) {
  const failures = new Set()
  const previous = new Map()
  for (const event of events) {
    const {kind, data} = event
    const key = JSON.stringify([event.turn_message_id, event.task_id, event.actor])
    const prior = previous.get(key)
    previous.set(key, event)
    if (kind === 'tool_result' && data?.name === 'run_command' && prior?.kind === 'command' &&
        failures.has(prior) && prior.data?.exit_code === data.result?.exit_code) continue
    if (kind === 'error' || data?.ok === false || data?.result?.ok === false ||
        (data?.exit_code != null && data.exit_code !== 0)) failures.add(event)
  }
  return failures
}

export function createMainAgents(React, glass, Choice) {
  const ConflictAgent = createConflictAgent(React, glass, Choice, request)
  const h = React.createElement
  const {useCallback, useEffect, useMemo, useRef, useState} = React
  const {Button, SegmentedControl, Modal, Input} = glass

  // 只生成 React 文本和固定标签，不把模型回复作为 HTML 插入页面。
  function inline(text, bold = true) {
    const parts = bold ? text.split(/(\x60[^\x60]+\x60|\*\*.+?\*\*)/g) : text.split(/(\x60[^\x60]+\x60)/g)
    return parts.map((part, i) => {
      if (i % 2 === 0) return part
      if (part.startsWith('`')) return h('code', {key: i}, part.slice(1, -1))
      return h('strong', {key: i}, inline(part.slice(2, -2), false))
    })
  }

  function cells(line) {
    return line.trim().replace(/^\||(?<!\\)\|$/g, '').split(/(?<!\\)\|/)
      .map(cell => cell.trim().replace(/\\\|/g, '|'))
  }

  function AgentReply({text}) {
    const lines = text.split(/\r?\n/)
    const blocks = []
    for (let i = 0; i < lines.length;) {
      const key = i
      const line = lines[i++].trim()
      if (!line) continue
      if (line.startsWith('```')) {
        const start = i
        while (i < lines.length && lines[i].trim() !== '```') i++
        blocks.push(h('pre', {key}, lines.slice(start, i).join('\n')))
        i++
        continue
      }
      if (line.includes('|') && lines[i]?.includes('|')) {
        const header = cells(line)
        const rule = cells(lines[i])
        if (header.length === rule.length && rule.every(value => /^:?-+:?$/.test(value))) {
          i++
          const rows = []
          while (i < lines.length && lines[i].includes('|')) {
            const row = cells(lines[i])
            if (row.length !== header.length) break
            rows.push(h('tr', {key: i++}, row.map((cell, j) => h('td', {key: j}, inline(cell)))))
          }
          blocks.push(h('div', {key, className: 'ma-table-scroll', tabIndex: 0},
            h('table', null,
              h('thead', null, h('tr', null, header.map((cell, j) => h('th', {key: j, scope: 'col'}, inline(cell))))),
              h('tbody', null, rows))))
          continue
        }
      }
      const heading = /^(#{1,6})\s+(.+)$/.exec(line)
      if (heading) {
        blocks.push(h('h' + Math.min(heading[1].length + 2, 6), {key}, inline(heading[2])))
      } else if (/^[-*+]\s+/.test(line)) {
        const items = [line]
        while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) items.push(lines[i++].trim())
        blocks.push(h('ul', {key}, items.map((item, j) => h('li', {key: j}, inline(item.slice(2))))))
      } else {
        blocks.push(h('div', {key}, inline(line)))
      }
    }
    return h('div', {className: 'ma-message-body ma-report'}, blocks)
  }

  function StatusBadge({agent, archived = false}) {
    const state = archived ? {label: '已归档', tone: 'idle'} : statusOf(agent)
    return h('span', {className: `ma-status ma-status-${state.tone}`},
      h('i', null), state.label)
  }

  function AgentListItem({
    agent,
    active,
    archived,
    actionBusy,
    onSelect,
    onArchive,
    onRestore,
    onDelete,
  }) {
    const executing = ['queued', 'running'].includes(agent.status)
    const disabled = executing || Boolean(actionBusy)
    return h('article', {
      className: `ma-agent-item${active ? ' active' : ''}${archived ? ' archived' : ''}`,
      role: 'listitem',
    },
      h('button', {
        type: 'button',
        className: 'ma-agent-open',
        onClick: () => onSelect(agent.id),
        'aria-current': active ? 'true' : undefined,
      },
        h('div', {className: 'ma-agent-item-top'},
          h('span', {className: 'ma-agent-orb'}, h('i', null), h('i', null)),
          h('div', {className: 'ma-agent-item-title'},
            h('strong', null, agent.requirement_title),
            h('small', null, agent.requirement_id.slice(0, 8))),
          h(StatusBadge, {agent, archived})),
        h('p', {className: 'ma-agent-executor'}, executorSummary(agent)),
        h('div', {className: 'ma-agent-meta'},
          h('span', {title: agent.branch}, '⑂ ', agent.branch),
          h('span', {title: agent.worktree_path}, '▱ ', leafName(agent.worktree_path))),
        agent.last_message?.content && h('p', {className: 'ma-agent-preview'},
          agent.last_message.role === 'tool' ? '工具执行记录' :
            agent.last_message.content.replace(/[#*`|]/g, '').replace(/\s+/g, ' ').trim().slice(0, 76))),
      h('div', {className: 'ma-agent-actions'},
        archived
          ? h('button', {
              type: 'button',
              className: 'ma-agent-action',
              disabled,
              title: executing ? '主 Agent 正在执行，暂不能恢复。' : '恢复到会话列表',
              onClick: () => onRestore(agent),
            }, actionBusy === 'restore' ? '恢复中…' : '恢复')
          : h('button', {
              type: 'button',
              className: 'ma-agent-action',
              disabled,
              title: executing ? '主 Agent 正在执行，暂不能归档。' : '移出会话列表，可随时恢复',
              onClick: () => onArchive(agent),
            }, actionBusy === 'archive' ? '归档中…' : '归档'),
        h('button', {
          type: 'button',
          className: 'ma-agent-action danger',
          disabled,
          title: executing ? '主 Agent 正在执行，暂不能删除。' : '永久删除这条会话记录',
          onClick: () => onDelete(agent),
        }, actionBusy === 'delete' ? '删除中…' : '删除')))
  }

  function QuickExecutor({item, active, disabled, busy, onChoose}) {
    const isApi = item.kind === 'api'
    const choose = value => {
      if (disabled || busy) return
      if (active && (!isApi || value === item.currentModel)) return
      onChoose(item, value, item.reasoning_effort || '', false)
    }
    return h('div', {
      className: `ma-quick-executor${active ? ' active' : ''}${!item.available ? ' unavailable' : ''}`,
    },
      h('button', {
        type: 'button',
        className: 'ma-quick-main',
        disabled: disabled || busy || !item.available || active,
        onClick: () => choose(isApi ? (item.selected_model || item.models?.[0] || '') : (item.selected_model || '')),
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
        : h(React.Fragment, null,
            h('div', {className: 'ma-cli-defaults'}, `模型: ${item.selected_model || '跟随默认'} · 思考: ${item.reasoning_effort || '跟随默认'}`),
            active && h(CliSessionOverride, {item, disabled, busy, onChoose})))
  }

  function TaskTrace({agentId, task, messages, close}) {
    const [events, setEvents] = useState([])
    const [snapshot, setSnapshot] = useState(task)
    const [problem, setProblem] = useState('')
    const [attempt, retry] = useState(0)
    const [visible, setVisible] = useState(20)
    useEffect(() => {
      let active = true, cursor = 0, timer
      setEvents([])
      setProblem('')
      async function sync() {
        try {
          const data = await request('/main-agents/' + agentId + '/tasks/' + task.id + '?after_rowid=' + cursor)
          if (!active) return
          setSnapshot(data.task)
          if (data.events.length) {
            cursor = data.events.at(-1).rowid
            setEvents(old => old.concat(data.events))
          }
          if (data.more || ['queued', 'running'].includes(data.task.status)) {
            timer = setTimeout(sync, data.more ? 0 : 2500)
          }
        } catch (error) {
          if (active) setProblem(error.message)
        }
      }
      sync()
      return () => { active = false; clearTimeout(timer) }
    }, [agentId, task.id, attempt])
    const source = messages.find(m => m.id === snapshot.turn_message_id)
    const reply = messages.find(m => m.role === 'assistant' && m.metadata?.delegated_task_ids?.includes(task.id))
    const operation = event => {
      const names = {read_file:'读取文件', search_code:'搜索代码', list_files:'列出目录', run_command:'运行命令', write_file:'写入文件', git_diff:'核对差异'}
      const tool = event.data?.name || event.data?.tool
      if (event.kind === 'command') return event.data?.exit_code == null ? '运行命令' : '运行命令 · 退出码 ' + event.data.exit_code
      if (event.kind === 'progress' && event.title === 'CLI 输出') return '终端输出'
      if (!names[tool]) return event.title
      const target = event.data?.args?.path || event.data?.args?.query
      return [names[tool], target, event.kind === 'tool_result' && (event.data?.result?.ok === false ? '失败' : '返回结果')].filter(Boolean).join(' · ')
    }
    const time = value => value && new Date(value).toLocaleTimeString('zh-CN', {hour12: false})
    const stream = useRef(null)
    const follow = useRef(!task.finished)
    useEffect(() => {
      const el = stream.current
      if (follow.current) el.scrollTop = el.scrollHeight
    }, [events.length, snapshot.status, reply?.id])
    const running = ['running', 'queued'].includes(snapshot.status)
    const last = events.at(-1)
    function progressText(event) {
      if (!event) return snapshot.status === 'queued' ? '已接收任务，等待执行' : '已开始处理，等待第一条操作记录'
      const done = event.kind === 'tool_result'
      if (!done && event.kind !== 'tool_call') return operation(event)
      const call = done ? events.findLast(e => e.kind === 'tool_call') : event
      const args = call?.data?.args || {}
      const tool = event.data?.name || event.data?.tool || call?.data?.name
      const result = event.data?.result
      const path = args.path && args.path !== '.' ? leafName(args.path) : '工作区'
      if (result?.ok === false || event.data?.ok === false || event.detail === 'ok=False') return operation(call || event) + '未成功，展开查看详情'
      if (tool === 'search_code') {
        const target = args.query ? '“' + String(args.query).slice(0, 48) + '”' : '关键词'
        if (done && result?.results) return '已在' + path + '搜索' + target + '，返回 ' + result.results.length + ' 处匹配'
        return (done ? '已在' : '正在') + path + '中搜索' + target
      }
      if (tool === 'read_file') {
        const lines = result?.start_line && result?.end_line ? ' 第 ' + result.start_line + '–' + result.end_line + ' 行' : ''
        return (done ? '已读取 ' : '正在读取 ') + path + lines
      }
      if (tool === 'list_files') return (done ? '已浏览 ' : '正在浏览 ') + path + ' 的目录结构'
      return (done ? '已完成操作 · ' : '正在执行 · ') + operation(call || event)
    }
    const message = (role, title, at, ...content) => h('article', {className: 'ma-message ma-message-' + role},
      h('div', {className: 'ma-message-head'}, h('strong', null, title), h('span', null, formatTime(at))),
      ...content)
    const calls = events.filter(e => e.kind === 'tool_call').length
    const failures = failedEvents(events).size
    const commands = events.filter(e => e.kind === 'command').length
    return h('main', {className: 'ma-workspace ma-child-thread', 'aria-label': '子 Agent 会话'},
      h('header', {className: 'ma-child-header'},
        h(Button, {type: 'button', size: 'sm', onClick: close}, '← 返回主会话'),
        h('h2', null, snapshot.title), h(StatusBadge, {agent: snapshot})),
      h('section', {className: 'ma-panel ma-chat-panel'},
        h('div', {className: 'ma-child-meta'},
          h('strong', null, '子 Agent'),
          [snapshot.executor_name || snapshot.executor_id, snapshot.model,
            snapshot.permission === 'readonly' ? '只读' : '可修改'].filter(Boolean).join(' · ')),
        h('div', {className: 'ma-messages', ref: stream, onScroll: e => {
          const el = e.currentTarget
          follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
        }},
          message('user', '主 Agent · 派发任务', snapshot.created,
            h('div', {className: 'ma-message-body'}, snapshot.instruction),
            snapshot.scope && h('details', null, h('summary', null, '查看任务范围'), h('p', null, snapshot.scope)),
            source && h('details', null, h('summary', null, '查看原始请求'), h('p', null, source.content))),
          message('assistant', '子 Agent · 执行过程', snapshot.started || snapshot.created,
            h('div', {role: 'status', 'aria-live': 'polite'}, problem ? '同步已暂停' :
              running ? progressText(last) : statusOf(snapshot).label,
              events.length > 0 && ' · ' + events.length + ' 条记录',
              !problem && running && ' · 自动更新'),
            problem && h('div', {role: 'alert'}, problem, h(Button, {onClick: () => retry(x => x + 1)}, '重试')),
            events.length > 0 && h('details', {className: 'ma-child-log'},
              h('summary', null, [calls && calls + ' 次工具调用', commands && commands + ' 条命令', failures && failures + ' 条异常'].filter(Boolean).join(' · ') || '操作详情'),
              events.length > visible && h(Button, {size: 'sm', onClick: () => setVisible(n => n + 40)}, '加载更早记录'),
              h('div', {className: 'ma-trace-events'}, events.slice(-visible).map(event =>
                h('details', {key: event.id, className: 'ma-trace-' + event.kind},
                  h('summary', null, h('time', null, time(event.created)), ' ', operation(event)),
                  h('pre', null, [event.title, event.data?.command, event.detail].filter(Boolean).join('\n'))))))),
          snapshot.finished && (snapshot.result || snapshot.error) && message('assistant',
            snapshot.error ? '子 Agent · 执行失败' : '子 Agent · 返回结果', snapshot.finished,
            h(AgentReply, {text: snapshot.error || snapshot.result})),
          reply && message('assistant', '主 Agent · 关联回复', reply.created,
            h('details', null, h('summary', null, '查看主 Agent 回复'), h(AgentReply, {text: reply.content}))))))
  }

  function CliSessionOverride({item, disabled, busy, onChoose}) {
    const [model, setModel] = useState(item.currentModel || '')
    const [effort, setEffort] = useState(item.currentEffort || '')
    useEffect(() => { setModel(item.currentModel || ''); setEffort(item.currentEffort || '') }, [item.currentModel, item.currentEffort])
    const efforts = [{value: '', label: '跟随默认'}, ...(item.reasoning_efforts || []).map(value => ({value, label: value}))]
    return h('div', {className: 'ma-cli-override'},
      h('input', {type: 'text', value: model, placeholder: '留空跟随 CLI / Magpie 默认', onChange: e => setModel(e.target.value)}),
      h('div', {className: 'ma-model-chips'}, ...(item.recommended_models || item.models || []).map(value => h('button', {type: 'button', key: value, onClick: () => setModel(value)}, value))),
      item.supports_reasoning_effort && h(Choice, {items: efforts, value: effort, onValueChange: setEffort}),
      h(Button, {type: 'button', size: 'sm', disabled: disabled || busy, onClick: () => onChoose(item, model.trim(), effort, true)}, '应用配置'))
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

  const actions = {
    read_file: '读取文件', list_files: '浏览目录', search_code: '搜索代码', run_command: '运行命令',
    write_file: '写入文件', apply_patch: '修改文件', delegate_task: '派发子任务',
    wait_tasks: '等待子任务', list_tasks: '查看任务进度', update_context_notes: '更新会话笔记',
  }

  function describeActivity(event) {
    const data = event.data || {}
    const args = data.args || {}
    const tool = data.tool || data.name
    const command = data.command || args.command
    if (command) {
      const script = String(command)
      if (/\b(pytest|vitest|npm test|node --test)\b/i.test(script)) return '运行测试'
      if (/\bgit (status|diff|log)\b/i.test(script)) return '核对 Git 变更'
      if (/\b(rg|Select-String|grep)\b/i.test(script)) return '搜索代码'
      if (/\b(Get-Content|read_text|cat)\b/i.test(script)) return '读取文件'
      if (/\b(Get-ChildItem|ls|dir)\b/i.test(script)) return '浏览目录'
      return '运行终端命令'
    }
    const target = args.title || args.path || args.query
    const label = actions[tool] || (tool ? '调用工具' : event.title)
    return [label, target && String(target).slice(0, 64)].filter(Boolean).join(' · ')
  }

  function EventSummary({events}) {
    const [open, setOpen] = useState(false)
    const count = kind => events.filter(e => e.kind === kind).length
    const failures = failedEvents(events)
    const failed = e => failures.has(e)
    const errors = failures.size
    return h('details', {className: 'ma-terminal-log ma-run-log', onToggle: e => setOpen(e.currentTarget.open)},
      h('summary', null,
        h('strong', null, '执行过程'),
        h('span', null, '最近 ', events.length, ' 条'),
        count('tool_call') > 0 && h('span', null, count('tool_call'), ' 次工具调用'),
        count('command') > 0 && h('span', null, count('command'), ' 条命令'),
        errors > 0 && h('span', {className: 'ma-terminal-failure'}, errors, ' 条异常')),
      open && h('div', {className: 'ma-event-list'}, events.slice().reverse().map(ev =>
        h('details', {key: ev.id, className: 'ma-event-detail'},
          h('summary', null, failed(ev) && h('span', {className: 'ma-terminal-failure'}, '异常 · '),
            formatTime(ev.created), ev.actor === 'sub_agent' ? ' · 子 Agent · ' : ' · 主 Agent · ',
            describeActivity(ev), ev.kind === 'tool_result' ? ' · 结果' : ''),
          h('pre', null, [ev.title, ev.detail, ev.data?.command].filter(Boolean).join('\n'))))))
  }

  function IntegrationReport({report}) {
    const {initial, remaining, changes, test} = report
    const {passed, total} = test?.tests || {}
    const rate = total ? Math.floor(passed / total * 1000) / 10 : null
    const status = report.error ? '未能读取 Git 状态'
      : remaining.length ? '仍有 ' + remaining.length + ' 个冲突文件'
        : initial ? '已解决 ' + initial + ' 个冲突文件' : '无未合并文件'
    return h('section', {className: 'ma-integration', 'aria-label': '集成检查'},
      h('div', {className: 'ma-integration-head'},
        h('strong', null, '集成检查'),
        h('span', {className: report.error || remaining.length ? 'is-warning' : 'is-clear'}, status)),
      report.error && h('p', {className: 'is-warning'}, report.error),
      remaining?.length > 0 && h('p', null, remaining.join('、')),
      h('div', {className: 'ma-test-meter'},
        h('span', null, '最近一次测试'),
        rate === null ? h('span', null, '没有可统计的测试结果')
          : h(React.Fragment, null,
            h('div', {className: 'ma-pass-track', role: 'progressbar', 'aria-label': '测试通过率',
              'aria-valuenow': passed, 'aria-valuemax': total, 'aria-valuetext': rate + '%'},
              h('span', {style: {width: (100 * passed / total) + '%'}})),
            h('strong', null, passed, ' / ', total, ' 通过 · ', rate, '%'))),
      test && h('code', {className: test.exit_code ? 'is-warning' : ''},
        test.command, ' · 退出码 ', test.exit_code),
      changes.length > 0 && h('details', {className: 'ma-terminal-log ma-integration-diff'},
        h('summary', null, '查看冲突处理前后对比', initial > changes.length && '（仅展示前 10 个文件）'),
        changes.map(change => h('div', {key: change.path},
          h('strong', null, change.path),
          change.diff ? h('pre', null, change.diff.split('\n').map((line, i) =>
            h('span', {key: i, className: line.startsWith('+') ? 'added' : line.startsWith('-') ? 'removed' : ''}, line, '\n')))
            : h('p', null, change.error || '文件内容未变化'),
          change.truncated && h('p', null, '差异过长，仅展示前 6000 个字符。')))))
  }

  function groupLogMessages(messages) {
    const rows = []
    let reportRow
    for (const message of messages) {
      if (message.role === 'user') {
        if (reportRow) rows.push(reportRow)
        reportRow = message.metadata?.report && {id: message.id + '-report', report: message.metadata.report}
      }
      const {event, tool} = message.metadata || {}
      const label = {
        command_call: '终端记录',
        command_result: '终端记录',
        tool_call: '协作工具',
        tool_result: '协作工具',
        file_change: '文件修改',
        subtask_summary: '子任务汇总',
        subtask_status: '子任务动态',
      }[event]
      if (!label && message.role !== 'tool') {
        rows.push(message)
        continue
      }
      const title = event === 'command_call' ? describeActivity({data: message.metadata})
        : event === 'command_result' && rows.at(-1)?.entries?.at(-1)?.metadata?.event === 'command_call'
          ? rows.at(-1).logTitle : actions[tool] || label || '工具记录'
      const last = rows.at(-1)
      if (last?.logTitle === title) last.entries.push(message)
      else rows.push({id: message.id, logTitle: title, entries: [message]})
    }
    if (reportRow) rows.push(reportRow)
    return rows
  }

  function ActivityLog({title, entries}) {
    const [expanded, setExpanded] = useState(false)
    const failures = entries.filter(({metadata = {}}) =>
      metadata.status === 'failed' || metadata.success === false ||
      (metadata.exit_code != null && metadata.exit_code !== 0)
    ).length
    return h('details', {
      className: 'ma-terminal-log',
      onToggle: event => setExpanded(event.currentTarget.open),
    },
      h('summary', null,
        h('strong', null, title),
        h('span', null, entries.length, ' 条'),
        failures > 0 && h('span', {className: 'ma-terminal-failure'}, failures, ' 条异常'),
        h('time', null, formatTime(entries.at(-1).created))),
      expanded && entries.map(message => h(ToolEventMessage, {key: message.id, message})))
  }

  function ToolEventMessage({message}) {
    const meta = message.metadata || {}
    const event = meta.event || ''
    const format = value => {
      if (typeof value === 'string') return value
      try { return JSON.stringify(value ?? {}, null, 2) } catch { return String(value ?? '') }
    }
    const eventLabel = {
      tool_call: '协作工具调用',
      tool_result: '协作工具结果',
      command_call: 'Codex 终端调用',
      command_result: 'Codex 终端结果',
      file_change: 'Codex 文件修改',
      subtask_status: '子任务状态',
      subtask_summary: '子任务汇总',
      cancelled: '执行已取消',
      run_error: '执行失败',
    }[event] || '执行事件'
    const tone = event === 'run_error' || meta.success === false || meta.status === 'failed'
      ? ' error'
      : event === 'cancelled' ? ' muted'
        : event === 'subtask_status' ? ` task-${meta.status || 'queued'}` : ''
    let detail = ''
    if (event === 'tool_call') {
      detail = format(meta.arguments || {})
    } else if (event === 'tool_result') {
      detail = format(meta.result ?? message.content)
    } else if (event === 'command_call') {
      detail = meta.command || message.content
    } else if (event === 'command_result') {
      detail = [
        meta.command ? `$ ${meta.command}` : '',
        meta.exit_code == null ? '' : `exit code: ${meta.exit_code}`,
        message.content || '',
      ].filter(Boolean).join('\n')
    } else if (event === 'file_change') {
      detail = format(meta.changes || [])
    } else if (event === 'subtask_status') {
      const subtaskState = {
        queued: '等待执行',
        running: '正在执行',
        done: '已完成',
        failed: '执行失败',
      }[meta.status] || meta.status || '状态更新'
      detail = [
        meta.title || meta.task_id || '',
        subtaskState,
        meta.executor_name || meta.executor_id || '',
      ].filter(Boolean).join(' · ')
    } else if (event === 'subtask_summary') {
      detail = format((meta.tasks || []).map(task => ({
        task_id: task.task_id,
        title: task.title,
        status: task.status,
        executor: task.executor,
        result: task.result,
        error: task.error,
      })))
    } else {
      detail = message.content
    }
    return h('article', {className: `ma-tool-event${tone}`},
      h('div', {className: 'ma-tool-event-head'},
        h('strong', null,
          meta.tool ? `${eventLabel} · ${meta.tool}` : eventLabel),
        h('span', null, formatTime(message.created))),
      h('pre', null, detail || message.content || '（无内容）'))
  }

  function DeliveryPanel({agent, close, prepare}) {
    const [summary, setSummary] = useState('')
    const [tests, setTests] = useState('')
    const [integration, setIntegration] = useState(null)
    const [picks, setPicks] = useState([])
    const [pending, setPending] = useState(false)
    const [problem, setProblem] = useState('')
    const [created, setCreated] = useState(null)
    const [batch, setBatch] = useState(null)
    const url = '/main-agents/' + agent.id
    async function run(action) {
      setProblem('')
      setPending(true)
      try { await action() } catch (err) { setProblem(err.message) }
      finally { setPending(false) }
    }
    function publish() {
      run(async () => setCreated(await request(url + '/delivery', {
        method: 'POST', body: JSON.stringify({branch: agent.branch, summary, tests}),
      })))
    }
    function refresh() {
      run(async () => {
        setPicks([])
        setIntegration(await request(url + '/integration'))
      })
    }
    function stage() {
      run(async () => setBatch(await request(url + '/integration', {
        method: 'POST', body: JSON.stringify({branch: agent.branch, pulls: picks}),
      })))
    }
    return h(glass.Modal, {open: true, className: 'fp-dialog ma-delivery',
      title: integration ? '集成工作台' : '交付需求',
      onOpenChange: open => { if (!open && !pending) close() },
      footer: h(React.Fragment, null,
        h(Button, {size: 'sm', disabled: pending, onClick: close}, '关闭'),
        batch ? h(Button, {onClick: () => prepare(batch.prompt)}, '交给集成 Agent · 预览任务')
          : integration ? h(Button, {disabled: pending || !picks.length || !agent.executor_kind || agent.execution_mode !== 'code',
              onClick: stage}, pending ? '处理中…' : '确认试合并到当前工作树')
          : !created && h(Button, {onClick: publish, disabled: pending || !summary.trim() || !tests.trim()},
              pending ? '处理中…' : '验收并推送创建 PR'))},
      h('div', {className: 'ma-delivery-body'},
        h('strong', null, agent.requirement_title),
        h('code', null, agent.branch, ' · ', agent.worktree_path),
        problem && h('div', {role: 'alert', className: 'ma-notice error'}, problem),
        batch ? h(React.Fragment, null,
          ...batch.results.map(r => h('div', {key: r.number}, h('strong', null, '#' + r.number + ' · ' + r.status),
            h('p', null, r.conflicts.join('、') || r.error))),
          batch.results.length < picks.length && h('p', null, '已暂停，剩余 PR 尚未应用。'),
          h('p', null, '结果留在当前工作树。下一步只填入草稿，核对后发送，交给此会话处理冲突并运行测试。'))
        : integration ? h(React.Fragment, null,
          h('div', null, h(Button, {size: 'sm', disabled: pending, onClick: () => setIntegration(null)}, '返回交付'),
            h(Button, {size: 'sm', disabled: pending, onClick: refresh}, '刷新 PR')),
          h('p', null, integration.repo, ' → main · 仅在干净、与最新 main 一致的独立集成分支上操作。按勾选顺序应用变更并暂存，遇冲突暂停，不提交、不推送。请核对 PR 来源与内容。'),
          (!agent.executor_kind || agent.execution_mode !== 'code') && h('p', null, '试合并需要先配置可读写的主执行器。'),
          !integration.pulls.length && h('p', null, '暂无目标为 main 的开放 PR。'),
          ...integration.pulls.map(pr => {
            const pos = picks.findIndex(p => p.number === pr.number)
            const blocked = pr.draft ? '草稿' : !pr.body.trim() ? '缺少描述' : pr.head.ref === agent.branch ? '当前分支' : ''
            return h('article', {key: pr.number},
              h('label', null, h('input', {type: 'checkbox', checked: pos >= 0, disabled: pending || !!blocked,
                onChange: () => setPicks(pos < 0 ? [...picks, {number: pr.number, sha: pr.head.sha}] : picks.filter(p => p.number !== pr.number))}),
                pos >= 0 && (pos + 1) + '. ', '#' + pr.number + ' ' + pr.title, blocked && ' · ' + blocked),
              h('details', null, h('summary', null, pr.head.label, ' · ', pr.head.sha.slice(0,8)), h('p', null, pr.body)))
          }))
        : created ? h('p', null, '已转入待合并，已创建 PR #', created.number, ' · ', created.html_url)
        : h(React.Fragment, null,
          h('p', null, '验收通过后，将已提交的分支推送至 GitHub，自动关联本需求并向 main 创建 PR。功能分支无需提前合并 main。'),
          h('label', null, '完成内容', h('textarea', {value: summary, disabled: pending, onChange: e => setSummary(e.target.value), placeholder: '说明实现了哪些需求、修改范围和限制'})),
          h('label', null, '验证情况', h('textarea', {value: tests, disabled: pending, onChange: e => setTests(e.target.value), placeholder: '实际测试命令、结果和未验证项'})),
          h(Button, {size: 'sm', disabled: pending, onClick: refresh}, '我是集成人 · 查看待集成 PR'))))
  }

  return function MainAgents({
    initialAgentId = '',
    initialTab = 'main', onTabChange, conflictRequirementId = '', onConsumedConflictRequirement, onOpenKanban,
    onOpenAgentRules,
    view: controlledView,
    onViewChange,
    initialView = 'setup',
  } = {}) {
    const [deliveryId, setDeliveryId] = useState('')
    const [agents, setAgents] = useState([])
    const [tab, setTab] = useState(initialTab)
    useEffect(() => { setTab(initialTab) }, [initialTab])
    useEffect(() => { if (conflictRequirementId) { setTab('conflict'); onTabChange?.('conflict') } }, [conflictRequirementId])
    const [selectedId, setSelectedId] = useState('')
    const [detail, setDetail] = useState(null)
    const [executors, setExecutors] = useState({api: [], cli: []})
    const [loading, setLoading] = useState(true)
    const [detailLoading, setDetailLoading] = useState(false)
    const [error, setError] = useState('')
    const [traceId, setTraceId] = useState('')
    const board = useRef(null)
    const [showTasks, setShowTasks] = useState(false)
    const [notice, setNotice] = useState('')
    const [drafts, setDrafts] = useState({})
    const draft = drafts[selectedId]?.text || ''
    const setDraft = (text, integration = drafts[selectedId]?.integration) => setDrafts(items => ({
      ...items, [selectedId]: {text, integration: !!text && integration},
    }))
    const [sending, setSending] = useState(false)
    const [cancelling, setCancelling] = useState(false)
    const [selectionBusy, setSelectionBusy] = useState('')
    const [syncing, setSyncing] = useState(false)
    const conversation = useRef(null)
    const follow = useRef(true)
    const [cleanup, setCleanup] = useState(null)
    const [cleaning, setCleaning] = useState(false)
    const [rebindOpen, setRebindOpen] = useState(false)
    const [rebindLoading, setRebindLoading] = useState(false)
    const [rebindData, setRebindData] = useState(null)
    const [rebindPath, setRebindPath] = useState('')
    const [rebindBusy, setRebindBusy] = useState(false)
    const [deleteBusy, setDeleteBusy] = useState(false)
    const [acceptPreviewBusy, setAcceptPreviewBusy] = useState(false)
    const [acceptBusy, setAcceptBusy] = useState(false)
    const [acceptOpen, setAcceptOpen] = useState(false)
    const [acceptPreview, setAcceptPreview] = useState(null)
    const [acceptForm, setAcceptForm] = useState({create_pr:true,pr_number:'',pr_url:'',pr_title:'',pr_body:'',pr_head:'',pr_base:'main'})
    const [acceptedNotice, setAcceptedNotice] = useState(false)
    const [showArchived, setShowArchived] = useState(false)
    const [agentAction, setAgentAction] = useState('')
    const [localView, setLocalView] = useState(initialView)
    const view = controlledView || localView
    const changeView = next => {
      if (onViewChange) onViewChange(next)
      else setLocalView(next)
    }
    const selectedRef = useRef('')
    selectedRef.current = selectedId
    const showArchivedRef = useRef(false)
    showArchivedRef.current = showArchived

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
        const data = await request('/main-agents?view=all')
        const items = Array.isArray(data?.items) ? data.items : []
        setAgents(items)
        if (preferredId && items.some(item => item.id === preferredId && item.archived) && !showArchivedRef.current) {
          showArchivedRef.current = true
          setShowArchived(true)
        }
        const visible = items.filter(item => showArchivedRef.current ? item.archived : !item.archived)
        const wanted = preferredId || selectedRef.current
        if (wanted && visible.some(item => item.id === wanted)) {
          if (wanted !== selectedRef.current) setSelectedId(wanted)
        } else if (visible.length) {
          setSelectedId(visible[0].id)
        } else {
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
      follow.current = true
      setDetail(null)
      setNotice('')
      setCleanup(null)
      setAcceptedNotice(false)
      setAcceptOpen(false)
      setRebindOpen(false)
      setRebindPath('')
      setRebindData(null)
      setTraceId('')
      setTreeOpen(true)
      setShowTasks(false)
      setDeliveryId('')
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

    async function toggleRebind(open) {
      const nextOpen = open !== undefined ? open : !rebindOpen
      setRebindOpen(nextOpen)
      if (nextOpen && selectedId) {
        setRebindLoading(true)
        try {
          const data = await request(`/main-agents/${selectedId}/worktrees`)
          setRebindData(data)
        } catch (problem) {
          setError(problem.message || String(problem))
        } finally {
          setRebindLoading(false)
        }
      }
    }

    async function executeRebind(targetPath, targetBranch = '') {
      if (!selectedId || rebindBusy) return
      setRebindBusy(true)
      setError('')
      try {
        await request(`/main-agents/${selectedId}/workspace`, {
          method: 'PUT',
          body: JSON.stringify({worktree_path: targetPath, branch: targetBranch, repo_root: rebindData?.repo_root || ''}),
        })
        setNotice('Worktree 换绑成功。')
        setRebindOpen(false)
        await Promise.all([loadDetail(selectedId), loadAgents(selectedId, true)])
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setRebindBusy(false)
      }
    }

    async function releaseWorkspace() {
      setCleaning(true)
      setError('')
      try {
        await request('/main-agents/' + cleanup.id + '/workspace', {
          method: 'DELETE', body: JSON.stringify({worktree_path: cleanup.worktree_path, branch: cleanup.branch}),
        })
        setCleanup(null)
        await loadDetail(cleanup.id, true)
      } catch (problem) {
        setError(problem.message)
      } finally {
        setCleaning(false)
      }
    }

    async function deleteSession(resetRequirement = false) {
      if (!selectedId || deleteBusy) return
      const promptText = resetRequirement
        ? '确定要删除此主 Agent 会话，并将关联需求退回需求池（状态变为 backlog）吗？'
        : '确定要删除此主 Agent 会话吗？（磁盘上的文件和 Git 分支不会被删除）'
      if (!window.confirm(promptText)) return
      setDeleteBusy(true)
      setError('')
      try {
        await request(`/main-agents/${selectedId}${resetRequirement ? '?reset_requirement=true' : ''}`, {
          method: 'DELETE',
        })
        setNotice('主 Agent 会话已删除。')
        setSelectedId('')
        setDetail(null)
        await loadAgents('')
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setDeleteBusy(false)
      }
    }
    async function chooseExecutor(item, model, reasoningEffort, overrideDefaults = false) {
      if (!selectedId) return
      const key = `${item.kind}:${item.id}:${model || ''}`
      setSelectionBusy(key)
      setError('')
      try {
        await request(`/main-agents/${selectedId}/executor`, {
          method: 'PUT',
          body: JSON.stringify({kind: item.kind, executor_id: item.id, model: model ?? '', reasoning_effort: reasoningEffort ?? '', override_defaults: Boolean(overrideDefaults)}),
        })
        setNotice(`主 Agent 已切换为 ${item.kind === 'api' ? 'API' : 'CLI'} · ${item.name}${model ? ` · ${model}` : ''}${reasoningEffort ? ` · ${reasoningEffort}` : ''}`)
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
      if (!content || !selectedId || sending || selected?.archived || selected?.workspace_released) return
      follow.current = true
      setSending(true)
      setError('')
      try {
        await request(`/main-agents/${selectedId}/messages`, {
          method: 'POST',
          body: JSON.stringify({content, integration: drafts[selectedId]?.integration}),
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

    async function openAcceptance() {
      if (!selectedId || acceptPreviewBusy) return
      setAcceptPreviewBusy(true); setError('')
      try {
        const data = await request(`/main-agents/${encodeURIComponent(selectedId)}/acceptance-preview`)
        if (selectedRef.current !== selectedId) return
        setAcceptPreview(data)
        setAcceptForm({create_pr:!data.matched, pr_number:data.matched ? (data.pr_number ?? '') : '', pr_url:data.pr_url || '', pr_title:data.pr_title || '', pr_body:data.pr_body || '', pr_head:data.pr_head || selected?.branch || '', pr_base:data.pr_base || 'main'})
        setAcceptOpen(true)
      } catch (problem) { setError(problem.message || String(problem)) }
      finally { setAcceptPreviewBusy(false) }
    }

    async function submitAcceptance(event) {
      event.preventDefault()
      if (!selectedId || acceptBusy) return
      setAcceptBusy(true); setError('')
      try {
        const body = {...acceptForm, create_pr:Boolean(acceptForm.create_pr), pr_number:acceptForm.pr_number === '' ? null : Number.parseInt(acceptForm.pr_number, 10)}
        await request(`/main-agents/${encodeURIComponent(selectedId)}/accept`, {method:'POST', body:JSON.stringify(body)})
        setAcceptOpen(false); setAcceptedNotice(true)
        await Promise.all([loadDetail(selectedId), loadAgents(selectedId, true)])
      } catch (problem) { setError(problem.message || String(problem)) }
      finally { setAcceptBusy(false) }
    }

    function switchArchiveView(next) {
      showArchivedRef.current = next
      setShowArchived(next)
      const visible = agents.filter(item => next ? item.archived : !item.archived)
      const nextId = visible.some(item => item.id === selectedRef.current)
        ? selectedRef.current
        : visible[0]?.id || ''
      setSelectedId(nextId)
      if (nextId !== selectedId) setDetail(null)
      setError('')
    }

    async function archiveAgent(agent) {
      setAgentAction(`archive:${agent.id}`)
      setError('')
      try {
        await request(`/main-agents/${encodeURIComponent(agent.id)}/archive`, {method: 'POST'})
        setNotice(`已归档“${agent.requirement_title}”；可在“已归档”中恢复。`)
        await loadAgents()
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setAgentAction('')
      }
    }

    async function restoreAgent(agent) {
      setAgentAction(`restore:${agent.id}`)
      setError('')
      try {
        await request(`/main-agents/${encodeURIComponent(agent.id)}/restore`, {method: 'POST'})
        setNotice(`已恢复“${agent.requirement_title}”。`)
        await loadAgents()
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setAgentAction('')
      }
    }

    async function deleteAgent(agent) {
      const confirmed = window.confirm(
        `永久删除“${agent.requirement_title}”的主 Agent 会话？\n\n`
        + '会删除全部消息、子任务记录和会话配置，无法恢复。'
        + '不会删除需求、分支、Worktree 或其中的文件，之后“同步需求”也不会自动恢复这条会话。'
      )
      if (!confirmed) return
      setAgentAction(`delete:${agent.id}`)
      setError('')
      try {
        await request(`/main-agents/${encodeURIComponent(agent.id)}`, {method: 'DELETE'})
        if (selectedRef.current === agent.id) setDetail(null)
        setNotice(`已永久删除“${agent.requirement_title}”的主 Agent 会话。`)
        await loadAgents()
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setAgentAction('')
      }
    }

    async function cancelRun() {
      if (!selectedId || cancelling) return
      setCancelling(true)
      setError('')
      try {
        const result = await request(`/main-agents/${encodeURIComponent(selectedId)}/cancel`, {
          method: 'POST',
        })
        setNotice(result.cancelled ? '主 Agent 执行已取消。' : '已请求取消，正在等待执行器停止。')
        await Promise.all([loadDetail(selectedId, true), loadAgents(selectedId, true)])
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setCancelling(false)
      }
    }

    const selected = (detail?.id === selectedId && detail) || agents.find(agent => agent.id === selectedId)
    const busy = ['queued', 'running'].includes(selected?.status)
    const archived = Boolean(selected?.archived)
    const archivedCount = agents.filter(agent => agent.archived).length
    const activeCount = agents.length - archivedCount
    const visibleAgents = agents.filter(agent => showArchived ? agent.archived : !agent.archived)
    const packet = selected?.context_packet || {}
    const requirement = packet.requirement || {}
    const workspace = packet.workspace || {}
    const messages = selected?.messages || []
    const events = selected?.events || []
    const currentTurn = messages.findLast(item => item.role === 'user')
    const latestEvent = events.findLast(item => item.turn_message_id === currentTurn?.id)
    const lastMessage = messages.at(-1)
    useEffect(() => {
      const el = conversation.current
      if (el && follow.current) el.scrollTop = el.scrollHeight
    }, [selectedId, view, lastMessage?.id])
    const tasks = Array.isArray(packet.tasks) ? packet.tasks : []
    const apiCards = executors.api || []
    const cliCards = executors.cli || []
    const [treeOpen, setTreeOpen] = useState(true)
    const trace = view === 'conversation' && tasks.find(task => task.id === traceId)
    function openThread(id) {
      setTreeOpen(true)
      setTraceId(id)
      changeView('conversation')
    }
    const activeTasks = tasks.filter(task => ['running', 'queued'].includes(task.status))
    const expandTasks = () => {
      setShowTasks(true)
      requestAnimationFrame(() => board.current?.parentElement.scrollIntoView({block: 'nearest'}))
    }

    return h('div', {className:'ma-tabs-shell'},
      h('div', {className:'ma-subtab-bar'}, h('div', {className:'ma-subtab-switch', role:'tablist', 'aria-label':'Agent 类型'},
        h('button', {type:'button', role:'tab', 'aria-selected':tab === 'main', className:tab === 'main' ? 'active' : '', onClick:()=>{setTab('main');onTabChange?.('main')}}, '需求主 Agent'),
        h('button', {type:'button', role:'tab', 'aria-selected':tab === 'conflict', className:tab === 'conflict' ? 'active' : '', onClick:()=>{setTab('conflict');onTabChange?.('conflict')}}, '冲突合并 Agent'))),
      h('div', {className:'ma-tabs-content'}, tab === 'conflict'
        ? h('div', {className:'ma-tabs-page'}, h(ConflictAgent, {initialRequirementId:conflictRequirementId, onConsumedRequirement:onConsumedConflictRequirement}))
        : h('section', {className: `ma-page ma-view-${view}`},
      h('aside', {className: 'ma-roster'},
        h('div', {className: 'ma-roster-head'},
          h('div', null,
            h('span', {className: 'ma-eyebrow'}, 'MAIN AGENT'),
            h('h1', null, '主 Agent'),
            h('p', null, `${showArchived ? archivedCount : activeCount} 个${showArchived ? '已归档会话' : '会话'}${activeAgents ? ` · ${activeAgents} 个执行中` : ''}`)),
          h(Button, {
            type: 'button',
            size: 'sm',
            onClick: syncRequirements,
            disabled: syncing,
          }, syncing ? '同步中…' : '同步需求')),
        h('div', {className: 'ma-roster-tip'},
          h('span', null, '①'), ' 领取需求后会绑定分支和 Worktree；选择主 Agent 后即可发送任务。'),
        h('div', {className: 'ma-roster-tabs', role: 'tablist', 'aria-label': '主 Agent 会话范围'},
          h('button', {
            type: 'button',
            role: 'tab',
            className: showArchived ? '' : 'active',
            'aria-selected': !showArchived,
            onClick: () => switchArchiveView(false),
          }, '会话 ', h('span', null, activeCount)),
          h('button', {
            type: 'button',
            role: 'tab',
            className: showArchived ? 'active' : '',
            'aria-selected': showArchived,
            onClick: () => switchArchiveView(true),
          }, '已归档 ', h('span', null, archivedCount))),
        h('div', {className: 'ma-agent-list', role: 'list'},
          loading
            ? h('div', {className: 'ma-empty'}, '正在读取主 Agent…')
            : visibleAgents.length
              ? visibleAgents.map(agent => h('div', {key: agent.id, style: {flexShrink: 0}},
                h(AgentListItem, {
                  agent,
                  active: agent.id === selectedId,
                  archived: showArchived,
                  actionBusy: agentAction === `${showArchived ? 'restore' : 'archive'}:${agent.id}`
                    ? (showArchived ? 'restore' : 'archive')
                    : agentAction === `delete:${agent.id}` ? 'delete' : '',
                  onSelect: id => { setTraceId(''); setSelectedId(id) },
                  onArchive: archiveAgent,
                  onRestore: restoreAgent,
                  onDelete: deleteAgent,
                }),
                agent.id === selectedId && tasks.length > 0 && h('div', {className: 'ma-child-tree'},
                  h('button', {type: 'button', 'aria-expanded': treeOpen, onClick: () => setTreeOpen(open => !open)},
                    treeOpen ? '⌄ ' : '› ', '子 Agent · ', tasks.length,
                    activeTasks.length > 0 && ' · ' + activeTasks.length + ' 执行中'),
                  treeOpen && tasks.slice().reverse().map(task =>
                    h('button', {type: 'button', key: task.id, className: 'ma-child-link',
                      'aria-current': trace?.id === task.id ? 'true' : undefined,
                      onClick: () => openThread(task.id), title: task.title},
                      h('span', null, task.title), h(StatusBadge, {agent: task}))))))
              : h('div', {className: 'ma-empty'},
                  h('strong', null, showArchived ? '还没有已归档会话' : '还没有主 Agent'),
                  h('p', null, showArchived
                    ? '归档后的会话会显示在这里，可恢复或永久删除。'
                    : '到左侧“需求看板”领取需求，系统会在这里自动创建会话。'),
                  !showArchived && h(Button, {type: 'button', size: 'sm', onClick: syncRequirements}, '同步已领取需求')))),

      trace && h(TaskTrace, {key: trace.id, task: trace, messages, agentId: selected.id, close: () => setTraceId('')}),
      h('main', {className: 'ma-workspace', hidden: Boolean(trace)},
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
        archived && selected && h('div', {className: 'ma-archived-banner', role: 'status'},
          h('strong', null, '此会话已归档'),
          h('span', null, '历史消息仍可查看；恢复后才能继续发送消息或切换执行器。')),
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
                  h('h2', {title: selected.requirement_title}, selected.requirement_title),
                  h('div', {className: 'ma-binding-row'},
                    h('span', {className: 'ma-binding branch', title: selected.branch}, '分支 ', h('strong', null, selected.branch)),
                    h('span', {className: 'ma-binding path', title: selected.worktree_path}, 'Worktree ', h('strong', null, leafName(selected.worktree_path))),
                    h('span', {className: 'ma-binding commit', title: selected.base_commit}, '基准 ', h('code', null, selected.base_commit.slice(0, 8))))),
                h('div', {className: 'ma-head-state'},
                  h(StatusBadge, {agent: selected, archived}),
                  h('small', null, executorSummary(selected)),
                  h('div', {className: 'ma-head-actions'},
                    h(Button, {type: 'button', size: 'sm', onClick: () => toggleRebind()}, rebindOpen ? '收起换绑' : '换绑 Worktree'),
                    h(Button, {type: 'button', size: 'sm', variant: 'outline', disabled: deleteBusy, onClick: () => deleteSession(false)}, '删除会话')))),
              selected.can_cleanup && h('section', {className: 'ma-panel ma-release'},
                h('div', null, h('strong', null, '需求已完成'),
                  h('p', null, '清理本地工作树，保留 Git 分支、提交和会话记录。')),
                cleanup?.id === selected.id
                  ? h('div', null,
                      h('p', null, '将移除 ', cleanup.branch, ' 对应的整个工作目录，无法撤销。'),
                      h('code', {style: {overflowWrap: 'anywhere'}}, cleanup.worktree_path),
                      h('div', {className: 'ma-head-actions'},
                        h(Button, {size: 'sm', disabled: cleaning, onClick: () => setCleanup(null)}, '取消'),
                        h(Button, {size: 'sm', disabled: busy || cleaning, onClick: releaseWorkspace}, cleaning ? '清理中…' : '确认移除工作树')))
                  : h(Button, {size: 'sm', variant: 'outline', disabled: busy, onClick: () => setCleanup(selected)}, '清理工作树')),
              selected.workspace_released && h('div', {className: 'ma-notice success'}, '工作树已清理，分支与会话记录已保留。'),
              !selected.workspace_released && selected.workspace_exists === false && h('div', {className: 'ma-workspace-missing', role: 'alert'},
                h('div', null,
                  h('strong', null, '当前绑定的 Worktree 目录已不存在，发送消息将会报错。')),
                h('div', {className: 'ma-missing-actions'},
                  h(Button, {type: 'button', size: 'sm', onClick: () => toggleRebind(true)}, '换绑 Worktree'),
                  h(Button, {type: 'button', size: 'sm', variant: 'outline', disabled: deleteBusy, onClick: () => deleteSession(false)}, '删除会话'),
                  h(Button, {type: 'button', size: 'sm', variant: 'outline', disabled: deleteBusy, onClick: () => deleteSession(true)}, '删除并退回需求池'))),
              rebindOpen && h('section', {className: 'ma-panel ma-rebind-panel'},
                h('div', {className: 'ma-panel-head'},
                  h('div', null,
                    h('span', {className: 'ma-panel-index'}, 'WB'),
                    h('h3', null, '换绑 Worktree'),
                    h('p', null, '选择本仓库内其他可用的 Git Worktree，或手动输入完整路径。')),
                  h(Button, {type: 'button', size: 'sm', onClick: () => toggleRebind(false)}, '关闭')),
                rebindLoading && h('div', {className: 'ma-loading'}, '正在读取仓库内可用 Worktree…'),
                !rebindLoading && rebindData && h('div', {className: 'ma-rebind-content'},
                  h('div', {className: 'ma-rebind-list'},
                    (rebindData.items || []).length
                      ? (rebindData.items || []).map(item => h('div', {
                          key: item.worktree_path,
                          className: `ma-rebind-item${item.is_current ? ' current' : ''}${item.occupied_by_other ? ' occupied' : ''}${!item.exists ? ' missing' : ''}`,
                        },
                          h('div', {className: 'ma-rebind-info'},
                            h('strong', null, leafName(item.worktree_path)),
                            h('code', null, item.worktree_path),
                            h('div', {className: 'ma-rebind-tags'},
                              h('span', null, item.branch || 'detached'),
                              item.is_current && h('span', {className: 'ma-tag current'}, '当前会话'),
                              item.occupied_by_other && h('span', {className: 'ma-tag occupied'}, '已被其他会话占用'),
                              !item.exists && h('span', {className: 'ma-tag missing'}, '目录不存在'))),
                          h('div', {className: 'ma-rebind-action'},
                            h(Button, {
                              type: 'button',
                              size: 'sm',
                              variant: item.is_current ? 'outline' : 'filled',
                              disabled: rebindBusy || item.is_current || item.occupied_by_other || !item.exists,
                              onClick: () => executeRebind(item.worktree_path, item.branch),
                            }, item.is_current ? '当前绑定' : '选用此 Worktree'))))
                      : h('div', {className: 'ma-card-empty'}, '当前仓库没有发现其他可用 Worktree。')),
                  h('div', {className: 'ma-rebind-manual'},
                    h('label', null, '或手动输入 Worktree 完整路径：'),
                    h('div', {className: 'ma-rebind-manual-row'},
                      h('input', {
                        type: 'text',
                        value: rebindPath,
                        placeholder: '例如 C:\\projects\\my-worktree 或 /path/to/worktree',
                        disabled: rebindBusy,
                        onChange: e => setRebindPath(e.target.value),
                      }),
                      h(Button, {
                        type: 'button',
                        disabled: rebindBusy || !rebindPath.trim(),
                        onClick: () => executeRebind(rebindPath.trim()),
                      }, rebindBusy ? '换绑中…' : '确认换绑'))))),
              h('section', {className: 'ma-runtime-strip', 'aria-label': '外部 CLI 会话状态'},
                h('div', {className: 'ma-runtime-cell wide'},
                  h('span', null, 'Harness'),
                  h('strong', null, harnessLabel(selected))),
                h('div', {className: 'ma-runtime-cell'},
                  h('span', null, '运行模式'),
                  h('strong', null, modeLabel(selected))),
                h('div', {className: 'ma-runtime-cell'},
                  h('span', null, '本次运行'),
                  h('strong', {className: `ma-run-state ${runStatusOf(selected).tone}`},
                    runStatusOf(selected).label)),
                h('div', {className: 'ma-runtime-cell wide'},
                  h('span', null, '外部 session_id'),
                  selected.external_session_id
                    ? h('code', {title: selected.external_session_id}, selected.external_session_id)
                    : h('em', null, '下一条消息将创建或确认外部会话'))),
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
                      onClick: () => onOpenAgentRules(selected.id),
                    }, '查看调用规则'))),
                !selected.executor_kind && h('p', {className: 'ma-context-branch'},
                  apiCards.length || cliCards.length ? '下一步：选择下方的执行器，再进入会话。' : '下一步：打开「查看调用规则」→「手动添加执行器」，加入规则表后回来选择。'),
                h('div', {className: 'ma-quick-groups'},
                  h('div', {className: 'ma-quick-group'},
                    h('div', {className: 'ma-group-label'},
                      h('span', null, '模型 API'),
                      h('small', null, '统一 Harness · 读写/命令/调度')),
                    h('div', {className: 'ma-quick-list'},
                      apiCards.length
                        ? apiCards.map(item => h(QuickExecutor, {
                            key: item.id,
                            item: {...item, currentModel: selected.executor_kind === 'api' && selected.executor_id === item.id ? selected.model : ''},
                            active: selected.executor_kind === 'api' && selected.executor_id === item.id,
                            disabled: busy || archived || !!selectionBusy,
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
                            item: {...item, currentModel: selected.executor_kind === 'cli' && selected.executor_id === item.id ? selected.model : '', currentEffort: selected.executor_kind === 'cli' && selected.executor_id === item.id ? detail?.reasoning_effort || '' : ''},
                            active: selected.executor_kind === 'cli' && selected.executor_id === item.id,
                            disabled: busy || archived || !!selectionBusy,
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
                  disabled: !selected.executor_kind || archived,
                  onClick: () => changeView('conversation'),
                }, '进入主 Agent 会话')),

              deliveryId === selected.id && h(DeliveryPanel, {
                agent: selected, close: () => setDeliveryId(''),
                prepare: prompt => {
                  setDraft(draft ? draft + '\n\n' + prompt : prompt, true)
                  setDeliveryId('')
                  changeView('conversation')
                },
              }),
              h('section', {className: 'ma-panel ma-chat-panel'},
                h('div', {className: 'ma-panel-head'},
                  h('div', null,
                    h('span', {className: 'ma-panel-index'}, '03'),
                    h('h3', null, '主 Agent 会话'),
                    view === 'conversation' && selected.executor_kind && h('span', {className: 'ma-runtime-hint'},
                      modeLabel(selected), ' · ', runStatusOf(selected).label),
                    h('p', null, '发送后开始执行，点开记录可查看原始输出。')),
                  h('div', {className: 'ma-chat-panel-tools'},
                    tasks.length > 0 && h(Button, {type: 'button', size: 'sm', onClick: expandTasks},
                      '子任务 ', activeTasks.length ? activeTasks.length + ' 执行中' : tasks.length),
                    !archived && selected.workspace_exists && h(Button, {
                      type: 'button', size: 'sm', disabled: busy, onClick: () => setDeliveryId(selected.id),
                    }, '交付与集成'),
                    view === 'conversation'
                      && h(Button, {type: 'button', size: 'sm', onClick: () => changeView('setup')}, '执行器配置'))),
                acceptedNotice && h('div', {className: 'ma-accept-notice'},
                  h('span', null, '验收已通过，需求已转入待合并并绑定 PR 信息'),
                  h('div', {className: 'ma-accept-notice-actions'},
                    h(Button, {type:'button', size:'sm', onClick: () => onOpenKanban?.()}, '前往需求看板'),
                    h('button', {type:'button', className:'ma-accept-dismiss', 'aria-label':'关闭提示', onClick:() => setAcceptedNotice(false)}, '×'))),
                h('div', {className: 'ma-messages', ref: conversation, onScroll: e => {
                  const el = e.currentTarget
                  follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
                }},
                  !messages.length && h('div', {className: 'ma-ready-card'},
                    h('span', {className: 'ma-ready-icon'}, '✓'),
                    h('div', null,
                      h('strong', null, selected.executor_kind ? '主 Agent 已准备好，等待你发送' : '请先选择这个主 Agent 的执行方式'),
                      h('p', null, selected.executor_kind
                        ? `当前使用 ${executorSummary(selected)}。发送后主 Agent 会在执行中判断是否拆分任务，按子任务类型派发给子 Agent，并跟踪进度、整合结果。`
                        : '可以从上面的模型 API 或 CLI Harness 中选择，不会自动启动任务。'))),
                  groupLogMessages(messages).map(message => {
                    if (message.report) return h(IntegrationReport, {key: message.id, report: message.report})
                    if (message.entries) return h(ActivityLog, {key: message.id, title: message.logTitle, entries: message.entries})
                    const event = message.metadata?.event || ''
                    if (event === 'route') return h(RouteMessage, {key: message.id, message})
                    if (event === 'accepted') {
                      const meta = message.metadata || {}
                      const prNumber = meta.pr_number ?? meta.pr?.number
                      const prTitle = meta.pr_title || meta.pr?.title
                      const prUrl = meta.pr_url || meta.pr?.html_url || meta.pr?.url
                      return h('article', {key:message.id, className:'ma-accepted-card'},
                        h('div', {className:'ma-accepted-card-head'}, h('strong', null, '✓ 已验收通过，需求已转入待合并'), h('span', null, formatTime(message.created))),
                        (prNumber || prTitle) && h('div', {className:'ma-accepted-pr'}, prNumber && h('strong', null, `PR #${prNumber}`), prTitle && (prUrl ? h('a', {href:prUrl, target:'_blank', rel:'noreferrer'}, prTitle) : h('span', null, prTitle))))
                    }
                    if (['cancelled', 'run_error'].includes(event)) {
                      return h(ToolEventMessage, {key: message.id, message})
                    }
                    return h('article', {
                      key: message.id,
                      className: `ma-message ma-message-${message.role}`,
                    },
                      h('div', {className: 'ma-message-head'},
                        h('strong', null,
                          message.role === 'user' ? '你'
                            : message.role === 'assistant' ? '主 Agent'
                              : message.role === 'tool' ? '工具' : '系统'),
                        h('span', null, formatTime(message.created))),
                      message.role === 'assistant'
                        ? h(AgentReply, {text: message.content})
                        : message.metadata?.integration
                          ? h('details', {className: 'ma-message-body'}, h('summary', null, '集成任务 · 查看原始要求'), message.content)
                          : h('div', {className: 'ma-message-body'}, message.content))
                  }),
                  events.length > 0 && h(EventSummary, {events, key: selectedId}),
                  tasks.length > 0 && h('section', {className: 'ma-task-board'},
                    h('button', {type: 'button', className: 'ma-task-head', ref: board, 'aria-expanded': showTasks, onClick: () => setShowTasks(open => !open)},
                      h('strong', null, showTasks ? '⌄ 子 Agent 任务' : '› 子 Agent 任务'),
                      h('span', null, [tasks.length + ' 个任务', activeTasks.length && activeTasks.length + ' 执行中', tasks.filter(t => t.status === 'done').length + ' 已完成', tasks.some(t => t.status === 'failed') && '有失败'].filter(Boolean).join(' · '))),
                    showTasks && tasks.slice().reverse().map(task => {
                      const fileChangesCount = Array.isArray(task.metadata?.file_changes) ? task.metadata.file_changes.length : (typeof task.metadata?.file_changes === 'number' ? task.metadata.file_changes : 0)
                      const commandsCount = Array.isArray(task.metadata?.commands) ? task.metadata.commands.length : (typeof task.metadata?.commands === 'number' ? task.metadata.commands : 0)
                      const last = events.findLast(e => e.task_id === task.id)
                      return h('article', {key: task.id, className: `ma-task ma-task-${task.status}`},
                        h('button', {type: 'button', className: 'ma-task-row ma-open-trace', onClick: () => openThread(task.id)},
                          h('strong', null, task.title),
                          h('span', {className: 'ma-task-status'}, statusOf(task).label),
                          h('span', {className: 'ma-task-executor'}, task.executor_name || task.executor_id),
                          h('span', {className: 'ma-trace-link'}, '打开会话 ›')),
                        task.status === 'running' && last && h('small', {className: 'ma-latest-step'},
                          last.kind === 'command' ? '运行命令' : last.title),
                        (fileChangesCount > 0 || commandsCount > 0) && h('div', {className: 'ma-task-metrics'},
                          fileChangesCount > 0 && h('span', {className: 'ma-task-metric-pill'}, `改动 ${fileChangesCount} 个文件`),
                          commandsCount > 0 && h('span', {className: 'ma-task-metric-pill'}, `执行 ${commandsCount} 条命令`)),
                        (task.result || task.error) && h('details', {className: 'ma-task-detail'},
                          h('summary', null, task.error ? '查看失败原因' : '查看子任务结果'),
                          h('pre', null, task.error || task.result)))
                    }))),
                h('form', {className: 'ma-composer', onSubmit: sendMessage},
                  busy && h('div', {className: 'ma-thinking ma-live', role: 'status'},
                    h('i', null), h('i', null), h('i', null),
                    h('span', null, selected.run_status === 'cancelling' ? '正在取消执行'
                      : selected.status === 'queued' ? '已进入执行队列'
                      : latestEvent ? (latestEvent.actor === 'sub_agent' ? '子 Agent · ' : '主 Agent · ') + describeActivity(latestEvent)
                      : lastMessage?.metadata?.event === 'command_call'
                        ? describeActivity({data: lastMessage.metadata}) : '主 Agent 正在处理任务')),
                  h('textarea', {
                    value: draft,
                    rows: 2,
                    maxLength: 12000,
                    disabled: busy || archived || selected.workspace_released || !selected.executor_kind,
                    onChange: event => setDraft(event.target.value),
                    onKeyDown: event => {
                      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
                        event.currentTarget.form?.requestSubmit()
                      }
                    },
                    placeholder: archived
                      ? '此会话已归档，请先恢复后再发送消息…'
                      : !selected.executor_kind
                        ? '请先选择 API 模型或 CLI Harness…'
                        : busy
                          ? '主 Agent 正在执行上一条消息…'
                          : '描述你的目标或问题，主 Agent 会自行判断如何推进并按需派发子 Agent…',
                    'aria-label': '给主 Agent 发送消息',
                  }),
                  h('div', {className: 'ma-composer-foot'},
                    h('span', null, draft.length ? draft.length + ' / 12000 · Ctrl + Enter 发送' : 'Enter 换行 · Ctrl / ⌘ + Enter 发送'),
                    h('div', {className: 'ma-composer-actions'},
                      !busy && !archived && selected && messages.some(m => m.role === 'assistant') && h(Button, {
                        type:'button', size:'sm', variant:'outline', disabled:busy || archived || selected.workspace_released || acceptPreviewBusy, onClick:openAcceptance,
                      }, acceptPreviewBusy ? '加载 PR 信息…' : '验收通过'),
                      busy && h(Button, {
                        type: 'button',
                        size: 'sm',
                        disabled: cancelling || selected.run_status === 'cancelling',
                        onClick: cancelRun,
                      }, cancelling || selected.run_status === 'cancelling' ? '取消中…' : '取消执行'),
                      h(Button, {
                        type: 'submit',
                        variant: 'filled',
                        disabled: busy || archived || selected.workspace_released || !selected.executor_kind || !draft.trim() || sending,
                        }, sending ? '发送中…' : busy ? '执行中…' : '发送给主 Agent'))))))),
      acceptOpen && h(Modal, {open:true, title:'验收通过并转入待合并', closeButton:true, dismissible:true, onOpenChange: open => { if (!open && !acceptBusy) setAcceptOpen(false) }, footer:h('div', {className:'ma-accept-modal-actions'},
        h(Button, {type:'button', disabled:acceptBusy, onClick:() => setAcceptOpen(false)}, '取消'),
        h(Button, {type:'submit', form:'ma-accept-form', variant:'filled', disabled:acceptBusy}, acceptBusy ? (acceptForm.create_pr ? '正在创建 PR 并转入待合并…' : '处理中…') : '确认验收通过并转入待合并'))},
        h('div', {className:'ma-accept-source'}, acceptPreview?.matched
          ? `已自动匹配当前分支的 GitHub PR #${acceptPreview.pr_number || ''}，确认后将需求转入待合并并绑定此 PR。`
          : '当前分支未匹配到已有 GitHub PR，请核对或补充 PR 信息。'),
        h('form', {id:'ma-accept-form', className:'ma-accept-form', onSubmit:submitAcceptance},
          !acceptPreview?.matched && h('div', {className:'ma-accept-create-pr'},
            h('label', null, h('input', {type:'checkbox', checked:Boolean(acceptForm.create_pr), onChange:e => setAcceptForm({...acceptForm, create_pr:e.target.checked})}), '自动推送当前分支并在 GitHub 创建 Pull Request'),
            h('p', null, '开启后将自动 push 当前分支并创建真实 PR，完成后再转入待合并')),
          h('div', {className:'ma-accept-row'},
            h('label', null, 'PR 编号（可选）', h(Input, {type:'number', min:'1', value:acceptForm.pr_number, onValueChange: value => setAcceptForm({...acceptForm, pr_number:value})})),
            h('label', null, 'PR 链接', h(Input, {value:acceptForm.pr_url, onValueChange: value => setAcceptForm({...acceptForm, pr_url:value})}))),
          h('label', null, 'PR 标题', h(Input, {value:acceptForm.pr_title, onValueChange: value => setAcceptForm({...acceptForm, pr_title:value})})),
          h('label', null, 'PR 功能描述（将注入冲突合并 Agent 上下文）', h('textarea', {value:acceptForm.pr_body, onChange:e => setAcceptForm({...acceptForm, pr_body:e.target.value})})),
          h('div', {className:'ma-accept-row'},
            h('label', null, '源分支', h(Input, {value:acceptForm.pr_head, onValueChange: value => setAcceptForm({...acceptForm, pr_head:value})})),
            h('label', null, '目标主分支', h(Input, {value:acceptForm.pr_base, onValueChange: value => setAcceptForm({...acceptForm, pr_base:value})}))))))))
  }
}
