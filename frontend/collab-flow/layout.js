// frontend/collab-flow/layout.js
// Pure ESM module for state normalization, conflict matching, and ReactFlow graph building

/**
 * Normalizes main agent state to tone and label.
 * Returns { tone: 'running'|'user'|'failed'|'merged'|'blocked'|'done'|'idle', label: string }
 */
export function normalizeMainState(agent) {
  if (!agent) return { tone: 'idle', label: '空闲' };
  const rawStatus = (agent.status || agent.state || agent.tone || '').toLowerCase();
  
  if (rawStatus.includes('run') || rawStatus.includes('exec') || rawStatus.includes('active')) {
    return { tone: 'running', label: '执行中' };
  }
  if (rawStatus.includes('user') || rawStatus.includes('wait') || rawStatus.includes('review') || rawStatus.includes('approval')) {
    return { tone: 'user', label: '等待用户' };
  }
  if (rawStatus.includes('fail') || rawStatus.includes('error') || rawStatus.includes('exception')) {
    return { tone: 'failed', label: '失败' };
  }
  if (rawStatus.includes('block') || rawStatus.includes('conflict')) {
    return { tone: 'blocked', label: '阻塞冲突' };
  }
  if (rawStatus.includes('merge')) {
    return { tone: 'merged', label: '已合并' };
  }
  if (rawStatus.includes('done') || rawStatus.includes('complet') || rawStatus.includes('success')) {
    return { tone: 'done', label: '已完成' };
  }
  return { tone: 'idle', label: '空闲' };
}

/**
 * Normalizes sub-task state.
 */
export function normalizeSubTaskState(task) {
  if (!task) return { tone: 'idle', label: '空闲' };
  const rawStatus = (task.status || task.state || task.tone || '').toLowerCase();
  
  if (rawStatus.includes('run') || rawStatus.includes('exec') || rawStatus.includes('active')) {
    return { tone: 'running', label: '执行中' };
  }
  if (rawStatus.includes('fail') || rawStatus.includes('error')) {
    return { tone: 'failed', label: '失败' };
  }
  if (rawStatus.includes('done') || rawStatus.includes('success') || rawStatus.includes('complet')) {
    return { tone: 'done', label: '已完成' };
  }
  if (rawStatus.includes('user') || rawStatus.includes('wait')) {
    return { tone: 'user', label: '等待中' };
  }
  return { tone: 'idle', label: '空闲' };
}

/**
 * Normalizes conflict session state.
 */
export function normalizeConflictState(session) {
  if (!session) return { tone: 'blocked', label: '冲突阻塞' };
  const rawStatus = (session.status || session.state || session.tone || '').toLowerCase();
  
  if (rawStatus.includes('merge') || rawStatus.includes('resolved') || rawStatus.includes('done')) {
    return { tone: 'merged', label: '已解决合入' };
  }
  if (rawStatus.includes('run') || rawStatus.includes('resolv')) {
    return { tone: 'running', label: '解决中' };
  }
  return { tone: 'blocked', label: '冲突阻塞' };
}

/**
 * Matches conflict sessions related to a main agent.
 */
export function matchRelatedConflicts(mainAgent, conflicts = []) {
  if (!mainAgent) return [];
  const reqId = mainAgent.requirement_id || mainAgent.kanban_requirement_id;
  const wtPath = (mainAgent.worktree_path || mainAgent.worktree || '').toLowerCase();
  const agentId = String(mainAgent.id || '').toLowerCase();

  return conflicts.filter(c => {
    if (!c) return false;
    const cReqId = c.requirement_id || c.kanban_requirement_id;
    if (reqId && cReqId && String(cReqId) === String(reqId)) return true;
    
    const cWt = (c.worktree_path || c.worktree || '').toLowerCase();
    if (wtPath && cWt && (cWt.includes(wtPath) || wtPath.includes(cWt))) return true;

    const cAgentId = String(c.agent_id || c.main_agent_id || '').toLowerCase();
    if (agentId && cAgentId && cAgentId === agentId) return true;

    return false;
  });
}

/**
 * Builds overview graph containing only main agent nodes in grid layout.
 */
