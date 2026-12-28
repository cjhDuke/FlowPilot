const NOTICE_PREFIX = 'flowpilot.git.worktreeDeleteNotices:'
const NOTICE_EVENT = 'flowpilot:worktree-delete-notices'
const MAX_RESOLVED_NOTICES = 240
const stateByStorage = new WeakMap()
const fallbackState = {memory: new Map(), degraded: new Set()}

function normalizeRepo(repo) {
  const value = String(repo || '').trim().replace(/\\/g, '/')
  return value ? value.toLowerCase() : '__current__'
}

function defaultStorage() {
  try {
    return globalThis.localStorage || null
  } catch {
    return null
  }
}

function text(value) {
  return typeof value === 'string' ? value.trim() : ''
}

function normalizeItem(value) {
  const jobId = text(value?.job_id || value?.jobId)
  if (!jobId) return null
  const status = value?.status === 'resolved' ? 'resolved' : 'pending'
  return {
    job_id: jobId,
    repo: text(value?.repo),
    path: text(value?.path),
    branch: text(value?.branch).replace(/^refs\/heads\//, ''),
    status,
    resolution: status === 'resolved' ? text(value?.resolution) : '',
    created_at: text(value?.created_at),
    finished_at: text(value?.finished_at),
    resolved_at: status === 'resolved' ? text(value?.resolved_at) : '',
  }
}

function cleanItems(items) {
  const seen = new Set()
  const pending = []
  const resolved = []
  for (const raw of Array.isArray(items) ? items : []) {
    const item = normalizeItem(raw)
    if (!item || seen.has(item.job_id)) continue
    seen.add(item.job_id)
    if (item.status === 'pending') pending.push(item)
    else resolved.push(item)
  }
  return [...pending, ...resolved.slice(0, MAX_RESOLVED_NOTICES)]
}

function stateFor(storage) {
  if (!storage || (typeof storage !== 'object' && typeof storage !== 'function')) {
    return fallbackState
  }
  let state = stateByStorage.get(storage)
  if (!state) {
    state = {memory: new Map(), degraded: new Set()}
    stateByStorage.set(storage, state)
  }
  return state
}

function announce(repo) {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function'
      || typeof window.CustomEvent !== 'function') return
  try {
    window.dispatchEvent(new window.CustomEvent(NOTICE_EVENT, {
      detail: {key: worktreeDeleteNoticeKey(repo)},
    }))
  } catch {
    // A same-window listener must not break persistence.
  }
}

function persist(repo, items, storage) {
  const key = worktreeDeleteNoticeKey(repo)
  const clean = cleanItems(items)
  const target = storage === undefined ? defaultStorage() : storage
  const state = stateFor(target)
  state.memory.set(key, clean)
  if (!target) return clean
  try {
    target.setItem(key, JSON.stringify({version: 1, items: clean}))
    state.degraded.delete(key)
  } catch {
    state.degraded.add(key)
  }
  announce(repo)
  return clean
}

export function worktreeDeleteNoticeKey(repo = '') {
  return NOTICE_PREFIX + normalizeRepo(repo)
}

export function readWorktreeDeleteNotices(repo = '', storage) {
  const target = storage === undefined ? defaultStorage() : storage
  const key = worktreeDeleteNoticeKey(repo)
  const state = stateFor(target)
  const fromMemory = () => (state.memory.get(key) || []).map(item => ({...item}))
  if (target) {
    try {
      const raw = target.getItem(key)
      if (!raw) {
        if (state.degraded.has(key)) return fromMemory()
        state.memory.delete(key)
        return []
      }
      const parsed = JSON.parse(raw)
      const items = Array.isArray(parsed) ? parsed : parsed?.items
      if (Array.isArray(items)) {
        if (state.degraded.has(key)) return fromMemory()
        const clean = cleanItems(items)
        state.memory.set(key, clean)
        return clean
      }
    } catch {
      // Fall back to memory when storage contains invalid data or is unavailable.
    }
  }
  return fromMemory()
}

