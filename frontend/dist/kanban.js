import {request as agentRequest} from './main-agents.js'
import {createConfirmDialog, createConfirmController} from './confirm-dialog.js'
import {
  COLUMNS, PRIORITIES, PRIORITY_LABELS, STATUS_LABELS,
  agentConnection, claimBranchName, decompositionAgentOptions, decompositionPayload, moveCard,
  githubAutoSyncWarning, kanbanCacheKey, kanbanPrDetails, parseTags, sortCards, visibleCards,
} from './kanban-model.js'

const STATUS_ITEMS = COLUMNS.map(item => ({value: item.id, label: item.label}))
const PRIORITY_FILTER_ITEMS = [
  {value: '', label: '全部优先级'},
  {value: 'high', label: '高优先级'},
  {value: 'medium', label: '中优先级'},
  {value: 'low', label: '低优先级'},
]

function onMenuKey(event) {
  const items = Array.from(event.currentTarget.querySelectorAll('[role="menuitem"]'))
    .filter(node => !node.disabled)
  if (!items.length) return
  const index = items.indexOf(document.activeElement)
  let next = -1
  if (event.key === 'ArrowDown') next = (index + 1 + items.length) % items.length
  else if (event.key === 'ArrowUp') next = (index - 1 + items.length) % items.length
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = items.length - 1
  if (next >= 0) { event.preventDefault(); items[next].focus() }
}

function comparePlanKeys(left, right) {
  const leftMatch = /^(\d+)([A-Z]+)$/.exec(String(left || ''))
  const rightMatch = /^(\d+)([A-Z]+)$/.exec(String(right || ''))
  if (leftMatch && rightMatch) {
    const numberDiff = Number(leftMatch[1]) - Number(rightMatch[1])
    return numberDiff || leftMatch[2].localeCompare(rightMatch[2])
  }
  return String(left || '').localeCompare(String(right || ''), 'en', {numeric: true})
}
const CLAIM_WORKTREE_KEY = 'flowpilot.kanban.claimWorktree'
const KANBAN_CACHE_LIMIT = 16
const KANBAN_CACHE_FRESH_MS = 5000
const AUTO_SYNC_STATUS_REFRESH_MS = 5000
const KANBAN_CARDS_CACHE = new Map()


function readKanbanCache(repo) {
  if (!repo) return null
  return KANBAN_CARDS_CACHE.get(repo) || null
}

function rememberKanbanCards(repo, cards) {
  if (KANBAN_CARDS_CACHE.get(repo)?.cards === cards) return
  if (!repo || !Array.isArray(cards)) return
  KANBAN_CARDS_CACHE.set(repo, {cards, at: Date.now()})
  while (KANBAN_CARDS_CACHE.size > KANBAN_CACHE_LIMIT) {
    KANBAN_CARDS_CACHE.delete(KANBAN_CARDS_CACHE.keys().next().value)
  }
}

function readClaimMemory(repo) {
  if (!repo) return ''
  try {
    const saved = JSON.parse(localStorage.getItem(CLAIM_WORKTREE_KEY) || '{}')
    return saved?.repo === repo && typeof saved.path === 'string' ? saved.path : ''
  } catch { /* Local storage is optional. */ }
  return ''
}

function rememberClaimMemory(repo, path) {
  try {
    localStorage.setItem(CLAIM_WORKTREE_KEY, JSON.stringify({repo, path}))
  } catch { /* The claim itself does not depend on local storage. */ }
}

function defaultWorktreeRoot(repo) {
  const clean = String(repo || '').trim().replace(/[\\/]+$/, '')
  const slash = Math.max(clean.lastIndexOf('\\'), clean.lastIndexOf('/'))
  if (!clean || slash < 0) return ''
  const separator = clean[slash] === '\\' ? '\\' : '/'
  const name = clean.slice(slash + 1).toLowerCase()
  return `${clean.slice(0, slash)}${separator}worktrees${separator}${name}`
}

function pathName(value) {
  return String(value || '').split(/[\\/]/).filter(Boolean).at(-1) || ''
}

function emptyForm(status = 'backlog') {
  return {title: '', detail: '', status, priority: 'medium', assignee: '', tags: ''}
}

function fromCard(card) {
  return {
    id: card.id,
    source: card.source || 'local',
    github_url: card.github_url || '',
    github_number: card.github_number || 0,
    github_repo: card.github_repo || '',
    title: card.title,
    detail: card.detail || '',
    status: card.status,
    priority: card.priority,
    assignee: card.assignee || '',
    tags: (card.tags || []).join('，'),
  }
}

