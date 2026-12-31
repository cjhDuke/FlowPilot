import {
  checkDetailLabel,
  checkDurationText,
  checkRunState,
  ciMeta,
  ciState,
  ciSummaryText,
  ciTone,
  statusContextState,
  statusDetailLabel,
} from './ci-status.js'

const PULL_STATE = {
  open: {label: '打开', tone: 'open'},
  closed: {label: '已关闭', tone: 'closed'},
  merged: {label: '已合并', tone: 'merged'},
}
const REVIEW_STATE = {
  APPROVED: '已批准',
  CHANGES_REQUESTED: '请求修改',
  COMMENTED: '已评论',
  DISMISSED: '已忽略',
  PENDING: '待处理',
}
const FILE_STATUS = {
  added: '新增',
  removed: '删除',
  modified: '修改',
  renamed: '重命名',
  copied: '复制',
  changed: '变更',
  unchanged: '未变',
}
const MERGE_METHODS = [
  {value: 'merge', label: '创建合并提交'},
  {value: 'squash', label: 'Squash 合并'},
  {value: 'rebase', label: 'Rebase 合并'},
]

function problemText(problem) {
  return String(problem?.message || problem || '').replace(/^Error:\s*/, '')
}

export function diffRows(patch) {
  const text = String(patch || '')
  if (!text) return []
  return text.split(/\r?\n/).map(line => {
    let kind = 'context'
    if (line.startsWith('@@')) kind = 'hunk'
    else if (/^(diff --git |index |--- |\+\+\+ |\\ )/.test(line)) kind = 'meta'
    else if (line.startsWith('+')) kind = 'add'
    else if (line.startsWith('-')) kind = 'del'
    return {kind, text: line}
  })
}

export function createReadAborters() {
  const active = new Map()
  return {
    start(kind) {
      active.get(kind)?.abort()
      const controller = new AbortController()
      active.set(kind, controller)
      return controller
    },
    finish(kind, controller) {
      if (active.get(kind) !== controller) return false
      active.delete(kind)
      return true
    },
    abortAll() {
      for (const controller of active.values()) controller.abort()
      active.clear()
    },
  }
}

async function requestRead(path, signal) {
  const response = await fetch('/api' + path, {method: 'GET', signal})
  if (!response.ok) {
    let detail = ''
    try {
      const body = await response.json()
      detail = typeof body?.detail === 'string'
        ? body.detail : JSON.stringify(body?.detail)
    } catch { /* Keep the HTTP status when no JSON error body is available. */ }
    throw new Error(detail || `请求失败（HTTP ${response.status}）`)
  }
  return response.status === 204 ? null : response.json()
}

function dateText(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

function timeText(value) {
  if (!value) return ''
  const date = value instanceof Date ? value : new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString('zh-CN', {
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  })
}

function withRepo(repo, params = {}) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && String(value) !== '') {
      search.set(key, String(value))
    }
  }
  if (repo) search.set('repo', repo)
  const text = search.toString()
  return text ? `?${text}` : ''
}

export function forkBranchOptions({
  defaultBranch = '', mainBranch = '', selected = '',
  localBranches = [], upstreamBranches = [], originBranches = [],
  remoteBranches = [],
}) {
  return [...new Set([
    defaultBranch, mainBranch, selected,
    ...localBranches, ...upstreamBranches, ...originBranches, ...remoteBranches,
  ].filter(Boolean))]
}

export function defaultForkSyncBranch({
  localBranches = [], upstreamBranches = [], originBranches = [],
  remoteBranches = [], upstreamDefault = '', mainBranch = '',
}) {
  const known = new Set([
    ...localBranches, ...upstreamBranches, ...originBranches, ...remoteBranches,
  ])
  return (known.has('main') ? 'main' : '')
    || upstreamDefault || mainBranch
    || upstreamBranches[0] || localBranches[0] || 'main'
}

