import test from 'node:test'
import assert from 'node:assert/strict'
import {
  commitBranchContext, focusKeepingBranch, graphGeometry, layoutGraph, colorFor, foldMergedTracks,
  remoteFocus, soloFocus, squashMergeLinks, summarizeRefs, LANE_COLORS,
} from './dist/git-graph.js'

test('linear history stays in one lane', () => {
  const result = layoutGraph([
    {sha: 'c', parents: ['b']},
    {sha: 'b', parents: ['a']},
    {sha: 'a', parents: []},
  ])
  assert.equal(result.width, 1)
  assert.deepEqual(result.rows.map(row => row.lane), [0, 0, 0])
})

test('merge commit opens and closes a second lane', () => {
  const result = layoutGraph([
    {sha: 'm', parents: ['a', 'b']},
    {sha: 'b', parents: ['c']},
    {sha: 'a', parents: ['c']},
    {sha: 'c', parents: []},
  ])
  assert.equal(result.width, 2)
  assert.equal(result.rows[0].lane, 0)
  assert.deepEqual(result.rows[0].parentLanes.map(item => item.lane), [0, 1])
  assert.equal(result.rows[1].lane, 1)
  assert.equal(result.rows[2].lane, 0)
  assert.equal(result.rows[3].lane, 1)
})

test('geometry exposes node, vertical lanes and parent links', () => {
  const result = layoutGraph([
    {sha: 'm', parents: ['a', 'b']},
    {sha: 'b', parents: ['a']},
    {sha: 'a', parents: []},
  ])
  const geometry = graphGeometry(result.rows[0])
  assert.equal(geometry.height, 54)
  assert.equal(geometry.nodeX, 9)
  assert.equal(geometry.nodeY, 27)
  assert.equal(geometry.links.length, 2)
  assert.ok(geometry.width >= 44)
})

test('colors are deterministic and come from the palette', () => {
  assert.equal(colorFor('abc'), colorFor('abc'))
  assert.notEqual(colorFor('abc'), colorFor('def'))
  assert.ok(LANE_COLORS.includes(colorFor('abc')))
})

test('squash links connect pull source and squash commit without changing topology', () => {
  const commits = [
    {sha: 'squash', parents: ['base'], subject: 'Feature (#16)'},
    {sha: 'source', parents: ['base'], subject: 'work'},
    {sha: 'base', parents: []},
  ]
  const before = layoutGraph(commits)
  const links = squashMergeLinks(commits, [{
    number: 16, state: 'closed', merged: true,
    head: {sha: 'source'}, merge_commit_sha: 'squash',
  }])

  assert.equal(links.length, 1)
  assert.equal(links[0].sourceSha, 'source')
  assert.equal(links[0].targetSha, 'squash')
  assert.equal(links[0].label, 'Squash · PR #16')
  assert.deepEqual(commits[0].parents, ['base'])
  assert.deepEqual(layoutGraph(commits), before)
})

test('normal merge PRs keep their real two-parent topology without squash links', () => {
  const commits = [
    {sha: 'merge', parents: ['main', 'source'], subject: 'Merge pull request #17'},
    {sha: 'source', parents: ['base'], subject: 'feature work'},
    {sha: 'main', parents: ['base'], subject: 'main work'},
    {sha: 'base', parents: []},
  ]
  const links = squashMergeLinks(commits, [{
    number: 17, state: 'closed', merged: true,
    head: {sha: 'source'}, merge_commit_sha: 'merge',
  }])
  assert.deepEqual(links, [])
})

test('merge records preserve explicit squash and ignore explicit non-squash merges', () => {
  const commits = [
    {sha: 'squash', parents: ['base'], subject: 'same title'},
    {sha: 'source', parents: ['base'], subject: 'same title'},
    {sha: 'base', parents: []},
  ]
  const squash = squashMergeLinks(commits, [], [{
    number: 18, method: 'squash', source_sha: 'source', target_sha: 'squash',
  }])
  assert.equal(squash.length, 1)
  assert.equal(squash[0].number, 18)

  const merged = squashMergeLinks(commits, [{
    number: 18, state: 'closed', merged: true,
    head: {sha: 'source'}, merge_commit_sha: 'squash',
  }], [{
    number: 18, method: 'merge', source_sha: 'source', target_sha: 'squash',
  }])
  assert.deepEqual(merged, [])
})

