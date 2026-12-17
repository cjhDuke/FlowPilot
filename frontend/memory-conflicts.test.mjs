import test from 'node:test'
import assert from 'node:assert/strict'
import {conflictingIds} from './dist/memory-conflicts.js'

test('同一类别不同取值判为冲突', () => {
  const memories = [
    {id: '1', category: 'preference', content: '报告用 Markdown'},
    {id: '2', category: 'preference', content: '报告用 Word'},
    {id: '3', category: 'fact', content: '小组有 3 人'},
  ]
  assert.deepEqual([...conflictingIds(memories)].sort(), ['1', '2'])
})

test('不同类别不判冲突', () => {
  const memories = [
    {id: '1', category: 'preference', content: '用中文'},
    {id: '2', category: 'convention', content: '用英文'},
  ]
  assert.equal(conflictingIds(memories).size, 0)
})

test('否定与肯定冲突（负向词优先）', () => {
  const memories = [
    {id: '1', category: 'decision', content: '评审不做风险'},
    {id: '2', category: 'decision', content: '评审只做风险'},
  ]
  assert.deepEqual([...conflictingIds(memories)].sort(), ['1', '2'])
})

test('无冲突时返回空集合', () => {
  const memories = [
    {id: '1', category: 'preference', content: '用中文'},
    {id: '2', category: 'preference', content: '报告用 Markdown'},
  ]
  assert.equal(conflictingIds(memories).size, 0)
})
