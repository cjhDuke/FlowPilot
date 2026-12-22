import {conflictStatusLabel} from './conflict-agent.js'
import {runStatusOf, statusOf} from './main-agents.js'

function pathKey(path) {
  const normalized = path.replaceAll('\\', '/').replace(/\/+$/, '')
  return /^[a-z]:\/|^\/\//i.test(normalized) ? normalized.toLowerCase() : normalized
}

export function worktreeGroups(agents, sessions) {
  const groups = new Map()
  const requirements = new Map()

  function groupFor(record, kind) {
    const {repo_root: repo, worktree_path: path, branch} = record
    const key = path ? JSON.stringify([pathKey(repo || ''), pathKey(path)]) : kind + ':' + record.id
    if (!groups.has(key)) {
      groups.set(key, {key, repo, path, branch, agents: [], sessions: [], related: []})
    }
    return groups.get(key)
  }

  for (const agent of agents) {
    const group = groupFor(agent, 'main')
    group.agents.push(agent)
    if (agent.requirement_id) requirements.set(agent.requirement_id, group)
  }
  for (const session of sessions) {
    const group = groupFor(session, 'conflict')
    group.sessions.push(session)
    const requirementId = session.source_kind === 'github_pr'
      ? session.kanban_requirement_id : session.requirement_id
    const source = requirements.get(requirementId)
    if (source && source !== group) source.related.push({session, worktreeKey: group.key})
  }
  return [...groups.values()]
}

export function conflictProgress(session) {
  if (session.pr_state === 'merged' || session.status === 'merged_cleaned') {
    return {step: 3, label: session.worktree_deleted || session.status === 'merged_cleaned' ? '已合并清理' : '已合并', tone: 'ready'}
  }
  switch (session.status) {
    case 'awaiting_acceptance': return {step: 2, label: conflictStatusLabel(session.status), tone: 'setup'}
    case 'completed': return {step: 1, label: '本地处理完成', tone: 'ready'}
    case 'running': return {step: 1, label: conflictStatusLabel(session.status), tone: 'busy'}
    case 'ready':
    case 'queued':
    case 'draft': return {step: 0, label: conflictStatusLabel(session.status), tone: 'idle'}
    case 'failed': return {step: -1, label: conflictStatusLabel(session.status), tone: 'error'}
    default: return {step: -1, label: conflictStatusLabel(session.status), tone: 'idle'}
  }
}

const conflictStages = ['待执行', '处理冲突', '人工验收', '合并 PR']