test('squash relation is recognized even when the source commit is unavailable', () => {
  const commits = [
    {sha: 'squash', parents: ['base'], subject: 'Feature (#20)'},
    {sha: 'base', parents: []},
  ]
  const fromPull = squashMergeLinks(commits, [{
    number: 20, state: 'closed', merged: true,
    head: {sha: 'missing-source'}, merge_commit_sha: 'squash',
  }])
  assert.equal(fromPull.length, 1)
  assert.equal(fromPull[0].source, null)
  assert.equal(fromPull[0].target.sha, 'squash')
  assert.equal(fromPull[0].label, 'Squash · PR #20')

  const fromRecord = squashMergeLinks([{
    sha: 'squash', parents: ['base'], subject: 'same title',
  }, {
    sha: 'base', parents: [],
  }], [], [{
    number: 21, method: 'squash',
    source_sha: 'missing-source', target_sha: 'squash',
  }])
  assert.equal(fromRecord.length, 1)
  assert.equal(fromRecord[0].source, null)
  assert.equal(fromRecord[0].target.sha, 'squash')
})

test('unavailable source without squash evidence does not label an ordinary commit', () => {
  const commits = [
    {sha: 'rebased', parents: ['base'], subject: 'same title'},
    {sha: 'base', parents: []},
  ]
  const links = squashMergeLinks(commits, [{
    number: 22, state: 'closed', merged: true,
    head: {sha: 'missing-source'}, merge_commit_sha: 'rebased',
  }])
  assert.deepEqual(links, [])
})

test('rebase-shaped history is not mislabeled as squash without a squash record', () => {
  const commits = [
    {sha: 'rebased', parents: ['base'], subject: 'same commit'},
    {sha: 'source', parents: ['base'], subject: 'same commit'},
    {sha: 'base', parents: []},
  ]
  const links = squashMergeLinks(commits, [{
    number: 19, state: 'closed', merged: true,
    head: {sha: 'source'}, merge_commit_sha: 'rebased',
  }])
  assert.deepEqual(links, [])
})

import {topologyLayout} from './dist/git-graph.js'

test('topology preserves both merge parents, shared tips and worktree pointers', () => {
  const commits = [
    {sha:'m', parents:['a','b']}, {sha:'a',parents:['c']},
    {sha:'b',parents:['c']}, {sha:'d',parents:['c']}, {sha:'c',parents:[]},
  ]
  const {nodes, edges} = topologyLayout(commits, {
    main_sha:'m', head:{sha:'m'}, lanes:[],
    refs:[{sha:'m',name:'main'}, {sha:'m',name:'copy'}], worktrees:[{head:'d'}],
  })
  assert.equal(nodes.get('m').labels.length, 2)
  assert.equal(nodes.get('d').trees.length, 1)
  assert.equal(nodes.get('c').children.length, 3)
  assert.equal(edges.length, 5)
  assert.ok(edges.every(e => e.child.column > e.parent.column))
  assert.equal(nodes.get('a').row, nodes.get('c').row)
  assert.equal(new Set(['a','b','d'].map(s => nodes.get(s).row)).size,3)
})

test('checked-out worktree branches stay visible after focus ref filtering', () => {
  const commits = [
    {sha: 'head', parents: ['base']},
    {sha: 'base', parents: []},
  ]
  const focused = topologyLayout(commits, {
    main_sha: 'base',
    head: {sha: 'head', branch: 'codex/cli-main-agent-sessions', detached: false},
    lanes: [],
    refs: [{sha: 'base', group: 'branch', name: 'main'}],
    worktrees: [{
      head: 'head', branch: 'codex/cli-main-agent-sessions', detached: false,
      label: '主工作树', bare: false,
    }],
  })
  assert.deepEqual(
    focused.nodes.get('head').labels.map(ref => ref.name),
    ['codex/cli-main-agent-sessions'],
  )

  const detached = topologyLayout(commits, {
    main_sha: 'base', head: {sha: 'head', detached: true}, lanes: [], refs: [],
    worktrees: [{head: 'head', branch: '', detached: true, label: '主工作树', bare: false}],
  })
  assert.deepEqual(detached.nodes.get('head').labels, [])
})

test('folding preserves junctions and can reveal every commit', () => {
  const commits = Array.from({length: 18}, (_,i) => ({sha:String(i), parents:i?[String(i-1)]:[]})).reverse()
  const topo = {main_sha:'17', head:{sha:'17'}, lanes:[], refs:[{sha:'3'}], worktrees:[]}
  const {nodes} = topologyLayout(commits,topo)
  assert.ok(nodes.has('3'))
  const key = [...nodes.values()].find(n => n.folded).sha
  assert.equal(topologyLayout(commits,topo,new Set([key])).nodes.size,18)
  assert.equal(topologyLayout(commits,topo,new Set(),false).nodes.size,18)
})

