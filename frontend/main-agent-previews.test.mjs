import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {activateReadyPreview, previewPromptFor} from './dist/main-agents.js'
import {
  acknowledgePreview,
  beginPreview,
  clearPreview,
  closePreview,
  consumeCompletedPreviewNotices,
  failPreview,
  failPreviewSubmit,
  finishPreview,
  finishPreviewSubmit,
  getPreview,
  getPreviewRevision,
  startPreviewSubmit,
  subscribePreviewEvents,
  subscribePreviews,
  updatePreview,
} from './dist/main-agent-previews.js'

test('Commit 与 PR 预览按主 Agent 会话独立保留并通知完成', () => {
  const commitId = 'agent-commit'
  const acceptId = 'agent-accept'
  clearPreview('commit', commitId)
  clearPreview('accept', acceptId)
  let revision = getPreviewRevision()
  const unsubscribe = subscribePreviews(() => { revision += 1 })

  assert.equal(beginPreview('commit', commitId), true)
  assert.equal(beginPreview('commit', commitId), false)
  assert.equal(beginPreview('accept', acceptId), true)
  assert.equal(getPreview('commit', commitId).generating, true)
  assert.equal(getPreview('accept', acceptId).generating, true)

  finishPreview('commit', commitId, {
    form: {title: 'feat: async preview', body: 'body'},
  })
  finishPreview('accept', acceptId, {
    preview: {matched: false},
    form: {pr_title: 'Async preview', pr_body: 'body', pr_head: 'feat', pr_base: 'main'},
  })

  const commit = getPreview('commit', commitId)
  const accept = getPreview('accept', acceptId)
  assert.equal(commit.ready, true)
  assert.equal(commit.open, false)
  assert.equal(commit.attention, true)
  assert.equal(commit.form.title, 'feat: async preview')
  assert.equal(accept.ready, true)
  assert.equal(accept.open, false)
  assert.equal(accept.attention, true)
  assert.ok(revision > 0)

  updatePreview('commit', commitId, {open: true})
  assert.equal(getPreview('commit', commitId).open, true)
  assert.equal(acknowledgePreview('commit', commitId), true)
  assert.equal(getPreview('commit', commitId).attention, false)
  assert.equal(getPreview('commit', acceptId).ready, false)
  assert.equal(getPreview('accept', commitId).ready, false)

  assert.equal(startPreviewSubmit('commit', commitId), true)
  const submitting = getPreview('commit', commitId)
  assert.equal(submitting.submitting, true)
  assert.equal(submitting.open, false)
  assert.equal(submitting.ready, true)
  assert.equal(submitting.form.title, 'feat: async preview')
  assert.equal(closePreview('commit', commitId), false)
  assert.equal(beginPreview('commit', commitId), false)
  updatePreview('commit', commitId, {open: true})
  assert.equal(closePreview('commit', commitId), true)
  assert.equal(getPreview('commit', commitId).open, false)
  clearPreview('commit', commitId)
  clearPreview('accept', acceptId)
  unsubscribe()
})

test('后台生成失败会保留会话提示且不清空其他会话结果', () => {
  const failedId = 'agent-failed'
  const readyId = 'agent-ready'
  clearPreview('commit', failedId)
  clearPreview('commit', readyId)
  finishPreview('commit', readyId, {form: {title: 'ready', body: ''}})
  beginPreview('commit', failedId)
  failPreview('commit', failedId, 'network down')

  assert.equal(getPreview('commit', failedId).ready, false)
  assert.equal(getPreview('commit', failedId).attention, true)
  assert.equal(getPreview('commit', failedId).error, 'network down')
  assert.equal(getPreview('commit', failedId).errorKind, 'generate')
  assert.equal(getPreview('commit', readyId).ready, true)
  clearPreview('commit', failedId)
  clearPreview('commit', readyId)
})