export function createCollaborationMap(React, glass, request) {
  const {createElement: h, useEffect, useState} = React
  const {Button} = glass
  const chip = ({label, tone}) => h('span', {className: 'collab-map-status', 'data-tone': tone}, label)
  const button = (label, onClick) => h(Button, {type: 'button', size: 'sm', variant: 'outline', onClick}, label)

  function useSnapshot(path, revision) {
    const [snapshot, setSnapshot] = useState({data: null, error: ''})
    useEffect(() => {
      let active = true
      let timer
      async function read() {
        let delay = 5000
        try {
          const data = await request(path)
          if (data.status === 'running' || data.status === 'queued') delay = 1500
          if (active) setSnapshot({data, error: ''})
        } catch (problem) {
          if (active) setSnapshot(previous => ({...previous, error: problem.message}))
        } finally {
          if (active) timer = setTimeout(read, delay)
        }
      }
      read()
      return () => { active = false; clearTimeout(timer) }
    }, [path, revision])
    return snapshot
  }

  function MainFlow({agent, revision, onOpenMainAgent}) {
    const {data, error} = useSnapshot('/main-agents/' + encodeURIComponent(agent.id), revision)
    const tasks = data?.context_packet?.tasks || []
    const current = data || agent
    const status = current.run_status && current.run_status !== 'idle' ? runStatusOf(current) : statusOf(current)
    return h('article', {className: 'collab-map-flow'},
      h('header', null,
        h('div', null, h('h3', null, '主 Agent · ', agent.requirement_title),
          h('small', null, [agent.executor_name || agent.executor_id, agent.archived && '已归档',
            agent.workspace_released ? 'Worktree 已释放' : agent.workspace_exists === false && 'Worktree 不可用'].filter(Boolean).join(' · '))),
        chip(status),
        button('打开主 Agent', () => onOpenMainAgent(agent.id, agent.status !== 'needs_selection'))),
      h('div', {className: 'collab-map-children'},
        h('h4', null, '派发给子 Agent'),
        error && h('p', {role: 'alert', className: 'kanban-error'}, '子任务刷新失败：', error),
        !data && !error && h('p', {role: 'status'}, '正在读取子任务…'),
        data && (tasks.length
          ? h('ul', null, tasks.slice().reverse().map(task => {
            const log = (data.events || []).filter(e => e.task_id === task.id && ['tool_call','error','command'].includes(e.kind))
            const seconds = Math.max(0, Math.floor(((task.finished ? Date.parse(task.finished) : Date.now()) - Date.parse(task.started)) / 1000))
            const latest = task.status === 'running' && log.at(-1)?.title
            return h('li', {key: task.id}, h('details', null,
              h('summary', null, h('strong', null, task.title),
                h('span', null, task.started ? seconds + ' 秒' : '等待启动'), chip(statusOf(task))),
              h('small', null, [task.executor_name || task.executor_id, task.model].filter(Boolean).join(' · ')),
              task.instruction && h('details', null, h('summary', null, '任务说明'), h('p', null, task.instruction)),
              log.map(e => h('p', {key:e.id}, new Date(e.created).toLocaleTimeString() + ' · ' + e.title)),
              (task.error || task.result) && h('pre', null, task.error || task.result)),
              latest && h('small', null, latest))
          }))
          : h('p', null, '暂无子任务记录。'))))
  }

  function ConflictFlow({session, onOpenConflictSession}) {
    const progress = conflictProgress(session)
    const head = session.pr_head_ref || session.branch
    const source = [session.pr_head_repo, head].filter(Boolean).join(':')
    const batch = session.batch_total ? `批次 ${session.batch_position}/${session.batch_total}` : ''
    return h('article', {className: 'collab-map-flow'},
      h('header', null,
        h('div', null,
          h('h3', null, '冲突合并 Agent', session.pr_number ? ` · PR #${session.pr_number}` : ''),
          h('small', null, [session.requirement_title || session.pr_title, batch].filter(Boolean).join(' · '))),
        chip(progress),
        button('打开冲突会话', () => onOpenConflictSession(session.id))),
      h('p', {className: 'collab-map-branches'},
        [source, session.base_branch].filter(Boolean).join(' → '),
        session.worktree_deleted ? ' · Worktree 已清理' : session.worktree_exists === false ? ' · Worktree 不可用' : ''),
      h('ol', {className: 'collab-map-stages', 'aria-label': '冲突合并流程'},
        conflictStages.map((label, index) => h('li', {key: label},
          h('span', {'aria-current': progress.step === index ? 'step' : undefined}, label)))),
      session.last_error && h('p', {className: 'kanban-error'}, session.last_error))
  }

  return function CollaborationMap({onOpenMainAgent, onOpenConflictSession}) {
    const [revision, setRevision] = useState(0)
    const [selectedKey, select] = useState('')
    const agents = useSnapshot('/main-agents?view=all', revision)
    const conflicts = useSnapshot('/conflict-agents/sessions', revision)
    const groups = worktreeGroups(agents.data?.items || [], conflicts.data?.sessions || [])
    const selected = groups.find(group => group.key === selectedKey) || groups[0]
    const loading = (!agents.data && !agents.error) || (!conflicts.data && !conflicts.error)
    return h('div', {className: 'collab-map'},
      h('div', {className: 'kanban-toolbar collab-map-toolbar'},
        h('strong', null, 'Worktree 协作流程'),
        button('刷新', () => setRevision(value => value + 1))),
      agents.error && h('p', {className: 'kanban-error', role: 'alert'}, '主 Agent 列表刷新失败：', agents.error),
      conflicts.error && h('p', {className: 'kanban-error', role: 'alert'}, '冲突会话列表刷新失败：', conflicts.error),
      loading && h('p', {role: 'status'}, '正在读取协作状态…'),
      !selected && !loading && !agents.error && !conflicts.error && h('p', null, '暂无主 Agent 或冲突会话。'),
      selected && h('div', {className: 'collab-map-layout'},
        h('nav', {className: 'collab-map-worktrees', 'aria-label': 'Worktree 列表'},
          groups.map(group => h('button', {
            key: group.key, type: 'button', onClick: () => select(group.key),
            'aria-current': group === selected ? 'true' : undefined,
          },
          h('strong', null, group.branch || '未记录分支'),
          h('small', null, group.path || group.repo || '未记录 Worktree 路径')))),
        h('section', {className: 'collab-map-detail', 'aria-label': '所选 Worktree 协作流程'},
          h('h2', null, selected.branch || '未记录分支'),
          h('p', {className: 'collab-map-path'}, selected.path || '未记录 Worktree 路径'),
          selected.agents.map(agent => h(MainFlow, {key: agent.id, agent, revision, onOpenMainAgent})),
          selected.sessions.map(session => h(ConflictFlow, {key: session.id, session, onOpenConflictSession})),
          selected.related.map(({session, worktreeKey}) => h('div', {className: 'collab-map-related', key: session.id},
            h('span', null, `关联冲突合并${session.pr_number ? ' · PR #' + session.pr_number : ''} · ${conflictProgress(session).label}`),
            button('查看冲突 Worktree', () => select(worktreeKey)))))))
  }
}