test('merged side tracks are removed without dropping active branches', () => {
  const commits = [
    {sha:'head', parents:['merge']},
    {sha:'merge', parents:['main','side-old']},
    {sha:'side-old', parents:['base']},
    {sha:'main', parents:['base']},
    {sha:'active', parents:['main']},
    {sha:'base', parents:[]},
  ]
  const topo = {
    main_sha:'merge', head:{sha:'head'}, merged_remote_refs:['origin/old'],
    lanes:[{sha:'head', merged:false}, {sha:'active', merged:false},
      {sha:'side-old', merged:true}],
    refs:[{sha:'active', group:'branch', name:'active'},
      {sha:'side-old', group:'remote', name:'origin/old'}],
  }
  assert.deepEqual(foldMergedTracks(commits, topo).map(c => c.sha),
    ['head', 'merge', 'main', 'active', 'base'])
})

test('solo focus keeps integration, current and worktree branches with their remotes', () => {
  const topo = {
    main: 'main',
    head: {branch: 'feat/current'},
    worktrees: [
      {branch: 'feat/current', bare: false},
      {branch: 'feat/worktree', bare: false},
      {branch: '', bare: false},
      {branch: 'bare/ignored', bare: true},
    ],
    refs: [
      {group: 'remote', name: 'origin/main'},
      {group: 'remote', name: 'upstream/main'},
      {group: 'remote', name: 'origin/feat/current'},
      {group: 'remote', name: 'upstream/feat/worktree'},
      {group: 'remote', name: 'origin/feat/unrelated'},
      {group: 'branch', name: 'main'},
    ],
    lanes: [
      {branch: 'feat/unrelated', upstream: 'origin/feat/unrelated', merged: false},
      {branch: 'feat/merged', merged: true},
    ],
  }
  assert.deepEqual(soloFocus(topo), [
    'main', 'feat/current', 'feat/worktree', 'origin/main', 'upstream/main',
    'origin/feat/current', 'upstream/feat/worktree',
  ])
})

test('solo focus follows the selected integration and tracking branches', () => {
  const topo = {
    main: 'develop',
    head: {branch: 'feat/current'},
    upstream: 'origin/feat/current',
    worktrees: [{branch: 'feat/current', bare: false}],
    refs: [
      {group: 'remote', name: 'origin/develop'},
      {group: 'remote', name: 'upstream/develop'},
      {group: 'remote', name: 'origin/main'},
      {group: 'remote', name: 'origin/feat/current'},
    ],
  }
  assert.deepEqual(soloFocus(topo), [
    'develop', 'feat/current', 'origin/develop', 'upstream/develop', 'origin/feat/current',
  ])
})

test('viewing a deleted worktree branch can explicitly add it to focus', () => {
  assert.deepEqual(focusKeepingBranch({
    mode: 'solo', branches: ['main', 'maincopy'],
  }, 'feat/cleanup'), {
    mode: 'custom', branches: ['feat/cleanup', 'main', 'maincopy'],
  })
  assert.deepEqual(focusKeepingBranch({mode: 'all', branches: []}, 'feat/cleanup'),
    {mode: 'custom', branches: ['feat/cleanup']})
})

test('a remote integration keeps its local counterpart and remote mainlines', () => {
  const topo = {
    main: 'origin/main',
    remotes: ['origin', 'upstream'],
    head: {branch: 'feat/current'},
    worktrees: [],
    refs: [
      {group: 'branch', name: 'main'},
      {group: 'remote', name: 'origin/main'},
      {group: 'remote', name: 'upstream/main'},
    ],
  }
  assert.deepEqual(soloFocus(topo), [
    'origin/main', 'feat/current', 'main', 'upstream/main',
  ])
})

test('solo focus keeps tracking remotes even when their branch names differ', () => {
  const topo = {
    main: 'main',
    head: {branch: 'feat/current'},
    upstream: 'origin/topic-mirror',
    worktrees: [{branch: 'feat/worktree', bare: false}],
    refs: [
      {group: 'branch', name: 'main'},
      {group: 'remote', name: 'origin/main'},
      {group: 'remote', name: 'origin/topic-mirror'},
      {group: 'remote', name: 'upstream/worktree-mirror'},
    ],
    lanes: [{branch: 'feat/worktree', upstream: 'upstream/worktree-mirror', merged: true}],
  }
  assert.deepEqual(soloFocus(topo), [
    'main', 'feat/current', 'feat/worktree', 'origin/main',
    'origin/topic-mirror', 'upstream/worktree-mirror',
  ])
})

