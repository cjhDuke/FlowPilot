import test from 'node:test';
import assert from 'node:assert';
import { normalizeMainState, normalizeSubTaskState, normalizeConflictState, matchRelatedConflicts, buildOverviewGraph, buildFocusedFlowGraph } from './layout.js';

test('normalizeMainState correctly classifies states', () => {
  assert.deepEqual(normalizeMainState({ status: 'running' }), { tone: 'running', label: '执行中' });
  assert.deepEqual(normalizeMainState({ status: 'wait_user' }), { tone: 'user', label: '等待用户' });
  assert.deepEqual(normalizeMainState({ status: 'failed' }), { tone: 'failed', label: '失败' });
  assert.deepEqual(normalizeMainState({ status: 'done' }), { tone: 'done', label: '已完成' });
});

test('matchRelatedConflicts matches by requirement_id and worktree', () => {
  const agent = { id: 1, requirement_id: 'req-100', worktree_path: 'feat-a' };
  const conflicts = [
    { id: 'c1', requirement_id: 'req-100' },
    { id: 'c2', worktree_path: 'feat-a' },
    { id: 'c3', requirement_id: 'req-999' }
  ];
  const matched = matchRelatedConflicts(agent, conflicts);
  assert.equal(matched.length, 2);
  assert.equal(matched[0].id, 'c1');
  assert.equal(matched[1].id, 'c2');
});

test('buildOverviewGraph produces main agent nodes without unfolding subtasks', () => {
  const agents = [
    { id: 1, status: 'running', title: 'Task 1', context_packet: { tasks: [{ id: 't1', status: 'running' }] } },
    { id: 2, status: 'done', title: 'Task 2' }
  ];
  const { nodes, edges } = buildOverviewGraph(agents, []);
  assert.equal(nodes.length, 2);
  assert.equal(edges.length, 0);
  assert.equal(nodes[0].type, 'mainAgentNode');
  assert.equal(nodes[0].data.subtaskStats.total, 1);
});

test('buildFocusedFlowGraph produces root main agent and downstream subagents', () => {
  const agent = {
    id: 1,
    status: 'running',
    title: 'Main Feature',
    context_packet: {
      tasks: [
        { id: 't1', status: 'running', title: 'Sub 1' },
        { id: 't2', status: 'done', title: 'Sub 2' }
      ]
    }
  };
  const conflicts = [{ id: 'c1', requirement_id: 'req-x' }];
  const { nodes, edges } = buildFocusedFlowGraph(agent, conflicts);
  assert.ok(nodes.length >= 3);
  assert.equal(nodes[0].type, 'mainAgentNode');
  assert.equal(nodes[0].data.focused, true);
  assert.equal(nodes[1].type, 'subAgentNode');
  assert.ok(edges.length >= 2);
});
