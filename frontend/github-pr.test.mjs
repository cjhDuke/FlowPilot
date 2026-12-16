import test from 'node:test'
import assert from 'node:assert/strict'

import {defaultForkSyncBranch, forkBranchOptions} from './dist/github-pr.js'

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