test('remote collaboration adds only unmerged remote branches to the solo set', () => {
  const topo = {
    main: 'main',
    head: {branch: 'main'},
    worktrees: [],
    refs: [
      {group: 'branch', name: 'main'},
      {group: 'branch', name: 'feat/unrelated'},
      {group: 'remote', name: 'origin/main'},
      {group: 'remote', name: 'upstream/main'},
      {group: 'remote', name: 'origin/review/ui'},
      {group: 'remote', name: 'origin/merged/old'},
      {group: 'remote', name: 'upstream/review/ui'},
    ],
    lanes: [{branch: 'feat/unrelated', merged: false}],
    merged_remote_refs: ['origin/main', 'origin/merged/old'],
  }
  assert.deepEqual(remoteFocus(topo), [
    'main', 'origin/main', 'upstream/main', 'origin/review/ui', 'upstream/review/ui',
  ])
})

test('same-node refs collapse into one compact summary', () => {
  const summary = summarizeRefs([
    {name: 'main'}, {name: 'origin/main'}, {name: 'upstream/main'}, {name: 'main'},
  ], 2)
  assert.deepEqual(summary.names, ['main', 'origin/main'])
  assert.equal(summary.extra, 1)
  assert.deepEqual(summary.all, ['main', 'origin/main', 'upstream/main'])
})

test('commit branch context explains local, remote and worktree relationships', () => {
  const topo = {
    main: 'main',
    main_sha: 'm',
    head: {sha: 'm', branch: 'topic'},
    refs: [
      {sha: 'm', group: 'branch', name: 'main'},
      {sha: 'm', group: 'branch', name: 'topic'},
      {sha: 'm', group: 'remote', name: 'origin/topic'},
      {sha: 'other', group: 'branch', name: 'unrelated'},
    ],
    primary: {branch: 'main', sha: 'm', merged: true, ahead: 0, behind: 0},
    lanes: [
      {branch: 'topic', sha: 'm', fork: 'base', merged: false, ahead: 2, behind: 0, commits: []},
    ],
    worktrees: [
      {head: 'm', branch: 'topic', label: '主工作树', path: 'D:/repo', dirty: 2, locked: false},
    ],
  }
  const context = commitBranchContext(topo, 'm')
  assert.deepEqual(context.rows.map(row => [row.kind, row.name]), [
    ['当前检出', 'topic'],
    ['本地分支', 'main'],
    ['本地分支', 'topic'],
    ['远端', 'origin/topic'],
    ['工作树', '主工作树'],
  ])
  assert.equal(context.rows[1].note, '集成分支顶端')
  assert.equal(context.rows[2].note, '本地分支顶端 · 尚未合并进 main · 领先 2')
  assert.match(context.rows[4].note, /检出 topic · 2 个未提交文件 · D:\/repo/)
})

test('commit branch context distinguishes branch chains and fork points', () => {
  const topo = {
    main: 'main',
    main_sha: 'm',
    head: {sha: 'tip-b', branch: 'feat/b'},
    refs: [
      {sha: 'tip-b', group: 'branch', name: 'feat/b'},
    ],
    lanes: [
      {branch: 'feat/a', sha: 'tip-a', fork: 'base', merged: false, ahead: 2, behind: 0,
        commits: [{sha: 'shared'}, {sha: 'tip-a'}]},
      {branch: 'feat/b', sha: 'tip-b', fork: 'base', merged: false, ahead: 1, behind: 0,
        commits: [{sha: 'tip-b'}]},
    ],
    worktrees: [],
  }
  const shared = commitBranchContext(topo, 'shared')
  assert.deepEqual(shared.rows.map(row => [row.kind, row.name]), [
    ['所属分支', 'feat/a'],
  ])
  const base = commitBranchContext(topo, 'base')
  assert.deepEqual(base.rows.map(row => [row.kind, row.name]), [
    ['分叉点', 'feat/a'],
    ['分叉点', 'feat/b'],
  ])
  assert.match(base.rows[0].note, /与 main 的共同祖先 · 该分支尚未合并/)
})

test('commit branch context reports when no pointer explains a commit', () => {
  const context = commitBranchContext({
    main: 'main', head: {sha: 'other'}, refs: [], lanes: [], worktrees: [],
  }, 'orphan')
  assert.equal(context.empty, true)
  assert.match(context.summary, /没有分支、标签或工作树/)
})

test('a focused merged remote keeps its track while other history folds', () => {
  const commits = [
    {sha: 'head', parents: ['main']},
    {sha: 'main', parents: ['base']},
    {sha: 'old-side', parents: ['base']},
    {sha: 'base', parents: []},
  ]
  const topo = {
    main_sha: 'main', head: {sha: 'head'}, merged_remote_refs: ['origin/old-side'],
    filter: {branches: ['main', 'origin/old-side']},
    lanes: [],
    refs: [
      {sha: 'main', group: 'branch', name: 'main'},
      {sha: 'old-side', group: 'remote', name: 'origin/old-side'},
    ],
  }
  assert.deepEqual(foldMergedTracks(commits, topo).map(commit => commit.sha),
    ['head', 'main', 'old-side', 'base'])
})
