import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {activateReadyPreview, previewPromptFor} from './dist/main-agents.js'
import {
  acknowledgePreview,
  beginPreview,
  clearPreview,
  closePreview,
  failPreview,
  finishPreview,
  getPreview,
  getPreviewRevision,
  startPreviewSubmit,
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
  assert.equal(closePreview('commit', commitId), false)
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
  assert.equal(getPreview('commit', readyId).ready, true)
  clearPreview('commit', failedId)
  clearPreview('commit', readyId)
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
