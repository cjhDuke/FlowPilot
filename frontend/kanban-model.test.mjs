import test from 'node:test'
import assert from 'node:assert/strict'
import {
  COLUMNS, moveCard, nextPosition, sortCards, visibleCards,
} from './dist/kanban-model.js'

const cards = [
  {id: 'b', title: '接口联调', detail: '', assignee: 'Claude Code', tags: ['API'],
    status: 'doing', position: 2000, created: '2026-01-02'},
  {id: 'a', title: 'Git 拓扑', detail: '上游状态', assignee: 'Codex', tags: ['Git', 'UI'],
    status: 'doing', position: 1000, created: '2026-01-01'},
  {id: 'c', title: '验收', detail: '', assignee: '', tags: [], status: 'done',
    position: 1000, created: '2026-01-03'},
]

test('sortCards orders by board status then position', () => {
  const sorted = sortCards(cards)
  assert.deepEqual(sorted.map(card => card.id), ['a', 'b', 'c'])
  assert.deepEqual(COLUMNS.map(column => column.id), ['backlog', 'doing', 'review', 'done'])
  assert.deepEqual(sorted.map(card => card.id), [...cards].sort((left, right) =>
    COLUMNS.findIndex(column => column.id === left.status)
    - COLUMNS.findIndex(column => column.id === right.status)
    || left.position - right.position).map(card => card.id))
})

test('visibleCards searches title, detail, assignee and tags', () => {
  assert.equal(visibleCards(cards, '').length, 3)
  assert.deepEqual(visibleCards(cards, 'codex').map(card => card.id), ['a'])
  assert.deepEqual(visibleCards(cards, 'api').map(card => card.id), ['b'])
  assert.deepEqual(visibleCards(cards, '上游').map(card => card.id), ['a'])
  assert.deepEqual(visibleCards(cards, '不存在'), [])
})

test('nextPosition appends, prepends and inserts between cards', () => {
  assert.equal(nextPosition(cards, 'doing', null), 3000)
  assert.equal(nextPosition(cards, 'doing', 'a'), 0)
  assert.equal(nextPosition(cards, 'doing', 'b'), 1500)
  assert.equal(nextPosition([], 'backlog'), 1000)
})

test('moveCard changes column without mutating the input', () => {
  const before = structuredClone(cards)
  const result = moveCard(cards, 'a', 'done', 'c')
  assert.deepEqual(cards, before)
  const moved = result.cards.find(card => card.id === 'a')
  assert.equal(moved.status, 'done')
  assert.equal(moved.position, 0)
  assert.deepEqual(result.patch, {status: 'done', position: 0})
})

test('moveCard ignores unknown cards', () => {
  const result = moveCard(cards, 'missing', 'done')
  assert.equal(result.patch, null)
  assert.equal(result.cards, cards)
})
