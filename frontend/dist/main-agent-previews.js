const previews = {
  commit: new Map(),
  accept: new Map(),
}
const listeners = new Set()
const eventListeners = new Set()
const labels = {
  commit: 'Commit',
  accept: 'PR',
}
const empty = Object.freeze({
  generating: false,
  submitting: false,
  ready: false,
  completed: false,
  open: false,
  attention: false,
  error: '',
  errorKind: '',
  completionNotice: '',
  completedAt: 0,
})
let revision = 0

function previewMap(kind) {
  const map = previews[kind]
  if (!map) throw new Error(`Unknown preview kind: ${kind}`)
  return map
}

function emit(kind, agentId, tone, message) {
  const event = {kind, agentId, tone, message}
  for (const listener of eventListeners) listener(event)
}

function write(kind, agentId, state) {
  previewMap(kind).set(agentId, state)
  revision += 1
  for (const listener of listeners) listener()
  return state
}

export function subscribePreviews(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function subscribePreviewEvents(listener) {
  eventListeners.add(listener)
  return () => eventListeners.delete(listener)
}

export function getPreviewRevision() {
  return revision
}

export function getPreview(kind, agentId) {
  return previewMap(kind).get(agentId) || empty
}

export function beginPreview(kind, agentId, initial = {}) {
  if (!agentId) return false
  const current = getPreview(kind, agentId)
  if (current.generating || current.submitting) return false
  write(kind, agentId, {
    ...current,
    ...initial,
    generating: true,
    submitting: false,
    ready: false,
    completed: false,
    open: false,
    attention: false,
    error: '',
    errorKind: '',
    completionNotice: '',
    completedAt: 0,
  })
  return true
}

export function finishPreview(kind, agentId, patch, {open = false} = {}) {
  const state = write(kind, agentId, {
    ...getPreview(kind, agentId),
    ...patch,
    generating: false,
    submitting: false,
    ready: true,
    completed: false,
    open: Boolean(open),
    attention: true,
    error: '',
    errorKind: '',
    completionNotice: '',
    completedAt: Date.now(),
  })
  emit(kind, agentId, 'success', `${labels[kind] || kind} 文案已生成，点击查看`)
  return state
}

export function failPreview(kind, agentId, error) {
  const message = String(error || '生成失败')
  const state = write(kind, agentId, {
    ...getPreview(kind, agentId),
    generating: false,
    submitting: false,
    ready: false,
    completed: false,
    open: false,
    attention: true,
    error: message,
    errorKind: 'generate',
    completionNotice: '',
  })
  emit(kind, agentId, 'error', `${labels[kind] || kind} 文案生成失败：${message}`)
  return state
}

export function updatePreview(kind, agentId, patch) {
  const current = getPreview(kind, agentId)
  const update = typeof patch === 'function' ? patch(current) : patch
  return write(kind, agentId, {...current, ...update})
}

export function startPreviewSubmit(kind, agentId) {
  const current = getPreview(kind, agentId)
  if (!current.ready || current.submitting || current.completed) return false
  updatePreview(kind, agentId, {
    submitting: true,
    open: false,
    attention: true,
    error: '',
    errorKind: '',
    completed: false,
    completionNotice: '',
    completedAt: 0,
  })
  return true
}

export function finishPreviewSubmit(kind, agentId, {notice = ''} = {}) {
  const message = String(notice || `${labels[kind] || kind} 已提交。`)
  const state = write(kind, agentId, {
    ...getPreview(kind, agentId),
    generating: false,
    submitting: false,
    ready: false,
    completed: true,
    open: false,
    attention: true,
    error: '',
    errorKind: '',
    completionNotice: message,
    completedAt: Date.now(),
  })
  emit(kind, agentId, 'success', message)
  return state
}

export function failPreviewSubmit(kind, agentId, error) {
  const message = String(error || '提交失败')
  const state = write(kind, agentId, {
    ...getPreview(kind, agentId),
    generating: false,
    submitting: false,
    completed: false,
    open: false,
    attention: true,
    error: message,
    errorKind: 'submit',
    completionNotice: '',
  })
  emit(kind, agentId, 'error', `${labels[kind] || kind} 提交失败：${message}`)
  return state
}

export function consumeCompletedPreviewNotices(agentId) {
  if (!agentId) return []
  const notices = []
  for (const kind of ['commit', 'accept']) {
    const current = getPreview(kind, agentId)
    if (!current.completed || !current.attention) continue
    notices.push({
      kind,
      notice: current.completionNotice || `${labels[kind] || kind} 已提交。`,
    })
    updatePreview(kind, agentId, {attention: false, completionNotice: ''})
  }
  return notices
}

export function closePreview(kind, agentId) {
  const current = getPreview(kind, agentId)
  if (!current.open) return false
  updatePreview(kind, agentId, {open: false})
  return true
}

export function acknowledgePreview(kind, agentId) {
  const current = getPreview(kind, agentId)
  if (!current.attention) return false
  updatePreview(kind, agentId, current.completed
    ? {attention: false, completionNotice: ''}
    : {attention: false})
  return true
}

export function clearPreview(kind, agentId) {
  if (!previewMap(kind).delete(agentId)) return false
  revision += 1
  for (const listener of listeners) listener()
  return true
}
