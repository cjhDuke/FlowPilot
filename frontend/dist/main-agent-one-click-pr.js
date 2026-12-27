import {
  beginPreview,
  closePreview,
  failPreview,
  failPreviewSubmit,
  finishPreviewSubmit,
  getPreview,
  startPreviewSubmit,
  updatePreview,
} from './main-agent-previews.js'

export const ONE_CLICK_PR_STORAGE_KEY = 'flowpilot:main-agent-one-click-pr:v1'
export const ONE_CLICK_PR_STEPS = Object.freeze([
  'commit-draft',
  'commit',
  'pr-draft',
  'pr-submit',
])
export const ONE_CLICK_PR_STEP_LABELS = Object.freeze({
  'commit-draft': '生成 Commit 文案',
  commit: '提交 Commit',
  'pr-draft': '生成 PR 文案',
  'pr-submit': '提交 PR',
})

const IDLE_STATE = Object.freeze({
  status: 'idle',
  step: '',
  commitSubmitted: false,
  completedThrough: '',
  error: '',
  commit: null,
  worktreePath: '',
  branch: '',
  updatedAt: 0,
})
const VALID_STATUSES = new Set(['idle', 'running', 'error', 'done'])
const VALID_STEPS = new Set(ONE_CLICK_PR_STEPS)
const activeRuns = new Map()
const EXPECTED_WORKTREE_HEADER = 'X-FlowPilot-Expected-Worktree'
const EXPECTED_BRANCH_HEADER = 'X-FlowPilot-Expected-Branch'

function defaultStorage() {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage
  } catch {
    return null
  }
}

function readStorage(storage, storageKey) {
  if (!storage || typeof storage.getItem !== 'function') return {}
  try {
    const parsed = JSON.parse(storage.getItem(storageKey) || '{}')
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {}
  } catch {
    return {}
  }
}

function normalizeCommit(commit) {
  if (!commit || typeof commit !== 'object') return null
  const short = String(commit.short || '').trim()
  const subject = String(commit.subject || '').trim()
  return short || subject ? Object.freeze({short, subject}) : null
}

function normalizeState(raw, {hydrate = false} = {}) {
  if (!raw || typeof raw !== 'object') return IDLE_STATE
  let status = VALID_STATUSES.has(raw.status) ? raw.status : 'idle'
  const step = VALID_STEPS.has(raw.step) ? raw.step : ''
  const commitSubmitted = Boolean(raw.commitSubmitted)
  let completedThrough = raw.completedThrough === 'pr'
    ? 'pr'
    : (raw.completedThrough === 'commit' || commitSubmitted ? 'commit' : '')
  let error = String(raw.error || '')
  const worktreePath = String(raw.worktreePath || '').trim()
  const branch = String(raw.branch || '').trim()
  const updatedAt = Number.isFinite(Number(raw.updatedAt)) ? Number(raw.updatedAt) : 0
  if (hydrate && status === 'running') {
    status = 'error'
    error = '页面刷新导致一键 PR 流程中断，请重试。'
    completedThrough = commitSubmitted ? 'commit' : ''
  }
  if (status === 'error') completedThrough = commitSubmitted ? 'commit' : ''
  if (status === 'done') completedThrough = 'pr'
  if (status === 'idle') return IDLE_STATE
  return Object.freeze({
    status,
    step,
    commitSubmitted,
    completedThrough,
    error: status === 'error' ? error : '',
    commit: normalizeCommit(raw.commit),
    worktreePath,
    branch,
    updatedAt,
  })
}

export function createOneClickPrStore(
  storage = defaultStorage(),
  storageKey = ONE_CLICK_PR_STORAGE_KEY,
) {
  const states = new Map()
  const listeners = new Set()
  let revision = 0

  function persist() {
    if (!storage || typeof storage.setItem !== 'function') return
    try {
      if (!states.size) {
        if (typeof storage.removeItem === 'function') storage.removeItem(storageKey)
        return
      }
      storage.setItem(storageKey, JSON.stringify(Object.fromEntries(states)))
    } catch {}
  }

  function notify() {
    revision += 1
    for (const listener of [...listeners]) listener()
  }

  const loaded = readStorage(storage, storageKey)
  let normalizedStoredState = false
  for (const [agentId, raw] of Object.entries(loaded)) {
    const state = normalizeState(raw, {hydrate: true})
    if (state !== IDLE_STATE) states.set(String(agentId), state)
    if (JSON.stringify(raw) !== JSON.stringify(state)) normalizedStoredState = true
  }
  if (normalizedStoredState) persist()

  function get(agentId) {
    return states.get(String(agentId || '')) || IDLE_STATE
  }

  function update(agentId, patch) {
    const id = String(agentId || '')
    if (!id) return IDLE_STATE
    const current = get(id)
    const value = typeof patch === 'function' ? patch(current) : patch
    const next = normalizeState({...current, ...(value || {})})
    if (next.status === 'idle') states.delete(id)
    else states.set(id, next)
    persist()
    notify()
    return next
  }

  function clear(agentId) {
    const id = String(agentId || '')
    if (!id || !states.delete(id)) return false
    persist()
    notify()
    return true
  }

  function subscribe(listener) {
    listeners.add(listener)
    return () => listeners.delete(listener)
  }

  return {
    get,
    update,
    clear,
    subscribe,
    getRevision: () => revision,
  }
}

