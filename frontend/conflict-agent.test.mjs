import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'

import {
  conflictStatusLabel,
  prHeadLabel,
} from './dist/conflict-agent.js'

test('remote PR batch exposes the manual acceptance gate', () => {
  assert.equal(conflictStatusLabel('awaiting_acceptance'), '待人工验收')
  assert.equal(conflictStatusLabel('queued'), '排队中')
})

test('remote PR labels keep the fork repository beside its branch', () => {
  assert.equal(
    prHeadLabel({
      head: {repo: 'other/fork', ref: 'feature/fix'},
      base: {ref: 'main'},
    }),
    'other/fork:feature/fix → main',
  )
})

test('conflict agent UI uses PR batches and explicit acceptance before merge', () => {
  const source = readFileSync(
    new URL('./dist/conflict-agent.js', import.meta.url),
    'utf8',
  )
  assert.match(source, /\/conflict-agents\/batches/)
  assert.match(source, /\/accept/)
  assert.match(source, /验收通过并合并 PR/)
  assert.doesNotMatch(source, /测试推送后自动合并 PR 到主分支/)
})
