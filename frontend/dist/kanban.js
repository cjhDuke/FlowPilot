import {request as agentRequest} from './main-agents.js'
import {
  COLUMNS, PRIORITIES, PRIORITY_LABELS, STATUS_LABELS,
  agentConnection, claimBranchName, decompositionAgentOptions, decompositionPayload, moveCard,
  githubAutoSyncWarning, kanbanCacheKey, kanbanPrDetails, parseTags, sortCards, visibleCards,
} from './kanban-model.js'
import {createGitHubPR} from './github-pr.js'

const STATUS_ITEMS = COLUMNS.map(item => ({value: item.id, label: item.label}))
const SOURCE_ITEMS = [
  {value: 'local', label: '本机（SQLite）'},
  {value: 'github', label: 'GitHub Issues（在线同步）'},
]
const GITHUB_REMOTE_ITEMS = [
  {value: 'upstream', label: 'upstream · 原始仓库'},
  {value: 'origin', label: 'origin · 当前远端'},
]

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
const KANBAN_REPO_KEY = 'flowpilot.kanban.lastRepo'
const KANBAN_CACHE_LIMIT = 16
const KANBAN_CACHE_FRESH_MS = 5000
const AUTO_SYNC_STATUS_REFRESH_MS = 5000
const KANBAN_CARDS_CACHE = new Map()

function readKanbanRepo() {
  try {
    return localStorage.getItem(KANBAN_REPO_KEY) || ''
  } catch {
    return ''
  }
}

function rememberKanbanRepo(repo) {
  try {
    if (repo) localStorage.setItem(KANBAN_REPO_KEY, repo)
    else localStorage.removeItem(KANBAN_REPO_KEY)
  } catch { /* The server setting remains the source of truth. */ }
}

function readKanbanCache(repo) {
  if (!repo) return null
  return KANBAN_CARDS_CACHE.get(repo) || null
}