const defaultStore = createOneClickPrStore()

export function getOneClickPrState(agentId) {
  return defaultStore.get(agentId)
}

export function subscribeOneClickPr(listener) {
  return defaultStore.subscribe(listener)
}

export function getOneClickPrRevision() {
  return defaultStore.getRevision()
}

export function clearOneClickPrState(agentId) {
  return defaultStore.clear(agentId)
}

export function isOneClickPrRunning(agentId) {
  return activeRuns.has(String(agentId || ''))
}

function normalizedPath(value) {
  return String(value || '').trim().replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
}

export function sameWorkspacePath(left, right) {
  const leftPath = normalizedPath(left)
  const rightPath = normalizedPath(right)
  return Boolean(leftPath && rightPath && leftPath === rightPath)
}

export function isMainWorktreeTarget(agent = {}) {
  const workspace = agent?.context_packet?.workspace || agent?.workspace || {}
  const repoRoot = agent?.repo_root || workspace.repo_root || agent?.repo || ''
  const worktreePath = agent?.worktree_path || workspace.worktree_path || agent?.worktree || ''
  return sameWorkspacePath(repoRoot, worktreePath)
}

export function oneClickPrStepNumber(step) {
  const index = ONE_CLICK_PR_STEPS.indexOf(step)
  return index < 0 ? 0 : index + 1
}

export function oneClickPrStepLabel(step) {
  return ONE_CLICK_PR_STEP_LABELS[step] || ''
}

export function oneClickPrCompletedLabel(state) {
  if (state?.status === 'done' || state?.completedThrough === 'pr') return 'PR 提交'
  if (state?.commitSubmitted || state?.completedThrough === 'commit') return 'Commit'
  return 'Commit 之前'
}

export function oneClickPrRetryLabel(state) {
  return state?.commitSubmitted
    ? '重试（跳过 Commit，继续 PR）'
    : '重试（从 Commit 开始）'
}

export function oneClickPrProgressLabel(state) {
  if (!state || state.status === 'idle') return ''
  if (state.status === 'running') {
    const number = oneClickPrStepNumber(state.step)
    const label = oneClickPrStepLabel(state.step)
    return number && label ? `一键 PR ${number}/4 · ${label}` : '一键 PR 进行中'
  }
  if (state.status === 'error') {
    return `已完成到：${oneClickPrCompletedLabel(state)}；失败原因：${state.error || '未知错误'}`
  }
  return '已完成到：PR 提交。'
}

function errorMessage(error) {
  return String(error?.message || error || '未知错误')
}

function flowError(step, error) {
  const value = error instanceof Error ? error : new Error(errorMessage(error))
  if (!value.step) value.step = step
  return value
}

function bindRequestToWorkspace(request, worktreePath = '', branch = '') {
  const expected = {}
  const normalizedWorktree = String(worktreePath || '').trim()
  const normalizedBranch = String(branch || '').trim()
  if (normalizedWorktree) {
    expected[EXPECTED_WORKTREE_HEADER] = encodeURIComponent(normalizedWorktree)
  }
  if (normalizedBranch) {
    expected[EXPECTED_BRANCH_HEADER] = encodeURIComponent(normalizedBranch)
  }
  if (!Object.keys(expected).length) return request
  return (path, options = {}) => {
    const existing = options.headers
    const headers = existing && typeof existing.entries === 'function'
      ? {...Object.fromEntries(existing.entries()), ...expected}
      : {...(existing || {}), ...expected}
    return request(path, {...options, headers})
  }
}

function markPreviewReady(kind, agentId, patch) {
  return updatePreview(kind, agentId, {
    ...patch,
    generating: false,
    submitting: false,
    ready: true,
    completed: false,
    open: false,
    attention: false,
    error: '',
    errorKind: '',
    completionNotice: '',
    completedAt: Date.now(),
  })
}

