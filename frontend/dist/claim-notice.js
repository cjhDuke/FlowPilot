export const CLAIM_NOTICE_EVENT = 'fp-claim-notice'

function cleanText(value) {
  return String(value ?? '').trim()
}

export function createClaimNotice(detail = {}) {
  const kind = detail.kind === 'create' ? 'create' : 'claim'
  const phase = ['progress', 'success', 'error'].includes(detail.phase)
    ? detail.phase
    : 'progress'
  const tone = phase === 'error' ? 'error' : phase === 'success' ? 'success' : 'busy'
  return {
    kind,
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

export function createProgressMessage(title, progress) {
  const subject = cleanText(title) ? `正在创建「${cleanText(title)}」` : '正在创建需求'
  const stage = cleanText(progress)
  return stage ? `${subject} · ${stage}` : subject
}

export function createSuccessMessage(saved = {}, options = {}) {
  const title = cleanText(saved.title)
  const subject = title ? `已创建「${title}」` : '需求已创建'
  const attachments = Array.isArray(saved.attachments) ? saved.attachments.length : 0
  const note = cleanText(options.note).replace(/[。.]+$/, '')
  const parts = [subject]
  if (attachments > 0) parts.push(`已上传 ${attachments} 个附件`)
  if (note) parts.push(note)
  return `${parts.join('，')}。`
}

export function createFailureMessage(title, error) {
  const subject = cleanText(title) ? `创建「${cleanText(title)}」失败` : '创建需求失败'
  const reason = cleanText(error)
  return reason ? `${subject}：${reason}` : subject
}

export function startCreateNoticeProgress(detail = {}, options = {}) {
  const emit = typeof options.emit === 'function' ? options.emit : emitClaimNotice
  const intervalMs = Math.max(1, Number(options.intervalMs) || 1000)
  const now = typeof options.now === 'function' ? options.now : () => Date.now()
  const itemId = cleanText(detail.itemId)
  const title = cleanText(detail.title)
  const stage = cleanText(detail.progress)
  const startedAt = now()
  let stopped = false
  let lastReported = -1
  const currentElapsed = () => Math.max(0, Math.floor((now() - startedAt) / 1000))
  const publish = () => {
    if (stopped) return null
    const elapsed = currentElapsed()
    if (elapsed === lastReported) return null
    lastReported = elapsed
    const notice = createClaimNotice({
      kind: 'create',
      itemId,
      title,
      phase: 'progress',
      message: createProgressMessage(title, stage),
      elapsed,
    })
    emit(notice)
    return notice
  }
  publish()
  const timer = setInterval(publish, intervalMs)
  return {
    stop() {
      if (stopped) return
      stopped = true
      clearInterval(timer)
    },
    get elapsed() {
      return currentElapsed()
    },
  }
}

export function emitClaimNotice(detail) {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function') return null
  const notice = createClaimNotice(detail)
  if (!notice.itemId || !notice.message) return null
  window.dispatchEvent(new CustomEvent(CLAIM_NOTICE_EVENT, {detail: notice}))
  return notice
}