export function createGitHubPR(React, glass, request, Choice) {
  const {createElement: h, useEffect, useRef, useState} = React
  const {Button, Input, Modal, SegmentedControl} = glass
  const btn = (label, onClick, props = {}) => h(Button, {type: 'button', onClick, ...props}, label)
  const externalIcon = h('svg', {
    viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 1.7,
    strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true,
  }, h('path', {d: 'M14 4h6v6M20 4l-9 9M18 14v5H5V6h5'}))
  const githubIcon = h('svg', {
    viewBox: '0 0 24 24', fill: 'currentColor', 'aria-hidden': true,
  }, h('path', {
    d: 'M12 0C5.37 0 0 5.37 0 12c0 5.31 3.435 9.795 8.205 11.385.6.105.825-.255.825-.57 0-.285-.015-1.23-.015-2.235-3.015.555-3.795-.735-4.035-1.41-.135-.345-.72-1.41-1.23-1.695-.42-.225-1.02-.78-.015-.795.945-.015 1.62.87 1.845 1.23 1.08 1.815 2.805 1.305 3.495.99.105-.78.42-1.305.765-1.605-2.67-.3-5.46-1.335-5.46-5.925 0-1.305.465-2.385 1.23-3.225-.12-.3-.54-1.53.12-3.18 0 0 1.005-.315 3.3 1.23.96-.27 1.98-.405 3-.405s2.04.135 3 .405c2.295-1.56 3.3-1.23 3.3-1.23.66 1.65.24 2.88.12 3.18.765.84 1.23 1.905 1.23 3.225 0 4.605-2.805 5.625-5.475 5.925.435.375.81 1.095.81 2.22 0 1.605-.015 2.895-.015 3.3 0 .315.225.69.825.57A12.02 12.02 0 0 0 24 12c0-6.63-5.37-12-12-12z',
  }))

  function UserLine({user, time}) {
    return h('span', {className: 'gh-user-line'},
      user?.avatar_url && h('img', {src: user.avatar_url, alt: '', loading: 'lazy'}),
      h('b', null, user?.login ? '@' + user.login : 'GitHub 用户'),
      time && h('time', null, dateText(time)))
  }

  function StateBadge({pull}) {
    const key = pull?.merged ? 'merged' : pull?.state === 'closed' ? 'closed' : 'open'
    const item = PULL_STATE[key]
    return h(React.Fragment, null,
      h('span', {className: `gh-state ${item.tone}`}, item.label),
      key === 'open' && pull?.draft && h('span', {className: 'gh-state draft'}, '草稿'))
  }

  return function GitHubPR({
    repo, data, status, open, initialView = 'list', initialBranch = '',
    initialNumber = 0, ignoreUpstream = false,
    onOpenChange, onStatusRefresh, onChanged, onNotify,
    mergeHandler, mergeDisabledReason = '', mergeOnly = false,
  }) {
    const [view, setView] = useState('loading')
    const [queued, setQueued] = useState(null)
    const [resume, setResume] = useState(null)
    const [loginId, setLoginId] = useState('')
    const [loginPending, setLoginPending] = useState(false)
    const [loginMessage, setLoginMessage] = useState('')
    const [notice, setNotice] = useState('')
    const [error, setError] = useState('')
    const [busy, setBusy] = useState(false)
    const [filter, setFilter] = useState('open')
    const [listItems, setListItems] = useState([])
    const [listBusy, setListBusy] = useState(false)
    const [listLoaded, setListLoaded] = useState(false)
    const [selectedNumber, setSelectedNumber] = useState(initialNumber || 0)
    const [detail, setDetail] = useState(null)
    const [detailBusy, setDetailBusy] = useState(false)
    const [detailError, setDetailError] = useState('')
    const [checksBusy, setChecksBusy] = useState(false)
    const [checksError, setChecksError] = useState('')
    const [checksUpdated, setChecksUpdated] = useState(null)
    const [editing, setEditing] = useState(false)
    const [editForm, setEditForm] = useState({title: '', body: ''})
    const [comment, setComment] = useState('')
    const [commentBusy, setCommentBusy] = useState(false)
    const [mergeOpen, setMergeOpen] = useState(false)
    const [mergeMethod, setMergeMethod] = useState('merge')
    const [mergeConfirm, setMergeConfirm] = useState(false)
    const [mergeResult, setMergeResult] = useState(null)
    const [createForm, setCreateForm] = useState({
      base: '', head: '', title: '', body: '', draft: false, push: true,
    })
    const [createBusy, setCreateBusy] = useState(false)
    const [forkBranch, setForkBranch] = useState('')
    const [forkBusy, setForkBusy] = useState(false)
    const [forkError, setForkError] = useState('')
    const [forkResult, setForkResult] = useState(null)
    const [forkRemoteBranches, setForkRemoteBranches] = useState([])
    const [forkBranchesNotice, setForkBranchesNotice] = useState('')
    const [upstreamUrl, setUpstreamUrl] = useState('')
    const reads = useRef(null)
    if (!reads.current) reads.current = createReadAborters()

    const closeBlocked = busy || createBusy || commentBusy || forkBusy
    const locked = closeBlocked || loginPending || listBusy || detailBusy
    const repository = status?.repository
    const repoName = repository?.full_name || ''
    const localBranches = (data?.refs || [])
      .filter(item => item.group === 'branch').map(item => item.name)
    const branchItems = localBranches.map(name => ({value: name, label: name}))
    const remotes = data?.remotes || []
    const fork = status?.fork || null
    const originRemote = fork?.origin_remote || 'origin'
    const upstreamRemote = fork?.upstream_remote || ''
    const forkEnabled = !!(fork?.is_fork && upstreamRemote
      && originRemote && upstreamRemote !== originRemote)
    const upstreamRequired = !ignoreUpstream && !!(status && !status.repository_error && !forkEnabled
      && status.upstream_required === true)
    const originRepo = fork?.origin || status?.origin_repository || null
    const upstreamRepo = fork?.upstream || status?.upstream_repository || null

    function remoteBranches(remote) {
      if (!remote) return []
      const prefix = remote + '/'
      return (data?.refs || [])
        .filter(item => item.group === 'remote' && item.name.startsWith(prefix)
          && !item.name.endsWith('/HEAD'))
        .map(item => item.name.slice(prefix.length))
    }

    function uniqueNames(values) {
      return [...new Set(values.filter(Boolean))]
    }

    const upstreamBranches = remoteBranches(upstreamRemote)
    const originBranches = remoteBranches(originRemote)
    const baseBranchNames = uniqueNames(
      forkEnabled
        ? (upstreamBranches.length
          ? [upstreamRepo?.default_branch, ...upstreamBranches]
          : [upstreamRepo?.default_branch, data?.main, ...localBranches])
        : localBranches)
    const forkBranchNames = forkBranchOptions({
      defaultBranch: upstreamRepo?.default_branch,
      mainBranch: data?.main,
      selected: forkBranch,
      localBranches, upstreamBranches, originBranches,
      remoteBranches: forkRemoteBranches,
    })
    const forkBranchItems = forkBranchNames.map(name => ({value: name, label: name}))
    const defaultForkBranch = defaultForkSyncBranch({
      localBranches,
      upstreamBranches,
      originBranches,
      remoteBranches: forkRemoteBranches,
      upstreamDefault: upstreamRepo?.default_branch,
      mainBranch: data?.main,
    })

    function abortReads(resetBusy = false) {
      reads.current.abortAll()
      if (!resetBusy) return
      setListBusy(false)
      setDetailBusy(false)
      setChecksBusy(false)
    }

    function closeDialog() {
      abortReads(true)
      onOpenChange?.(false)
    }

    useEffect(() => {
      if (!open) abortReads(true)
    }, [open])

    useEffect(() => () => reads.current?.abortAll(), [])

    useEffect(() => {
      if (!open) {
        setLoginPending(false)
        setLoginMessage('')
        setNotice('')
        setError('')
        setResume(null)
        setQueued(null)
        setForkBranch('')
        setForkError('')
        setForkResult(null)
        setForkRemoteBranches([])
        setForkBranchesNotice('')
        setUpstreamUrl('')
        setChecksBusy(false)
        setChecksError('')
        setChecksUpdated(null)
        return
      }
      setNotice('')
      setError('')
      setDetailError('')
      setChecksBusy(false)
      setChecksError('')
      setChecksUpdated(null)
      setForkBranch(initialBranch || '')
      setForkError('')
      setForkResult(null)
      setForkRemoteBranches([])
      setForkBranchesNotice('')
      setQueued({view: initialView || 'list', branch: initialBranch, number: initialNumber})
    }, [open, initialView, initialBranch, initialNumber])

    useEffect(() => {
      if (open || !loginId) return undefined
      const pendingId = loginId
      setLoginId('')
      setLoginPending(false)
      setLoginMessage('')
      request(`/github/login/${encodeURIComponent(pendingId)}`, 'DELETE').catch(() => {})
      return undefined
    }, [open, loginId])

    useEffect(() => {
      if (!open || !loginId) return undefined
      let live = true
      let timer = 0
      async function poll() {
        try {
          const result = await request(`/github/login/${encodeURIComponent(loginId)}`)
          if (!live) return
          if (result.status === 'pending') {
            if (result.message) setLoginMessage(result.message)
            timer = window.setTimeout(poll, 1200)
            return
          }
          if (result.status === 'connected') {
            await onStatusRefresh?.()
            if (!live) return
            setLoginId('')
            setLoginPending(false)
            setLoginMessage('')
            setNotice('GitHub 登录成功，登录凭据已通过 Windows DPAPI 加密保存在本机。')
            const target = resume && resume.view !== 'connect' ? resume : {view: 'list'}
            setResume(null)
            executeRequest(target, true)
            return
          }
          setLoginId('')
          setLoginPending(false)
          setLoginMessage('')
          if (result.status === 'cancelled') {
            setNotice('已取消 GitHub 登录。')
          } else {
            setError(result.error || result.message || 'GitHub 登录未完成，请重试。')
          }
        } catch (problem) {
          if (!live) return
          setLoginId('')
          setLoginPending(false)
          setLoginMessage('')
          setError(problemText(problem))
        }
      }
      timer = window.setTimeout(poll, 600)
      return () => {
        live = false
        window.clearTimeout(timer)
      }
    }, [open, loginId])

    useEffect(() => {
      if (!open || !queued) return
      if (status == null) {
        setView('loading')
        return
      }
      const next = queued
      setQueued(null)
      if (upstreamRequired) {
        setView('upstream')
        return
      }
      if (next.view === 'fork') {
        setForkBranch(current => current || next.branch || defaultForkBranch)
        setView('fork')
        return
      }
      if (!status.connected) {
        setResume(next)
        setError(status.error || '')
        setView('connect')
        return
      }
      executeRequest(next)
    }, [open, queued, status, defaultForkBranch])

    useEffect(() => {
      if (!open || view !== 'fork' || forkBranch) return
      setForkBranch(defaultForkBranch)
    }, [open, view, forkBranch, defaultForkBranch])

    useEffect(() => {
      if (!open || view !== 'fork' || !forkEnabled) {
        setForkRemoteBranches([])
        setForkBranchesNotice('')
        return undefined
      }
      let live = true
      async function loadForkBranches() {
        try {
          const result = await request('/git/fork/branches' + withRepo(repo, {
            fork_remote: originRemote, upstream_remote: upstreamRemote,
          }))
          if (!live) return
          setForkRemoteBranches(Array.isArray(result.branches) ? result.branches : [])
          const failed = Object.keys(result.errors || {})
          setForkBranchesNotice(failed.length
            ? `部分远端分支读取失败（${failed.map(name =>
              name === 'upstream' ? upstreamRemote : originRemote).join('、')}），列表可能不完整。`
            : '')
        } catch (problem) {
          if (!live) return
          setForkRemoteBranches([])
          setForkBranchesNotice(problemText(problem))
        }
      }
      loadForkBranches()
      return () => {
        live = false
      }
    }, [open, view, forkEnabled, repo, originRemote, upstreamRemote])

    useEffect(() => {
      if (!open || !upstreamRequired) return
      if (status?.upstream_url) setUpstreamUrl(status.upstream_url)
    }, [open, upstreamRequired, status?.upstream_url])

    function executeRequest(next, connected = status?.connected) {
      if (upstreamRequired) {
        setView('upstream')
        return
      }
      if (!next || next.view === 'list') {
        setView('list')
        loadList(filter, connected)
      } else if (next.view === 'detail' && next.number) {
        openDetail(next.number)
      } else if (next.view === 'create') {
        beginCreate(next.branch || '')
      } else if (next.view === 'connect') {
        setView('connect')
      } else if (next.view === 'fork') {
        setView('fork')
      } else {
        setView('list')
        loadList(filter)
      }
    }

    async function loadList(nextFilter = filter, connected = status?.connected, verified = false) {
      if (upstreamRequired && !verified) {
        setListItems([])
        setListLoaded(true)
        setView('upstream')
        return
      }
      if (!connected) {
        setListItems([])
        setListLoaded(true)
        return
      }
      setListBusy(true)
      setListLoaded(false)
      setError('')
      const controller = reads.current.start('list')
      try {
        const result = await requestRead('/github/pulls' + withRepo(repo, {
          state: nextFilter, per_page: 100, page: 1, include_checks: 1,
        }), controller.signal)
        if (controller.signal.aborted) return
        setListItems(result.pulls || [])
      } catch (problem) {
        if (controller.signal.aborted) return
        setListItems([])
        setError(problemText(problem))
      } finally {
        if (reads.current.finish('list', controller)) {
          setListBusy(false)
          setListLoaded(true)
        }
      }
    }

    function changeFilter(next) {
      setFilter(next)
      setError('')
      loadList(next)
    }

    function backToList() {
      setView('list')
      loadList(filter)
    }

    async function openDetail(number, keep = false) {
      if (upstreamRequired) {
        setView('upstream')
        return
      }
      setSelectedNumber(number)
      setView('detail')
      setDetailError('')
      setError('')
      if (!keep) {
        setDetail(null)
        setMergeResult(null)
        setEditing(false)
        setMergeOpen(false)
        setMergeConfirm(false)
      }
      setDetailBusy(true)
      setChecksError('')
      const controller = reads.current.start('detail')
      try {
        const result = await requestRead(
          `/github/pulls/${number}` + withRepo(repo), controller.signal,
        )
        if (controller.signal.aborted) return
        setDetail(result)
        setChecksUpdated(Date.now())
        setEditForm({
          title: result.pull?.title || '',
          body: result.pull?.body || '',
        })
      } catch (problem) {
        if (controller.signal.aborted) return
        setDetailError(problemText(problem))
      } finally {
        if (reads.current.finish('detail', controller)) setDetailBusy(false)
      }
    }

    function applyChecksResult(number, result) {
      setDetail(previous => {
        if (!previous || previous.pull?.number !== number) return previous
        return {
          ...previous,
          checks: result.checks || previous.checks,
          pull: result.pull ? {...previous.pull, ...result.pull} : previous.pull,
          warnings: result.warnings || previous.warnings,
        }
      })
      if (result.checks) {
        setListItems(items => items.map(item => item.number === number ? {
          ...item,
          checks: {state: result.checks.state, summary: result.checks.summary},
        } : item))
      }
      setChecksUpdated(Date.now())
    }

    async function loadChecks(number = detail?.pull?.number || selectedNumber) {
      if (!number || checksBusy) return
      setChecksBusy(true)
      setChecksError('')
      const controller = reads.current.start('checks')
      try {
        const result = await requestRead(
          `/github/pulls/${number}/checks` + withRepo(repo), controller.signal,
        )
        if (controller.signal.aborted) return
        applyChecksResult(number, result)
      } catch (problem) {
        if (controller.signal.aborted) return
        setChecksError(problemText(problem))
      } finally {
        if (reads.current.finish('checks', controller)) setChecksBusy(false)
      }
    }

    useEffect(() => {
      if (!open || view !== 'detail' || detailBusy || checksBusy || checksError) return undefined
      const pull = detail?.pull
      if (!pull || pull.state !== 'open' || pull.merged) return undefined
      if (ciState(detail.checks) !== 'pending') return undefined
      const number = pull.number || selectedNumber
      if (!number) return undefined
      const timer = window.setTimeout(() => { loadChecks(number) }, 5000)
      return () => window.clearTimeout(timer)
    }, [
      open, view, detailBusy, checksBusy, checksError,
      detail?.pull?.number, detail?.pull?.state, detail?.pull?.merged,
      detail?.checks?.state, checksUpdated,
    ])

    function beginCreate(branch = '') {
      if (upstreamRequired) {
        setView('upstream')
        return
      }
      const preferredHead = branch || data?.head?.branch || localBranches[0] || ''
      let head = localBranches.includes(preferredHead)
        ? preferredHead
        : (data?.head?.branch || localBranches[0] || '')
      if (head && head === data?.main && localBranches.length > 1) {
        head = localBranches.find(name => name !== data.main) || head
      }
      let base = forkEnabled
        ? (upstreamRepo?.default_branch
          || (baseBranchNames.includes(data?.main) ? data.main : baseBranchNames[0]) || '')
        : (data?.main && data.main !== head
          ? data.main : (localBranches.find(name => name !== head) || ''))
      if (base === head) {
        base = baseBranchNames.find(name => name !== head) || ''
      }
      setCreateForm({
        base, head, title: '', body: '', draft: false, push: true,
      })
      setError('')
      setNotice('')
      setView('create')
    }

    async function beginLogin(options = {}) {
      if (busy || loginPending) return
      setBusy(true)
      setError('')
      setNotice('')
      setLoginMessage('')
      try {
        const result = await request('/github/login', 'POST', {
          force: !!options.force,
          username: options.username || '',
        })
        if (result.status === 'connected') {
          setNotice('GitHub 登录成功，登录凭据已通过 Windows DPAPI 加密保存在本机。')
          await onStatusRefresh?.()
          const target = resume && resume.view !== 'connect' ? resume : {view: 'list'}
          setResume(null)
          executeRequest(target, true)
          return
        }
        if (result.status === 'pending' && result.login_id) {
          setLoginId(result.login_id)
          setLoginPending(true)
          setLoginMessage(result.message || '已打开浏览器，请在 GitHub 页面完成授权。')
          return
        }
        setError(result.message || '无法开始 GitHub 登录。')
      } catch (problem) {
        setError(problemText(problem))
      } finally {
        setBusy(false)
      }
    }

    async function cancelLogin(silent = false) {
      const pendingId = loginId
      setLoginId('')
      setLoginPending(false)
      setLoginMessage('')
      if (!pendingId) return
      try {
        await request(`/github/login/${encodeURIComponent(pendingId)}`, 'DELETE')
      } catch {
        // The login session may already have completed or expired.
      }
      if (!silent) setNotice('已取消 GitHub 登录。')
    }

    async function disconnect() {
      setBusy(true)
      setError('')
      try {
        await request('/github/connection', 'DELETE')
        setResume(null)
        setListItems([])
        setListLoaded(false)
        setDetail(null)
        setView('connect')
        setNotice('已断开 FlowPilot 中的 GitHub 连接，系统 Git 登录不受影响。')
        await onStatusRefresh?.()
      } catch (problem) {
        setError(problemText(problem))
      } finally {
        setBusy(false)
      }
    }

    async function submitCreate(event) {
      event.preventDefault()
      if (!createForm.base || !createForm.head || createForm.base === createForm.head) {
        setError('请选择不同的源分支和目标分支。')
        return
      }
      if (!createForm.title.trim()) {
        setError('请输入 Pull Request 标题。')
        return
      }
      setCreateBusy(true)
      setError('')
      try {
        const result = await request('/github/pulls', 'POST', {
          repo, base: createForm.base, head: createForm.head,
          title: createForm.title.trim(), body: createForm.body,
          draft: createForm.draft, push: createForm.push,
        })
        const pushed = createForm.push ? ' · 已推送分支' : ''
        const message = `已创建 PR #${result.number}${pushed}`
        setNotice(message)
        onNotify?.(message)
        await onStatusRefresh?.()
        onChanged?.()
        setFilter('open')
        openDetail(result.number)
      } catch (problem) {
        setError(problemText(problem))
      } finally {
        setCreateBusy(false)
      }
    }

    async function submitForkSync(event) {
      event.preventDefault()
      if (!forkEnabled) {
        setForkError('请先配置有效的 upstream 原始 GitHub 仓库，再同步 Fork。')
        return
      }
      const branch = forkBranch.trim()
      if (!branch) {
        setForkError('请选择要同步的分支。')
        return
      }
      setForkBusy(true)
      setForkError('')
      setForkResult(null)
      setNotice('')
      try {
        const result = await request('/git/fork/sync', 'POST', {
          repo, branch, fork_remote: originRemote, upstream_remote: upstreamRemote,
        })
        setForkResult(result)
        setNotice(result.message || 'Fork 同步完成。')
        onNotify?.(result.message)
        onChanged?.()
      } catch (problem) {
        setForkError(problemText(problem))
      } finally {
        setForkBusy(false)
      }
    }

    async function submitEdit(event) {
      event.preventDefault()
      if (!editForm.title.trim()) {
        setError('Pull Request 标题不能为空。')
        return
      }
      setBusy(true)
      setError('')
      try {
        await request(`/github/pulls/${selectedNumber}`, 'PATCH', {
          repo, title: editForm.title.trim(), body: editForm.body,
        })
        setEditing(false)
        setNotice('Pull Request 已更新。')
        await openDetail(selectedNumber, true)
        onChanged?.({
          type: 'edit', number: selectedNumber,
          title: editForm.title.trim(), body: editForm.body,
        })
      } catch (problem) {
        setError(problemText(problem))
      } finally {
        setBusy(false)
      }
    }

    async function toggleState() {
      const current = detail?.pull
      if (!current || current.merged) return
      const next = current.state === 'open' ? 'closed' : 'open'
      setBusy(true)
      setError('')
      try {
        await request(`/github/pulls/${selectedNumber}`, 'PATCH', {repo, state: next})
        setNotice(next === 'closed' ? `已关闭 PR #${selectedNumber}。`
          : `已重新打开 PR #${selectedNumber}。`)
        await onStatusRefresh?.()
        onChanged?.({type: 'state', number: selectedNumber, state: next})
        await openDetail(selectedNumber, true)
      } catch (problem) {
        setError(problemText(problem))
      } finally {
        setBusy(false)
      }
    }

    async function submitComment(event) {
      event.preventDefault()
      const text = comment.trim()
      if (!text) {
        setError('评论内容不能为空。')
        return
      }
      setCommentBusy(true)
      setError('')
      try {
        await request(`/github/pulls/${selectedNumber}/comments`, 'POST', {
          repo, body: text,
        })
        setComment('')
        setNotice('评论已发布。')
        await openDetail(selectedNumber, true)
        onChanged?.({type: 'comment', number: selectedNumber})
      } catch (problem) {
        setError(problemText(problem))
      } finally {
        setCommentBusy(false)
      }
    }

    async function submitMerge(event) {
      event.preventDefault()
      if (!mergeConfirm) return
      setBusy(true)
      setError('')
      try {
        const method = mergeOnly ? 'merge' : mergeMethod
        const result = mergeHandler
          ? await mergeHandler({number: selectedNumber, method, repo})
          : await request(`/github/pulls/${selectedNumber}/merge`, 'POST', {
            repo, method, confirm: mergeConfirm, sync: true,
          })
        setMergeResult(result)
        setMergeOpen(false)
        setMergeConfirm(false)
        const local = result.local_sync?.message ? ' · ' + result.local_sync.message : ''
        setNotice(result.message + local)
        onNotify?.(`PR #${selectedNumber} 已合并${local}`)
        await onStatusRefresh?.()
        await openDetail(selectedNumber, true)
        onChanged?.({type: 'merge', number: selectedNumber})
      } catch (problem) {
        setError(problemText(problem))
      } finally {
        setBusy(false)
      }
    }

    function forkSummary() {
      if (!forkEnabled) return null
      return h('div', {className: 'github-fork-summary'},
        h('div', {className: 'github-fork-summary-node'},
          h('small', null, '原始 GitHub 仓库 · upstream'),
          h('strong', null, upstreamRepo?.full_name || upstreamRemote || 'upstream')),
        h('span', {className: 'github-fork-summary-arrow', 'aria-hidden': true},
          h('small', null, 'PR ↑'),
          h('small', null, '同步 ↓')),
        h('div', {className: 'github-fork-summary-node'},
          h('small', null, '个人远端仓库 · origin'),
          h('strong', null, originRepo?.full_name || originRemote || 'origin')),
        h('p', null, 'Pull Request 提交到上游仓库；Fork 同步把上游更新快进到个人 Fork。'
          + ' 本地仓库与个人 Fork 之间继续使用 Git 树中的“同步”、Push 与 Fetch。'))
    }

    async function submitConfigureUpstream(event) {
      event.preventDefault()
      if (busy) return
      const url = upstreamUrl.trim()
      if (!url) {
        setError('请输入原始 GitHub 仓库地址。')
        return
      }
      setBusy(true)
      setError('')
      setNotice('')
      try {
        const saved = await request('/github/upstream', 'PUT', {repo, url})
        const next = (await onStatusRefresh?.()) || saved
        if (next.repository_error) {
          setError(next.repository_error)
          return
        }
        if (!next.fork?.is_fork) {
          setError('仍未检测到有效的 upstream 原始仓库，请确认远端地址与 origin 不同后再重试。')
          return
        }
        setNotice(`已检测到原始仓库 ${
          next.repository?.full_name || next.upstream_repository?.full_name || 'upstream'}。`)
        onChanged?.()
        setResume(null)
        if (!next.connected) {
          setView('connect')
          return
        }
        setView('list')
        await loadList(filter, true, true)
      } catch (problem) {
        setError(problemText(problem))
      } finally {
        setBusy(false)
      }
    }

    function upstreamSetupView() {
      const originName = originRepo?.full_name || originRemote
      return h('form', {id: 'github-upstream-configure-form',
        className: 'github-pr-body github-upstream-setup', onSubmit: submitConfigureUpstream},
        h('div', {className: 'github-upstream-banner'},
          h('strong', null, '尚未配置原始 GitHub 仓库'),
          h('p', null, 'Pull Request 和 Fork 同步需要先配置 upstream 远端；'
            + ' FlowPilot 不会再把 origin 当作原始仓库显示。')),
        h('div', {className: 'github-fork-flow'},
          h('section', {className: 'github-fork-node missing'},
            h('span', {className: 'github-fork-node-kind'}, '原始 GitHub 仓库'),
            h('strong', null, '未配置 upstream'),
            h('small', null, '需要指向原始 GitHub 仓库')),
          h('div', {className: 'github-fork-arrow down'},
            h('span', null, '↓ Fork 同步'),
            h('small', null, '配置后启用')),
          h('section', {className: 'github-fork-node origin'},
            h('span', {className: 'github-fork-node-kind'}, '个人远端仓库 · origin'),
            h('strong', null, originName),
            h('small', null, '本地仓库与个人 Fork 的 Push / 同步保持不变'))),
        h('ol', {className: 'github-upstream-steps'},
          h('li', null,
            h('strong', null, '输入原始 GitHub 仓库地址'),
            h('p', null, '直接粘贴原始仓库网址，保存后 FlowPilot 会自动添加或更新本仓库的 upstream 远端。'),
            h('div', {className: 'github-upstream-url'},
              h(Input, {
                value: upstreamUrl,
                maxLength: 2048,
                autoFocus: true,
                autoComplete: 'off',
                spellCheck: false,
                disabled: busy,
                placeholder: 'https://github.com/owner/repo',
                onValueChange: setUpstreamUrl,
                'aria-label': '原始 GitHub 仓库地址',
              }),
              h('small', null, '支持 https://github.com/owner/repo、github.com/owner/repo '
                + '或 git@github.com:owner/repo.git；地址会自动规范为 HTTPS。'))),
          h('li', null,
            h('strong', null, '保存后自动继续'),
            h('p', null, '点击“保存并配置”后，FlowPilot 会校验地址并立即刷新仓库状态；'
              + '已连接 GitHub 时进入 PR 列表，否则先进入 GitHub 连接页。'))),
        notice && h('p', {className: 'github-pr-notice', role: 'status'}, notice),
        error && h('p', {className: 'git-error', role: 'alert'}, error))
    }

    function connectView() {
      const loggedIn = !!status?.connected
      return h('div', {className: 'github-pr-body github-connect-view'},
        status?.repository_error && h('p', {className: 'git-op-warning'}, status.repository_error),
        !status?.repository_error && repository && h('div', {className: 'github-repo-summary'},
          h('strong', null, repository.full_name),
          h('small', null, repository.html_url,
            status.proxy_enabled ? ' · Git 代理已启用' : ' · 当前未检测到 Git 代理')),
        forkSummary(),
        loggedIn && h('div', {className: 'github-account-card'},
          h('div', null,
            status.account?.avatar_url && h('img', {src: status.account.avatar_url, alt: ''}),
            h('span', null,
              h('strong', null, status.account?.name || status.account?.login || 'GitHub'),
              h('small', null, '@' + (status.account?.login || 'unknown'),
                status.proxy_enabled ? ' · API 走 Git 代理' : ' · API 未检测到代理'))),
          btn('断开连接', disconnect, {size: 'md', disabled: busy || loginPending})),
        loginPending
          ? h('section', {className: 'github-login-pending', role: 'status'},
            h('span', {className: 'github-login-spinner', 'aria-hidden': true}),
            h('div', null,
              h('strong', null, '等待浏览器完成 GitHub 授权'),
              h('p', null, loginMessage || '已打开浏览器，请在 GitHub 页面确认授权，完成后会自动返回。'),
              h('small', null, '请保持此窗口打开；授权完成后 FlowPilot 会自动连接并刷新。')))
          : h('section', {className: 'github-login-card'},
            h('div', {className: 'github-login-badge', 'aria-hidden': true}, githubIcon),
            h('div', {className: 'github-login-copy'},
              h('strong', null, loggedIn ? 'GitHub 登录已验证' : '使用 GitHub 账号登录'),
              h('p', null, loggedIn
                ? 'FlowPilot 已保存本机加密登录凭据。如需刷新授权，可重新登录 GitHub。'
                : '点击下方按钮后会在浏览器打开 GitHub 授权页面，确认后自动返回 FlowPilot。'),
              !loggedIn && h('ul', {className: 'github-login-points'},
                h('li', null, '复用本机 Git Credential Manager 的 GitHub 登录，无需手动填写 PAT'),
                h('li', null, '登录凭据只在本机通过 Windows DPAPI 加密保存'),
                h('li', null, 'GitHub API 复用 Git 代理，模型 API 不受影响')))),
        notice && h('p', {className: 'github-pr-notice', role: 'status'}, notice),
        error && h('p', {className: 'git-error', role: 'alert'}, error))
    }

    function listView() {
      return h('div', {className: 'github-pr-body'},
        h('div', {className: 'github-pr-sticky-top'},
          forkSummary(),
          h('div', {className: 'github-pr-toolbar'},
            h('div', {className: 'github-pr-account'},
              h('span', {className: 'gh-state open'}, '已连接'),
              h('strong', null, '@' + (status?.account?.login || 'GitHub')),
              repoName && h('code', null, repoName)),
            h('div', {className: 'github-pr-toolbar-actions'},
              btn('连接设置', () => { setError(''); setView('connect') },
                {size: 'md', disabled: locked}),
              forkEnabled && btn('Fork 同步', () => {
                setError('')
                setForkError('')
                setForkResult(null)
                setView('fork')
              }, {size: 'md', disabled: locked,
                title: '将上游仓库同步到个人 Fork（上游 → origin）'}),
              btn('创建 PR', () => beginCreate(data?.head?.branch || ''),
                {size: 'md', disabled: locked || !repository}),
              btn(listBusy ? '刷新中…' : '刷新', () => loadList(filter),
                {size: 'md', disabled: listBusy}))),
          h('div', {className: 'github-pr-filter-row'},
            h(SegmentedControl, {
              items: [
                {value: 'open', label: '打开'},
                {value: 'closed', label: '已关闭'},
                {value: 'all', label: '全部'},
              ],
              value: filter, onValueChange: changeFilter,
              'aria-label': 'Pull Request 状态筛选',
            }))),
        notice && h('p', {className: 'github-pr-notice', role: 'status'}, notice),
        error && h('p', {className: 'git-error', role: 'alert'}, error),
        listBusy && !listLoaded
          ? h('p', {className: 'git-commit-state'}, '正在读取 Pull Requests…')
          : !listLoaded
            ? h('p', {className: 'git-commit-state'},
              '请选择状态筛选，或点击“刷新”读取 Pull Requests。')
            : !listItems.length
              ? h('div', {className: 'github-pr-empty'},
                h('strong', null, filter === 'open' ? '没有打开的 Pull Request' : '没有匹配的 Pull Request'),
                h('p', null, '可点击右上角「创建 PR」从当前分支发起。'))
              : h('div', {className: 'github-pr-list'},
                ...listItems.map(pr => {
                  const ci = pr.checks ? ciMeta(ciState(pr.checks)) : null
                  const ciText = pr.checks ? ciSummaryText(pr.checks) : ''
                  const hasStats = (pr.commits || 0) > 0 || (pr.changed_files || 0) > 0
                    || (pr.additions || 0) > 0 || (pr.deletions || 0) > 0
                  const hasLabels = (pr.labels || []).length > 0
                  return h('article', {key: pr.number, className: 'github-pr-card'},
                  h('div', {className: 'github-pr-card-row'},
                    h('button', {type: 'button', className: 'github-pr-card-main',
                      onClick: () => openDetail(pr.number)},
                    h('div', {className: 'github-pr-card-title'},
                      h('strong', null, `#${pr.number} ${pr.title}`),
                      h(StateBadge, {pull: pr}),
                      ci && h('span', {className: `gh-check-state ${ci.tone}`,
                        title: ciText || ci.label}, ci.short)),
                    h('div', {className: 'github-pr-card-meta'},
                      `@${pr.user?.login || 'unknown'} · ${pr.head?.ref || '?'} → ${pr.base?.ref || '?'}`
                      + ` · ${dateText(pr.updated_at)}`),
                    (hasStats || hasLabels) && h('div', {className: 'github-pr-card-stats'},
                      hasStats && h('span', null, `${pr.commits || 0} 个提交`),
                      hasStats && h('span', null, `${pr.changed_files || 0} 个文件`),
                      hasStats && h('span', {className: 'add'}, `+${pr.additions || 0}`),
                      hasStats && h('span', {className: 'del'}, `-${pr.deletions || 0}`),
                      ...(pr.labels || []).slice(0, 3).map(label =>
                        h('em', {key: label.name, className: 'github-pr-label'}, label.name)))),
                    pr.html_url && h('a', {className: 'git-link github-pr-open-link',
                      href: pr.html_url, target: '_blank', rel: 'noreferrer',
                      title: '在 GitHub 打开'}, externalIcon, 'GitHub')))
                })))
    }

    function detailView() {
      if (detailBusy && !detail) {
        return h('div', {className: 'github-pr-body'},
          h('p', {className: 'git-commit-state'}, `正在读取 PR #${selectedNumber}…`))
      }
      if (detailError) {
        return h('div', {className: 'github-pr-body'},
          h('div', {className: 'github-pr-detail-actions'},
            btn('返回列表', backToList, {size: 'md'}),
            btn('重新连接', () => setView('connect'), {size: 'md'})),
          h('p', {className: 'git-error', role: 'alert'}, detailError))
      }
      if (!detail?.pull) {
        return h('div', {className: 'github-pr-body'},
          h('div', {className: 'github-pr-detail-actions'},
            btn('返回列表', backToList, {size: 'md', disabled: locked})),
          h('p', {className: 'git-commit-state'}, '暂无可显示的 Pull Request 详情。'))
      }
      const pull = detail.pull
      const checks = detail.checks || {}
      const checkMeta = ciMeta(ciState(checks))
      const checkSummaryText = ciSummaryText(checks)
      const mergeBlocked = !!mergeDisabledReason
        || pull.mergeable === false
        || ['dirty', 'blocked'].includes(pull.mergeable_state)
      const canMerge = pull.state === 'open' && !pull.draft && !pull.merged && !mergeBlocked
      return h('div', {className: 'github-pr-body'},
        h('div', {className: 'github-pr-detail-actions'},
          btn('返回列表', backToList, {size: 'md', disabled: locked}),
          pull.html_url && h('a', {className: 'git-link', href: pull.html_url,
            target: '_blank', rel: 'noreferrer'}, externalIcon, '在 GitHub 打开')),
        h('section', {className: 'github-pr-hero'},
          h('div', {className: 'github-pr-hero-title'},
            h('span', {className: 'github-pr-number'}, `#${pull.number}`),
            h('strong', null, pull.title),
            h(StateBadge, {pull}),
            h('span', {className: `gh-check-state ${checkMeta.tone}`,
              title: checkSummaryText || checkMeta.label}, checkMeta.label)),
          h('div', {className: 'github-pr-hero-meta'},
            h(UserLine, {user: pull.user, time: pull.created_at}),
            h('span', null, `${pull.head?.ref || '?'} → ${pull.base?.ref || '?'}`),
            ((pull.commits || 0) > 0 || (pull.changed_files || 0) > 0
              || (pull.additions || 0) > 0 || (pull.deletions || 0) > 0)
              && h(React.Fragment, null,
                h('span', null, `${pull.commits || 0} 个提交 · ${pull.changed_files || 0} 个文件`),
                h('span', {className: 'add'}, `+${pull.additions || 0}`),
                h('span', {className: 'del'}, `-${pull.deletions || 0}`))),
          h('div', {className: 'github-pr-detail-buttons'},
            pull.state === 'open' && !pull.merged && btn(editing ? '收起编辑' : '编辑标题与描述',
              () => setEditing(value => !value), {size: 'md', disabled: locked}),
            pull.state === 'open' && !pull.merged && btn('关闭 PR', toggleState,
              {size: 'md', disabled: locked}),
            pull.state === 'closed' && !pull.merged && btn('重新打开', toggleState,
              {size: 'md', disabled: locked}),
            pull.state === 'open' && !pull.merged && btn(mergeOpen ? '收起合并' : '合并 PR',
              () => { setMergeOpen(value => !value); setMergeConfirm(false) },
              {size: 'md', variant: canMerge ? 'filled' : undefined,
                disabled: locked || !!mergeDisabledReason}))),
        pull.state === 'open' && !pull.merged && mergeDisabledReason
          && h('p', {className: 'git-op-warning'}, mergeDisabledReason),
        notice && h('p', {className: 'github-pr-notice', role: 'status'}, notice),
        error && h('p', {className: 'git-error', role: 'alert'}, error),
        mergeResult && h('section', {className: `github-pr-merge-result ${
          mergeResult.local_sync?.status === 'synced' || mergeResult.local_sync?.status === 'up_to_date'
            ? 'ok' : 'warn'}`},
          h('strong', null, mergeResult.message),
          h('span', null, mergeResult.local_sync?.message || '未执行本地同步。')),
        editing && h('form', {className: 'github-pr-edit-form', onSubmit: submitEdit},
          h('label', null, '标题',
            h(Input, {value: editForm.title, maxLength: 256, disabled: busy,
              onValueChange: value => setEditForm({...editForm, title: value}),
              'aria-label': 'Pull Request 标题'})),
          h('label', null, '描述',
            h('textarea', {className: 'kanban-textarea github-pr-textarea',
              value: editForm.body, maxLength: 65536, disabled: busy,
              onChange: event => setEditForm({...editForm, body: event.target.value}),
              'aria-label': 'Pull Request 描述'})),
          h('div', {className: 'github-pr-form-actions'},
            h(Button, {type: 'submit', variant: 'filled', size: 'md', loading: busy,
              disabled: busy || !editForm.title.trim()}, '保存修改'),
            btn('取消', () => setEditing(false), {size: 'md', disabled: busy}))),
        mergeOpen && h('form', {className: 'github-pr-merge-box', onSubmit: submitMerge},
          h('strong', null, `合并 #${pull.number} 到 ${pull.base?.ref || '目标分支'}`),
          h('p', null, `合并后 FlowPilot 会经代理 Fetch ${
            forkEnabled ? '上游仓库' : '远端'}，并只在集成分支工作树干净时快进本地同步。`
            + (forkEnabled ? ' 个人 Fork 可通过 Fork 同步更新。' : '')
            + ' 不会自动强推、删除分支或删除工作树。'),
          pull.draft
            ? h('p', {className: 'git-op-warning'}, '草稿 PR 需要先在 GitHub 标记为可评审，才能合并。')
            : h(React.Fragment, null,
              mergeBlocked && h('p', {className: 'git-op-warning danger'},
                mergeDisabledReason
                  || '当前 PR 存在冲突、分支保护限制或尚未满足合并条件，GitHub 可能拒绝合并。'),
              mergeOnly
                ? h('p', null, '合并方式：仅创建合并提交，保留独立双亲提交。')
                : h('label', null, '合并方式',
                    h(Choice, {items: MERGE_METHODS, value: mergeMethod,
                      onValueChange: setMergeMethod, disabled: busy,
                      'aria-label': 'Pull Request 合并方式'})),
              h('label', {className: 'git-force'},
                h('input', {type: 'checkbox', checked: mergeConfirm, disabled: busy,
                  onChange: event => setMergeConfirm(event.target.checked)}),
                `我确认将 PR #${pull.number} 合并到 ${pull.base?.ref || '目标分支'}`),
              h(Button, {type: 'submit', variant: 'filled', loading: busy,
                disabled: busy || !mergeConfirm || mergeBlocked || pull.draft},
              `确认合并 #${pull.number}`))),
        pull.body && h('pre', {className: 'github-pr-description'}, pull.body),
        h('div', {className: 'github-pr-detail-grid'},
          h('section', {className: 'github-pr-section github-pr-ci-section'},
            h('header', null,
              h('div', {className: 'github-pr-ci-head'},
                h('strong', null, 'CI 反馈'),
                h('span', {className: `gh-check-state ${checkMeta.tone}`}, checkMeta.label),
                checkSummaryText && h('small', {className: 'github-pr-muted'}, checkSummaryText)),
              h('div', {className: 'github-pr-ci-tools'},
                checksUpdated && h('small', {className: 'github-pr-muted'},
                  `更新于 ${timeText(checksUpdated)}`),
                btn(checksBusy ? '刷新中…' : '刷新 CI', () => loadChecks(pull.number),
                  {size: 'md', disabled: checksBusy,
                    title: '重新获取当前 PR 的 CI 检查结果'}))),
            checksError && h('p', {className: 'git-error', role: 'alert'}, checksError),
            ((checks.runs || []).length > 0 || (checks.statuses || []).length > 0) && h('details', {className: 'github-pr-ci-details'},
              h('summary', null, `查看 ${(checks.runs || []).length + (checks.statuses || []).length} 项检查明细`),
              (checks.runs || []).map((run, index) => {
                const state = checkRunState(run)
                const elapsed = checkDurationText(run.started_at, run.completed_at)
                const meta = [run.app || '', checkDetailLabel(run), elapsed]
                  .filter(Boolean).join(' · ')
                const link = run.html_url || run.details_url
                return h('div', {key: 'run-' + index, className: 'github-pr-check-row'},
                  h('span', {className: `gh-check-dot ${ciTone(state)}`}),
                  h('span', null,
                    h('b', null, run.name || 'Check'),
                    meta && h('small', null, meta)),
                  link && h('a', {href: link, target: '_blank',
                    rel: 'noreferrer', className: 'git-link'}, '查看详情'))
              }),
              (checks.statuses || []).map((item, index) => {
                const state = statusContextState(item)
                const meta = [item.description || '', statusDetailLabel(item)]
                  .filter(Boolean).join(' · ')
                return h('div', {key: 'status-' + index, className: 'github-pr-check-row'},
                  h('span', {className: `gh-check-dot ${ciTone(state)}`}),
                  h('span', null,
                    h('b', null, item.context || 'Status'),
                    meta && h('small', null, meta)),
                  item.target_url && h('a', {href: item.target_url, target: '_blank',
                    rel: 'noreferrer', className: 'git-link'}, '查看详情'))
              })),
            !(checks.runs || []).length && !(checks.statuses || []).length && !checksError
              && h('p', {className: 'github-pr-muted'}, '暂无 CI 检查结果。')),
          h('section', {className: 'github-pr-section'},
            h('header', null, h('strong', null, '评审'),
              h('span', {className: 'github-pr-muted'}, `${(detail.reviews || []).length} 条`)),
            (detail.reviews || []).length
              ? detail.reviews.map(review => h('article', {key: review.id,
                className: 'github-pr-review'},
              h(UserLine, {user: review.user, time: review.submitted_at}),
              h('span', {className: 'gh-state neutral'},
                REVIEW_STATE[review.state] || review.state),
              review.body && h('p', null, review.body)))
              : h('p', {className: 'github-pr-muted'}, '还没有评审记录。'))),
        h('section', {className: 'github-pr-section'},
          h('header', null, h('strong', null, '提交'),
            h('span', {className: 'github-pr-muted'}, `${(detail.commits || []).length} 个`)),
          ...(detail.commits || []).map(item => h('div', {key: item.sha,
            className: 'github-pr-commit-row'},
          h('code', null, item.short),
          h('span', null, item.message?.split('\n')[0] || '（无说明）'),
          h('small', null, item.author?.login ? '@' + item.author.login : item.author?.name || '')))),
        h('section', {className: 'github-pr-section'},
          h('header', null, h('strong', null, '修改文件'),
            h('span', {className: 'github-pr-muted'},
              `${(detail.files || []).length}${detail.files_truncated ? '+' : ''} 个`)),
          ...(detail.files || []).map((file, index) => {
            const rows = diffRows(file.patch)
            return h('details', {
              key: `${file.filename}-${index}`,
              className: 'github-pr-file-card',
              open: index === 0,
            },
            h('summary', {className: 'github-pr-file-row'},
              h('code', {title: file.filename}, file.filename),
              h('span', {className: `gh-file-status ${file.status}`},
                FILE_STATUS[file.status] || file.status),
              h('small', {className: 'add'}, `+${file.additions || 0}`),
              h('small', {className: 'del'}, `-${file.deletions || 0}`),
              h('span', {className: 'github-pr-file-toggle'},
                rows.length ? '展开 / 收起 diff' : '无文本 diff')),
            rows.length > 0
              ? h('pre', {className: 'github-pr-diff'}, rows.map((row, rowIndex) =>
                  h('span', {
                    key: rowIndex,
                    className: `github-pr-diff-line ${row.kind}`,
                  }, row.text || ' ')))
              : h('p', {className: 'github-pr-muted'},
                  'GitHub 未返回该文件的文本 diff，可能是二进制文件、文件过大或被折叠。'),
            file.patch_truncated && h('p', {className: 'git-op-warning'},
              '该文件 diff 较长，已截断显示；请打开 GitHub 查看完整改动。'))
          }),
          detail.files_truncated && h('p', {className: 'github-pr-muted'},
            'GitHub 仅返回前 100 个修改文件，更多文件请打开 GitHub 查看。')),
        h('section', {className: 'github-pr-section'},
          h('header', null, h('strong', null, '讨论'),
            h('span', {className: 'github-pr-muted'}, `${(detail.comments || []).length} 条`)),
          (detail.comments || []).length
            ? detail.comments.map(item => h('article', {key: item.kind + item.id,
              className: 'github-pr-comment'},
            h(UserLine, {user: item.user, time: item.created_at}),
            item.kind === 'review' && item.path && h('code', {className: 'github-pr-comment-path'},
              `${item.path}${item.line ? ':' + item.line : ''}`),
            h('p', null, item.body)))
            : h('p', {className: 'github-pr-muted'}, '还没有讨论。'),
          pull.state === 'open' && h('form', {className: 'github-pr-comment-form',
            onSubmit: submitComment},
          h('textarea', {className: 'kanban-textarea github-pr-textarea',
            value: comment, maxLength: 65536, disabled: commentBusy,
            onChange: event => setComment(event.target.value),
            placeholder: '写下评审意见或补充说明…',
            'aria-label': 'Pull Request 评论'}),
          h('div', {className: 'github-pr-form-actions'},
            h(Button, {type: 'submit', variant: 'filled', size: 'md', loading: commentBusy,
              disabled: commentBusy || !comment.trim()}, '发布评论')))),
        (detail.warnings || []).length > 0 && h('p', {className: 'git-op-warning'},
          detail.warnings.join(' ')))
    }

    function createView() {
      const headLane = (data?.lanes || []).find(lane => lane.branch === createForm.head)
        || (data?.primary?.branch === createForm.head ? data.primary : null)
      const headTree = (data?.worktrees || []).find(tree => tree.branch === createForm.head)
      const dirty = Number(headTree?.dirty || 0)
      const sameBranch = createForm.base && createForm.base === createForm.head
      const baseChoices = uniqueNames([createForm.base, ...baseBranchNames])
        .filter(name => name !== createForm.head)
      const baseChoiceItems = baseChoices.map(name => ({value: name, label: name}))
      return h('form', {id: 'github-pr-create-form', className: 'github-pr-body github-pr-create-form',
        onSubmit: submitCreate},
      forkEnabled && h('div', {className: 'github-fork-flow-bar'},
        h('span', null, '源仓库 ', h('strong', null, originRepo?.full_name || originRemote)),
        h('span', {className: 'github-fork-flow-arrow', 'aria-hidden': true}, '→'),
        h('span', null, '目标仓库 ', h('strong', null, upstreamRepo?.full_name || upstreamRemote))),
      h('div', {className: 'gt-dir-preview'},
        h('code', null, createForm.head || '源分支'),
        h('span', null, '→'),
        h('code', null, createForm.base || '目标分支')),
      h('div', {className: 'github-pr-create-grid'},
        h('label', null, '源分支 head',
          h(Choice, {items: branchItems, value: createForm.head, disabled: createBusy,
            onValueChange: value => setCreateForm(form => {
              let base = form.base
              if (!base || base === value) {
                base = baseBranchNames.find(name => name !== value) || ''
              }
              return {...form, head: value, base}
            }),
            'aria-label': 'Pull Request 源分支'})),
        h('label', null, forkEnabled ? '目标分支 base（上游）' : '目标分支 base',
          h(Choice, {items: baseChoiceItems, value: createForm.base, disabled: createBusy,
            onValueChange: value => setCreateForm({...createForm, base: value}),
            'aria-label': 'Pull Request 目标分支'}))),
      sameBranch && h('p', {className: 'git-op-warning danger'},
        '源分支和目标分支不能相同。'),
      forkEnabled && h('p', {className: 'git-op-note'},
        `PR 将创建在上游仓库 ${upstreamRepo?.full_name || upstreamRemote}；`
        + ` 源分支来自个人 Fork ${originRepo?.full_name || originRemote}（${originRemote}/${
          createForm.head || '…'}）。`),
      h('p', {className: 'git-op-note'},
        headLane?.upstream
          ? `${createForm.head} 当前跟踪 ${headLane.upstream} · ↑${headLane.up_ahead} ↓${headLane.up_behind}`
          : `${createForm.head || '源分支'} 尚未设置上游；勾选“先推送”会自动建立上游。`),
      dirty > 0 && h('p', {className: 'git-op-warning'},
        `该工作树还有 ${dirty} 个未提交改动，它们不会被包含到 Pull Request 中。`),
      h('label', null, '标题',
        h(Input, {value: createForm.title, maxLength: 256, disabled: createBusy,
          onValueChange: value => setCreateForm({...createForm, title: value}),
          placeholder: '例如：feat: 增加 GitHub PR 协作', 'aria-label': 'Pull Request 标题'})),
      h('label', null, '描述（可选）',
        h('textarea', {className: 'kanban-textarea github-pr-textarea',
          value: createForm.body, maxLength: 65536, disabled: createBusy,
          onChange: event => setCreateForm({...createForm, body: event.target.value}),
          placeholder: '说明改动内容、验证结果与需要关注的地方。',
          'aria-label': 'Pull Request 描述'})),
      h('label', {className: 'git-force github-pr-check-option'},
        h('input', {type: 'checkbox', checked: createForm.push, disabled: createBusy,
          onChange: event => setCreateForm({...createForm, push: event.target.checked})}),
        '创建前先推送源分支（普通 Push，--set-upstream，不强推）'),
      h('label', {className: 'git-force github-pr-check-option'},
        h('input', {type: 'checkbox', checked: createForm.draft, disabled: createBusy,
          onChange: event => setCreateForm({...createForm, draft: event.target.checked})}),
        '创建为草稿 PR'),
      h('p', {className: 'git-op-note'},
        'FlowPilot 只创建 Pull Request；不会自动合并、删除分支或删除工作树。'),
      notice && h('p', {className: 'github-pr-notice', role: 'status'}, notice),
      error && h('p', {className: 'git-error', role: 'alert'}, error))
    }

    function forkView() {
      const syncBranchItems = forkBranchItems.length
        ? forkBranchItems : [{value: forkBranch || 'main', label: forkBranch || 'main'}]
      const canCreatePr = !!forkBranch && localBranches.includes(forkBranch)
      return h('div', {className: 'github-pr-body github-fork-body'},
        h('div', {className: 'github-fork-flow'},
          h('section', {className: 'github-fork-node upstream'},
            h('span', {className: 'github-fork-node-kind'}, '原始 GitHub 仓库'),
            h('strong', null, upstreamRepo?.full_name || upstreamRemote || '未检测到 upstream'),
            h('small', null, `上游仓库 · ${upstreamRemote || 'upstream'}`),
            upstreamRepo?.html_url && h('a', {className: 'git-link',
              href: upstreamRepo.html_url, target: '_blank', rel: 'noreferrer'},
            externalIcon, '在 GitHub 打开')),
          h('div', {className: 'github-fork-arrow down'},
            h('span', null, '↓ Fork 同步'),
            h('small', null, '上游 → 个人 Fork')),
          h('section', {className: 'github-fork-node origin'},
            h('span', {className: 'github-fork-node-kind'}, '你自己的 GitHub 仓库'),
            h('strong', null, originRepo?.full_name || originRemote || 'origin'),
            h('small', null, `个人远端仓库 · ${originRemote || 'origin'}`),
            originRepo?.html_url && h('a', {className: 'git-link',
              href: originRepo.html_url, target: '_blank', rel: 'noreferrer'},
            externalIcon, '在 GitHub 打开')),
          h('div', {className: 'github-fork-arrow up'},
            h('span', null, '↑ Pull Request'),
            h('small', null, '个人 Fork → 上游'))),
        h('p', {className: 'git-op-note'},
          'GitHub 仓库之间的双向协作：Fork 同步负责上游 → 个人 Fork，Pull Request 负责个人 Fork → 上游。'
          + ' 本地仓库与个人 Fork 之间仍使用 Git 树中的“同步”、Push 与 Fetch。'),
        !forkEnabled && h('p', {className: 'git-op-warning'},
          `未检测到 ${upstreamRemote || 'upstream'} 远端。请先添加指向原始 GitHub 仓库的 upstream 远端。`),
        h('form', {id: 'github-fork-sync-form', className: 'git-operation-form',
          onSubmit: submitForkSync},
        h('label', null, '同步分支',
          h(Choice, {items: syncBranchItems, value: forkBranch,
            disabled: forkBusy || !forkEnabled,
            onValueChange: value => {
              setForkBranch(value)
              setForkResult(null)
              setForkError('')
            }, 'aria-label': 'Fork 同步分支'})),
        forkBranchesNotice && h('p', {className: 'git-op-warning'}, forkBranchesNotice),
        h('div', {className: 'github-pr-form-actions'},
          btn(canCreatePr ? '用此分支创建 PR' : '创建 Pull Request', () => beginCreate(forkBranch),
            {size: 'md', disabled: forkBusy || !canCreatePr,
              title: canCreatePr ? '打开 PR 创建表单并以该本地分支作为源分支'
                : '该分支不在本地，请先在 Git 树中检出或选择本地分支'})),
        h('p', {className: 'git-op-note'},
          '同步会先 Fetch upstream 和 origin：上游领先时仅快进个人 Fork 分支；一致时不写入；'
          + ' Fork 领先时提示创建 PR；分叉、无权限或分支不存在时停止，绝不强推、不自动合并，也不会改动本地工作树。'),
        notice && h('p', {className: 'github-pr-notice', role: 'status'}, notice),
        forkResult && h('div', {className: `gt-sync-result ${
          forkResult.state === 'ahead' ? 'warn' : ''}`},
          h('strong', null, forkResult.message || 'Fork 同步完成'),
          h('ol', null, ...(forkResult.steps || []).map((step, index) => h('li',
            {key: index, className: step.status},
          h('span', null, {fetch: 'Fetch', push: 'Push', sync: '同步'}[step.action] || step.action),
          h('b', null, {success: '完成', none: '无需执行',
            skipped: '跳过', failed: '失败'}[step.status] || step.status),
          h('small', null, step.message))))),
        forkResult?.state === 'ahead' && h('p', {className: 'git-op-warning'},
          '个人 Fork 领先上游，不能直接修改上游分支。请创建 Pull Request；分叉时可先用 Merge、Rebase 或 Agent 冲突处理。'),
        forkError && h('p', {className: 'git-error', role: 'alert'}, forkError)))
    }

    function body() {
      if (upstreamRequired) return upstreamSetupView()
      if (view === 'loading') {
        return h('div', {className: 'github-pr-body'},
          h('p', {className: 'git-commit-state'}, '正在检查 GitHub 连接…'))
      }
      if (view === 'connect') return connectView()
      if (view === 'fork') return forkView()
      if (view === 'create') return createView()
      if (view === 'detail') return detailView()
      return listView()
    }

    const title = upstreamRequired ? '配置原始仓库 · upstream'
      : view === 'connect' ? 'GitHub 登录'
      : view === 'fork' ? 'Fork 同步 · 上游 → 个人 Fork'
        : view === 'create' ? '创建 Pull Request'
          : view === 'detail' ? `Pull Request #${selectedNumber}`
            : repoName ? `Pull Requests · ${repoName}` : 'Pull Requests'

    let footer = null
    if (upstreamRequired) {
      footer = h(Button, {type: 'submit', form: 'github-upstream-configure-form', variant: 'filled',
        size: 'md', loading: busy, disabled: busy || !upstreamUrl.trim()}, '保存并配置')
    } else if (view === 'connect') {
      if (loginPending) {
        footer = btn('取消登录', () => cancelLogin(), {size: 'md', disabled: busy})
      } else {
        const loggedIn = !!status?.connected
        footer = h(Button, {
          type: 'button', variant: 'filled', size: 'md', loading: busy, disabled: busy,
          onClick: () => beginLogin({
            force: loggedIn,
            username: loggedIn ? (status?.account?.login || '') : '',
          }),
        }, loggedIn ? '重新登录 GitHub' : '使用 GitHub 登录')
      }
    } else if (view === 'create') {
      footer = h(React.Fragment, null,
        btn('取消', backToList, {size: 'md', disabled: createBusy}),
        h(Button, {type: 'submit', form: 'github-pr-create-form', variant: 'filled', size: 'md',
          loading: createBusy,
          disabled: createBusy || !createForm.base || !createForm.head
            || createForm.base === createForm.head || !createForm.title.trim()},
        createForm.push ? '推送并创建 PR' : '创建 Pull Request'))
    } else if (view === 'fork') {
      footer = h(Button, {type: 'submit', form: 'github-fork-sync-form', variant: 'filled', size: 'md',
        loading: forkBusy, disabled: forkBusy || !forkEnabled || !forkBranch},
      '从上游同步到 Fork')
    } else {
      footer = null
    }

    return h(Modal, {
      className: 'fp-dialog gt-dialog github-pr-dialog',
      open, title, closeButton: true,
      onOpenChange: next => {
        if (!next && (loginPending || !closeBlocked)) closeDialog()
      },
      footer,
    }, body())
  }
}