export function buildOverviewGraph(mainAgents = [], conflicts = [], options = {}) {
  let list = Array.isArray(mainAgents) ? [...mainAgents] : [];

  if (options.filterMode === 'active') {
    list = list.filter(a => {
      const st = normalizeMainState(a).tone;
      return ['running', 'user', 'failed', 'blocked'].includes(st);
    });
  }

  // Sorting: running > user/wait > failed/blocked > done/merged > idle
  const score = (tone) => {
    switch (tone) {
      case 'running': return 5;
      case 'user': return 4;
      case 'failed': return 3;
      case 'blocked': return 3;
      case 'done': return 2;
      case 'merged': return 2;
      default: return 1;
    }
  };

  list.sort((a, b) => {
    const sA = score(normalizeMainState(a).tone);
    const sB = score(normalizeMainState(b).tone);
    if (sA !== sB) return sB - sA;
    return String(b.id || '').localeCompare(String(a.id || ''));
  });

  const cardWidth = 304;
  const cardHeight = 164;
  const gapX = options.gapX ?? 110;
  const gapY = options.gapY ?? 92;
  const maxCols = Math.max(1, options.columns ?? 3);
  const cols = Math.min(maxCols, Math.max(1, list.length));

  const nodes = list.map((agent, index) => {
    const col = index % cols;
    const row = Math.floor(index / cols);
    const itemsInRow = Math.min(cols, list.length - row * cols);
    const rowWidth = itemsInRow * cardWidth + (itemsInRow - 1) * gapX;
    const x = -rowWidth / 2 + col * (cardWidth + gapX);
    const y = row * (cardHeight + gapY);

    const tasks = agent.context_packet?.tasks || agent.tasks || [];
    const totalTasks = tasks.length;
    const runningTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'running').length;
    const doneTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'done').length;
    const failedTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'failed').length;
    
    const related = matchRelatedConflicts(agent, conflicts);
    const isCurrent = options.currentAgentId && String(options.currentAgentId) === String(agent.id);

    return {
      id: 'main:' + agent.id,
      type: 'mainAgentNode',
      position: { x, y },
      data: {
        agent,
        stateInfo: normalizeMainState(agent),
        subtaskStats: { total: totalTasks, running: runningTasks, done: doneTasks, failed: failedTasks },
        conflictCount: related.length,
        isCurrent: Boolean(isCurrent),
        focused: false
      }
    };
  });

  return { nodes, edges: [] };
}

function taskTimestamp(task, fallbackIndex) {
  const raw = task?.created || task?.created_at || task?.started || task?.started_at || task?.timestamp;
  const parsed = raw ? Date.parse(raw) : NaN;
  return Number.isFinite(parsed) ? parsed : fallbackIndex;
}

function taskDependencies(task) {
  const deps = [];
  const rawList = task?.depends_on || task?.dependsOn || task?.dependencies || [];
  if (Array.isArray(rawList)) {
    rawList.forEach(dep => {
      if (dep !== null && dep !== undefined && dep !== '') deps.push(String(dep));
    });
  }
  const parent = task?.parent_task_id || task?.parentId;
  if (parent !== null && parent !== undefined && parent !== '') {
    deps.push(String(parent));
  }
  return [...new Set(deps)];
}

/**
 * Computes topological layers (Kahn's algorithm) for sub-tasks.
 * Falls back to explicit stage / chronological order when no dependency links exist.
 */
