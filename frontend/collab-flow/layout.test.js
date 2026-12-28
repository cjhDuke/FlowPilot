import test from 'node:test';
import assert from 'node:assert';
import {
  normalizeMainState,
  normalizeSubTaskState,
  normalizeConflictState,
  subtaskTypeLabel,
  matchRelatedConflicts,
  MAIN_AGENT_STATUS_FILTERS,
  ACTIVE_MAIN_TONES,
  buildOverviewGraph,
  buildFocusedFlowGraph,
  buildExpandedGraph,
  calculateInitialViewport,
  getGraphBounds,
  tasksOf,
} from './layout.js';

test('subtaskTypeLabel prefers backend title and degrades safely', () => {
  assert.equal(subtaskTypeLabel({ task_type: 'code_research', task_title: '代码调研' }), '代码调研');
  assert.equal(subtaskTypeLabel({ task_type: 'future_custom_type' }), 'future_custom_type');
  assert.equal(subtaskTypeLabel({}), '未分类');
  assert.equal(subtaskTypeLabel({ task_type: ' ', task_title: ' ' }), '未分类');
});

test('normalizeMainState correctly classifies states', () => {
  assert.deepEqual(normalizeMainState({ status: 'running' }), { tone: 'running', label: '执行中' });
  assert.deepEqual(normalizeMainState({ status: 'queued' }), { tone: 'queued', label: '排队中' });
  assert.deepEqual(normalizeMainState({ status: 'wait_user' }), { tone: 'user', label: '等待用户' });
  assert.deepEqual(normalizeMainState({ status: 'failed' }), { tone: 'failed', label: '失败' });
  assert.deepEqual(normalizeMainState({ status: 'done' }), { tone: 'done', label: '已完成' });
  assert.deepEqual(normalizeMainState({ status: 'waiting' }), { tone: 'user', label: '等待发送' });
  assert.deepEqual(
    normalizeMainState({ status: 'done', requirement_status: 'ready' }),
    { tone: 'merge', label: '待合并' },
  );
});

test('normalizeSubTaskState keeps queued separate and reports executor return honestly', () => {
  assert.deepEqual(normalizeSubTaskState({ status: 'queued' }), { tone: 'queued', label: '排队中' });
  assert.deepEqual(normalizeSubTaskState({ status: 'done' }), { tone: 'done', label: '执行器已返回' });
});

test('tasksOf prefers backend task_states and falls back to legacy tasks', () => {
  const states = {
    t1: { id: 't1', status: 'queued' },
    t2: { id: 't2', status: 'done' },
  };
  assert.deepEqual(tasksOf({
    context_packet: {
      task_states: states,
      tasks: [{ id: 'legacy', status: 'running' }],
    },
  }), Object.values(states));
  assert.deepEqual(tasksOf({ tasks: [{ id: 'legacy' }] }), [{ id: 'legacy' }]);
});