test('提交完成保存提示并可消费，提交失败保留表单便于重试', () => {
  const agentId = 'agent-submit-state'
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  finishPreview('commit', agentId, {
    form: {title: 'feat: async', body: 'body'},
    mainWorktree: false,
  })
  updatePreview('commit', agentId, {open: true})

  assert.equal(startPreviewSubmit('commit', agentId), true)
  let state = getPreview('commit', agentId)
  assert.equal(state.submitting, true)
  assert.equal(state.open, false)
  assert.equal(state.ready, true)
  assert.equal(state.completed, false)
  assert.equal(state.errorKind, '')
  assert.equal(state.completedAt, 0)
  assert.equal(state.form.title, 'feat: async')

  const failed = failPreviewSubmit('commit', agentId, 'push rejected')
  assert.equal(failed.submitting, false)
  assert.equal(failed.ready, true)
  assert.equal(failed.completed, false)
  assert.equal(failed.open, false)
  assert.equal(failed.attention, true)
  assert.equal(failed.errorKind, 'submit')
  assert.equal(failed.error, 'push rejected')
  assert.equal(failed.form.title, 'feat: async')
  assert.equal(failed.form.body, 'body')

  assert.equal(activateReadyPreview(agentId)?.kind, 'commit')
  assert.equal(getPreview('commit', agentId).open, true)
  assert.equal(startPreviewSubmit('commit', agentId), true)
  const completed = finishPreviewSubmit('commit', agentId, {
    notice: '已 Commit abc123：feat: async',
  })
  assert.equal(completed.submitting, false)
  assert.equal(completed.ready, false)
  assert.equal(completed.completed, true)
  assert.equal(completed.open, false)
  assert.equal(completed.attention, true)
  assert.equal(completed.error, '')
  assert.equal(completed.errorKind, '')
  assert.equal(completed.completionNotice, '已 Commit abc123：feat: async')
  assert.ok(completed.completedAt > 0)

  assert.equal(activateReadyPreview(agentId), null)
  assert.deepEqual(consumeCompletedPreviewNotices(agentId), [
    {kind: 'commit', notice: '已 Commit abc123：feat: async'},
  ])
  state = getPreview('commit', agentId)
  assert.equal(state.completed, true)
  assert.equal(state.attention, false)
  assert.equal(state.completionNotice, '')
  assert.deepEqual(consumeCompletedPreviewNotices(agentId), [])
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
})

test('开始生成与生成完成都会重置上一轮提交状态', () => {
  const agentId = 'agent-reset-state'
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  finishPreview('commit', agentId, {form: {title: 'old', body: ''}})
  startPreviewSubmit('commit', agentId)
  finishPreviewSubmit('commit', agentId, {notice: 'old notice'})

  assert.equal(getPreview('commit', agentId).completed, true)
  assert.equal(beginPreview('commit', agentId), true)
  let state = getPreview('commit', agentId)
  assert.equal(state.generating, true)
  assert.equal(state.completed, false)
  assert.equal(state.completionNotice, '')
  assert.equal(state.errorKind, '')
  assert.equal(state.attention, false)
  assert.equal(state.ready, false)

  finishPreview('commit', agentId, {form: {title: 'new', body: 'body'}})
  state = getPreview('commit', agentId)
  assert.equal(state.completed, false)
  assert.equal(state.completionNotice, '')
  assert.equal(state.errorKind, '')
  assert.equal(state.generating, false)
  assert.equal(state.ready, true)

  beginPreview('accept', agentId)
  failPreview('accept', agentId, 'model error')
  const failed = getPreview('accept', agentId)
  assert.equal(failed.errorKind, 'generate')
  assert.equal(failed.ready, false)
  assert.equal(failed.attention, true)
  assert.equal(failed.error, 'model error')
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
})

