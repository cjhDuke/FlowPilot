import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'

import {
  createReadAborters,
  defaultForkSyncBranch,
  diffRows,
  forkBranchOptions,
} from './dist/github-pr.js'

test('fork sync branch options include remote-only branches', () => {
  const names = forkBranchOptions({
    defaultBranch: 'main',
    mainBranch: 'main',
    selected: 'feat/a',
    localBranches: ['feat/a', 'fix/b'],
    upstreamBranches: ['main', 'feat/local-cuda-triton'],
    originBranches: ['main', 'feat/a'],
    remoteBranches: ['feat/local-cuda-triton', 'feat/only-on-fork'],
  })

  assert.deepEqual(names, [
    'main',
    'feat/a',
    'fix/b',
    'feat/local-cuda-triton',
    'feat/only-on-fork',
  ])
})

test('fork sync defaults to main when it exists on any known branch source', () => {
  assert.equal(defaultForkSyncBranch({
    localBranches: ['feat/a'],
    upstreamBranches: ['main', 'feat/a'],
    upstreamDefault: 'feat/a',
    mainBranch: 'feat/a',
  }), 'main')
  assert.equal(defaultForkSyncBranch({
    localBranches: ['feat/a'],
    upstreamDefault: 'feat/a',
    mainBranch: 'feat/a',
  }), 'feat/a')
})

test('PR read aborters cancel closing reads and superseded filters', () => {
  const reads = createReadAborters()
  const first = reads.start('list')
  const second = reads.start('list')

  assert.equal(first.signal.aborted, true)
  assert.equal(reads.finish('list', first), false)
  reads.abortAll()
  assert.equal(second.signal.aborted, true)
})

test('PR diff rows classify headers, hunks and changed lines', () => {
  assert.deepEqual(diffRows('@@ -1 +1 @@\n-old\n+new\n context'), [
    {kind: 'hunk', text: '@@ -1 +1 @@'},
    {kind: 'del', text: '-old'},
    {kind: 'add', text: '+new'},
    {kind: 'context', text: ' context'},
  ])
  assert.deepEqual(diffRows('diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py'), [
    {kind: 'meta', text: 'diff --git a/a.py b/a.py'},
    {kind: 'meta', text: '--- a/a.py'},
    {kind: 'meta', text: '+++ b/a.py'},
  ])
  assert.deepEqual(diffRows(''), [])
})

test('PR detail renders per-file diff and supports guarded merge handlers', () => {
  const source = readFileSync(
    new URL('./dist/github-pr.js', import.meta.url),
    'utf8',
  )
  assert.match(source, /diffRows\(file\.patch\)/)
  assert.match(source, /github-pr-diff-line/)
  assert.match(source, /patch_truncated/)
  assert.match(source, /mergeHandler/)
  assert.match(source, /mergeDisabledReason/)
  assert.match(source, /mergeOnly = false/)
  assert.match(source, /const method = mergeOnly \? 'merge' : mergeMethod/)
  assert.match(source, /mergeOnly\s*\? h\('p', null, '合并方式：仅创建合并提交，保留独立双亲提交/)
  assert.match(source, /: h\('label', null, '合并方式',[\s\S]*?Choice, \{items: MERGE_METHODS/)
})