export function createKanban(React, glass, request, Choice) {
  const {createElement: h, useEffect, useMemo, useRef, useState} = React
  const {Button, Input, Modal, SearchField} = glass
  const ConfirmDialog = createConfirmDialog(React, glass)
  const useConfirmDialog = createConfirmController(React, ConfirmDialog)
  const glyph = path => h('svg', {viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor',
    strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true},
  h('path', {d: path}))
  const icons = {
    plus: glyph('M12 4v16M4 12h16'),
    arrowLeft: glyph('M15 5l-7 7 7 7'),
    arrowRight: glyph('M9 5l7 7-7 7'),
    edit: glyph('M4 20h4L19 9l-4-4L4 16ZM14 6l4 4'),
    folder: glyph('M3 6Q3 4 5 4H9L12 7H19Q21 7 21 9V18Q21 20 19 20H5Q3 20 3 18Z'),
    refresh: glyph('M20 11a8 8 0 1 0-2.3 6M20 4v7h-7'),
    more: h('svg', {viewBox: '0 0 24 24', fill: 'currentColor', 'aria-hidden': true},
      h('circle', {cx: 5, cy: 12, r: 1.65}), h('circle', {cx: 12, cy: 12, r: 1.65}), h('circle', {cx: 19, cy: 12, r: 1.65})),
  }
  const btn = (label, onClick, props = {}) => h(Button, {type: 'button', onClick, ...props}, label)

  function Card({card, onEdit, onMove, onClaim, onOpenPr, onSession, onDragStart, onDragOver, onDrop, dragging, dropBefore, blockedBy = []}) {
    const repoName = pathName(card.repo)
    return h('article', {
      className: 'kanban-card' + (dragging ? ' dragging' : '') + (dropBefore ? ' drop-before' : ''),
      draggable: true,
      onDragStart: event => onDragStart(event, card),
      onDragOver: event => onDragOver(event, card),
      onDrop: event => onDrop(event, card.status, card.id),
    },
    h('div', {className: 'kanban-card-top'},
      h('span', {className: 'kanban-card-meta'},
        h('span', {className: `kanban-priority ${card.priority}`}, PRIORITY_LABELS[card.priority] || '中'),
        (card.pr_number || card.pr_title || card.pr_url) && h('a', {className:'kanban-pr-badge', href:card.pr_url||undefined, target:card.pr_url?'_blank':undefined, rel:'noopener noreferrer', onClick:event=>event.stopPropagation()}, card.pr_number ? `PR #${card.pr_number}` : 'PR'),
        card.github_url && h('a', {
          className: 'kanban-github-link',
          href: card.github_url, target: '_blank', rel: 'noopener noreferrer',
          title: `在 GitHub 打开 Issue #${card.github_number}`,
          onClick: event => event.stopPropagation(),
        }, `#${card.github_number}`)),
      h('span', {className: 'kanban-updated'}, new Date(card.updated).toLocaleDateString('zh-CN',
        {month: '2-digit', day: '2-digit'}))),
    h('button', {
      type: 'button',
      className: 'kanban-card-title-btn',
      title: card.title,
      'aria-label': `编辑需求 ${card.title}`,
      onClick: () => onEdit(card),
    }, h('span', {className: 'kanban-card-title'}, card.title)),
    (card.plan_key || card.stage > 1 || card.depends_on?.length > 0) && h('div', {className: 'kanban-plan-meta'},
      card.plan_key && h('span', {className: 'kanban-plan-key'}, card.plan_key),
      !card.depends_on?.length && h('span', {className: 'kanban-plan-parallel'}, '可并行'),
      card.depends_on?.length > 0 && h('span', {className: 'kanban-plan-deps'},
        `需先完成 ${card.depends_on.join('、')}`)),
    card.detail && h('p', {className: 'kanban-card-detail'}, card.detail),
    card.worktree && h('div', {className: 'kanban-worktree', title: card.worktree},
      h('span', null, [repoName, card.branch || '已领取'].filter(Boolean).join(' · ')),
      h('code', null, pathName(card.worktree))),
    card.tags?.length > 0 && h('div', {className: 'kanban-tags'},
      ...card.tags.map(tag => h('span', {key: tag}, tag))),
    h('div', {className: 'kanban-card-foot'},
      h('span', {className: 'kanban-assignee', title: card.assignee || '未指派'},
        card.assignee ? card.assignee.slice(0, 1).toLocaleUpperCase() : '·',
        h('small', null, card.assignee || '未指派')),
      h('div', {className: 'kanban-card-actions'},
        card.status === 'ready' && h('button', {
          type: 'button', className: 'kanban-claim-btn', title: '查看 PR 详情', 'aria-haspopup': 'dialog',
          onClick: event => { event.stopPropagation(); onOpenPr(card) },
        }, 'PR'),
        card.status === 'backlog' && h('button', {type: 'button', className: 'kanban-claim-btn is-primary',
          disabled: blockedBy.length > 0,
          title: blockedBy.length
            ? `需先完成 ${blockedBy.join('、')} 才能领取`
            : '先检查 main，再创建分支和 worktree',
          onClick: event => { event.stopPropagation(); onClaim(card)}}, '领取'),
        card.worktree && card.status === 'doing' && onSession && h('button', {
          type: 'button', className: 'kanban-claim-btn is-agent', title: '打开对应需求的主 Agent',
          onClick: event => { event.stopPropagation(); onSession(card) }
        }, '主 Agent'),
        h('span', {className: 'kanban-move'},
          h('button', {type: 'button', title: '移到上一列', 'aria-label': '移到上一列',
            onClick: event => { event.stopPropagation(); onMove(card, -1) }}, icons.arrowLeft),
          h('button', {type: 'button', title: '移到下一列', 'aria-label': '移到下一列',
            onClick: event => { event.stopPropagation(); onMove(card, 1) }}, icons.arrowRight)))))
  }

  function buildPlanTracks(tasks) {
    const byNumber = new Map()
    for (const task of tasks) {
      const match = /^(\d+)([A-Z]+)$/.exec(String(task.plan_key || ''))
      const number = match ? match[1] : '其他'
      if (!byNumber.has(number)) byNumber.set(number, [])
      byNumber.get(number).push(task)
    }
    return [...byNumber.entries()].sort((left, right) => {
      const numeric = Number(left[0]) - Number(right[0])
      return Number.isNaN(numeric) || numeric === 0
        ? String(left[0]).localeCompare(String(right[0]))
        : numeric
    }).map(([number, items]) => {
      const ordered = [...items].sort((left, right) => comparePlanKeys(left.plan_key, right.plan_key))
      const current = ordered.find(task => task.status !== 'done')
      return {
        number,
        tasks: ordered,
        summary: current
          ? `进行到 ${current.plan_key || current.title} · ${STATUS_LABELS[current.status] || current.status}`
          : '全部完成',
      }
    })
  }

  function FlowBoard({tracks, activeId = '', onSelect}) {
    return h('div', {className: 'kanban-plan-tracks'},
      ...tracks.map(track => h('div', {key: track.number, className: 'kanban-plan-track'},
        ...track.tasks.map(task => h('button', {
              key: task.id,
              type: 'button',
              className: 'kanban-flow-light status-' + task.status
                + (task.id === activeId ? ' active' : ''),
              title: `${task.plan_key || ''} ${task.title} · ${STATUS_LABELS[task.status] || task.status}`,
              'aria-label': `${task.plan_key || task.id}，${STATUS_LABELS[task.status] || task.status}`,
              onClick: () => onSelect?.(task),
            },
              h('span', null, task.plan_key || task.id),
              h('i', {'aria-hidden': true}))))))
  }

  // The standalone workbench also embeds this view without the desktop shell.
  return function Kanban(props) {
    const [fallback, setFallback] = useState(null)
    useEffect(() => {
      if (props.project) return
      let live = true
      request('/kanban/settings').then(value => {
        if (live) setFallback(value)
      }).catch(error => {
        if (live) setFallback({error: String(error)})
      })
      return () => { live = false }
    }, [props.project])
    const project = props.project || fallback
    if (!project) return null
    if (project.error) return h('p', {role: 'alert'}, project.error)
    return h(Board, {...props, project, key: kanbanCacheKey(project.repo, project.source, project.github_remote)})
  }

  function Board({models, onOpenMainAgent, onGuide, onGit, onOpenConflict, project}) {
    const {repo: boardRepo = '', source: boardSource = 'local', github_remote: githubRemote = 'upstream'} = project
    const boardCacheKey = kanbanCacheKey(boardRepo, boardSource, githubRemote)
    const [confirm, confirmDialog] = useConfirmDialog()
    const [confirming, setConfirming] = useState(false)
    const [cards, setCards] = useState(() => readKanbanCache(boardCacheKey)?.cards || null)
    const [query, setQuery] = useState('')
    const [priorityFilter, setPriorityFilter] = useState('')
    const [editing, setEditing] = useState(null)
    const [prDetails, setPrDetails] = useState(null)
    const [busy, setBusy] = useState(false)
    const [action, setAction] = useState('')
    const [error, setError] = useState('')
    const [notice, setNotice] = useState('')
    const [agentId, setAgentId] = useState('')
    const [githubTarget, setGithubTarget] = useState(project.github_target || null)
    const [progressOpen, setProgressOpen] = useState(false)
    const [syncBusy, setSyncBusy] = useState(false)
    const [autoSync, setAutoSync] = useState(null)
    const [trashOpen, setTrashOpen] = useState(false)
    const [trash, setTrash] = useState([])
    const [trashBusy, setTrashBusy] = useState(false)
    const [restoreBusy, setRestoreBusy] = useState('')
    const [trashError, setTrashError] = useState('')
    const [trashClearBusy, setTrashClearBusy] = useState(false)
    const [claiming, setClaiming] = useState(null)
    const [claimForm, setClaimForm] = useState({path: '', branch: ''})
    const [claimBusy, setClaimBusy] = useState(false)
    const [nameBusy, setNameBusy] = useState(false)
    const [claimError, setClaimError] = useState('')
    const [dragging, setDragging] = useState('')
    const [drop, setDrop] = useState(null)
    const [moreOpen, setMoreOpen] = useState(false)
    const [morePos, setMorePos] = useState({left: 0, top: 0, maxHeight: 360})
    const drag = useRef(null)
    const ignoreClick = useRef(false)
    const mutating = useRef(false)
    const pollingPaused = useRef(false)
    const moreTrigger = useRef(null)
    const moreMenu = useRef(null)
    const profiles = models?.profiles
    const agentOptions = useMemo(() => decompositionAgentOptions(profiles), [profiles])
    const preferredAgent = agentOptions.find(item => item.value === models?.active?.id)?.value
      || agentOptions[0]?.value || ''
    const selectedAgent = (profiles || []).find(profile =>
      profile.id === agentId && profile.key && String(profile.model || '').trim())
    pollingPaused.current = busy || claimBusy || nameBusy || syncBusy || trashBusy
      || !!restoreBusy || trashClearBusy || !!editing || !!prDetails || !!claiming || confirming || trashOpen


    async function openSession(card) {
      try {
        const {items} = await agentRequest('/main-agents')
        const session = items.find(item => item.requirement_id === card.id)
        if (!session) {
          setError('未找到对应会话，请在主 Agent 页面检查已归档会话或同步需求。')
          return
        }
        onOpenMainAgent(session.id, Boolean(session.executor_kind))
      } catch (problem) {
        setError(problem.message)
      }
    }


    useEffect(() => {
      if (boardSource !== 'github' || !boardRepo) {
        setAutoSync(null)
        return undefined
      }
      let live = true
      async function loadAutoSync() {
        if (document.hidden) return
        try {
          const status = await request('/kanban/github/auto-sync')
          if (live) setAutoSync(status)
        } catch {
          if (live) setAutoSync(null)
        }
      }
      loadAutoSync()
      const timer = window.setInterval(loadAutoSync, AUTO_SYNC_STATUS_REFRESH_MS)
      const focused = () => loadAutoSync()
      window.addEventListener('focus', focused)
      return () => {
        live = false
        window.clearInterval(timer)
        window.removeEventListener('focus', focused)
      }
    }, [boardSource, boardRepo])

    useEffect(() => {
      let live = true
      if (!boardRepo) {
        setCards([])
        return () => { live = false }
      }
      const cached = readKanbanCache(boardCacheKey)
      setCards(cached?.cards || null)
      const query = encodeURIComponent(boardRepo)
      async function load(background = false) {
        if (background && (pollingPaused.current || mutating.current)) return
        try {
          const items = await request('/kanban?repo=' + query)
          if (!live) return
          setCards(sortCards(items))
          if (!background) setError('')
        } catch (problem) {
          if (live && !background) setError(String(problem))
        }
      }
      if (!cached || Date.now() - cached.at >= KANBAN_CACHE_FRESH_MS) {
        load(!!cached)
      }
      const timer = window.setInterval(() => {
        if (!document.hidden) load(true)
      }, 5000)
      const focused = () => load(true)
      window.addEventListener('focus', focused)
      return () => {
        live = false
        window.clearInterval(timer)
        window.removeEventListener('focus', focused)
      }
    }, [boardRepo, boardCacheKey])

    useEffect(() => {
      if (boardCacheKey && Array.isArray(cards)) rememberKanbanCards(boardCacheKey, cards)
    }, [boardCacheKey, cards])

    useEffect(() => {
      if (!agentId || !agentOptions.some(item => item.value === agentId)) setAgentId(preferredAgent)
    }, [agentId, preferredAgent, agentOptions])

    useEffect(() => {
      if (!moreOpen) return undefined
      const close = event => {
        if (moreMenu.current?.contains(event.target) || moreTrigger.current?.contains(event.target)) return
        setMoreOpen(false)
      }
      const key = event => {
        if (event.key === 'Escape') {
          setMoreOpen(false)
          moreTrigger.current?.focus?.()
        }
      }
      const reposition = () => setMoreOpen(false)
      const frame = window.requestAnimationFrame(() => {
        moreMenu.current?.querySelector('[role="menuitem"]:not([disabled])')?.focus()
      })
      document.addEventListener('pointerdown', close, true)
      document.addEventListener('keydown', key)
      window.addEventListener('resize', reposition)
      return () => {
        window.cancelAnimationFrame(frame)
        document.removeEventListener('pointerdown', close, true)
        document.removeEventListener('keydown', key)
        window.removeEventListener('resize', reposition)
      }
    }, [moreOpen])

    function openMore(event) {
      const trigger = event.currentTarget
      moreTrigger.current = trigger
      if (moreOpen) {
        setMoreOpen(false)
        return
      }
      const rect = trigger.getBoundingClientRect()
      const width = Math.min(232, window.innerWidth - 24)
      setMorePos({
        left: Math.max(12, Math.min(rect.right - width, window.innerWidth - width - 12)),
        top: rect.bottom + 8,
        maxHeight: Math.max(180, Math.min(360, window.innerHeight - rect.bottom - 20)),
      })
      setMoreOpen(true)
    }

    const filtered = useMemo(() => visibleCards(cards || [], query)
      .filter(card => !priorityFilter || card.priority === priorityFilter),
    [cards, query, priorityFilter])
    const grouped = useMemo(() => Object.fromEntries(COLUMNS.map(column => {
      const entries = filtered.filter(card => card.status === column.id)
      if (column.id !== 'backlog') return [column.id, entries]
      const groupOrder = new Map()
      for (const card of entries) {
        if (card.plan_group && !groupOrder.has(card.plan_group)) {
          groupOrder.set(card.plan_group, groupOrder.size)
        }
      }
      const ordered = [...entries].sort((left, right) => {
        if (!!left.plan_group !== !!right.plan_group) return left.plan_group ? -1 : 1
        if (left.plan_group) {
          if (left.plan_group !== right.plan_group) {
            return (groupOrder.get(left.plan_group) ?? 0) - (groupOrder.get(right.plan_group) ?? 0)
          }
          return comparePlanKeys(left.plan_key, right.plan_key)
        }
        return (left.position ?? 0) - (right.position ?? 0)
      })
      return [column.id, ordered]
    })), [filtered])
    const counts = useMemo(() => Object.fromEntries(
      COLUMNS.map(column => [column.id, (cards || []).filter(card => card.status === column.id).length])
    ), [cards])
    const githubSyncWarning = boardSource === 'github' && autoSync?.enabled
      ? githubAutoSyncWarning(autoSync) : ''

    function pendingDependencies(card) {
      const dependencies = Array.isArray(card?.depends_on) ? card.depends_on : []
      if (!dependencies.length || !card?.plan_group) return []
      return dependencies.filter(key => {
        const dependency = (cards || []).find(item =>
          item.plan_group === card.plan_group && item.plan_key === key)
        return !dependency || dependency.status !== 'done'
      })
    }

    function openNew(status = 'backlog') {
      if (!boardRepo) {
        setNotice('请先在侧栏设置项目，再新建需求。')
        return
      }
      setEditing(emptyForm(status))
      setAgentId(preferredAgent)
      setError('')
      setNotice('')
    }

    function openEdit(card) {
      if (ignoreClick.current) return
      setEditing(fromCard(card))
      setError('')
      setNotice('')
    }

    function openClaim(card) {
      if (!boardRepo) {
        setNotice('请先在侧栏设置项目，再领取需求。')
        return
      }
      setClaiming(card)
      setClaimForm({
        path: readClaimMemory(boardRepo) || defaultWorktreeRoot(boardRepo),
        branch: claimBranchName(card.id),
      })
      setClaimError('')
      setNotice('')
    }

    async function syncGithub(targetRepo = boardRepo) {
      if (!targetRepo || syncBusy) return
      setSyncBusy(true)
      setError('')
      try {
        const result = await request('/kanban/github/sync', 'POST', {repo: targetRepo})
        const items = await request('/kanban?repo=' + encodeURIComponent(targetRepo))
        setCards(sortCards(items))
        setGithubTarget(current => ({
          ...(current || {}), full_name: result.repository || '', github_url: result.github_url || '',
        }))
        setNotice(`已同步 GitHub · ${result.repository || ''}：新增 ${result.imported ?? 0} 条，`
          + `更新 ${result.updated ?? 0} 条，共 ${result.total ?? items.length} 条需求。`)
      } catch (problem) {
        setError(String(problem))
      } finally {
        setSyncBusy(false)
      }
    }

    async function openTrash() {
      setTrashOpen(true)
      setTrashBusy(true)
      setTrashError('')
      try {
        const items = await request('/kanban/trash?repo=' + encodeURIComponent(boardRepo))
        setTrash(items)
      } catch (problem) {
        setTrashError(String(problem))
      } finally {
        setTrashBusy(false)
      }
    }

    async function restore(item) {
      if (!item || restoreBusy) return
      setRestoreBusy(item.id)
      setTrashError('')
      try {
        const saved = await request('/kanban/' + item.id + '/restore', 'POST')
        setTrash(items => items.filter(current => current.id !== item.id))
        setCards(items => sortCards([...(items || []), saved]))
        setNotice(`已恢复「${saved.title}」`
          + (saved.source === 'github' && saved.status !== 'done' ? '，GitHub Issue 已重新打开。' : '。'))
      } catch (problem) {
        setTrashError(String(problem))
      } finally {
        setRestoreBusy('')
      }
    }

    async function clearTrash() {
      if (trashClearBusy || !trash.length) return
      setConfirming(true)
      const ok = await confirm({
        title: '确认清空当前看板的回收站？',
        message: '当前看板回收站中的需求将被永久移除；已关闭的 GitHub Issue 不会在后续同步时重新出现在看板中。',
        confirmLabel: '确认清空',
        cancelLabel: '取消',
        danger: true,
      })
      setConfirming(false)
      if (!ok) return
      setTrashClearBusy(true)
      setTrashError('')
      try {
        const result = await request('/kanban/trash?repo=' + encodeURIComponent(boardRepo), 'DELETE')
        setTrash([])
        setNotice(`已清空回收站${result?.cleared ? `，共移除 ${result.cleared} 条记录` : ''}。`)
      } catch (problem) {
        setTrashError(String(problem))
      } finally {
        setTrashClearBusy(false)
      }
    }

    function close() {
      if (!busy) { setEditing(null); setError('') }
    }

    function payload() {
      const data = {
        title: editing.title.trim(),
        detail: editing.detail.trim(),
        status: editing.status,
        priority: editing.priority,
        assignee: editing.assignee.trim(),
        tags: parseTags(editing.tags),
      }
      if (!editing.id) data.project_repo = boardRepo
      return data
    }

    async function save(event) {
      event.preventDefault()
      if (!editing || busy || !editing.title.trim()) return
      setBusy(true)
      setAction('save')
      setError('')
      try {
        const saved = editing.id
          ? await request('/kanban/' + editing.id, 'PATCH', payload())
          : await request('/kanban', 'POST', payload())
        setCards(items => sortCards(editing.id
          ? items.map(item => item.id === saved.id ? saved : item)
          : [...items, saved]))
        setEditing(null)
      } catch (problem) {
        setError(String(problem))
      } finally {
        setBusy(false)
        setAction('')
      }
    }

    async function decompose() {
      if (!editing || editing.id || busy || !editing.title.trim() || !selectedAgent) return
      setBusy(true)
      setAction('decompose')
      setError('')
      try {
        const result = await request('/kanban/decompose', 'POST',
          {...decompositionPayload(editing, selectedAgent), project_repo: boardRepo},
          selectedAgent.key)
        setCards(items => sortCards([...items, ...(result.items || [])]))
        setEditing(null)
      } catch (problem) {
        setError(String(problem))
      } finally {
        setBusy(false)
        setAction('')
      }
    }

    async function removeEditing() {
      const target = editing
      if (!target?.id || busy) return
      setEditing(null)
      setConfirming(true)
      const ok = await confirm({
        title: target.source === 'github' ? '将这条 GitHub 需求移入回收站？' : '将这条需求移入回收站？',
        message: h('span', {className: 'kanban-confirm-copy'},
          target.source === 'github'
            ? `「${target.title}」将关闭 Issue ${target.github_number ? `#${target.github_number}` : ''} 并移入回收站，可随时恢复。`
            : `「${target.title}」将移入回收站，可随时恢复。`),
        confirmLabel: '移入回收站',
        cancelLabel: '取消',
        danger: true,
      })
      setConfirming(false)
      if (!ok) {
        setEditing(target)
        return
      }
      setBusy(true)
      setAction('delete')
      setError('')
      try {
        await request('/kanban/' + target.id, 'DELETE')
        setCards(items => (items || []).filter(item => item.id !== target.id))
        setEditing(current => (current?.id === target.id ? null : current))
        setNotice(`已将「${target.title}」移入回收站。`)
      } catch (problem) {
        setError(String(problem))
        setEditing(current => current || target)
      } finally {
        setBusy(false)
        setAction('')
      }
    }

    async function claim(event) {
      event.preventDefault()
      if (!claiming || claimBusy || nameBusy) return
      const path = claimForm.path.trim()
      const branch = claimForm.branch.trim()
      if (!boardRepo) {
        setClaimError('请先在侧栏设置项目。')
        return
      }
      if (!branch) {
        setClaimError('请填写分支名称，或先用 Agent 生成。')
        return
      }
      setClaimBusy(true)
      setClaimError('')
      try {
        const saved = await request('/kanban/' + claiming.id + '/claim', 'POST', {path, branch, sync_main: true})
        setCards(items => sortCards(items.map(item => item.id === saved.id ? saved : item)))
        rememberClaimMemory(boardRepo, path)
        setNotice(`已领取「${saved.title}」，分支 ${saved.branch} 已创建。工作树位置：${saved.worktree}`)
        setClaiming(null)
        if (saved.main_agent_id && onOpenMainAgent) onOpenMainAgent(saved.main_agent_id, saved.main_agent_status !== 'needs_selection')
      } catch (problem) {
        setClaimError(String(problem))
      } finally {
        setClaimBusy(false)
      }
    }

    async function suggestNames() {
      if (!claiming || nameBusy || claimBusy || !selectedAgent) return
      setNameBusy(true)
      setClaimError('')
      try {
        const result = await request('/kanban/' + claiming.id + '/suggest-names', 'POST',
          {connection: agentConnection(selectedAgent)}, selectedAgent.key)
        setClaimForm(current => ({
          ...current,
          branch: result.branch || current.branch,
        }))
      } catch (problem) {
        setClaimError(String(problem))
      } finally {
        setNameBusy(false)
      }
    }

    function moveTo(card, status, beforeId = null) {
      const result = moveCard(cards, card.id, status, beforeId)
      if (!result.patch) return
      const previous = cards
      mutating.current = true
      setCards(result.cards)
      setError('')
      request('/kanban/' + card.id, 'PATCH', result.patch).then(saved => {
        setCards(items => sortCards(items.map(item => item.id === saved.id ? saved : item)))
      }).catch(problem => {
        setCards(previous)
        setError(String(problem))
      }).finally(() => {
        mutating.current = false
      })
    }

    function shift(card, direction) {
      const index = COLUMNS.findIndex(column => column.id === card.status)
      const next = COLUMNS[index + direction]
      if (next) moveTo(card, next.id, null)
    }

    function onDragStart(event, card) {
      drag.current = card
      ignoreClick.current = true
      event.dataTransfer.effectAllowed = 'move'
      event.dataTransfer.setData('text/plain', card.id)
      setDragging(card.id)
    }

    function onCardDragOver(event, card) {
      event.preventDefault()
      event.stopPropagation()
      setDrop({status: card.status, before: card.id})
    }

    function onColumnDragOver(event, status) {
      event.preventDefault()
      setDrop(current => current?.status === status && !current.before ? current : {status, before: null})
    }

    function onDrop(event, status, before = null) {
      event.preventDefault()
      event.stopPropagation()
      const card = drag.current
      drag.current = null
      setDragging('')
      setDrop(null)
      if (card) moveTo(card, status, before)
      window.setTimeout(() => { ignoreClick.current = false }, 180)
    }

    const dialogTitle = editing?.id ? '编辑需求' : '新建需求'
    const boardName = pathName(boardRepo)
    const planTasks = editing?.plan_group
      ? [...(cards || [])]
        .filter(item => item.plan_group === editing.plan_group)
        .sort((left, right) => comparePlanKeys(left.plan_key, right.plan_key))
      : []
    const planTracks = planTasks.length > 1 ? buildPlanTracks(planTasks) : []
    const workflowMap = new Map()
    for (const card of cards || []) {
      if (!card.plan_group) continue
      if (!workflowMap.has(card.plan_group)) workflowMap.set(card.plan_group, [])
      workflowMap.get(card.plan_group).push(card)
    }
    const workflowGroups = [...workflowMap.entries()].map(([groupId, tasks]) => {
      const ordered = [...tasks].sort((left, right) => comparePlanKeys(left.plan_key, right.plan_key))
      return {
        id: groupId,
        tasks: ordered,
        tracks: buildPlanTracks(ordered),
        done: ordered.filter(item => item.status === 'done').length,
      }
    })
    const menuItem = (label, action, props = {}) => h('button', {
      type: 'button', role: 'menuitem', className: 'gt-menu-item', ...props,
      onClick: () => { setMoreOpen(false); action?.() },
    }, label)
    const sourceLabel = boardSource === 'github'
      ? (githubTarget?.full_name ? `GitHub · ${githubTarget.full_name}` : 'GitHub Issues')
      : '本机'
    return h('section', {className: 'kanban-view'},
      h('header', {className: 'kanban-head'},
        h('div', {className: 'kanban-head-main'},
          h('h1', {className: 'kanban-title'}, '需求看板'),
          h('div', {className: 'kanban-head-status'},
            boardRepo && h('span', {className: 'kanban-repo', title: boardRepo}, boardName),
            boardRepo && h('span', {
              className: 'kanban-source ' + boardSource,
              title: boardSource === 'github'
                ? (githubTarget ? `Issue 仓库：${githubTarget.full_name}（${githubTarget.remote || githubRemote}）` : '')
                : '需求数据保存在本机',
            }, sourceLabel),
            boardRepo && boardSource === 'github' && autoSync?.enabled && h('span', {
              className: 'kanban-sync-state' + (autoSync.last_error ? ' is-warning' : ''),
              title: `每 ${Math.round(autoSync.interval_seconds)} 秒自动从 GitHub Issues 拉取最新需求`
                + (autoSync.last_error ? `；上次同步失败：${autoSync.last_error}` : ''),
            }, autoSync.last_error ? '自动同步异常' : '自动同步'),
            h('span', {className: 'kanban-count'},
              !boardRepo ? '尚未选择项目' : cards === null ? '正在读取…' : `${cards.length} 条需求`))),
        h('div', {className: 'kanban-head-actions'},
          boardRepo && boardSource === 'github' && btn('同步 GitHub', () => syncGithub(), {
            size: 'md', className: 'kanban-secondary-btn', disabled: syncBusy, loading: syncBusy,
            icon: icons.refresh, title: autoSync?.enabled
              ? '也可点击立即从 GitHub Issues 拉取最新需求'
              : '从 GitHub Issues 拉取最新需求'}),
          h('button', {
            type: 'button', className: 'kanban-more-btn', onClick: openMore,
            'aria-label': '更多操作', 'aria-haspopup': 'menu', 'aria-expanded': moreOpen, title: '更多操作',
          }, icons.more),
          btn('新建需求', () => openNew(), {
            variant: 'filled', size: 'md', className: 'kanban-primary-btn',
            icon: icons.plus, disabled: !cards,
          }))),
      moreOpen && h('div', {
        ref: moreMenu, className: 'gt-context-menu kanban-more-menu', role: 'menu',
        'aria-label': '看板更多操作', onKeyDown: onMenuKey,
        style: {left: morePos.left, top: morePos.top, maxHeight: morePos.maxHeight},
      },
        onGuide && menuItem('领取与交付', onGuide),
        menuItem('流程进度', () => setProgressOpen(true), {title: '查看各任务的流程进度'}),
        onOpenConflict && menuItem('冲突合并', onOpenConflict, {title: '进入冲突合并页'}),
        boardRepo && menuItem('回收站', openTrash, {title: '查看误删的需求并恢复到看板'})),
      h('div', {className: 'kanban-tools'},
        h(SearchField, {className: 'kanban-search', value: query, onValueChange: setQuery,
          placeholder: '搜索需求、负责人或标签…', 'aria-label': '搜索需求'}),
        h('div', {className: 'kanban-tools-side'},
          h('div', {className: 'kanban-priority-filter'},
            h(Choice, {items: PRIORITY_FILTER_ITEMS, value: priorityFilter,
              onValueChange: setPriorityFilter, 'aria-label': '按优先级筛选'})),
          (query || priorityFilter) && h('span', {className: 'kanban-filter-count'}, `${filtered.length} 条`))),
      githubSyncWarning && h('div', {className: 'kanban-sync-warning', role: 'alert'},
        h('strong', null, 'GitHub 自动同步失败'),
        h('span', null, githubSyncWarning)),
      error && !editing && h('p', {className: 'kanban-error', role: 'alert'}, error),
      notice && h('p', {className: 'kanban-notice', role: 'status'}, notice),
      h('div', {className: 'kanban-board'},
        ...COLUMNS.map(column => h('section', {key: column.id,
          className: 'kanban-column'
            + (drop?.status === column.id ? ' over' : ''),
          'data-status': column.id,
          onDragOver: event => onColumnDragOver(event, column.id),
          onDrop: event => onDrop(event, column.id)},
        h('header', {className: 'kanban-column-head', title: column.hint},
          h('span', {className: 'kanban-dot ' + column.id}),
          h('span', {className: 'kanban-column-title'}, column.label),
          h('span', {className: 'kanban-column-count'}, counts[column.id] ?? 0),
          btn(null, () => openNew(column.id), {size: 'sm', icon: icons.plus, className: 'kanban-column-add',
            'aria-label': `在${column.label}中新建需求`, title: `在${column.label}中新建需求`})),
        h('div', {className: 'kanban-cards'},
          grouped[column.id].map(card => h(Card, {key: card.id, card,
            blockedBy: pendingDependencies(card),
            onEdit: openEdit, onMove: shift, onClaim: openClaim, onOpenPr: card => setPrDetails(kanbanPrDetails(card)),
            onSession: onOpenMainAgent && openSession,
            onDragStart, onDragOver: onCardDragOver,
            onDrop: (event, status, before) => onDrop(event, status, before),
            dragging: dragging === card.id,
            dropBefore: drop?.before === card.id})),
          !grouped[column.id].length && h('p', {className: 'kanban-empty'},
            !boardRepo ? '请先在侧栏设置项目'
              : cards === null ? '正在读取当前项目需求…'
              : query || priorityFilter ? '没有匹配的需求' : '暂无需求，点击 + 新建'))))),
      h(Modal, {className: 'fp-dialog kanban-dialog', open: !!prDetails, title: prDetails?.heading,
        closeButton: true,
        onOpenChange: open => { if (!open) setPrDetails(null) },
        footer: btn('关闭', () => setPrDetails(null), {size: 'md'})},
      h('div', {className: 'kanban-form'},
        h('div', {className: 'github-pr-hero-title'}, h('strong', null, prDetails?.title)),
        h('pre', {className: 'github-pr-description'}, prDetails?.body))),
      h(Modal, {className: 'fp-dialog kanban-dialog', open: !!editing, title: dialogTitle,
        closeButton: true, dismissible: !busy,
        onOpenChange: open => { if (!open) close() },
        footer: h(React.Fragment, null,
          editing?.id && btn('删除', removeEditing, {size: 'md', className: 'fp-btn-danger', disabled: busy}),
          btn('取消', close, {size: 'md', disabled: busy}),
          !editing?.id && h(Button, {type: 'button', size: 'md', onClick: decompose, disabled: busy
            || !editing?.title?.trim() || !selectedAgent, loading: busy && action === 'decompose'},
          'Agent 拆解到待办'),
          h(Button, {type: 'submit', form: 'kanban-form', variant: 'filled', size: 'md', loading: busy,
            disabled: busy || !editing?.title?.trim()}, '保存'))},
      h('form', {id: 'kanban-form', className: 'kanban-form', onSubmit: save},
        h('label', null, '标题',
          h(Input, {value: editing?.title || '', maxLength: 200,
            onValueChange: value => setEditing({...editing, title: value}),
            placeholder: '例如：补充分支拓扑的上游状态', 'aria-label': '需求标题'})),
        h('label', null, '说明',
          h('textarea', {className: 'kanban-textarea', value: editing?.detail || '', maxLength: 5000,
            onChange: event => setEditing({...editing, detail: event.target.value}),
            placeholder: '补充验收标准、边界条件或实现提示。'})),
        !editing?.id && h('section', {className: 'kanban-agent-box', 'aria-label': 'Agent 需求拆解'},
          h('div', {className: 'kanban-agent-head'},
            h('strong', null, 'Agent 拆解'),
            h('span', null, agentOptions.length ? `${agentOptions.length} 个可用 Agent` : '尚未配置')),
          agentOptions.length > 0
            ? h('label', null, '拆解 Agent',
              h(Choice, {items: agentOptions, value: agentId, disabled: busy,
                onValueChange: setAgentId, 'aria-label': '拆解 Agent'}))
            : h('p', {className: 'kanban-agent-note'},
              '请先在「模型与密钥」配置模型与密钥。'),
          agentOptions.length > 0 && h('p', {className: 'kanban-agent-note'},
            '拆解结果将写入「待办」。')),
        h('div', {className: 'kanban-form-grid'},
          h('label', null, '状态',
            h(Choice, {items: STATUS_ITEMS, value: editing?.status || 'backlog',
              onValueChange: value => setEditing({...editing, status: value}), 'aria-label': '需求状态'})),
          h('label', null, '优先级',
            h(Choice, {items: PRIORITIES, value: editing?.priority || 'medium',
              onValueChange: value => setEditing({...editing, priority: value}), 'aria-label': '需求优先级'}))),
        h('label', null, '负责人',
          h(Input, {value: editing?.assignee || '', maxLength: 80,
            onValueChange: value => setEditing({...editing, assignee: value}),
            placeholder: boardSource === 'github' ? 'GitHub 用户名，例如 octocat' : '例如：Codex、Claude Code、DeepSeek',
            'aria-label': '负责人'})),
        h('label', null, '标签',
          h(Input, {value: editing?.tags || '', maxLength: 300,
            onValueChange: value => setEditing({...editing, tags: value}),
            placeholder: '用逗号分隔，例如：UI、Git、评审', 'aria-label': '需求标签'})),
        editing?.source === 'github' && h('p', {className: 'kanban-agent-note'},
          '来自 GitHub ',
          editing.github_repo ? `${editing.github_repo} ` : '',
          editing.github_url
            ? h('a', {href: editing.github_url, target: '_blank', rel: 'noopener noreferrer'},
              `#${editing.github_number}`)
            : `#${editing.github_number}`,
          '（移入回收站会关闭 Issue，恢复时重新打开）。'),
        planTasks.length > 1 && h('section', {className: 'kanban-plan-progress', 'aria-label': '工作流程进度'},
          h('div', {className: 'kanban-plan-progress-head'},
            h('strong', null, '工作流程进度')),
          h(FlowBoard, {tracks: planTracks, activeId: editing.id, onSelect: task => {
            setEditing({...task, tags: task.tags || []})
            setError('')
          }})),
        error && h('p', {className: 'kanban-error', role: 'alert'}, error))),
      h(Modal, {className: 'fp-dialog kanban-dialog kanban-progress-dialog', open: progressOpen,
        title: '流程进度', closeButton: true, onOpenChange: setProgressOpen,
        footer: btn('关闭', () => setProgressOpen(false), {size: 'md'})},
      h('div', {className: 'kanban-form'},
        !workflowGroups.length && h('div', {className: 'kanban-empty kanban-progress-empty'}, '暂无流程记录'),
        ...workflowGroups.map(group => h('section', {
          key: group.id, className: 'kanban-progress-group',
        },
          h(FlowBoard, {tracks: group.tracks, onSelect: task => {
            setProgressOpen(false)
            setEditing(fromCard(task))
            setError('')
            setNotice('')
          }}))))),
      h(Modal, {className: 'fp-dialog kanban-dialog kanban-claim-dialog', open: !!claiming,
        title: '领取需求', closeButton: true, dismissible: !claimBusy && !nameBusy,
        onOpenChange: open => {
          if (!open && !claimBusy && !nameBusy) { setClaiming(null); setClaimError('') }
        },
        footer: h(React.Fragment, null,
          btn('取消', () => { setClaiming(null); setClaimError('') },
            {size: 'md', disabled: claimBusy || nameBusy}),
          h(Button, {type: 'submit', form: 'kanban-claim-form', variant: 'filled', size: 'md',
            loading: claimBusy,
            disabled: claimBusy || nameBusy || !boardRepo || !claimForm.branch.trim()},
          '确认领取'))},
      h('form', {id: 'kanban-claim-form', className: 'kanban-form', onSubmit: claim},
        h('p', {className: 'kanban-claim-copy'},
          h('strong', null, claiming?.title || ''),
          ' 将同步上游 main 后创建分支与工作树。'),
        h('div', {className: 'kanban-claim-repo'},
          h('div', null,
            h('span', null, '看板项目仓库'),
            h('code', {title: boardRepo}, pathName(boardRepo)))),
        h('section', {className: 'kanban-agent-box', 'aria-label': 'Agent 生成名称'},
          h('div', {className: 'kanban-agent-head'},
            h('strong', null, 'Agent 生成名称'),
            h('span', null, agentOptions.length ? `${agentOptions.length} 个可用 Agent` : '尚未配置')),
          agentOptions.length > 0
            ? h(Choice, {items: agentOptions, value: agentId, disabled: claimBusy || nameBusy,
              onValueChange: setAgentId, 'aria-label': '命名 Agent'})
            : h('p', {className: 'kanban-agent-note'},
              '请先在「模型与密钥」配置模型与密钥。'),
          agentOptions.length > 0 && h(Button, {type: 'button', size: 'md', onClick: suggestNames,
            loading: nameBusy, disabled: claimBusy || nameBusy || !selectedAgent}, 'Agent 生成名称'),
          agentOptions.length > 0 && h('p', {className: 'kanban-agent-note'},
            '仅发送标题与说明生成分支名，可手动修改。')),
        h('label', null, '分支名称',
          h(Input, {value: claimForm.branch, maxLength: 200,
            onValueChange: value => setClaimForm({...claimForm, branch: value}),
            placeholder: '例如：feat/agent-name-worktree', 'aria-label': '领取分支名称'})),
        h('label', null, 'Worktree 根目录',
          h(Input, {value: claimForm.path, maxLength: 4096,
            onValueChange: value => setClaimForm({...claimForm, path: value}),
            placeholder: '例如：D:\\GithubProjects\\worktrees\\flowpilot',
            'aria-label': 'Worktree 根目录'})),
        h('p', {className: 'kanban-agent-note'},
          '将在该目录下按分支名创建子文件夹，并按项目记住。'),
        onGit && claimError.includes('本地 main 与') && h('div', {className: 'kanban-claim-repo'},
          h('span', null, '请先核对 main 上游并同步主线。'),
          btn('前往 Git 树', onGit, {size: 'md'})),
        claimError && h('p', {className: 'kanban-error', role: 'alert'}, claimError))),
      confirmDialog,
      h(Modal, {className: 'fp-dialog kanban-dialog kanban-trash-dialog', open: trashOpen,
        title: '需求回收站', closeButton: true,
        onOpenChange: open => {
          if (!open && !restoreBusy && !trashClearBusy) setTrashOpen(false)
        },
        footer: h(React.Fragment, null,
          btn('清空回收站', clearTrash, {
            size: 'md', className: 'fp-btn-danger',
            disabled: trashBusy || !!restoreBusy || trashClearBusy || !trash.length,
          }),
          btn('关闭', () => setTrashOpen(false), {size: 'md', disabled: !!restoreBusy}))},
      h('div', {className: 'kanban-trash-list'},
        trashError && h('p', {className: 'kanban-error', role: 'alert'}, trashError),
        trashBusy && h('p', {className: 'kanban-agent-note'}, '正在读取回收站…'),
        !trashBusy && !trashError && !trash.length && h('p', {className: 'kanban-agent-note'}, '回收站是空的。'),
        ...trash.map(item => h('article', {key: item.id, className: 'kanban-trash-item'},
          h('div', {className: 'kanban-trash-copy'},
            h('strong', null, item.title),
            h('span', null,
              (item.source === 'github'
                ? `GitHub ${item.github_repo || ''} #${item.github_number || ''}`
                : '本机需求'),
              ' · ', item.deleted_at
                ? new Date(item.deleted_at).toLocaleString('zh-CN', {month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'})
                : '')),
          btn(restoreBusy === item.id ? '恢复中…' : '恢复', () => restore(item), {
            size: 'md', className: 'kanban-secondary-btn',
            disabled: !!restoreBusy || trashClearBusy,
          }))))))
  }
}
