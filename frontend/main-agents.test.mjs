import test from 'node:test'
import assert from 'node:assert/strict'
import {failedEvents} from './dist/main-agents.js'

test('同一次命令失败只统计一次，主子任务交错和重复执行互不干扰', () => {
  const command = {kind: 'command', data: {exit_code: 2}}
  const result = {kind: 'tool_result', data: {name: 'run_command', result: {ok: false, exit_code: 2}}}
  const child = {...command, task_id: 'child'}
  const retry = {...command}
  const failures = failedEvents([command, child, result, {...result, task_id: 'child'}, retry, result])
  assert.deepEqual([...failures], [command, child, retry])
  assert.equal(failedEvents([result]).size, 1)
  assert.equal(failedEvents([command, {...result, turn_message_id: 'next'}]).size, 2)
  assert.equal(failedEvents([{kind: 'error'}, {kind: 'tool_result', data: {result: {ok: false}}}]).size, 2)
})