function computeTaskTopologyLayers(tasks) {
  const indexed = tasks.map((task, idx) => ({
    task,
    idx,
    id: String(task?.id || `task-${idx}`),
    ts: taskTimestamp(task, idx),
  }));
  const byId = new Map(indexed.map(item => [item.id, item]));
  const inDegree = new Map(indexed.map(item => [item.id, 0]));
  const dependents = new Map(indexed.map(item => [item.id, []]));
  const validParents = new Map(indexed.map(item => [item.id, []]));

  for (const item of indexed) {
    const deps = taskDependencies(item.task).filter(depId => depId !== item.id && byId.has(depId));
    validParents.set(item.id, deps);
    inDegree.set(item.id, deps.length);
    for (const depId of deps) {
      dependents.get(depId).push(item.id);
    }
  }

  const layerOf = new Map();
  const queue = indexed
    .filter(item => inDegree.get(item.id) === 0)
    .sort((a, b) => a.ts - b.ts || a.idx - b.idx)
    .map(item => item.id);

  for (const id of queue) {
    const rawStage = Number(byId.get(id)?.task?.stage);
    layerOf.set(id, Number.isFinite(rawStage) && rawStage > 0 ? Math.round(rawStage) - 1 : 0);
  }

  const visited = new Set();
  while (queue.length > 0) {
    const currentId = queue.shift();
    if (visited.has(currentId)) continue;
    visited.add(currentId);
    const currentLayer = layerOf.get(currentId) || 0;

    for (const nextId of dependents.get(currentId) || []) {
      const nextLayer = Math.max(layerOf.get(nextId) ?? 0, currentLayer + 1);
      layerOf.set(nextId, nextLayer);
      const remaining = (inDegree.get(nextId) || 1) - 1;
      inDegree.set(nextId, remaining);
      if (remaining <= 0) {
        queue.push(nextId);
      }
    }
  }

  // Handle any cyclic tasks safely by placing them at the end in chronological order
  const maxLayer = layerOf.size > 0 ? Math.max(...layerOf.values()) : 0;
  for (const item of indexed) {
    if (!layerOf.has(item.id)) {
      layerOf.set(item.id, maxLayer + 1);
    }
  }

  const layerMap = new Map();
  for (const item of indexed) {
    const layer = layerOf.get(item.id) || 0;
    if (!layerMap.has(layer)) layerMap.set(layer, []);
    layerMap.get(layer).push(item);
  }

  const sortedLayerKeys = [...layerMap.keys()].sort((a, b) => a - b);
  const layers = sortedLayerKeys.map(k =>
    layerMap.get(k).sort((a, b) => a.ts - b.ts || a.idx - b.idx)
  );

  return { layers, validParents };
}

/**
 * Builds focused flow graph for a single main agent and its downstream sub-agents & conflict sessions.
 * Uses smooth bezier curves ('default') and generous topological spacing.
 * Supports optional compact options (e.g. single-column mobile layout) without changing defaults.
 */
