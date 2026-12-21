import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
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

test('主 Agent 拆分 Commit 与 PR，并按真实差异生成提交和 PR 内容', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  assert.match(source, /commit-preview/)
  assert.match(source, /\/main-agents\/\$\{encodeURIComponent\(selectedId\)\}\/commit/)
  assert.match(source, /main-agents\/\$\{encodeURIComponent\(selectedId\)\}\/accept/)
  assert.match(source, /当前工作树尚未提交的改动/)
  assert.match(source, /confirm_main_worktree/)
  assert.match(source, /当前为仓库主工作树/)
  assert.match(source, /我已确认只提交本次需求相关改动/)
  assert.match(source, /当前分支相对 main 的真实差异/)
  assert.match(source, /新增、修改、删除的功能以及测试概要/)
  assert.match(source, /requirementStateOf\(selected\)/)
  assert.doesNotMatch(source, /验收通过/)
  assert.doesNotMatch(source, /\/submit-pr/)
  assert.doesNotMatch(source, /setAcceptedNotice/)
  assert.doesNotMatch(source, /交付与集成/)
  assert.doesNotMatch(source, /\/delivery/)
  assert.doesNotMatch(source, /\/integration/)
})
