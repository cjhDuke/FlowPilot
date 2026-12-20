import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'

import {
  agentWorktreeLabel,
  branchSyncItems,
  defaultSyncBranch,
  ignoreCandidateFiles,
  preferredRepoPath,
  removeRecentPath,
  switchableBranches,
  upstreamFetchKey,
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

test('last selected repository wins and recent history is the fallback', () => {
  assert.equal(preferredRepoPath('D:/repo/current', ['D:/repo/old']), 'D:/repo/current')
  assert.equal(preferredRepoPath('', ['D:/repo/old', 'D:/repo/older']), 'D:/repo/old')
  assert.equal(preferredRepoPath('   ', []), '')
})

test('worktree branch switching excludes branches checked out elsewhere', () => {
  const trees = [
    {path: 'D:/repo', branch: 'main'},
    {path: 'D:/repo-wt', branch: 'feat/a'},
  ]
  assert.deepEqual(
    switchableBranches(trees[1], trees, ['main', 'feat/a', 'feat/b', 'feat/b']),
    ['feat/b'],
  )
  assert.deepEqual(
    switchableBranches({path: 'D:/detached', branch: ''}, trees, ['main', 'feat/a', 'feat/b']),
    ['feat/b'],
  )
})

test('manual gitignore selection lists only untracked files except gitignore itself', () => {
  const files = [
    {path: 'build.log', untracked: true, conflict: false},
    {path: 'src/app.js', untracked: false, conflict: false},
    {path: '.gitignore', untracked: true, conflict: false},
    {path: 'conflict.tmp', untracked: true, conflict: true},
  ]
  assert.deepEqual(ignoreCandidateFiles(files), [
    {path: 'build.log', untracked: true, conflict: false},
  ])
})

test('removing one recent repository keeps every other history item', () => {
  assert.deepEqual(removeRecentPath(['D\\one', 'D\\two', 'D\\three'], 'D\\two'),
    ['D\\one', 'D\\three'])
  assert.deepEqual(removeRecentPath(null, 'D\\two'), [])
})

test('recent repositories are removed from a right-click confirmation without visible buttons', () => {
  const controls = readFileSync(new URL('./dist/controls.js', import.meta.url), 'utf8')
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')

  assert.match(controls, /onContextMenu:onItemRemove/)
  assert.doesNotMatch(controls, /fp-option-remove|'×'/)
  assert.match(tree, /window\.confirm/)
  assert.match(tree, /只删除历史记录，不会删除磁盘目录/)
})

test('automatic upstream fetch is keyed only by a changed remote SHA', () => {
  const changed = {
    remote_changed: true,
    remote: 'upstream',
    branch: 'main',
    sha: 'a'.repeat(40),
  }

  assert.equal(upstreamFetchKey({...changed, remote_changed: false}, 'D:/repo'), '')
  assert.equal(upstreamFetchKey(changed, 'D:/repo'),
    upstreamFetchKey({...changed}, 'D:/repo'))
  assert.notEqual(upstreamFetchKey(changed, 'D:/repo'),
    upstreamFetchKey({...changed, sha: 'b'.repeat(40)}, 'D:/repo'))
})

test('git tree exposes worktree branch switching and commit-time gitignore editing', () => {
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  assert.match(tree, /切换工作分支/)
  assert.doesNotMatch(tree, /切换到此工作树/)
  assert.doesNotMatch(tree, /将工作树切换到此分支/)
  assert.match(tree, /选择忽略文件/)
  assert.match(tree, /高级：直接编辑 \.gitignore/)
  assert.match(tree, /\/git\/gitignore\/files/)
  assert.match(tree, /\/git\/gitignore/)
  assert.match(tree, /saveGitignore/)
})

test('git tree exposes one-click upstream main sync to fork and local main', () => {
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')

  assert.match(tree, /一键同步 main/)
  assert.match(tree, /\/git\/fork\/sync-main/)
  assert.match(tree, /fork_remote: 'origin', upstream_remote: 'upstream'/)
  assert.match(tree, /不强推、不 reset/)
})

test('collaboration views retain their last repository and cached content', () => {
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  const kanban = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  assert.match(tree, /LAST_REPO_KEY/)
  assert.match(tree, /TOPOLOGY_CACHE/)
  assert.match(tree, /rememberTopologyCache/)
  assert.match(kanban, /KANBAN_REPO_KEY/)
  assert.match(kanban, /KANBAN_CARDS_CACHE/)
  assert.match(kanban, /rememberKanbanCards/)
})