function rememberKanbanCards(repo, cards) {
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
  const glyph = path => h('svg', {viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor',
    strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true},
  h('path', {d: path}))
  const icons = {
    plus: glyph('M12 4v16M4 12h16'),
    arrowLeft: glyph('M15 5l-7 7 7 7'),
    arrowRight: glyph('M9 5l7 7-7 7'),
    edit: glyph('M4 20h4L19 9l-4-4L4 16ZM14 6l4 4'),
    folder: glyph('M3 6Q3 4 5 4H9L12 7H19Q21 7 21 9V18Q21 20 19 20H5Q3 20 3 18Z'),
  }
  const btn = (label, onClick, props = {}) => h(Button, {type: 'button', onClick, ...props}, label)
  const GitHubPR = createGitHubPR(React, glass, request, Choice)

  function Card({card, onEdit, onMove, onClaim, onOpenPr, onSession, onDragStart, onDragOver, onDrop, dragging, dropBefore, blockedBy = []}) {
    const repoName = pathName(card.repo)
    return h('article', {
      className: 'kanban-card' + (dragging ? ' dragging' : '') + (dropBefore ? ' drop-before' : ''),
      draggable: true, tabIndex: 0, role: 'button',
      'aria-label': `编辑需求 ${card.title}`,
      onClick: () => onEdit(card),
      onKeyDown: event => {
        if (event.target === event.currentTarget && (event.key === 'Enter' || event.key === ' ')) {
          event.preventDefault()
          onEdit(card)
        }
      },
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
    h('strong', {className: 'kanban-card-title'}, card.title),
    (card.plan_key || card.stage > 1 || card.depends_on?.length > 0) && h('div', {className: 'kanban-plan-meta'},
      card.plan_key && h('span', {className: 'kanban-plan-key'}, card.plan_key),
      !card.depends_on?.length && h('span', {className: 'kanban-plan-parallel'}, '可并行'),
      card.depends_on?.length > 0 && h('span', {className: 'kanban-plan-deps'},
        `需先完成 ${card.depends_on.join('、')}`)),
    card.detail && h('p', {className: 'kanban-card-detail'}, card.detail),
    card.worktree && h('div', {className: 'kanban-worktree'},
      h('span', null, [repoName, card.branch || '已领取'].filter(Boolean).join(' · ')),
      h('code', {title: card.worktree}, card.worktree)),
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
        card.status === 'backlog' && h('button', {type: 'button', className: 'kanban-claim-btn',
          disabled: blockedBy.length > 0,
          title: blockedBy.length
            ? `需先完成 ${blockedBy.join('、')} 才能领取`
            : '先检查 main，再创建分支和 worktree',
          onClick: event => { event.stopPropagation(); onClaim(card)}}, '领取'),
        card.worktree && card.status === 'doing' && onSession && h('button', {
          type: 'button', className: 'kanban-claim-btn', title: '打开对应需求的主 Agent',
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

  return function Kanban({models, onOpenMainAgent, onGuide, onGit} = {}) {
    const [cards, setCards] = useState(null)
    const [query, setQuery] = useState('')
    const [editing, setEditing] = useState(null)
    const [prDetails, setPrDetails] = useState(null)
    const [confirm, setConfirm] = useState(null)
    const [busy, setBusy] = useState(false)
    const [action, setAction] = useState('')
    const [error, setError] = useState('')
    const [notice, setNotice] = useState('')
    const [agentId, setAgentId] = useState('')
    const [boardRepo, setBoardRepo] = useState(readKanbanRepo)
    const [boardSource, setBoardSource] = useState('local')
    const [githubTarget, setGithubTarget] = useState(null)
    const [githubRemote, setGithubRemote] = useState('upstream')
    const [githubOpen, setGithubOpen] = useState(false)
    const [githubStatus, setGithubStatus] = useState(null)
    const [projects, setProjects] = useState([])
    const [repoOpen, setRepoOpen] = useState(false)
    const [progressOpen, setProgressOpen] = useState(false)
    const [repoDraft, setRepoDraft] = useState('')
    const [sourceDraft, setSourceDraft] = useState('local')
    const [remoteDraft, setRemoteDraft] = useState('upstream')
    const [repoBusy, setRepoBusy] = useState(false)
    const [repoError, setRepoError] = useState('')
    const [syncBusy, setSyncBusy] = useState(false)
    const [autoSync, setAutoSync] = useState(null)
    const [trashOpen, setTrashOpen] = useState(false)
    const [trash, setTrash] = useState([])
    const [trashBusy, setTrashBusy] = useState(false)
    const [restoreBusy, setRestoreBusy] = useState('')
    const [trashError, setTrashError] = useState('')
    const [trashClearOpen, setTrashClearOpen] = useState(false)
    const [trashClearBusy, setTrashClearBusy] = useState(false)
    const [claiming, setClaiming] = useState(null)
    const [claimForm, setClaimForm] = useState({path: '', branch: ''})
    const [claimBusy, setClaimBusy] = useState(false)
    const [nameBusy, setNameBusy] = useState(false)
    const [claimError, setClaimError] = useState('')
    const [dragging, setDragging] = useState('')
    const [drop, setDrop] = useState(null)
    const boardCacheKey = kanbanCacheKey(boardRepo, boardSource, githubRemote)
    const drag = useRef(null)
    const ignoreClick = useRef(false)
    const mutating = useRef(false)
    const pollingPaused = useRef(false)
    const profiles = models?.profiles
    const agentOptions = useMemo(() => decompositionAgentOptions(profiles), [profiles])
    const preferredAgent = agentOptions.find(item => item.value === models?.active?.id)?.value
      || agentOptions[0]?.value || ''
    const selectedAgent = (profiles || []).find(profile =>
      profile.id === agentId && profile.key && String(profile.model || '').trim())
    pollingPaused.current = busy || claimBusy || nameBusy || syncBusy || trashBusy
      || !!restoreBusy || trashClearBusy || !!editing || !!prDetails || !!claiming || !!confirm || trashOpen

    useEffect(() => {
      let live = true
      Promise.all([request('/kanban/settings'), request('/kanban/projects')]).then(([settings, known]) => {
        if (!live) return
        const repo = settings?.repo || ''
        rememberKanbanRepo(repo)
        setBoardRepo(repo)
        setBoardSource(settings?.source || 'local')
        setGithubTarget(settings?.github_target || null)
        setGithubRemote(settings?.github_remote || 'upstream')
        setProjects([...new Set((known?.items || []).filter(item => typeof item === 'string' && item))])
      }).catch(problem => {
        if (live) setError(String(problem))
      })
      return () => { live = false }
    }, [])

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

    async function loadGitHubStatus() {
      const query = boardRepo ? '?repo=' + encodeURIComponent(boardRepo) : ''
      try {
        const status = await request('/github/status' + query)
        setGithubStatus(status)
        return status
      } catch (problem) {
        const failed = {
          configured: false, connected: false, needs_reconnect: false,
          account: null, repository: null, repository_error: String(problem),
        }
        setGithubStatus(failed)
        return failed
      }
    }

    useEffect(() => {
      let live = true
      const query = boardRepo ? '?repo=' + encodeURIComponent(boardRepo) : ''
      request('/github/status' + query).then(status => {
        if (live) setGithubStatus(status)
      }).catch(problem => {
        if (!live) return
        setGithubStatus({
          configured: false, connected: false, needs_reconnect: false,
          account: null, repository: null, repository_error: String(problem),
        })
      })
      return () => { live = false }
    }, [boardRepo])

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

    const filtered = useMemo(() => visibleCards(cards || [], query), [cards, query])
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
        openRepo()
        setNotice('请先选择或添加项目，再新建需求。')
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
        openRepo()
        setNotice('请先设置需求看板项目路径，再领取需求。')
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

    function openRepo() {
      setRepoDraft(boardRepo)
      setSourceDraft(boardSource)
      setRemoteDraft(githubRemote)
      setRepoError('')
      setNotice('')
      setRepoOpen(true)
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
      setTrashClearOpen(false)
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
      if (trashClearBusy) return
      setTrashClearBusy(true)
      setTrashError('')
      try {
        const result = await request('/kanban/trash?repo=' + encodeURIComponent(boardRepo), 'DELETE')
        setTrash([])
        setTrashClearOpen(false)
        setNotice(`已清空回收站${result?.cleared ? `，共移除 ${result.cleared} 条记录` : ''}。`
          + 'GitHub Issue 保持关闭状态，不会被删除。')
      } catch (problem) {
        setTrashError(String(problem))
      } finally {
        setTrashClearBusy(false)
      }
    }

    async function saveRepo(event) {
      event.preventDefault()
      if (repoBusy) return
      setRepoBusy(true)
      setRepoError('')
      try {
        const saved = await request('/kanban/settings', 'PUT',
          {repo: repoDraft.trim(), source: sourceDraft, github_remote: remoteDraft})
        const repo = saved.repo || ''
        const source = saved.source || sourceDraft
        const remote = saved.github_remote || remoteDraft
        const previousCacheKey = kanbanCacheKey(boardRepo, boardSource, githubRemote)
        const nextCacheKey = kanbanCacheKey(repo, source, remote)
        setGithubTarget(saved.github_target || null)
        setGithubRemote(remote)
        rememberKanbanRepo(repo)
        KANBAN_CARDS_CACHE.delete(previousCacheKey)
        KANBAN_CARDS_CACHE.delete(nextCacheKey)
        setCards(null)
        setBoardSource(source)
        setBoardRepo(repo)
        if (saved.repo) {
          setProjects(current => [saved.repo, ...current.filter(item => item !== saved.repo)])
        }
        setEditing(null)
        setClaiming(null)
        setQuery('')
        setError(saved.github_target_error || '')
        setRepoOpen(false)
        setNotice(saved.repo
          ? `已切换到项目：${saved.repo}（${source === 'github'
            ? `GitHub Issues${saved.github_target?.full_name
              ? ' · ' + saved.github_target.full_name + '（' + remote + '）' : ''}`
            : '本机'}）`
          : '已清除当前项目。')
        if (source === 'github' && repo) await syncGithub(repo)
      } catch (problem) {
        setRepoError(String(problem))
      } finally {
        setRepoBusy(false)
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

    async function remove() {
      if (!confirm || busy) return
      setBusy(true)
      setAction('delete')
      setError('')
      try {
        await request('/kanban/' + confirm.id, 'DELETE')
        setCards(items => items.filter(item => item.id !== confirm.id))
        setConfirm(null)
        setEditing(null)
      } catch (problem) {
        setError(String(problem))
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
        setClaimError('请先设置需求看板项目路径。')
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
    const githubModalStatus = githubStatus
      ? {...githubStatus, fork: null, upstream_required: false}
      : null
    return h('section', {className: 'kanban-view'},
      h('div', {className: 'kanban-toolbar'},
        h('div', {className: 'kanban-toolbar-row'},
          h('div', {className: 'kanban-summary'},
            h('strong', null, !boardRepo ? '尚未选择项目'
              : cards === null ? '正在读取…' : `${cards.length} 条需求`),
            h('span', null, boardSource === 'github'
              ? '拖动卡片调整阶段，状态与负责人写回 GitHub Issues。'
              : '拖动卡片调整阶段，数据保存在本机。')),
          h('div', {className: 'kanban-toolbar-context'},
            btn(boardRepo ? `项目仓库 · ${boardName}` : '项目仓库 · 未设置', openRepo, {
              className: 'kanban-repo-btn', icon: icons.folder,
              title: boardRepo || '设置需求看板项目路径', 'aria-label': '设置需求看板项目路径'}),
            btn(
              h('span', {className: 'gh-account-chip-content'},
                h('span', {className: 'gh-account-dot', 'aria-hidden': true}),
                githubStatus?.connected && githubStatus.account?.avatar_url
                  && h('img', {src: githubStatus.account.avatar_url, alt: ''}),
                githubStatus?.connected
                  ? `@${githubStatus.account?.login || 'GitHub'}`
                  : githubStatus?.needs_reconnect ? '重新登录 GitHub' : '连接 GitHub'),
              () => { setGithubOpen(true); loadGitHubStatus() },
              {size: 'sm',
                className: 'gh-account-chip' + (githubStatus?.connected ? ' on' : ''),
                title: githubStatus?.connected
                  ? 'GitHub 已登录，点击查看账号与登录设置'
                  : '登录 GitHub',
                'aria-label': 'GitHub 登录状态'}),
            boardRepo && h('span', {
              className: 'kanban-source-badge ' + boardSource,
              title: boardSource === 'github'
                ? (githubTarget ? `Issue 仓库：${githubTarget.full_name}（${githubTarget.remote || githubRemote}）` : '')
                : '',
            },
              boardSource === 'github'
                ? (githubTarget?.full_name
                  ? `GitHub · ${githubTarget.full_name} · ${githubRemote}`
                  : 'GitHub Issues')
                : '本机'),
            boardRepo && boardSource === 'github' && autoSync?.enabled && h('span', {
              className: 'kanban-source-badge auto',
              title: `每 ${Math.round(autoSync.interval_seconds)} 秒自动从 GitHub Issues 拉取最新需求`
                + (autoSync.last_error ? `；上次同步失败：${autoSync.last_error}` : ''),
            }, `自动同步 · 每 ${Math.round(autoSync.interval_seconds)} 秒`),
            boardRepo && boardSource === 'github' && btn(syncBusy ? '同步中…' : '同步 GitHub', () => syncGithub(), {
              disabled: syncBusy, title: autoSync?.enabled
                ? '也可点击立即从 GitHub Issues 拉取最新需求'
                : '从 GitHub Issues 拉取最新需求'}))),
        h('div', {className: 'kanban-toolbar-row kanban-toolbar-actions'},
          h(SearchField, {className: 'kanban-search', value: query, onValueChange: setQuery,
            placeholder: '搜索需求、负责人或标签…', 'aria-label': '搜索需求'}),
          h('div', {className: 'kanban-toolbar-buttons'},
            onGuide && btn('领取与交付', onGuide, {size: 'sm'}),
            workflowGroups.length > 0 && h('button', {
              type: 'button',
              className: 'kanban-progress-trigger',
              onClick: () => setProgressOpen(true),
              title: '查看各任务的流程进度',
              'aria-label': '查看各任务流程进度',
            }, '流程进度'),
            boardRepo && btn('回收站', openTrash, {
              size: 'sm', title: '查看误删的需求并恢复到看板',
            }),
            btn('新建需求', () => openNew(), {variant: 'filled', icon: icons.plus, disabled: !cards})))),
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
        h('header', {className: 'kanban-column-head'},
          h('span', {className: 'kanban-dot ' + column.id}),
          h('strong', null, column.label),
          h('small', null, counts[column.id] ?? 0),
          h('span', {className: 'kanban-column-hint'}, column.hint),
          btn(null, () => openNew(column.id), {size: 'sm', icon: icons.plus,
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
            !boardRepo ? '请先选择项目仓库'
              : cards === null ? '正在读取当前项目需求…'
              : query ? '没有匹配的需求' : '暂无需求，点击 + 新建'))))),
      h(Modal, {className: 'fp-dialog kanban-dialog', open: !!prDetails, title: prDetails?.heading,
        onOpenChange: open => { if (!open) setPrDetails(null) },
        footer: btn('关闭', () => setPrDetails(null))},
      h('div', {className: 'kanban-form'},
        h('div', {className: 'github-pr-hero-title'}, h('strong', null, prDetails?.title)),
        h('pre', {className: 'github-pr-description'}, prDetails?.body))),
      h(Modal, {className: 'fp-dialog kanban-dialog', open: !!editing, title: dialogTitle,
        closeButton: false, dismissible: !busy,
        onOpenChange: open => { if (!open) close() },
        footer: h(React.Fragment, null,
          editing?.id && btn('删除', () => setConfirm(editing), {className: 'kanban-danger', disabled: busy}),
          btn('取消', close, {disabled: busy}),
          !editing?.id && h(Button, {type: 'button', onClick: decompose, disabled: busy
            || !editing?.title?.trim() || !selectedAgent, loading: busy && action === 'decompose'},
          'Agent 拆解到待办'),
          h(Button, {type: 'submit', form: 'kanban-form', variant: 'filled', loading: busy,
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
              '请先在“模型与密钥”中为要使用的 Agent 配置模型和 API Key。'),
          agentOptions.length > 0 && h('p', {className: 'kanban-agent-note'},
            '按真实、可操作、容易复现和验收的功能点把需求拆成子需求，不事无巨细地切碎；每条只写一句简明易懂的需求和一句怎么验收。每条之后单独领取并创建自己的 worktree。只发送当前标题、说明与标签；'
            + '拆解结果直接写入“待办”，不保存原需求或对话上下文。')),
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
          '。移入回收站时会关闭 GitHub Issue，不再需要管理员删除权限；恢复需求时会重新打开这个 Issue。状态、优先级和负责人仍会写回 Issue。'),
        planTasks.length > 1 && h('section', {className: 'kanban-plan-progress', 'aria-label': '工作流程进度'},
          h('div', {className: 'kanban-plan-progress-head'},
            h('strong', null, '工作流程进度')),
          h(FlowBoard, {tracks: planTracks, activeId: editing.id, onSelect: task => {
            setEditing({...task, tags: task.tags || []})
            setError('')
          }})),
        error && h('p', {className: 'kanban-error', role: 'alert'}, error))),
      h(Modal, {className: 'fp-dialog kanban-dialog kanban-progress-dialog', open: progressOpen,
        title: '流程进度', onOpenChange: setProgressOpen,
        footer: h(React.Fragment, null, btn('关闭', () => setProgressOpen(false)))},
      h('div', {className: 'kanban-form'},
        !workflowGroups.length && h('p', {className: 'kanban-agent-note'}, '暂无拆解生成的流程任务。'),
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
        title: '领取需求', closeButton: false, dismissible: !claimBusy && !nameBusy,
        onOpenChange: open => {
          if (!open && !claimBusy && !nameBusy) { setClaiming(null); setClaimError('') }
        },
        footer: h(React.Fragment, null,
          btn('取消', () => { setClaiming(null); setClaimError('') },
            {disabled: claimBusy || nameBusy}),
          h(Button, {type: 'submit', form: 'kanban-claim-form', variant: 'filled', loading: claimBusy,
            disabled: claimBusy || nameBusy || !boardRepo || !claimForm.branch.trim()},
          '确认领取'))},
      h('form', {id: 'kanban-claim-form', className: 'kanban-form', onSubmit: claim},
        h('p', {className: 'kanban-claim-copy'},
          h('strong', null, claiming?.title || ''),
          ' 会先获取上游 main。如果本地 main 落后且工作树干净，将自动快进，再从最新 main 创建需求分支和工作树。'),
        h('div', {className: 'kanban-claim-repo'},
          h('div', null,
            h('span', null, '看板项目仓库'),
            h('code', {title: boardRepo}, boardRepo)),
          btn('更改', () => { setClaiming(null); openRepo() }, {size: 'sm',
            disabled: claimBusy || nameBusy, 'aria-label': '更改看板项目路径'})),
        h('section', {className: 'kanban-agent-box', 'aria-label': 'Agent 生成名称'},
          h('div', {className: 'kanban-agent-head'},
            h('strong', null, 'Agent 生成名称'),
            h('span', null, agentOptions.length ? `${agentOptions.length} 个可用 Agent` : '尚未配置')),
          agentOptions.length > 0
            ? h(Choice, {items: agentOptions, value: agentId, disabled: claimBusy || nameBusy,
              onValueChange: setAgentId, 'aria-label': '命名 Agent'})
            : h('p', {className: 'kanban-agent-note'},
              '请先在“模型与密钥”中为要使用的 Agent 配置模型和 API Key。'),
          agentOptions.length > 0 && h(Button, {type: 'button', size: 'md', onClick: suggestNames,
            loading: nameBusy, disabled: claimBusy || nameBusy || !selectedAgent}, 'Agent 生成名称'),
          agentOptions.length > 0 && h('p', {className: 'kanban-agent-note'},
            '只发送当前需求的标题和说明，生成分支名；工作树目录会按分支名自动创建，结果仍可手动修改。')),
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
          '会自动在这个根目录下按分支名创建子文件夹（例如 feat/xxx → feat-xxx）。'
          + '同一项目仓库会记住上一次填写的根目录；若 main 无法安全同步，将不会创建分支或工作树，需求仍留在“待办”。'),
        onGit && claimError.includes('本地 main 与') && h('div', {className: 'kanban-claim-repo'},
          h('span', null, '先核对 main 的上游，再同步主线。若已分叉，请保留本地提交并请组员协助。'),
          btn('前往 Git 树', onGit, {size: 'sm'})),
        claimError && h('p', {className: 'kanban-error', role: 'alert'}, claimError))),
      h(Modal, {className: 'fp-dialog kanban-dialog kanban-repo-dialog', open: repoOpen,
        title: '需求看板项目路径', closeButton: false, dismissible: !repoBusy,
        onOpenChange: open => { if (!open && !repoBusy) { setRepoOpen(false); setRepoError('') } },
        footer: h(React.Fragment, null,
          btn('取消', () => { setRepoOpen(false); setRepoError('') }, {disabled: repoBusy}),
          h(Button, {type: 'submit', form: 'kanban-repo-form', variant: 'filled', loading: repoBusy,
            disabled: repoBusy}, '切换并加载需求'))},
      h('form', {id: 'kanban-repo-form', className: 'kanban-form', onSubmit: saveRepo},
        h('p', {className: 'kanban-claim-copy'},
          '每个项目仓库对应一块独立需求看板。切换后会立即读取该项目的需求，'
          + '新建和领取也只作用于当前项目。GitHub 模式以 Issue 为线上真源，本地只缓存并保存工作树等执行信息；'
          + '切换来源只改变显示与写入目标，不会删除另一种来源的本机需求。'),
        h('label', null, '需求来源',
          h(Choice, {items: SOURCE_ITEMS, value: sourceDraft, disabled: repoBusy,
            onValueChange: setSourceDraft, 'aria-label': '需求来源'})),
        sourceDraft === 'github' && h('label', null, 'Issue 仓库',
          h(Choice, {items: GITHUB_REMOTE_ITEMS, value: remoteDraft, disabled: repoBusy,
            onValueChange: setRemoteDraft, 'aria-label': 'Issue 仓库远端'})),
        projects.length > 0 && h('label', null, '已有项目看板',
          h(Choice, {items: [
            ...projects.map(item => ({
              value: item,
              label: pathName(item) ? `${pathName(item)} · ${item}` : item,
            })),
            {value: '__custom__', label: '输入其他项目路径…'},
          ], value: projects.includes(repoDraft) ? repoDraft : '__custom__',
          onValueChange: value => setRepoDraft(value === '__custom__' ? '' : value),
          'aria-label': '已有项目看板'})),
        h('label', null, '项目仓库路径',
          h(Input, {value: repoDraft, maxLength: 4096,
            onValueChange: setRepoDraft, placeholder: '例如：D:\\GithubProjects\\FlowPilot',
            'aria-label': '看板项目仓库路径'})),
        h('p', {className: 'kanban-agent-note'},
          sourceDraft === 'github'
            ? '需要先在“项目与 Git → GitHub”连接账号。同步与写回使用上面选择的远端（upstream 或 origin）；所选远端不存在或不是 GitHub 地址时会提示切换。同步会把仓库中的 Issue 映射为需求，状态写入 fp:* 标签，优先级写入 priority:* 标签。'
            : '必须是本机 Git 仓库。新项目路径会加入已有项目列表；领取前仍会校验本地 main 与上游 main。'),
        repoError && h('p', {className: 'kanban-error', role: 'alert'}, repoError))),
      h(Modal, {className: 'fp-dialog kanban-dialog', open: !!confirm,
        title: confirm?.source === 'github' ? '将这条 GitHub 需求移入回收站？' : '将这条需求移入回收站？',
        closeButton: false, dismissible: !busy,
        onOpenChange: open => { if (!open) setConfirm(null) },
        footer: h(React.Fragment, null,
          btn('取消', () => setConfirm(null), {disabled: busy}),
          btn('移入回收站', remove,
            {variant: 'filled', loading: busy, className: 'kanban-danger-fill'}))},
      h('p', null, confirm
        ? (confirm.source === 'github'
          ? `「${confirm.title}」会关闭 GitHub Issue ${confirm.github_number ? `#${confirm.github_number}` : ''} 并移入需求回收站。` +
            '不会永久删除 Issue，可在回收站中恢复并重新打开它。'
          : `「${confirm.title}」会移入需求回收站，不会永久删除，可随时恢复。`)
        : '')),
      h(Modal, {className: 'fp-dialog kanban-dialog kanban-trash-dialog', open: trashOpen,
        title: '需求回收站',
        onOpenChange: open => {
          if (!open && !restoreBusy && !trashClearBusy) {
            setTrashOpen(false)
            setTrashClearOpen(false)
          }
        },
        footer: trashClearOpen
          ? h(React.Fragment, null,
            btn('取消', () => setTrashClearOpen(false), {disabled: trashClearBusy}),
            btn('确认清空', clearTrash, {
              variant: 'filled', loading: trashClearBusy, className: 'kanban-danger-fill',
            }))
          : h(React.Fragment, null,
            btn('清空回收站', () => setTrashClearOpen(true), {
              size: 'sm', className: 'kanban-danger',
              disabled: trashBusy || !!restoreBusy || !trash.length,
            }),
            btn('关闭', () => setTrashOpen(false), {disabled: !!restoreBusy}))},
      h('div', {className: 'kanban-trash-list'},
        trashError && h('p', {className: 'kanban-error', role: 'alert'}, trashError),
        trashClearOpen && h('div', {className: 'kanban-trash-confirm', role: 'alert'},
          h('strong', null, '确认清空当前看板的回收站？'),
          h('p', null, '清空后这些记录无法恢复。GitHub Issue 会保持关闭状态，但不会被删除；'
            + '已清空的 GitHub 需求也不会在后续同步时重新出现在看板中。')),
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
            size: 'sm', variant: 'filled',
            disabled: !!restoreBusy || trashClearBusy || trashClearOpen,
          }))))),
      h(GitHubPR, {
        repo: boardRepo, data: null, status: githubModalStatus, open: githubOpen,
        initialView: 'connect', ignoreUpstream: true, onOpenChange: setGithubOpen,
        onStatusRefresh: loadGitHubStatus,
        onChanged: () => { loadGitHubStatus() },
        onNotify: setNotice,
      }))
  }
}
