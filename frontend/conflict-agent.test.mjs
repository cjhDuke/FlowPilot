import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'

import {
  conflictStatusLabel,
  prHeadLabel,
} from './dist/conflict-agent.js'
import {conflictReviewQueue} from './dist/conflict-chat.js'

test('review queue excludes archived sessions', () => {
  assert.deepEqual(conflictReviewQueue([
    {id: 'active', status: 'awaiting_acceptance', pr_state: 'open'},
    {id: 'archived', archived: 1, status: 'awaiting_acceptance', pr_state: 'open'},
  ]).map(session => session.id), ['active'])
})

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
  assert.match(source, /归档对话/)
  assert.match(source, /恢复对话/)
  assert.match(source, /删除对话/)
  assert.match(source, /force_release_lock=true/)
})

import {createConflictTestTriage} from './dist/conflict-test-triage.js'

test('only an unrelated baseline failure offers a follow-up action', () => {
  const h = (tag, props, ...children) => ({tag, props, children})
  const Button = Symbol('Button')
  const Triage = createConflictTestTriage({createElement: h}, Button)
  const clicked = []
  const result = Triage({
    report: {status: 'failed', base: '1234567890abcdef', conflicts: [], planned: 1, tests: [{
      file: 'test_sample.py', status: 'failed', failures: [
        {id: 'new', kind: 'new', case: 'regression'},
        {id: 'old', kind: 'unrelated', case: 'existing'},
        {id: 'saved', kind: 'unrelated', case: 'tracked', requirement_id: 'card'},
      ],
    }]},
    onFollowup: id => clicked.push(id),
  })
  function walk(node) {
    if (Array.isArray(node)) return node.flatMap(walk)
    if (!node || typeof node !== 'object') return []
    return [node, ...walk(node.children)]
  }
  const nodes = walk(result)
  const actions = nodes.filter(node => node.tag === Button)
  assert.equal(actions.length, 1)
  actions[0].props.onClick()
  assert.deepEqual(clicked, ['old'])
  assert.ok(nodes.some(node => node.children.includes('已转需求待办')))
})

import {createConflictChat} from './dist/conflict-chat.js'

test('conflict log expands stderr and keeps diagnostics after truncation', () => {
  const logs = []
  const Chat = createConflictChat({
    createElement(tag, props, ...children) {
      if (tag === 'details' && props.className === 'ca-event') logs.push(children.at(-1))
      return {tag, children}
    },
    useEffect() {}, useRef: () => ({}), useState: value => [value],
  }, {Button: 'button'})
  const events = [false, true].map(truncated => ({
    title: 'CLI 日志', detail: '末尾诊断',
    data: JSON.stringify({stream: 'stderr', raw: '首行\n第二行', truncated}),
  }))
  Chat({session: {messages: [], events}})
  assert.equal(logs[0].children[0], '首行\n第二行')
  assert.match(logs[1].children[0], /^首行\n第二行\n.*已截断.*\n末尾诊断$/)
})

test('冲突助手复用安全的 Markdown 渲染，用户输入保持原文', () => {
  const h = (tag, props, ...children) =>
    typeof tag === 'function' ? tag(props) : {tag, children}
  const Chat = createConflictChat({
    createElement: h, useEffect() {}, useRef: () => ({}), useState: value => [value],
  }, {Button: 'button'})
  const content = '**修复** `price` <img>\n|文件|结果|\n|---|---|\n|price.py|通过|'
  const result = JSON.stringify(Chat({session: {events: [], messages: [
    {role:'assistant', content}, {role:'user', content:'**原文**'},
  ]}}))
  for (const tag of ['strong', 'code', 'table']) assert.ok(result.includes('"tag":"' + tag + '"'))
  assert.ok(result.includes('**原文**') && !result.includes('**修复**'))
  assert.ok(!result.includes('"tag":"img"'))
})
