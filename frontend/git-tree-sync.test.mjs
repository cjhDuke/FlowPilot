import test from 'node:test'
import assert from 'node:assert/strict'

import {
  agentWorktreeLabel,
  branchSyncItems,
  defaultSyncBranch,
} from './dist/git-tree.js'

test('branch sync options include remote-only branches with a clear label', () => {
  const items = branchSyncItems(
    ['main', 'feat/a'],
    ['feat/a', 'feat/remote-only'],
    'feat/remote-only',
  )

  assert.deepEqual(items, [
    {value: 'feat/remote-only', label: 'feat/remote-only（仅远端）'},
    {value: 'main', label: 'main'},
    {value: 'feat/a', label: 'feat/a'},
  ])
})

test('agent task worktree labels stay textual for API objects', () => {
  assert.equal(
    agentWorktreeLabel({label: '主工作树', branch: 'main', path: 'D:/repo'}),
    '主工作树',
  )
  assert.equal(agentWorktreeLabel({branch: 'feat/a'}), 'feat/a')
  assert.equal(agentWorktreeLabel('WT1'), 'WT1')
  assert.equal(agentWorktreeLabel(null), '')
})

test('sync defaults to main when the local main branch exists', () => {
  assert.equal(defaultSyncBranch(['feat/a', 'main'], 'feat/a'), 'main')
  assert.equal(defaultSyncBranch(['feat/a'], 'feat/a'), 'feat/a')
})
