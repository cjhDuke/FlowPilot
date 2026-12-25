export const COLUMNS = [
  { id: 'backlog', label: '待办', hint: '待评估与排期' },
  { id: 'doing', label: '开发中', hint: '正在实现' },
  { id: 'ready', label: '待合并', hint: '等待检查与合入' },
  { id: 'done', label: '已完成', hint: '已交付' },
]
export const PENDING_REVIEW_STATUS = 'pending_review'

export const PRIORITIES = [
  { value: 'high', label: '高' },
  { value: 'medium', label: '中' },
  { value: 'low', label: '低' },
]

export const PRIORITY_LABELS = Object.fromEntries(PRIORITIES.map(item => [item.value, item.label]))
export const STATUS_LABELS = Object.fromEntries(COLUMNS.map(item => [item.id, item.label]))
const STATUS_ORDER = Object.fromEntries(COLUMNS.map((item, index) => [item.id, index]))

export function kanbanPrDetails(card) {
  const number = card.pr_number ?? card.pr_url?.match(/\/pull\/(\d+)(?:[/?#]|$)/)?.[1]
  return {
    heading: number ? `PR #${number}` : 'PR 详情（暂无编号）',
    title: card.pr_title?.trim() || '暂无 PR 标题',
    body: card.pr_body?.trim() ? card.pr_body : '暂无 PR 说明',
  }
}

export function githubAutoSyncWarning(status) {
  const error = String(status?.last_error || '').trim()
  if (!error) return ''
  const seconds = Math.max(1, Math.round(Number(status?.interval_seconds) || 30))
  return `每 ${seconds} 秒自动同步未成功：${error}。当前看板可能不是最新数据，恢复后会自动重试。`
}

export function sortCards(cards) {
  return [...cards].sort((left, right) =>
    (STATUS_ORDER[left.status] ?? 9) - (STATUS_ORDER[right.status] ?? 9)
    || Number(left.position) - Number(right.position)
    || String(left.created).localeCompare(String(right.created))
    || String(left.id).localeCompare(String(right.id)))
}

export function pendingReviewCards(cards = []) {
  return (Array.isArray(cards) ? cards : [])
    .filter(card => card?.status === PENDING_REVIEW_STATUS)
    .sort((left, right) =>
      Number(left.position) - Number(right.position)
      || String(right.updated || '').localeCompare(String(left.updated || ''))
      || String(left.id).localeCompare(String(right.id)))
}

export function boardCards(cards = []) {
  return (Array.isArray(cards) ? cards : [])
    .filter(card => card?.status !== PENDING_REVIEW_STATUS && STATUS_ORDER[card?.status] !== undefined)
}

export function visibleCards(cards, query = '') {
  const needle = query.trim().toLocaleLowerCase()
  if (!needle) return cards
  return cards.filter(card => [
    card.title, card.detail, card.assignee, ...(card.tags || []),
  ].join(' ').toLocaleLowerCase().includes(needle))
}

export function kanbanCacheKey(repo, source = 'local', remote = 'upstream') {
  const path = String(repo || '').trim()
  if (!path) return ''
  const github = source === 'github'
  return JSON.stringify([path, github ? 'github' : 'local', github ? String(remote || 'upstream') : ''])
}

export function parseTags(value = '') {
  return [...new Set(String(value).split(/[,，]/).map(tag => tag.trim()).filter(Boolean))].slice(0, 10)
}

export function decompositionAgentOptions(profiles = []) {
  return (Array.isArray(profiles) ? profiles : [])
    .filter(profile => profile?.key && String(profile.model || '').trim())
    .map(profile => ({
      value: profile.id,
      label: `${profile.name || '未命名供应商'} · ${String(profile.model).trim()}`,
    }))
}

export function claimBranchName(id) {
  const prefix = String(id || '').slice(0, 8)
  return prefix ? `requirement/${prefix}` : 'requirement/…'
}

export function agentConnection(profile) {
  return {
    protocol: profile.protocol,
    base_url: String(profile.base_url || '').trim().replace(/\/+$/, ''),
    model: String(profile.model || '').trim(),
  }
}

export function suggestedWorktreePath(repository, name) {
  const folder = String(name || '').trim()
  if (!folder) return ''
  const repo = String(repository || '').trim().replace(/[\\/]+$/, '')
  const slash = Math.max(repo.lastIndexOf('\\'), repo.lastIndexOf('/'))
  if (!repo || slash < 0) return folder
  const separator = repo[slash] === '\\' ? '\\' : '/'
  return repo.slice(0, slash) + separator + folder
}

export function decompositionPayload(form, profile) {
  return {
    title: String(form.title || '').trim(),
    detail: String(form.detail || '').trim(),
    priority: form.priority || 'medium',
    assignee: String(form.assignee || '').trim(),
    tags: parseTags(form.tags),
    connection: agentConnection(profile),
  }
}

export function nextPosition(cards, status, beforeId = null, movingId = null) {
  const column = sortCards(cards).filter(card => card.status === status && card.id !== movingId)
  if (!beforeId) return column.length ? Number(column.at(-1).position) + 1000 : 1000
  const index = column.findIndex(card => card.id === beforeId)
  if (index < 0) return column.length ? Number(column.at(-1).position) + 1000 : 1000
  if (index === 0) return Number(column[0].position) - 1000
  return (Number(column[index - 1].position) + Number(column[index].position)) / 2
}

export function moveCard(cards, id, status, beforeId = null) {
  const card = cards.find(item => item.id === id)
  if (!card) return { cards, patch: null }
  const position = nextPosition(cards, status, beforeId, id)
  return {
    cards: sortCards(cards.map(item => item.id === id ? { ...item, status, position } : item)),
    patch: { status, position },
  }
}
