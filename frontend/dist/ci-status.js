export const CI_STATE = {
  success: {label: 'CI 通过', short: 'CI 通过', tone: 'ok'},
  failure: {label: 'CI 未通过', short: 'CI 失败', tone: 'bad'},
  pending: {label: 'CI 进行中', short: 'CI 中', tone: 'wait'},
  unknown: {label: 'CI 状态未知', short: 'CI 未知', tone: 'neutral'},
  none: {label: '未收到 CI 状态', short: '无 CI', tone: 'neutral'},
}

const CHECK_STATES = new Set([
  'success', 'failure', 'pending', 'skipped', 'neutral', 'unknown',
])
const FAILED_CONCLUSIONS = new Set([
  'failure', 'timed_out', 'cancelled', 'action_required',
  'startup_failure', 'stale',
])
const CHECK_LABELS = {
  success: '通过',
  failure: '未通过',
  pending: '进行中',
  skipped: '已跳过',
  neutral: '中性',
  unknown: '状态未知',
}

export function ciState(checks) {
  const value = typeof checks === 'string' ? checks : checks?.state
  return CI_STATE[value] ? value : 'unknown'
}

export function ciMeta(value) {
  return CI_STATE[ciState(value)]
}

export function ciTone(value) {
  const state = ciState(value)
  if (state === 'success') return 'ok'
  if (state === 'failure') return 'bad'
  if (state === 'pending') return 'wait'
  return 'neutral'
}

export function checkRunState(run) {
  if (!run) return 'unknown'
  const normalized = String(run.state || '').toLowerCase()
  if (CHECK_STATES.has(normalized)) return normalized
  const status = String(run.status || '').toLowerCase()
  const conclusion = String(run.conclusion || '').toLowerCase()
  if (status && status !== 'completed') return 'pending'
  if (FAILED_CONCLUSIONS.has(conclusion)) return 'failure'
  if (conclusion === 'success') return 'success'
  if (conclusion === 'skipped') return 'skipped'
  if (conclusion === 'neutral') return 'neutral'
  return 'unknown'
}

export function statusContextState(item) {
  const value = String(item?.state || '').toLowerCase()
  if (value === 'success') return 'success'
  if (value === 'failure' || value === 'error') return 'failure'
  if (value === 'pending') return 'pending'
  return 'unknown'
}

export function checkStateLabel(value) {
  return CHECK_LABELS[ciState(value)] || CHECK_LABELS.unknown
}

export function checkDetailLabel(run) {
  return CHECK_LABELS[checkRunState(run)] || CHECK_LABELS.unknown
}

export function statusDetailLabel(item) {
  return CHECK_LABELS[statusContextState(item)] || CHECK_LABELS.unknown
}

export function ciSummary(checks) {
  const summary = {
    total: 0, success: 0, failure: 0, pending: 0,
    skipped: 0, neutral: 0, unknown: 0,
  }
  const source = checks?.summary
  if (source && typeof source === 'object') {
    for (const key of ['success', 'failure', 'pending', 'skipped', 'neutral', 'unknown']) {
      const count = Number(source[key])
      summary[key] = Number.isFinite(count) && count > 0 ? Math.floor(count) : 0
    }
    const total = Number(source.total)
    summary.total = Number.isFinite(total) && total >= 0
      ? Math.floor(total)
      : summary.success + summary.failure + summary.pending
        + summary.skipped + summary.neutral + summary.unknown
    return summary
  }
  if (!checks || typeof checks !== 'object') return summary
  for (const run of checks.runs || []) {
    summary[checkRunState(run)] += 1
    summary.total += 1
  }
  for (const item of checks.statuses || []) {
    summary[statusContextState(item)] += 1
    summary.total += 1
  }
  return summary
}

export function ciSummaryText(checks) {
  const summary = ciSummary(checks)
  if (!summary.total) return ''
  const parts = []
  if (summary.success) parts.push(`${summary.success} 通过`)
  if (summary.failure) parts.push(`${summary.failure} 未通过`)
  if (summary.pending) parts.push(`${summary.pending} 进行中`)
  if (summary.skipped) parts.push(`${summary.skipped} 跳过`)
  if (summary.neutral) parts.push(`${summary.neutral} 中性`)
  if (summary.unknown) parts.push(`${summary.unknown} 未知`)
  return `${summary.total} 项检查${parts.length ? ' · ' + parts.join(' · ') : ''}`
}

export function checkDurationText(startedAt, completedAt) {
  const start = Date.parse(startedAt || '')
  const end = Date.parse(completedAt || '')
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return ''
  const seconds = Math.round((end - start) / 1000)
  if (seconds < 60) return `${seconds} 秒`
  const minutes = Math.floor(seconds / 60)
  const rest = seconds % 60
  return rest ? `${minutes} 分 ${rest} 秒` : `${minutes} 分钟`
}
