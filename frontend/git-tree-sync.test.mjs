import test from 'node:test'
import assert from 'node:assert/strict'

import {branchSyncItems} from './dist/git-tree.js'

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