export function rememberWorktreeDeleteNotices(repo, jobs, storage) {
  const source = Array.isArray(jobs) ? jobs : [jobs]
  const current = readWorktreeDeleteNotices(repo, storage)
  const existing = new Set(current.map(item => item.job_id))
  const added = []
  for (const job of source) {
    if (!job || (job.status && job.status !== 'succeeded')) continue
    const item = normalizeItem({
      job_id: job.job_id || job.jobId,
      repo: job.repo || repo,
      path: job.path || job.worktree_path || job.worktreePath,
      branch: job.branch,
      status: 'pending',
      created_at: job.created_at || job.createdAt,
      finished_at: job.finished_at || job.finishedAt || job.updated_at || job.updatedAt,
    })
    if (!item || existing.has(item.job_id)) continue
    existing.add(item.job_id)
    added.push(item)
  }
  if (!added.length) return {items: current, changed: false}
  return {
    items: persist(repo, [...added, ...current], storage),
    changed: true,
  }
}

export function rememberWorktreeDeleteNotice(repo, job, storage) {
  return rememberWorktreeDeleteNotices(repo, [job], storage)
}

// Transient messages are already handled when shown. Keep only their IDs in
// the resolved history so reloading the tree cannot reopen them as successes.
export function rememberDeleteFeedback(repo, job, storage) {
  if (job?.status !== 'failed' && job?.status !== 'cancelled') return false
  const jobId = text(job.job_id)
  if (!jobId) return false
  const current = readWorktreeDeleteNotices(repo, storage)
  if (current.some(item => item.job_id === jobId)) return false
  persist(repo, [{
    job_id: jobId, status: 'resolved', resolution: job.status,
    resolved_at: new Date().toISOString(),
  }, ...current], storage)
  return true
}

export function resolveWorktreeDeleteNotices(repo, jobIds, resolution = 'dismiss', storage) {
  const ids = new Set((Array.isArray(jobIds) ? jobIds : [jobIds]).map(text).filter(Boolean))
  const current = readWorktreeDeleteNotices(repo, storage)
  if (!ids.size) return {items: current, changed: false}
  let changed = false
  const resolvedAt = new Date().toISOString()
  const items = current.map(item => {
    if (item.status !== 'pending' || !ids.has(item.job_id)) return item
    changed = true
    return {
      ...item,
      status: 'resolved',
      resolution: text(resolution) || 'dismiss',
      resolved_at: resolvedAt,
    }
  })
  if (!changed) return {items: current, changed: false}
  return {items: persist(repo, items, storage), changed: true}
}

export function pendingWorktreeDeleteNotices(items = []) {
  return (Array.isArray(items) ? items : [])
    .filter(item => item?.status === 'pending')
    .map(item => ({...item}))
}

export function worktreeDeleteNoticeSummary(items = []) {
  const pending = pendingWorktreeDeleteNotices(items)
  if (!pending.length) return ''
  if (pending.length > 1) {
    return `已清除 ${pending.length} 个工作树；分支、提交和会话记录仍保留。`
  }
  const item = pending[0]
  const target = item.path ? `：${item.path}` : ''
  return item.branch
    ? `工作树已清除${target}；分支 ${item.branch} 和提交仍保留。`
    : `工作树已清除${target}；已移除工作树登记。`
}

export function subscribeWorktreeDeleteNotices(repo = '', listener, browser = globalThis) {
  if (typeof listener !== 'function' || !browser
      || typeof browser.addEventListener !== 'function') {
    return () => {}
  }
  const key = worktreeDeleteNoticeKey(repo)
  const notify = () => listener(readWorktreeDeleteNotices(repo))
  const onStorage = event => {
    if (event?.key === key || event?.key === null) {
      notify()
    }
  }
  const onLocalChange = event => {
    if (event?.detail?.key === key) notify()
  }
  browser.addEventListener('storage', onStorage)
  browser.addEventListener(NOTICE_EVENT, onLocalChange)
  return () => {
    browser.removeEventListener('storage', onStorage)
    browser.removeEventListener(NOTICE_EVENT, onLocalChange)
  }
}