test('buildOverviewGraph counts queued tasks separately from running tasks', () => {
  const { nodes } = buildOverviewGraph([{
    id: 1,
    status: 'running',
    context_packet: {
      task_states: {
        queued: { id: 'queued', status: 'queued' },
        running: { id: 'running', status: 'running' },
        returned: { id: 'returned', status: 'done' },
      },
    },
  }], []);
  assert.deepEqual(nodes[0].data.subtaskStats, {
    total: 3,
    queued: 1,
    running: 1,
    done: 1,
    failed: 0,
  });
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

test('buildOverviewGraph keeps pending-merge agents in the active status filter', () => {
  const agents = [
    { id: 1, status: 'done', requirement_status: 'ready', title: 'Ready to merge' },
    { id: 2, status: 'done', requirement_status: 'done', title: 'Completed' },
  ];
  const { nodes } = buildOverviewGraph(agents, [], { statusTones: ACTIVE_MAIN_TONES });
  assert.equal(nodes.length, 1);
  assert.equal(nodes[0].data.agent.id, 1);
  assert.deepEqual(nodes[0].data.stateInfo, { tone: 'merge', label: '待合并' });
});

test('buildOverviewGraph filters status tones and treats an omitted filter as all', () => {
  const agents = [
    { id: 'run', status: 'running', title: 'Running' },
    { id: 'wait', status: 'user', title: 'Waiting' },
    { id: 'merge', status: 'done', requirement_status: 'ready', title: 'Merge' },
    { id: 'fail', status: 'failed', title: 'Failed' },
    { id: 'conflict', status: 'blocked', title: 'Blocked' },
    { id: 'done', status: 'done', title: 'Done' },
    { id: 'merged', status: 'merged', title: 'Merged' },
    { id: 'idle', status: 'cancelled', title: 'Idle' },
  ];

  const allNodes = buildOverviewGraph(agents, []).nodes;
  assert.equal(allNodes.length, 8);

  const activeNodes = buildOverviewGraph(agents, [], { statusTones: new Set(ACTIVE_MAIN_TONES) }).nodes;
  assert.deepEqual(
    new Set(activeNodes.map(node => node.data.agent.id)),
    new Set(['run', 'wait', 'merge', 'fail', 'conflict']),
  );

  const doneFilter = MAIN_AGENT_STATUS_FILTERS.find(filter => filter.id === 'done');
  const completedNodes = buildOverviewGraph(agents, [], { statusTones: doneFilter.tones }).nodes;
  assert.deepEqual(
    new Set(completedNodes.map(node => node.data.agent.id)),
    new Set(['done', 'merged']),
  );
});

test('buildOverviewGraph returns no nodes for empty status tone filters', () => {
  const agents = [
    { id: 1, status: 'running', title: 'Running' },
    { id: 2, status: 'done', title: 'Done' },
  ];

  assert.deepEqual(buildOverviewGraph(agents, [], { statusTones: [] }).nodes, []);
  assert.deepEqual(buildOverviewGraph(agents, [], { statusTones: new Set() }).nodes, []);
});

test('buildOverviewGraph keeps queued main agents in the active filter above done', () => {
  const agents = [
    { id: 1, status: 'done', title: 'Completed' },
    { id: 2, status: 'queued', title: 'Waiting for capacity' },
  ];
  const { nodes } = buildOverviewGraph(agents, [], { filterMode: 'active' });
  assert.equal(nodes.length, 1);
  assert.equal(nodes[0].data.agent.id, 2);
  assert.deepEqual(nodes[0].data.stateInfo, { tone: 'queued', label: '排队中' });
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
  assert.ok(edges.every(e => e.type === 'default'), 'all edges should use smooth bezier curves');
});

test('buildFocusedFlowGraph orders dependent tasks topologically with generous spacing', () => {
  const agent = {
    id: 2,
    status: 'running',
    title: 'Pipeline',
    context_packet: {
      tasks: [
        { id: 't2', status: 'queued', title: 'Step 2', depends_on: ['t1'] },
        { id: 't1', status: 'done', title: 'Step 1' },
        { id: 't3', status: 'queued', title: 'Step 3', depends_on: ['t2'] }
      ]
    }
  };
  const { nodes, edges } = buildFocusedFlowGraph(agent, []);
  const byId = new Map(nodes.map(n => [n.id, n]));
  assert.ok(byId.get('sub:t1').position.y > byId.get('main:2').position.y + 200);
  assert.ok(byId.get('sub:t2').position.y > byId.get('sub:t1').position.y + 200);
  assert.ok(byId.get('sub:t3').position.y > byId.get('sub:t2').position.y + 200);
  assert.ok(edges.some(e => e.source === 'sub:t1' && e.target === 'sub:t2' && e.type === 'default'));
  assert.ok(edges.some(e => e.source === 'sub:t2' && e.target === 'sub:t3' && e.type === 'default'));
});

test('calculateInitialViewport chooses zoom from layout and actual canvas size', () => {
  const agents = [
    { id: 1, status: 'running', title: 'One' },
    { id: 2, status: 'done', title: 'Two' },
    { id: 3, status: 'waiting', title: 'Three' },
  ];
  const overview = buildOverviewGraph(agents, []);
  const smallCanvas = calculateInitialViewport(overview.nodes, { width: 600, height: 400 }, { maxZoom: 1 });
  const largeCanvas = calculateInitialViewport(overview.nodes, { width: 1600, height: 1000 }, { maxZoom: 1 });
  assert.equal(smallCanvas.fitted, true);
  assert.equal(largeCanvas.fitted, true);
  assert.ok(smallCanvas.zoom > 0 && smallCanvas.zoom <= 1);
  assert.ok(largeCanvas.zoom > smallCanvas.zoom, 'larger canvas should use a larger zoom for the same layout');
  assert.ok(Number.isFinite(smallCanvas.x) && Number.isFinite(smallCanvas.y));

  const expandedAgents = agents.map(agent => ({
    ...agent,
    context_packet: {
      tasks: Array.from({ length: 8 }, (_, index) => ({
        id: `t-${agent.id}-${index}`,
        status: index === 0 ? 'running' : 'done',
        title: `Task ${index}`,
      })),
    },
  }));
  const expanded = buildExpandedGraph(expandedAgents, []);
  const expandedViewport = calculateInitialViewport(expanded.nodes, { width: 1200, height: 720 }, { maxZoom: 1 });
  const overviewViewport = calculateInitialViewport(
    buildOverviewGraph(expandedAgents, []).nodes,
    { width: 1200, height: 720 },
    { maxZoom: 1 },
  );
  assert.equal(expandedViewport.fitted, true);
  assert.ok(expandedViewport.zoom < overviewViewport.zoom, 'dense expanded layout should zoom out further');
});

test('buildExpandedGraph shows every main agent and all of its subagents at once', () => {
  const agents = [
    {
      id: 1,
      status: 'running',
      title: 'Main One',
      context_packet: {
        tasks: [
          { id: 't1', status: 'running', title: 'Sub 1' },
          { id: 't2', status: 'done', title: 'Sub 2', depends_on: ['t1'] },
        ],
      },
    },
    {
      id: 2,
      status: 'waiting',
      title: 'Main Two',
      context_packet: {
        tasks: [{ id: 't1', status: 'queued', title: 'Shared task id' }],
      },
    },
  ];
  const conflicts = [{ id: 'c1', requirement_id: undefined, title: 'Conflict' }];
  const { nodes, edges } = buildExpandedGraph(agents, conflicts);

  const mainNodes = nodes.filter(node => node.type === 'mainAgentNode');
  const subNodes = nodes.filter(node => node.type === 'subAgentNode');
  assert.equal(mainNodes.length, 2);
  assert.equal(subNodes.length, 3, 'all subagents across all main agents should be present');
  assert.ok(mainNodes.every(node => node.data.expandedAll === true));
  assert.equal(new Set(subNodes.map(node => node.id)).size, 3, 'task node ids must stay unique across groups');
  assert.ok(edges.some(edge => edge.source === 'main:1' && edge.target === 'sub:1:t1'));
  assert.ok(edges.some(edge => edge.source === 'sub:1:t1' && edge.target === 'sub:1:t2'));
  assert.ok(edges.some(edge => edge.source === 'main:2' && edge.target === 'sub:2:t1'));

  const nodeIds = new Set(nodes.map(node => node.id));
  assert.ok(edges.every(edge => nodeIds.has(edge.source) && nodeIds.has(edge.target)));

  const groupBounds = (agentId) => getGraphBounds(nodes.filter(node =>
    node.id === `main:${agentId}` || node.id.startsWith(`sub:${agentId}:`)));
  const first = groupBounds(1);
  const second = groupBounds(2);
  const separated = first.maxX < second.minX || second.maxX < first.minX
    || first.maxY < second.minY || second.maxY < first.minY;
  assert.ok(separated, 'main agent groups should not overlap');
});

test('buildExpandedGraph handles agents without tasks and empty input safely', () => {
  assert.deepEqual(buildExpandedGraph([], []), { nodes: [], edges: [] });
  const { nodes, edges } = buildExpandedGraph([
    { id: 1, status: 'idle', title: 'No Tasks' },
    { id: 2, status: 'done', title: 'Also Empty' },
  ], []);
  assert.equal(nodes.length, 2);
  assert.equal(edges.length, 0);
  assert.ok(nodes.every(node => node.type === 'mainAgentNode'));
});

test('buildExpandedGraph filters main agents and their subagents by status tones', () => {
  const agents = [
    {
      id: 1,
      status: 'running',
      title: 'Running',
      context_packet: {
        tasks: [
          { id: 'a', status: 'running', title: 'Sub A' },
          { id: 'b', status: 'done', title: 'Sub B' },
        ],
      },
    },
    {
      id: 2,
      status: 'done',
      title: 'Done',
      context_packet: { tasks: [{ id: 'c', status: 'done', title: 'Sub C' }] },
    },
    {
      id: 3,
      status: 'merged',
      title: 'Merged',
      context_packet: { tasks: [{ id: 'd', status: 'done', title: 'Sub D' }] },
    },
  ];

  const expanded = buildExpandedGraph(agents, [], { statusTones: new Set(['done', 'merged']) });
  const mainNodes = expanded.nodes.filter(node => node.type === 'mainAgentNode');
  const subNodes = expanded.nodes.filter(node => node.type === 'subAgentNode');
  assert.deepEqual(mainNodes.map(node => node.data.agent.id).sort(), [2, 3]);
  assert.equal(subNodes.length, 2);
  assert.ok(subNodes.every(node => [2, 3].includes(node.data.parentAgent.id)));
  const nodeIds = new Set(expanded.nodes.map(node => node.id));
  assert.ok(expanded.edges.every(edge => nodeIds.has(edge.source) && nodeIds.has(edge.target)));

  assert.deepEqual(buildExpandedGraph(agents, [], { statusTones: new Set() }), { nodes: [], edges: [] });
});