export function buildFocusedFlowGraph(mainAgent, relatedConflicts = [], options = {}) {
  if (!mainAgent) return { nodes: [], edges: [] };

  const nodes = [];
  const edges = [];

  const mainCardW = 304;
  const subCardW = 288;
  const subGapX = options.gapX ?? 96;
  const layerGapY = options.layerGapY ?? 260;
  const maxColsPerRow = Math.max(1, options.maxColsPerRow ?? 4);
  const conflictColumns = Math.max(1, options.conflictColumns ?? relatedConflicts.length);

  const mainState = normalizeMainState(mainAgent);
  const tasks = mainAgent.context_packet?.tasks || mainAgent.tasks || [];
  const totalTasks = tasks.length;
  const runningTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'running').length;
  const doneTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'done').length;
  const failedTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'failed').length;

  // Root main agent centered at x = 0 axis
  nodes.push({
    id: 'main:' + mainAgent.id,
    type: 'mainAgentNode',
    position: { x: -mainCardW / 2, y: 0 },
    data: {
      agent: mainAgent,
      stateInfo: mainState,
      subtaskStats: { total: totalTasks, running: runningTasks, done: doneTasks, failed: failedTasks },
      conflictCount: relatedConflicts.length,
      focused: true,
      isCurrent: true
    }
  });

  let currentY = layerGapY;

  if (tasks.length === 0 && relatedConflicts.length === 0) {
    const emptyW = 288;
    nodes.push({
      id: 'empty:' + mainAgent.id,
      type: 'emptyFlowNode',
      position: { x: -emptyW / 2, y: currentY },
      data: { agent: mainAgent }
    });
    edges.push({
      id: `e-main-empty-${mainAgent.id}`,
      source: 'main:' + mainAgent.id,
      target: 'empty:' + mainAgent.id,
      type: 'default',
      animated: false,
      style: { stroke: '#7b8aa3', strokeWidth: 1.8 }
    });
  } else {
    const { layers, validParents } = computeTaskTopologyLayers(tasks);
    const hasOutgoing = new Set();

    for (const layerItems of layers) {
      const subRows = Math.ceil(layerItems.length / maxColsPerRow);
      for (let r = 0; r < subRows; r++) {
        const slice = layerItems.slice(r * maxColsPerRow, (r + 1) * maxColsPerRow);
        const rowWidth = slice.length * subCardW + (slice.length - 1) * subGapX;
        slice.forEach((item, colIdx) => {
          const x = -rowWidth / 2 + colIdx * (subCardW + subGapX);
          const y = currentY + r * layerGapY;
          const subState = normalizeSubTaskState(item.task);

          nodes.push({
            id: 'sub:' + item.id,
            type: 'subAgentNode',
            position: { x, y },
            data: {
              task: item.task,
              stateInfo: subState,
              parentAgent: mainAgent
            }
          });

          const isRunning = subState.tone === 'running';
          const isFailed = subState.tone === 'failed';
          const isDone = subState.tone === 'done';
          const edgeStyle = {
            stroke: isFailed ? '#c4453d' : (isRunning ? '#4176e6' : (isDone ? '#1f7a5c' : '#7b8aa3')),
            strokeWidth: isRunning ? 2.4 : 1.8
          };

          const parents = validParents.get(item.id) || [];
          if (parents.length > 0) {
            parents.forEach(depId => {
              hasOutgoing.add(depId);
              edges.push({
                id: `e-sub-${depId}-sub-${item.id}`,
                source: 'sub:' + depId,
                target: 'sub:' + item.id,
                type: 'default',
                animated: isRunning,
                style: edgeStyle
              });
            });
          } else {
            edges.push({
              id: `e-main-sub-${item.id}`,
              source: 'main:' + mainAgent.id,
              target: 'sub:' + item.id,
              type: 'default',
              animated: isRunning,
              style: edgeStyle
            });
          }
        });
      }
      currentY += subRows * layerGapY;
    }

    // Bottom layer: Conflict sessions centered horizontally
    if (relatedConflicts.length > 0) {
      const confCardW = 300;
      const confGapX = 96;
      const confCols = Math.min(conflictColumns, relatedConflicts.length);
      const leafTasks = tasks.length > 0
        ? tasks.map((t, idx) => String(t?.id || `task-${idx}`)).filter(id => !hasOutgoing.has(id))
        : [];

      relatedConflicts.forEach((conf, idx) => {
        const confRow = Math.floor(idx / confCols);
        const confCol = idx % confCols;
        const itemsInRow = Math.min(confCols, relatedConflicts.length - confRow * confCols);
        const confRowWidth = itemsInRow * confCardW + (itemsInRow - 1) * confGapX;
        const x = -confRowWidth / 2 + confCol * (confCardW + confGapX);
        const y = currentY + confRow * layerGapY;
        const confState = normalizeConflictState(conf);
        const confId = conf.id || `conf-${idx}`;

        nodes.push({
          id: 'conflict:' + confId,
          type: 'conflictAgentNode',
          position: { x, y },
          data: {
            conflict: conf,
            stateInfo: confState
          }
        });

        const edgeStyle = {
          stroke: confState.tone === 'merged' ? '#1f7a5c' : (confState.tone === 'running' ? '#4176e6' : '#9a6a12'),
          strokeWidth: 2
        };

        if (leafTasks.length > 0 && leafTasks.length <= 4) {
          leafTasks.forEach(leafId => {
            edges.push({
              id: `e-sub-${leafId}-conf-${confId}`,
              source: 'sub:' + leafId,
              target: 'conflict:' + confId,
              type: 'default',
              animated: confState.tone === 'running',
              style: edgeStyle
            });
          });
        } else {
          edges.push({
            id: `e-main-conf-${confId}`,
            source: 'main:' + mainAgent.id,
            target: 'conflict:' + confId,
            type: 'default',
            animated: confState.tone === 'running',
            style: edgeStyle
          });
        }
      });
    }
  }

  return { nodes, edges };
}
