import {COLUMNS, PRIORITIES} from './kanban-model.js'

const NEW_REQUIREMENT_DRAFT_PREFIX = 'flowpilot.kanban.newRequirementDraft:'
const NEW_REQUIREMENT_DRAFT_VERSION = 1
const DRAFT_STATUSES = new Set(COLUMNS.map(item => item.id))
const DRAFT_PRIORITIES = new Set(PRIORITIES.map(item => item.value))

function browserStorage() {
  try {
    return globalThis.localStorage || null
  } catch {
    return null
  }
}

function resolveStorage(storage) {
  return storage === undefined ? browserStorage() : storage
}

function textField(value, limit) {
  return typeof value === 'string' ? value.slice(0, limit) : ''
}

export function newRequirementDraftKey(boardCacheKey) {
  const scope = String(boardCacheKey || '').trim()
  return scope ? NEW_REQUIREMENT_DRAFT_PREFIX + encodeURIComponent(scope) : ''
}

export function normalizeNewRequirementDraft(form, fallbackStatus = 'backlog') {
  const status = DRAFT_STATUSES.has(form?.status)
    ? form.status
    : DRAFT_STATUSES.has(fallbackStatus) ? fallbackStatus : 'backlog'
  const priority = DRAFT_PRIORITIES.has(form?.priority) ? form.priority : 'medium'
  return {
    title: textField(form?.title, 200),
    detail: textField(form?.detail, 5000),
    status,
    priority,
    assignee: textField(form?.assignee, 80),
    tags: textField(form?.tags, 300),
    attachments: [],
  }
}

export function hasNewRequirementDraft(form) {
  const normalized = normalizeNewRequirementDraft(form)
  return Boolean(
    normalized.title.trim()
    || normalized.detail.trim()
    || normalized.assignee.trim()
    || normalized.tags.trim()
  )
}

function readDraftRecord(key, storage) {
  try {
    const record = JSON.parse(storage.getItem(key) || 'null')
    if (!record || record.version !== NEW_REQUIREMENT_DRAFT_VERSION
      || !record.form || typeof record.form !== 'object') {
      return null
    }
    return record
  } catch {
    return null
  }
}

export function readNewRequirementDraft(boardCacheKey, storage) {
  const key = newRequirementDraftKey(boardCacheKey)
  const target = resolveStorage(storage)
  if (!key || !target) return null
  const record = readDraftRecord(key, target)
  if (!record) return null
  const form = normalizeNewRequirementDraft(record.form)
  if (!hasNewRequirementDraft(form)) return null
  const savedAt = Number(record.savedAt)
  return {form, savedAt: Number.isFinite(savedAt) ? savedAt : 0}
}

export function writeNewRequirementDraft(boardCacheKey, form, storage) {
  const key = newRequirementDraftKey(boardCacheKey)
  const target = resolveStorage(storage)
  if (!key || !target) return ''
  const normalized = normalizeNewRequirementDraft(form)
  const snapshot = JSON.stringify(normalized)
  try {
    if (!hasNewRequirementDraft(normalized)) {
      target.removeItem(key)
      return ''
    }
    target.setItem(key, JSON.stringify({
      version: NEW_REQUIREMENT_DRAFT_VERSION,
      savedAt: Date.now(),
      form: normalized,
    }))
    return snapshot
  } catch {
    return ''
  }
}

export function clearNewRequirementDraft(boardCacheKey, storage) {
  const key = newRequirementDraftKey(boardCacheKey)
  const target = resolveStorage(storage)
  if (!key || !target) return false
  try {
    target.removeItem(key)
    return true
  } catch {
    return false
  }
}

export function clearNewRequirementDraftIfMatching(boardCacheKey, snapshot, storage) {
  const key = newRequirementDraftKey(boardCacheKey)
  const target = resolveStorage(storage)
  if (!key || !target || !snapshot) return false
  const record = readDraftRecord(key, target)
  if (!record) return false
  const current = JSON.stringify(normalizeNewRequirementDraft(record.form))
  if (current !== snapshot) return false
  try {
    target.removeItem(key)
    return true
  } catch {
    return false
  }
}
