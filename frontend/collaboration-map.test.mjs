import assert from 'node:assert/strict'
import test from 'node:test'
import {conflictProgress, worktreeGroups} from './dist/collaboration-map.js'

test('groups Windows worktrees by repository and path, and links remote conflicts by requirement', () => {
  const main = {id: 'agent', requirement_id: 'req1', repo_root: 'C:/项目/仓库', worktree_path: 'C:/项目/工作树/甲'}
  const sameWorktree = {id: 'local', requirement_id: 'req1', repo_root: 'c:\\项目\\仓库', worktree_path: 'c:\\项目\\工作树\\甲\\'}
  const remote = {
    id: 'remote', source_kind: 'github_pr', requirement_id: 'synthetic', kanban_requirement_id: 'req1',
    repo_root: main.repo_root, worktree_path: 'C:/项目/工作树/冲突',
  }
  const unlinked = {...remote, id: 'unlinked', requirement_id: 'req1', kanban_requirement_id: '', worktree_path: ''}
  const [source, resolution, noPath] = worktreeGroups([main], [sameWorktree, remote, unlinked])
  assert.deepEqual(source.agents, [main])
  assert.deepEqual(source.sessions, [sameWorktree])
  assert.deepEqual(source.related, [{session: remote, worktreeKey: resolution.key}])
  assert.deepEqual(resolution.sessions, [remote])
  assert.deepEqual(noPath.sessions, [unlinked])
})

test('only recorded PR merges reach the merge stage', () => {
  assert.equal(conflictProgress({status: 'queued'}).step, 0)
  assert.equal(conflictProgress({status: 'running'}).step, 1)
  assert.equal(conflictProgress({status: 'awaiting_acceptance'}).step, 2)
  assert.equal(conflictProgress({status: 'completed', pr_state: 'open'}).label, '本地处理完成')
  assert.equal(conflictProgress({status: 'completed', pr_state: 'open'}).step, 1)
  assert.equal(conflictProgress({status: 'completed', pr_state: 'merged'}).step, 3)
  assert.equal(conflictProgress({status: 'merged_cleaned'}).label, '已合并清理')
  assert.equal(conflictProgress({status: 'failed'}).step, -1)
})
