import test from 'node:test'
import assert from 'node:assert/strict'
import {
  beginDraftSend, finishDraftSend, getDraft, setDraftText, subscribeDrafts,
} from './dist/main-agent-drafts.js'

test('重挂载后按会话恢复草稿，发送成功仅清除已提交的版本', () => {
  let changes = 0
  const unmount = subscribeDrafts(() => { changes++ })
  setDraftText('first', '第一条草稿')
  unmount()
  setDraftText('second', '另一个会话')
  assert.equal(changes, 1)
  assert.equal(getDraft('first').text, '第一条草稿')

  const submitted = beginDraftSend('first')
  assert.equal(beginDraftSend('first'), null)
  setDraftText('first', '发送期间继续输入')
  finishDraftSend('first', submitted, true)
  assert.deepEqual(getDraft('first'), {text: '发送期间继续输入', sending: false})

  finishDraftSend('first', beginDraftSend('first'), false)
  assert.equal(getDraft('first').text, '发送期间继续输入')
  finishDraftSend('first', beginDraftSend('first'), true)
  assert.equal(getDraft('first').text, '')
  assert.equal(getDraft('second').text, '另一个会话')
})