function markPreviewCompleted(kind, agentId) {
  return updatePreview(kind, agentId, {
    generating: false,
    submitting: false,
    ready: false,
    completed: true,
    open: false,
    attention: false,
    error: '',
    errorKind: '',
    completionNotice: '',
    completedAt: Date.now(),
  })
}

async function generateCommitDraft({
  agentId,
  request,
  mainWorktree,
  confirmMainWorktree,
}) {
  if (!beginPreview('commit', agentId)) {
    throw flowError('commit-draft', '已有 Commit 操作正在执行，请等待完成后再重试。')
  }
  try {
    const data = await request(`/main-agents/${encodeURIComponent(agentId)}/commit-preview`)
    const title = String(data?.title || '').trim()
    if (!title) throw new Error('Commit 文案为空，无法继续。')
    const isMainWorktree = Boolean(data?.main_worktree ?? mainWorktree)
    if (isMainWorktree && !confirmMainWorktree) {
      updatePreview('commit', agentId, {mainWorktree: true})
      throw new Error('当前为仓库主工作树，需要先确认提交全部未提交改动。')
    }
    const body = String(data?.body || '')
    markPreviewReady('commit', agentId, {
      form: {title, body},
      generatedBy: String(data?.generated_by || ''),
      mainWorktree: isMainWorktree,
      confirmed: !isMainWorktree || Boolean(confirmMainWorktree),
    })
    return {title, body, mainWorktree: isMainWorktree}
  } catch (error) {
    const message = errorMessage(error)
    failPreview('commit', agentId, message)
    throw flowError('commit-draft', error)
  }
}

async function submitCommitStep({
  agentId,
  request,
  draft,
  mainWorktree,
  confirmMainWorktree,
}) {
  if (!startPreviewSubmit('commit', agentId)) {
    throw flowError('commit', 'Commit 预览已失效，请重试。')
  }
  try {
    const data = await request(`/main-agents/${encodeURIComponent(agentId)}/commit`, {
      method: 'POST',
      body: JSON.stringify({
        title: draft.title,
        body: draft.body,
        confirm_main_worktree: Boolean(mainWorktree && confirmMainWorktree),
      }),
    })
    markPreviewCompleted('commit', agentId)
    return data
  } catch (error) {
    const message = errorMessage(error)
    failPreviewSubmit('commit', agentId, message)
    throw flowError('commit', error)
  }
}

async function generatePrDraft({agentId, request, branch}) {
  if (!beginPreview('accept', agentId)) {
    throw flowError('pr-draft', '已有 PR 操作正在执行，请等待完成后再重试。')
  }
  try {
    const data = await request(`/main-agents/${encodeURIComponent(agentId)}/acceptance-preview`)
    const prTitle = String(data?.pr_title || '').trim()
    if (!prTitle) throw new Error('PR 标题为空，无法继续。')
    const form = {
      pr_title: prTitle,
      pr_body: String(data?.pr_body || ''),
      pr_head: String(data?.pr_head || branch || ''),
      pr_base: String(data?.pr_base || 'main'),
    }
    markPreviewReady('accept', agentId, {preview: data || {}, form})
    return {data: data || {}, form}
  } catch (error) {
    const message = errorMessage(error)
    failPreview('accept', agentId, message)
    throw flowError('pr-draft', error)
  }
}

async function submitPrStep({agentId, request, form}) {
  if (!startPreviewSubmit('accept', agentId)) {
    throw flowError('pr-submit', 'PR 预览已失效，请重试。')
  }
  try {
    await request(`/main-agents/${encodeURIComponent(agentId)}/accept`, {
      method: 'POST',
      body: JSON.stringify({...form, create_pr: true}),
    })
  } catch (error) {
    const message = errorMessage(error)
    failPreviewSubmit('accept', agentId, message)
    throw flowError('pr-submit', error)
  }
}

function commitSummary(result) {
  const source = result?.commit && typeof result.commit === 'object' ? result.commit : result
  return normalizeCommit({
    short: source?.short || '',
    subject: source?.subject || '',
  })
}

function successNotice(commit, prDraft) {
  const commitText = commit?.short ? `Commit ${commit.short} 已提交，` : ''
  const prText = prDraft?.matched && prDraft?.pr_number
    ? `PR #${prDraft.pr_number} 已更新`
    : 'PR 已创建或更新'
  return `一键 PR 已完成：${commitText}${prText}。`
}

