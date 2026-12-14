import test from 'node:test'
import assert from 'node:assert/strict'
import {
  graphGeometry, layoutGraph, colorFor, foldMergedTracks, LANE_COLORS,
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
