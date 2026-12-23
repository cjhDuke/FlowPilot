import test from 'node:test'
import assert from 'node:assert/strict'
import {createMainAgentCache} from './dist/main-agent-cache.js'

test('主 Agent 列表和详情可复用于再次打开，详情按最近访问淘汰', () => {
  const cache = createMainAgentCache({maxDetails: 2})
  const listToken = cache.beginListRequest()
  assert.equal(cache.acceptList(listToken, [{id: 'a'}, {id: 'b'}]), true)
  assert.deepEqual(cache.getAgents().map(agent => agent.id), ['a', 'b'])

  cache.acceptDetail(cache.beginDetailRequest('a'), {id: 'a', messages: [1]})
  cache.acceptDetail(cache.beginDetailRequest('b'), {id: 'b'})
  assert.equal(cache.getDetail('a').messages[0], 1)
  cache.acceptDetail(cache.beginDetailRequest('c'), {id: 'c'})

  assert.equal(cache.getDetail('b'), null)
  assert.deepEqual(cache.getDetail('a'), {id: 'a', messages: [1]})
  assert.deepEqual(cache.getDetail('c'), {id: 'c'})
})

test('归档后的本地状态会阻挡归档前发出的列表响应', () => {
  const cache = createMainAgentCache()
  cache.acceptList(cache.beginListRequest(), [{id: 'a', archived: false}])
  const stale = cache.beginListRequest()

  cache.updateAgent('a', {archived: true})
  assert.equal(cache.acceptList(stale, [{id: 'a', archived: false}]), false)
  assert.equal(cache.getAgents()[0].archived, true)

  const fresh = cache.beginListRequest()
  assert.equal(cache.acceptList(fresh, [{id: 'a', archived: true}]), true)
})

test('同一会话只接受最新详情请求，旧响应不能覆盖归档状态', () => {
  const cache = createMainAgentCache()
  cache.updateAgent('a', {archived: false})
  cache.acceptDetail(cache.beginDetailRequest('a'), {id: 'a', archived: false})
  const stale = cache.beginDetailRequest('a')

  cache.updateAgent('a', {archived: true})
  assert.equal(cache.acceptDetail(stale, {id: 'a', archived: false}), false)
  assert.equal(cache.getDetail('a').archived, true)

  const newer = cache.beginDetailRequest('a')
  assert.equal(cache.acceptDetail(newer, {id: 'a', archived: false}), true)
  assert.equal(cache.getDetail('a').archived, false)
})

test('不同会话的详情请求和本地更新互不失效', () => {
  const cache = createMainAgentCache()
  const detailA = cache.beginDetailRequest('a')
  cache.updateAgent('b', {archived: true})
  assert.equal(cache.acceptDetail(detailA, {id: 'a', title: 'A'}), true)

  const detailB = cache.beginDetailRequest('b')
  const newerB = cache.beginDetailRequest('b')
  assert.equal(cache.acceptDetail(detailB, {id: 'b', title: 'old'}), false)
  assert.equal(cache.acceptDetail(newerB, {id: 'b', title: 'new'}), true)
  assert.equal(cache.getDetail('b').title, 'new')
})

test('删除会话后清除缓存，迟到的列表和详情不能恢复已删除会话', () => {
  const cache = createMainAgentCache()
  cache.acceptList(cache.beginListRequest(), [{id: 'a'}, {id: 'b'}])
  cache.acceptDetail(cache.beginDetailRequest('a'), {id: 'a'})
  const list = cache.beginListRequest()
  const detail = cache.beginDetailRequest('a')
  assert.deepEqual(cache.removeAgent('a'), [{id: 'b'}])
  assert.equal(cache.acceptList(list, [{id: 'a'}]), false)
  assert.equal(cache.acceptDetail(detail, {id: 'a'}), false)
  assert.equal(cache.getDetail('a'), null)
})
