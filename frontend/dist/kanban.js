import {
  COLUMNS, PRIORITIES, PRIORITY_LABELS, STATUS_LABELS,
  agentConnection, claimBranchName, decompositionAgentOptions, decompositionPayload, moveCard,
  parseTags, sortCards, suggestedWorktreePath, visibleCards,
} from './kanban-model.js'

const STATUS_ITEMS = COLUMNS.map(item => ({value: item.id, label: item.label}))
const SOURCE_ITEMS = [
  {value: 'local', label: '本机（SQLite）'},
  {value: 'github', label: 'GitHub Issues（在线同步）'},
]
const GITHUB_REMOTE_ITEMS = [
  {value: 'upstream', label: 'upstream · 原始仓库'},
  {value: 'origin', label: 'origin · 当前远端'},
]
const CLAIM_WORKTREE_KEY = 'flowpilot.kanban.claimWorktree'
const KANBAN_REPO_KEY = 'flowpilot.kanban.lastRepo'
const KANBAN_CACHE_LIMIT = 16
const KANBAN_CACHE_FRESH_MS = 5000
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

  function Card({card, onEdit, onMove, onClaim, onDispatch, onDragStart, onDragOver, onDrop, dragging, dropBefore}) {
    const repoName = pathName(card.repo)
    return h('article', {
      className: 'kanban-card' + (dragging ? ' dragging' : '') + (dropBefore ? ' drop-before' : ''),
      draggable: true, tabIndex: 0, role: 'button',
      'aria-label': `编辑需求 ${card.title}`,
      onClick: () => onEdit(card),
      onKeyDown: event => {
        if (event.key === 'Enter' || event.key === ' ') {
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
        card.github_url && h('a', {
          className: 'kanban-github-link',
          href: card.github_url, target: '_blank', rel: 'noopener noreferrer',
          title: `在 GitHub 打开 Issue #${card.github_number}`,
          onClick: event => event.stopPropagation(),
        }, `#${card.github_number}`)),
      h('span', {className: 'kanban-updated'}, new Date(card.updated).toLocaleDateString('zh-CN',
        {month: '2-digit', day: '2-digit'}))),
    h('strong', {className: 'kanban-card-title'}, card.title),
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
        card.status === 'backlog' && h('button', {type: 'button', className: 'kanban-claim-btn',
          title: '先检查 main，再创建分支和 worktree',
          onClick: event => { event.stopPropagation(); onClaim(card)}}, '领取'),
        onDispatch && h('button', {
          type: 'button',
          className: 'kanban-claim-btn',
          title: '将该需求载入协作工作台发起多 Agent 协作',
          onClick: event => { event.stopPropagation(); onDispatch(card) }
        }, '载入工作台'),
        h('span', {className: 'kanban-move'},
          h('button', {type: 'button', title: '移到上一列', 'aria-label': '移到上一列',
            onClick: event => { event.stopPropagation(); onMove(card, -1) }}, icons.arrowLeft),
          h('button', {type: 'button', title: '移到下一列', 'aria-label': '移到下一列',
            onClick: event => { event.stopPropagation(); onMove(card, 1) }}, icons.arrowRight)))))
  }

  return function Kanban({models, onDispatch, onOpenMainAgent} = {}) {
    const [cards, setCards] = useState(() =>
      readKanbanCache(readKanbanRepo())?.cards || null)
    const [query, setQuery] = useState('')
    const [editing, setEditing] = useState(null)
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
    const [projects, setProjects] = useState([])
    const [repoOpen, setRepoOpen] = useState(false)
    const [repoDraft, setRepoDraft] = useState('')
    const [sourceDraft, setSourceDraft] = useState('local')
    const [remoteDraft, setRemoteDraft] = useState('upstream')
    const [repoBusy, setRepoBusy] = useState(false)
    const [repoError, setRepoError] = useState('')
    const [syncBusy, setSyncBusy] = useState(false)
    const [claiming, setClaiming] = useState(null)
    const [claimForm, setClaimForm] = useState({path: '', branch: ''})
    const [claimBusy, setClaimBusy] = useState(false)
    const [nameBusy, setNameBusy] = useState(false)
    const [claimError, setClaimError] = useState('')
    const [dragging, setDragging] = useState('')
    const [drop, setDrop] = useState(null)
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
    pollingPaused.current = busy || claimBusy || nameBusy || syncBusy || !!editing || !!claiming || !!confirm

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

    useEffect(() => {
      let live = true
      if (!boardRepo) {
        setCards([])
        return () => { live = false }
      }
      const cached = readKanbanCache(boardRepo)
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
    }, [boardRepo, boardSource])

    useEffect(() => {
      if (boardRepo && Array.isArray(cards)) rememberKanbanCards(boardRepo, cards)
    }, [boardRepo, cards])

    useEffect(() => {
      if (!agentId || !agentOptions.some(item => item.value === agentId)) setAgentId(preferredAgent)
    }, [agentId, preferredAgent, agentOptions])

    const filtered = useMemo(() => visibleCards(cards || [], query), [cards, query])
    const grouped = useMemo(() => Object.fromEntries(
      COLUMNS.map(column => [column.id, filtered.filter(card => card.status === column.id)])
    ), [filtered])
    const counts = useMemo(() => Object.fromEntries(
      COLUMNS.map(column => [column.id, (cards || []).filter(card => card.status === column.id).length])
    ), [cards])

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
      setClaimForm({path: readClaimMemory(boardRepo), branch: claimBranchName(card.id)})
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
        setGithubTarget(saved.github_target || null)
        setGithubRemote(remote)
        rememberKanbanRepo(repo)
        KANBAN_CARDS_CACHE.delete(boardRepo)
        KANBAN_CARDS_CACHE.delete(repo)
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
        const saved = await request('/kanban/' + claiming.id + '/claim', 'POST', {path, branch})
        setCards(items => sortCards(items.map(item => item.id === saved.id ? saved : item)))
        rememberClaimMemory(boardRepo, path)
        setNotice(`已领取「${saved.title}」，分支 ${saved.branch} 已创建。工作树位置：${saved.worktree}`)
        setClaiming(null)
        if (saved.main_agent_id && onOpenMainAgent) onOpenMainAgent(saved.main_agent_id)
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
          path: suggestedWorktreePath(boardRepo, result.worktree_name) || current.path,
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
    return h('section', {className: 'kanban-view'},
      h('div', {className: 'kanban-toolbar'},
        h('div', {className: 'kanban-summary'},
          h('strong', null, !boardRepo ? '尚未选择项目'
            : cards === null ? '正在读取…' : `${cards.length} 条需求`),
          h('span', null, boardSource === 'github'
            ? '拖动卡片调整阶段，状态与负责人写回 GitHub Issues。'
            : '拖动卡片调整阶段，数据保存在本机。')),
        btn(boardRepo ? `项目仓库 · ${boardName}` : '项目仓库 · 未设置', openRepo, {
          className: 'kanban-repo-btn', icon: icons.folder,
          title: boardRepo || '设置需求看板项目路径', 'aria-label': '设置需求看板项目路径'}),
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
        boardRepo && boardSource === 'github' && btn(syncBusy ? '同步中…' : '同步 GitHub', () => syncGithub(), {
          disabled: syncBusy, title: '从 GitHub Issues 拉取最新需求'}),
        h(SearchField, {className: 'kanban-search', value: query, onValueChange: setQuery,
          placeholder: '搜索需求、负责人或标签…', 'aria-label': '搜索需求'}),
        btn('新建需求', () => openNew(), {variant: 'filled', icon: icons.plus, disabled: !cards})),
      error && !editing && h('p', {className: 'kanban-error', role: 'alert'}, error),
      notice && h('p', {className: 'kanban-notice', role: 'status'}, notice),
      h('div', {className: 'kanban-board'},
        ...COLUMNS.map(column => h('section', {key: column.id,
          className: 'kanban-column' + (drop?.status === column.id ? ' over' : ''),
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
            onEdit: openEdit, onMove: shift, onClaim: openClaim, onDispatch,
            onDragStart, onDragOver: onCardDragOver,
            onDrop: (event, status, before) => onDrop(event, status, before),
            dragging: dragging === card.id,
            dropBefore: drop?.before === card.id})),
          !grouped[column.id].length && h('p', {className: 'kanban-empty'},
            !boardRepo ? '请先选择项目仓库'
              : cards === null ? '正在读取当前项目需求…'
              : query ? '没有匹配的需求' : '暂无需求，点击 + 新建'))))),
      h(Modal, {className: 'fp-dialog kanban-dialog', open: !!editing, title: dialogTitle,
        closeButton: false, dismissible: !busy,
        onOpenChange: open => { if (!open) close() },
        footer: h(React.Fragment, null,
          editing?.id && editing.source !== 'github'
            && btn('删除', () => setConfirm(editing), {className: 'kanban-danger', disabled: busy}),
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
            '把需求拆成适合在单个 worktree 完成的原子需求。只发送当前标题、说明与标签；'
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
          '。删除需求请在 GitHub 上关闭或保留 Issue；状态、优先级和负责人会写回 Issue。'),
        error && h('p', {className: 'kanban-error', role: 'alert'}, error))),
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
          ' 会先获取上游并检查本地 main 与上游 main 是否完全一致；一致后才创建新分支和 worktree，并移到“开发中”。'),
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
            '只发送当前需求的标题和说明，生成分支名与 worktree 目录名；不保存对话上下文，结果仍可手动修改。')),
        h('label', null, '分支名称',
          h(Input, {value: claimForm.branch, maxLength: 200,
            onValueChange: value => setClaimForm({...claimForm, branch: value}),
            placeholder: '例如：feat/agent-name-worktree', 'aria-label': '领取分支名称'})),
        h('label', null, 'Worktree 路径',
          h(Input, {value: claimForm.path, maxLength: 4096,
            onValueChange: value => setClaimForm({...claimForm, path: value}),
            placeholder: '可自行填写；留空则在仓库同级目录自动生成',
            'aria-label': 'Worktree 路径'})),
        h('p', {className: 'kanban-agent-note'},
          '同一项目仓库会记住上一次填写的 worktree 路径。如果 main 不一致，将不会创建分支或工作树，需求仍留在“待办”。'),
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
      h(Modal, {className: 'fp-dialog kanban-dialog', open: !!confirm, title: '删除这条需求？',
        closeButton: false, dismissible: !busy,
        onOpenChange: open => { if (!open) setConfirm(null) },
        footer: h(React.Fragment, null,
          btn('取消', () => setConfirm(null), {disabled: busy}),
          btn('确认删除', remove, {variant: 'filled', loading: busy, className: 'kanban-danger-fill'}))},
      h('p', null, confirm ? `「${confirm.title}」删除后不会进入归档，也无法恢复。` : '')))
  }
}