test('预览事件覆盖生成完成、生成失败、提交完成与提交失败', () => {
  const agentId = 'agent-preview-events'
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  const events = []
  const unsubscribe = subscribePreviewEvents(event => events.push(event))

  finishPreview('commit', agentId, {form: {title: 't', body: ''}})
  failPreview('accept', agentId, 'boom')
  startPreviewSubmit('commit', agentId)
  finishPreviewSubmit('commit', agentId, {notice: '已提交成功'})
  finishPreview('commit', agentId, {form: {title: 't2', body: ''}})
  startPreviewSubmit('commit', agentId)
  failPreviewSubmit('commit', agentId, 'rejected')
  unsubscribe()
  finishPreview('accept', agentId, {
    form: {pr_title: 'p', pr_body: '', pr_head: 'feat', pr_base: 'main'},
  })

  assert.equal(events.length, 5)
  assert.deepEqual(events.map(({kind, agentId: id}) => [kind, id]), [
    ['commit', agentId],
    ['accept', agentId],
    ['commit', agentId],
    ['commit', agentId],
    ['commit', agentId],
  ])
  assert.equal(events[0].tone, 'success')
  assert.match(events[0].message, /Commit 文案已生成/)
  assert.equal(events[1].tone, 'error')
  assert.match(events[1].message, /PR 文案生成失败：boom/)
  assert.equal(events[2].tone, 'success')
  assert.match(events[2].message, /已提交成功/)
  assert.equal(events[3].tone, 'success')
  assert.equal(events[4].tone, 'error')
  assert.match(events[4].message, /Commit 提交失败：rejected/)
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
})

test('列表提示覆盖生成中、提交中、成功、失败重试与已生成', () => {
  const agentId = 'agent-prompt-states'
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  assert.equal(previewPromptFor(agentId), null)

  beginPreview('commit', agentId)
  let prompt = previewPromptFor(agentId)
  assert.equal(prompt.tone, 'busy')
  assert.match(prompt.label, /Commit 文案生成中/)

  finishPreview('commit', agentId, {form: {title: 't', body: ''}})
  prompt = previewPromptFor(agentId)
  assert.equal(prompt.tone, 'ready')
  assert.match(prompt.label, /Commit 文案已生成，点击查看/)

  startPreviewSubmit('commit', agentId)
  prompt = previewPromptFor(agentId)
  assert.equal(prompt.tone, 'busy')
  assert.match(prompt.label, /Commit 提交中/)

  failPreviewSubmit('commit', agentId, 'permission denied')
  prompt = previewPromptFor(agentId)
  assert.equal(prompt.tone, 'error')
  assert.match(prompt.label, /Commit 提交失败，点击重试/)

  startPreviewSubmit('commit', agentId)
  finishPreviewSubmit('commit', agentId, {notice: '已提交'})
  prompt = previewPromptFor(agentId)
  assert.equal(prompt.tone, 'ready')
  assert.match(prompt.label, /Commit 已提交成功，点击查看/)
  assert.equal(activateReadyPreview(agentId), null)
  consumeCompletedPreviewNotices(agentId)

  beginPreview('accept', agentId)
  failPreview('accept', agentId, 'timeout')
  prompt = previewPromptFor(agentId)
  assert.equal(prompt.tone, 'error')
  assert.match(prompt.label, /PR 文案生成失败，点击查看/)
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
})

test('点击带提示的会话时自动打开最新的可用预览', () => {
  const agentId = 'agent-activate'
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  finishPreview('commit', agentId, {form: {title: 'commit', body: ''}})
  finishPreview('accept', agentId, {form: {pr_title: 'pr', pr_body: '', pr_head: 'feat', pr_base: 'main'}})
  updatePreview('commit', agentId, {completedAt: 100})
  updatePreview('accept', agentId, {completedAt: 200})

  const prompt = previewPromptFor(agentId)
  assert.match(prompt.label, /Commit/)
  assert.match(prompt.label, /PR/)
  assert.equal(prompt.tone, 'ready')
  assert.equal(activateReadyPreview(agentId)?.kind, 'accept')
  assert.equal(getPreview('accept', agentId).open, true)
  assert.equal(getPreview('commit', agentId).open, false)

  acknowledgePreview('accept', agentId)
  acknowledgePreview('commit', agentId)
  assert.equal(previewPromptFor(agentId), null)
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
})

test('主 Agent 页在切换后保存完成结果并显示会话提示', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/main-agents.css', import.meta.url), 'utf8')
  assert.match(source, /finishPreview\('commit', agentId, \{/)
  assert.match(source, /finishPreview\('accept', agentId, \{/)
  assert.match(source, /selectedRef\.current === agentId && !\(other\.ready && other\.open\)/)
  assert.match(source, /previewPromptFor\(agent\.id\)/)
  assert.match(source, /activateReadyPreview\(agentId\)/)
  assert.match(source, /ma-agent-preview-prompt/)
  assert.match(css, /\.ma-agent-preview-prompt\.ready/)
})
