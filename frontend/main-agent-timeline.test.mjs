import test from 'node:test'
import assert from 'node:assert/strict'
import {mergeTimeline} from './dist/main-agent-timeline.js'
import {sessionsForTab, nextSelectionAfterListChange} from './dist/main-agents.js'

test('待合并排在已完成上方，组内稳定，邻选遵循显示顺序', () => {
  const rows = [
    {id:'done',status:'done',requirement_status:'done'},
    {id:'ready',status:'done',requirement_status:'ready'},
    {id:'waiting',status:'waiting'},
    {id:'running',status:'running'},
    {id:'archived',archived:true},
  ]
  assert.deepEqual(sessionsForTab(rows, false).map(a => a.id), ['waiting','running','ready','done'])
  assert.equal(nextSelectionAfterListChange(rows, rows.slice(1), 'done', false), 'ready')
  assert.equal(nextSelectionAfterListChange(rows, rows.filter(r => r.id !== 'ready'), 'ready', false), 'done')
  assert.deepEqual(sessionsForTab(rows, true).map(a => a.id), ['archived'])
})

test('游标增量、前插历史、重复记录与原地更新不丢失消息', () => {
  const initial = mergeTimeline(undefined, {cursor:'first',messages:[{id:'two',rowid:2}],tasks:[{id:'task'}]})
  const delta = mergeTimeline(initial, {cursor:'second',messages:[{id:'three',rowid:3}],edits:[{id:'two',rowid:2,content:'edited'}]})
  const page = mergeTimeline(delta, {messages:[{id:'one',rowid:1},{id:'three',rowid:3}]})
  assert.deepEqual(page.messages.map(m => m.id), ['one','two','three'])
  assert.equal(page.messages[1].content, 'edited')
  assert.equal(page.cursor, 'second')
  assert.equal(page.context_packet, initial.context_packet)
  assert.equal(mergeTimeline(page, {status:'done'}).messages, page.messages)
})
