export const CLAIM_NOTICE_EVENT = 'fp-claim-notice'

function cleanText(value) {
  return String(value ?? '').trim()
}

export function createClaimNotice(detail = {}) {
  const phase = ['progress', 'success', 'error'].includes(detail.phase)
    ? detail.phase
    : 'progress'
  const tone = phase === 'error' ? 'error' : phase === 'success' ? 'success' : 'busy'
  return {
    itemId: cleanText(detail.itemId),
    phase,
    tone,
    title: cleanText(detail.title),
    message: cleanText(detail.message),
    elapsed: Math.max(0, Number(detail.elapsed) || 0),
    agentId: cleanText(detail.agentId),
    configured: detail.configured !== false,
  }
}

export function claimProgressMessage(title, progress) {
  const subject = cleanText(title) ? `正在领取「${cleanText(title)}」` : '正在领取需求'
  const stage = cleanText(progress)
  return stage ? `${subject} · ${stage}` : subject
}

export function claimSuccessMessage(saved = {}) {
  const title = cleanText(saved.title)
  const branch = cleanText(saved.branch)
  const subject = title ? `已领取「${title}」` : '需求已领取'
  const created = branch ? `，分支 ${branch} 已创建` : ''
  const agent = cleanText(saved.main_agent_id) ? '，主 Agent 会话已创建。' : '。'
  return `${subject}${created}${agent}`
}

export function claimFailureMessage(title, error) {
  const subject = cleanText(title) ? `领取「${cleanText(title)}」失败` : '领取需求失败'
  const reason = cleanText(error)
  return reason ? `${subject}：${reason}` : subject
}

export function emitClaimNotice(detail) {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function') return null
  const notice = createClaimNotice(detail)
  if (!notice.itemId || !notice.message) return null
  window.dispatchEvent(new CustomEvent(CLAIM_NOTICE_EVENT, {detail: notice}))
  return notice
}
