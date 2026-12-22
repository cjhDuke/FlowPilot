// Retain unsent text across view unmounts for this tab's lifetime.
const drafts = new Map()
const listeners = new Set()
const empty = {text: '', sending: false}

export function subscribeDrafts(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function getDraft(id) {
  return drafts.get(id) ?? empty
}

function update(id, draft) {
  if (draft.text || draft.sending) drafts.set(id, draft)
  else drafts.delete(id)
  for (const listener of listeners) listener()
}

export function setDraftText(id, text) {
  update(id, {...getDraft(id), text})
}

export function beginDraftSend(id, hasAttachments = false) {
  const draft = getDraft(id)
  if (draft.sending || (!hasAttachments && !draft.text.trim())) return null
  const submitted = {...draft, sending: true}
  update(id, submitted)
  return submitted
}

export function finishDraftSend(id, submitted, accepted) {
  const current = getDraft(id)
  update(id, {text: accepted && current === submitted ? '' : current.text, sending: false})
}
