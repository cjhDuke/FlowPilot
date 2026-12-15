import test from 'node:test'
import assert from 'node:assert/strict'

import {
  checkDetailLabel,
  checkDurationText,
  checkRunState,
  ciMeta,
  ciState,
  ciSummary,
  ciSummaryText,
  ciTone,
  statusContextState,
} from './dist/ci-status.js'

test('CI aggregate state maps to labels and tones', () => {
  assert.equal(ciState({state: 'failure'}), 'failure')
  assert.equal(ciState({state: 'new-state'}), 'unknown')
  assert.equal(ciMeta('success').label, 'CI 通过')
  assert.equal(ciTone('pending'), 'wait')
  assert.equal(ciTone('skipped'), 'neutral')
})

test('check run state handles pending, failures, skipped and neutral', () => {
  assert.equal(checkRunState({status: 'in_progress', conclusion: null}), 'pending')
  assert.equal(checkRunState({status: 'completed', conclusion: 'failure'}), 'failure')
  assert.equal(checkRunState({status: 'completed', conclusion: 'timed_out'}), 'failure')
  assert.equal(checkRunState({status: 'completed', conclusion: 'skipped'}), 'skipped')
  assert.equal(checkRunState({status: 'completed', conclusion: 'neutral'}), 'neutral')
  assert.equal(checkRunState({status: 'completed', conclusion: 'success'}), 'success')
  assert.equal(checkRunState({state: 'pending'}), 'pending')
  assert.equal(checkDetailLabel({status: 'completed', conclusion: 'failure'}), '未通过')
})

test('commit status contexts normalize to the same states', () => {
  assert.equal(statusContextState({state: 'success'}), 'success')
  assert.equal(statusContextState({state: 'error'}), 'failure')
  assert.equal(statusContextState({state: 'pending'}), 'pending')
  assert.equal(statusContextState({}), 'unknown')
})

test('CI summary uses backend counts or derives them from runs and statuses', () => {
  const fromBackend = ciSummary({
    summary: {total: 3, success: 1, failure: 1, pending: 1},
  })
  assert.deepEqual(fromBackend, {
    total: 3, success: 1, failure: 1, pending: 1,
    skipped: 0, neutral: 0, unknown: 0,
  })

  const derived = ciSummary({
    runs: [
      {status: 'completed', conclusion: 'success'},
      {status: 'in_progress'},
    ],
    statuses: [{state: 'failure'}],
  })
  assert.equal(derived.total, 3)
  assert.equal(derived.success, 1)
  assert.equal(derived.pending, 1)
  assert.equal(derived.failure, 1)
  assert.equal(ciSummaryText({summary: fromBackend}), '3 项检查 · 1 通过 · 1 未通过 · 1 进行中')
})

test('check duration formats seconds and minutes', () => {
  assert.equal(checkDurationText(
    '2026-12-15T01:00:00Z', '2026-12-15T01:00:45Z',
  ), '45 秒')
  assert.equal(checkDurationText(
    '2026-12-15T01:00:00Z', '2026-12-15T01:02:05Z',
  ), '2 分 5 秒')
  assert.equal(checkDurationText('', ''), '')
})