async function executeOneClickPr(options, resumeFromCommit) {
  const {
    agentId,
    request,
    branch = '',
    worktreePath = '',
    refresh,
    store,
  } = options
  const boundRequest = bindRequestToWorkspace(request, worktreePath, branch)
  let commit = resumeFromCommit ? store.get(agentId).commit : null
  try {
    if (!resumeFromCommit) {
      const commitDraft = await generateCommitDraft({...options, request: boundRequest})
      store.update(agentId, {
        step: 'commit',
        completedThrough: '',
        updatedAt: Date.now(),
      })
      const committed = await submitCommitStep({
        ...options,
        request: boundRequest,
        draft: commitDraft,
        mainWorktree: commitDraft.mainWorktree,
      })
      commit = commitSummary(committed)
      store.update(agentId, {
        step: 'commit',
        commitSubmitted: true,
        completedThrough: 'commit',
        commit,
        error: '',
        updatedAt: Date.now(),
      })
    }

    store.update(agentId, {
      step: 'pr-draft',
      commitSubmitted: true,
      completedThrough: 'commit',
      error: '',
      updatedAt: Date.now(),
    })
    const prDraft = await generatePrDraft({agentId, request: boundRequest, branch})
    store.update(agentId, {step: 'pr-submit', updatedAt: Date.now()})
    await submitPrStep({agentId, request: boundRequest, form: prDraft.form})

    const notice = successNotice(commit, prDraft.data)
    store.update(agentId, {
      status: 'done',
      step: 'pr-submit',
      commitSubmitted: true,
      completedThrough: 'pr',
      commit,
      error: '',
      updatedAt: Date.now(),
    })
    finishPreviewSubmit('accept', agentId, {notice})
    if (typeof refresh === 'function') {
      try {
        await refresh(agentId)
      } catch {}
    }
    return {ok: true, state: store.get(agentId), notice}
  } catch (error) {
    const current = store.get(agentId)
    const step = error?.step || current.step || 'commit-draft'
    const message = errorMessage(error)
    const commitSubmitted = Boolean(current.commitSubmitted)
    const state = store.update(agentId, {
      status: 'error',
      step,
      commitSubmitted,
      completedThrough: commitSubmitted ? 'commit' : '',
      error: message,
      updatedAt: Date.now(),
    })
    return {ok: false, state, error: message, step}
  }
}

export function startOneClickPr(options = {}) {
  const agentId = String(options.agentId || '')
  const store = options.store || defaultStore
  if (!agentId || typeof options.request !== 'function') {
    return Promise.resolve({ok: false, error: '缺少主 Agent 会话或请求函数。'})
  }
  const active = activeRuns.get(agentId)
  if (active) return active
  const previewStateBusy = ['commit', 'accept'].some(kind => {
    const state = getPreview(kind, agentId)
    return state.generating || state.submitting
  })
  if (previewStateBusy) {
    return Promise.resolve({
      ok: false,
      error: '已有 Commit 或 PR 操作正在执行，请等待完成后再试。',
      state: store.get(agentId),
    })
  }
  for (const kind of ['commit', 'accept']) {
    if (getPreview(kind, agentId).open) closePreview(kind, agentId)
  }

  const previous = store.get(agentId)
  const requestedWorktree = String(options.worktreePath || '').trim()
  const requestedBranch = String(options.branch || '').trim()
  const bindingChanged = previous.status !== 'idle' && (
    (previous.worktreePath && requestedWorktree
      && !sameWorkspacePath(previous.worktreePath, requestedWorktree))
    || (previous.branch && requestedBranch && previous.branch !== requestedBranch)
  )
  if (bindingChanged) {
    const error = 'Worktree 或分支绑定已变化，请关闭旧的一键 PR 进度后重新开始。'
    const state = store.update(agentId, {
      error,
      updatedAt: Date.now(),
    })
    return Promise.resolve({ok: false, error, state, step: previous.step})
  }
  const lockedWorktree = previous.worktreePath || requestedWorktree
  const lockedBranch = previous.branch || requestedBranch
  const resumeFromCommit = previous.status === 'error' && previous.commitSubmitted
  store.update(agentId, {
    status: 'running',
    step: resumeFromCommit ? 'pr-draft' : 'commit-draft',
    commitSubmitted: resumeFromCommit,
    completedThrough: resumeFromCommit ? 'commit' : '',
    commit: resumeFromCommit ? previous.commit : null,
    worktreePath: lockedWorktree,
    branch: lockedBranch,
    error: '',
    updatedAt: Date.now(),
  })

  const run = executeOneClickPr({...options, agentId, store}, resumeFromCommit)
    .finally(() => {
      if (activeRuns.get(agentId) === run) activeRuns.delete(agentId)
    })
  activeRuns.set(agentId, run)
  return run
}
