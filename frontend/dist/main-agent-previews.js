const previews = {
  commit: new Map(),
  accept: new Map(),
}
const listeners = new Set()
const empty = Object.freeze({
  generating: false,
  submitting: false,
  ready: false,
  open: false,
  attention: false,
  error: '',
  completedAt: 0,
})
let revision = 0

function previewMap(kind) {
  const map = previews[kind]
  if (!map) throw new Error(`Unknown preview kind: ${kind}`)
  return map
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
    open: false,
    attention: false,
    error: '',
    completedAt: 0,
  })
  return true
}

export function finishPreview(kind, agentId, patch, {open = false} = {}) {
  return write(kind, agentId, {
    ...getPreview(kind, agentId),
    ...patch,
    generating: false,
    submitting: false,
    ready: true,
    open: Boolean(open),
    attention: true,
    error: '',
    completedAt: Date.now(),
  })
}

export function failPreview(kind, agentId, error) {
  return write(kind, agentId, {
    ...getPreview(kind, agentId),
    generating: false,
    submitting: false,
    ready: false,
    open: false,
    attention: true,
    error: String(error || '生成失败'),
  })
}

export function updatePreview(kind, agentId, patch) {
  const current = getPreview(kind, agentId)
  const update = typeof patch === 'function' ? patch(current) : patch
  return write(kind, agentId, {...current, ...update})
}

export function startPreviewSubmit(kind, agentId) {
  const current = getPreview(kind, agentId)
  if (!current.ready || current.submitting) return false
  updatePreview(kind, agentId, {submitting: true})
  return true
}

export function failPreviewSubmit(kind, agentId, error) {
  updatePreview(kind, agentId, {
    submitting: false,
    error: String(error || '提交失败'),
  })
}

export function closePreview(kind, agentId) {
  const current = getPreview(kind, agentId)
  if (current.submitting || !current.open) return false
  updatePreview(kind, agentId, {open: false})
  return true
}

export function acknowledgePreview(kind, agentId) {
  if (!getPreview(kind, agentId).attention) return false
  updatePreview(kind, agentId, {attention: false})
  return true
}

export function clearPreview(kind, agentId) {
  if (!previewMap(kind).delete(agentId)) return false
  revision += 1
  for (const listener of listeners) listener()
  return true
}
