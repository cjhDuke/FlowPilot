// frontend/collab-flow/layout.js
// Pure ESM module for state normalization, conflict matching, and ReactFlow graph building

const MAIN_AGENT_STATES = {
  needs_selection: { tone: 'idle', label: '待选择执行器' },
  waiting: { tone: 'user', label: '等待发送' },
  queued: { tone: 'queued', label: '排队中' },
  running: { tone: 'running', label: '执行中' },
  error: { tone: 'failed', label: '执行失败' },
  cancelled: { tone: 'idle', label: '已取消' },
  timeout: { tone: 'failed', label: '已超时' },
  done: { tone: 'done', label: '已完成' },
  failed: { tone: 'failed', label: '失败' },
};

/**
 * Normalizes main agent state to tone and label.
 * Returns { tone: 'running'|'user'|'merge'|'failed'|'merged'|'blocked'|'done'|'idle', label: string }
 */
export function normalizeMainState(agent) {
  if (!agent) return { tone: 'idle', label: '空闲' };
  const rawStatus = (agent.status || agent.state || agent.tone || '').toLowerCase();
  const requirementStatus = String(agent.requirement_status || '').toLowerCase();
  const runStatus = String(agent.run_status || '').toLowerCase();
  const queueStatus = String(agent.queue_status || '').toLowerCase();
  const backendLabel = String(agent.status_label || '').trim();
  const withLabel = state => backendLabel ? { ...state, label: backendLabel } : state;

  if (rawStatus === 'done' && requirementStatus === 'ready') {
    return { tone: 'merge', label: '待合并' };
  }
  if (queueStatus === 'cancelling' || runStatus === 'cancelling') {
    return { tone: 'running', label: '取消中' };
  }
  if (queueStatus === 'running' && rawStatus === 'queued' && ['', 'idle', 'queued'].includes(runStatus)) {
    return withLabel({ tone: 'running', label: '执行中' });
  }
  if (queueStatus === 'queued' && rawStatus === 'queued' && !['starting', 'dispatching', 'running'].includes(runStatus)) {
    return withLabel({ tone: 'queued', label: '排队中' });
  }

  if (MAIN_AGENT_STATES[rawStatus]) return withLabel(MAIN_AGENT_STATES[rawStatus]);
  
  if (rawStatus.includes('run') || rawStatus.includes('exec') || rawStatus.includes('active')) {
    return withLabel({ tone: 'running', label: '执行中' });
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
  const backendLabel = String(task.status_label || '').trim();
  const withLabel = state => backendLabel ? { ...state, label: backendLabel } : state;
  if (rawStatus === 'queued') return withLabel({ tone: 'queued', label: '排队中' });
  if (rawStatus === 'running') return withLabel({ tone: 'running', label: '执行中' });
  if (rawStatus === 'done') return withLabel({ tone: 'done', label: '执行器已返回' });
  if (rawStatus === 'failed') return withLabel({ tone: 'failed', label: '执行失败' });
  if (rawStatus === 'cancelled') return withLabel({ tone: 'idle', label: '已取消' });
  if (rawStatus.includes('run') || rawStatus.includes('exec') || rawStatus.includes('active')) {
    return { tone: 'running', label: '执行中' };
  }
  if (rawStatus.includes('fail') || rawStatus.includes('error')) {
    return { tone: 'failed', label: '失败' };
  }
  if (rawStatus.includes('done') || rawStatus.includes('success') || rawStatus.includes('complet')) {
    return { tone: 'done', label: '执行器已返回' };
  }
  if (rawStatus.includes('user') || rawStatus.includes('wait')) {
    return { tone: 'user', label: '等待中' };
  }
  return { tone: 'idle', label: '空闲' };
}

export function tasksOf(agent) {
  const states = agent?.context_packet?.task_states
  if (states && typeof states === 'object' && !Array.isArray(states)) {
    const values = Object.values(states).filter(item => item && typeof item === 'object')
    if (values.length) return values
  }
  const tasks = agent?.context_packet?.tasks ?? agent?.tasks
  return Array.isArray(tasks) ? tasks : []
}

export function subtaskTypeLabel(task) {
  const taskType = task?.task_type == null ? '' : String(task.task_type).trim();
  if (!taskType) return '未分类';
  const taskTitle = task?.task_title == null ? '' : String(task.task_title).trim();
  return taskTitle || taskType;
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
  const conflictList = Array.isArray(conflicts) ? conflicts : [];
  const reqId = mainAgent.requirement_id || mainAgent.kanban_requirement_id;
  const wtPath = (mainAgent.worktree_path || mainAgent.worktree || '').toLowerCase();
  const agentId = String(mainAgent.id || '').toLowerCase();

  return conflictList.filter(c => {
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

export const ACTIVE_MAIN_TONES = Object.freeze(['running', 'queued', 'merge', 'user', 'failed', 'blocked']);

export const MAIN_AGENT_STATUS_FILTERS = Object.freeze([
  Object.freeze({ id: 'running', label: '执行中', tones: Object.freeze(['running']) }),
  Object.freeze({ id: 'queued', label: '排队中', tones: Object.freeze(['queued']) }),
  Object.freeze({ id: 'user', label: '待办', tones: Object.freeze(['user']) }),
  Object.freeze({ id: 'merge', label: '待合并', tones: Object.freeze(['merge']) }),
  Object.freeze({ id: 'failed', label: '失败', tones: Object.freeze(['failed']) }),
  Object.freeze({ id: 'blocked', label: '冲突', tones: Object.freeze(['blocked']) }),
  Object.freeze({ id: 'done', label: '已完成', tones: Object.freeze(['done', 'merged']) }),
  Object.freeze({ id: 'idle', label: '空闲', tones: Object.freeze(['idle']) }),
]);

function filterMainAgentsForDisplay(mainAgents, statusTones) {
  const list = Array.isArray(mainAgents) ? [...mainAgents] : [];
  if (statusTones == null) return list;
  const tones = statusTones instanceof Set
    ? statusTones
    : typeof statusTones === 'string'
      ? new Set([statusTones])
      : Array.isArray(statusTones)
        ? new Set(statusTones)
        : null;
  if (!tones) return list;
  return list.filter(agent => tones.has(normalizeMainState(agent).tone));
}

function mainAgentPriority(tone) {
  switch (tone) {
    case 'running': return 5;
    case 'queued': return 4;
    case 'merge': return 4;
    case 'user': return 4;
    case 'failed': return 3;
    case 'blocked': return 3;
    case 'done': return 2;
    case 'merged': return 2;
    default: return 1;
  }
}

function sortMainAgentsForDisplay(list) {
  return list.sort((a, b) => {
    const sA = mainAgentPriority(normalizeMainState(a).tone);
    const sB = mainAgentPriority(normalizeMainState(b).tone);
    if (sA !== sB) return sB - sA;
    return String(b.id || '').localeCompare(String(a.id || ''));
  });
}

export const NODE_SIZE_ESTIMATES = {
  mainAgentNode: { width: 304, height: 210 },
  subAgentNode: { width: 288, height: 224 },
  conflictAgentNode: { width: 300, height: 170 },
  emptyFlowNode: { width: 320, height: 200 },
};

const DEFAULT_NODE_SIZE = { width: 288, height: 200 };
const DEFAULT_CANVAS_SIZE = { width: 1280, height: 720 };
const DEFAULT_INITIAL_MIN_ZOOM = 0.2;
const DEFAULT_INITIAL_MAX_ZOOM = 1.08;

export function estimateNodeSize(node) {
  return NODE_SIZE_ESTIMATES[node?.type] || DEFAULT_NODE_SIZE;
}

export function getGraphBounds(nodes = []) {
  if (!Array.isArray(nodes) || nodes.length === 0) return null;
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  for (const node of nodes) {
    if (!node || !node.position) continue;
    const x = Number(node.position.x);
    const y = Number(node.position.y);
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    const size = estimateNodeSize(node);
    minX = Math.min(minX, x);
    minY = Math.min(minY, y);
    maxX = Math.max(maxX, x + size.width);
    maxY = Math.max(maxY, y + size.height);
  }

  if (!Number.isFinite(minX) || !Number.isFinite(minY) || !Number.isFinite(maxX) || !Number.isFinite(maxY)) {
    return null;
  }

  return { minX, minY, maxX, maxY, width: maxX - minX, height: maxY - minY };
}

function clampNumber(value, min, max, fallback) {
  const num = Number(value);
  if (!Number.isFinite(num)) return fallback;
  return Math.min(max, Math.max(min, num));
}

/**
 * Calculates an initial viewport from estimated node sizes and the real canvas dimensions.
 * Reserves room for the floating Liquid Glass toolbars, then fits and centres the graph.
 */
export function calculateInitialViewport(nodes = [], canvasSize = {}, options = {}) {
  const minZoom = clampNumber(options.minZoom, 0.05, 2, DEFAULT_INITIAL_MIN_ZOOM);
  const maxZoom = Math.max(minZoom, clampNumber(options.maxZoom, 0.1, 3, DEFAULT_INITIAL_MAX_ZOOM));
  const defaultZoom = clampNumber(options.defaultZoom, minZoom, maxZoom, Math.min(1, maxZoom));

  const fallbackSize = options.fallbackSize || DEFAULT_CANVAS_SIZE;
  const rawWidth = Number(canvasSize?.width);
  const rawHeight = Number(canvasSize?.height);
  const hasMeasuredCanvas = Number.isFinite(rawWidth) && rawWidth > 0 && Number.isFinite(rawHeight) && rawHeight > 0;
  const width = hasMeasuredCanvas ? rawWidth : clampNumber(fallbackSize.width, 320, 10000, DEFAULT_CANVAS_SIZE.width);
  const height = hasMeasuredCanvas ? rawHeight : clampNumber(fallbackSize.height, 240, 10000, DEFAULT_CANVAS_SIZE.height);
  const canvas = { width, height };
  const bounds = getGraphBounds(nodes);

  if (!bounds || bounds.width <= 0 || bounds.height <= 0) {
    return {
      x: 0,
      y: 0,
      zoom: defaultZoom,
      bounds,
      canvas,
      usable: { width, height },
      fitted: false,
      clamped: false,
    };
  }

  const sideInset = Math.min(72, Math.max(24, width * 0.035));
  const topInset = Math.min(144, Math.max(124, height * 0.16));
  const bottomInset = Math.min(96, Math.max(60, height * 0.085));
  const usableWidth = Math.max(120, width - sideInset * 2);
  const usableHeight = Math.max(96, height - topInset - bottomInset);
  const contentPadding = clampNumber(options.contentPadding, 0, 0.4, 0);
  const fitWidth = usableWidth * (1 - contentPadding);
  const fitHeight = usableHeight * (1 - contentPadding);

  const rawZoom = Math.min(fitWidth / bounds.width, fitHeight / bounds.height);
  const zoom = Math.min(maxZoom, Math.max(minZoom, rawZoom));
  const boundsCenterX = bounds.minX + bounds.width / 2;
  const boundsCenterY = bounds.minY + bounds.height / 2;
  const viewportCenterX = width / 2;
  const viewportCenterY = topInset + usableHeight / 2;

  return {
    x: viewportCenterX - boundsCenterX * zoom,
    y: viewportCenterY - boundsCenterY * zoom,
    zoom,
    bounds,
    canvas,
    usable: { width: usableWidth, height: usableHeight },
    fitted: true,
    clamped: rawZoom < minZoom || rawZoom > maxZoom,
  };
}

/**
 * Builds overview graph containing only main agent nodes in grid layout.
 */
export function buildOverviewGraph(mainAgents = [], conflicts = [], options = {}) {
  const statusTones = options.statusTones ?? (options.filterMode === 'active' ? ACTIVE_MAIN_TONES : null);
  const list = sortMainAgentsForDisplay(filterMainAgentsForDisplay(mainAgents, statusTones));
  const safeConflicts = Array.isArray(conflicts) ? conflicts : [];
  const cardWidth = NODE_SIZE_ESTIMATES.mainAgentNode.width;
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

    const tasks = tasksOf(agent);
    const totalTasks = tasks.length;
    const queuedTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'queued').length;
    const runningTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'running').length;
    const doneTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'done').length;
    const failedTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'failed').length;
    
    const related = matchRelatedConflicts(agent, safeConflicts);
    const isCurrent = options.currentAgentId && String(options.currentAgentId) === String(agent.id);

    return {
      id: 'main:' + agent.id,
      type: 'mainAgentNode',
      position: { x, y },
      data: {
        agent,
        stateInfo: normalizeMainState(agent),
        subtaskStats: { total: totalTasks, queued: queuedTasks, running: runningTasks, done: doneTasks, failed: failedTasks },
        conflictCount: related.length,
        isCurrent: Boolean(isCurrent),
        focused: false,
        expandedAll: false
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
 * Builds one main-agent group (root + downstream sub-agents + conflict sessions).
 * Uses smooth bezier curves ('default') and generous topological spacing.
 * Supports optional compact options (e.g. single-column mobile layout) without changing defaults.
 */
function buildAgentGroupNodes(mainAgent, relatedConflicts = [], options = {}) {
  const nodes = [];
  const edges = [];
  if (!mainAgent) return { nodes, edges };

  const idPrefix = options.idPrefix ? String(options.idPrefix) : '';
  const focused = Boolean(options.focused);
  const expandedAll = Boolean(options.expandedAll);
  const isCurrent = options.isCurrent !== undefined ? Boolean(options.isCurrent) : true;
  const maxColsPerRow = Math.max(1, Number(options.maxColsPerRow) || 4);
  const layerGapY = Number(options.layerGapY) || 260;
  const subGapX = Number(options.subGapX ?? options.gapX) || 96;
  const conflictGapX = Number(options.conflictGapX ?? options.gapX) || 96;
  const includeEmpty = options.includeEmpty !== false;
  const conflicts = Array.isArray(relatedConflicts) ? relatedConflicts.filter(Boolean) : [];
  const conflictColsPerRow = Math.max(1, Number(options.conflictColsPerRow ?? options.conflictColumns) || conflicts.length || 1);
  const tasks = tasksOf(mainAgent);

  const mainId = 'main:' + mainAgent.id;
  const emptyId = 'empty:' + mainAgent.id;
  const subId = (taskId) => idPrefix ? `sub:${idPrefix}:${taskId}` : `sub:${taskId}`;
  const conflictId = (rawId) => idPrefix ? `conflict:${idPrefix}:${rawId}` : `conflict:${rawId}`;
  const edgeId = (suffix) => `e-${idPrefix ? `${idPrefix}-` : ''}${suffix}`;

  const mainState = normalizeMainState(mainAgent);
  const totalTasks = tasks.length;
  const queuedTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'queued').length;
  const runningTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'running').length;
  const doneTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'done').length;
  const failedTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'failed').length;

  nodes.push({
    id: mainId,
    type: 'mainAgentNode',
    position: { x: -NODE_SIZE_ESTIMATES.mainAgentNode.width / 2, y: 0 },
    data: {
      agent: mainAgent,
      stateInfo: mainState,
      subtaskStats: { total: totalTasks, queued: queuedTasks, running: runningTasks, done: doneTasks, failed: failedTasks },
      conflictCount: conflicts.length,
      focused,
      expandedAll,
      isCurrent,
    }
  });

  let currentY = layerGapY;

  if (tasks.length === 0 && conflicts.length === 0) {
    if (includeEmpty) {
      nodes.push({
        id: emptyId,
        type: 'emptyFlowNode',
        position: { x: -NODE_SIZE_ESTIMATES.emptyFlowNode.width / 2, y: currentY },
        data: { agent: mainAgent }
      });
      edges.push({
        id: edgeId(`main-empty-${mainAgent.id}`),
        source: mainId,
        target: emptyId,
        type: 'default',
        animated: false,
        style: { stroke: '#7b8aa3', strokeWidth: 1.8 }
      });
    }
    return { nodes, edges };
  }

  const { layers, validParents } = computeTaskTopologyLayers(tasks);
  const hasOutgoing = new Set();
  const subCardW = NODE_SIZE_ESTIMATES.subAgentNode.width;

  for (const layerItems of layers) {
    const subRows = Math.ceil(layerItems.length / maxColsPerRow);
    for (let r = 0; r < subRows; r++) {
      const slice = layerItems.slice(r * maxColsPerRow, (r + 1) * maxColsPerRow);
      const rowWidth = slice.length * subCardW + (slice.length - 1) * subGapX;
      slice.forEach((item, colIdx) => {
        const x = -rowWidth / 2 + colIdx * (subCardW + subGapX);
        const y = currentY + r * layerGapY;
        const subState = normalizeSubTaskState(item.task);
        const taskNodeId = subId(item.id);

        nodes.push({
          id: taskNodeId,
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
              id: edgeId(`sub-${depId}-sub-${item.id}`),
              source: subId(depId),
              target: taskNodeId,
              type: 'default',
              animated: isRunning,
              style: edgeStyle
            });
          });
        } else {
          edges.push({
            id: edgeId(`main-sub-${item.id}`),
            source: mainId,
            target: taskNodeId,
            type: 'default',
            animated: isRunning,
            style: edgeStyle
          });
        }
      });
    }
    currentY += subRows * layerGapY;
  }

  if (conflicts.length > 0) {
    const confCardW = NODE_SIZE_ESTIMATES.conflictAgentNode.width;
    const leafTasks = tasks.length > 0
      ? tasks.map((t, idx) => String(t?.id || `task-${idx}`)).filter(id => !hasOutgoing.has(id))
      : [];
    const conflictRows = Math.ceil(conflicts.length / conflictColsPerRow);

    for (let r = 0; r < conflictRows; r++) {
      const slice = conflicts.slice(r * conflictColsPerRow, (r + 1) * conflictColsPerRow);
      const rowWidth = slice.length * confCardW + (slice.length - 1) * conflictGapX;

      slice.forEach((conf, colIdx) => {
        const idx = r * conflictColsPerRow + colIdx;
        const x = -rowWidth / 2 + colIdx * (confCardW + conflictGapX);
        const y = currentY + r * layerGapY;
        const confState = normalizeConflictState(conf);
        const confId = conf.id || `conf-${idx}`;
        const conflictNodeId = conflictId(confId);

        nodes.push({
          id: conflictNodeId,
          type: 'conflictAgentNode',
          position: { x, y },
          data: {
            conflict: conf,
            stateInfo: confState,
            parentAgent: mainAgent
          }
        });

        const edgeStyle = {
          stroke: confState.tone === 'merged' ? '#1f7a5c' : (confState.tone === 'running' ? '#4176e6' : '#9a6a12'),
          strokeWidth: 2
        };

        if (leafTasks.length > 0 && leafTasks.length <= 4) {
          leafTasks.forEach(leafId => {
            edges.push({
              id: edgeId(`sub-${leafId}-conf-${confId}`),
              source: subId(leafId),
              target: conflictNodeId,
              type: 'default',
              animated: confState.tone === 'running',
              style: edgeStyle
            });
          });
        } else {
          edges.push({
            id: edgeId(`main-conf-${confId}`),
            source: mainId,
            target: conflictNodeId,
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

/**
 * Builds focused flow graph for a single main agent and its downstream sub-agents & conflict sessions.
 * Supports optional compact options (e.g. single-column mobile layout) without changing defaults.
 */
export function buildFocusedFlowGraph(mainAgent, relatedConflicts = [], options = {}) {
  if (!mainAgent) return { nodes: [], edges: [] };
  return buildAgentGroupNodes(mainAgent, relatedConflicts, {
    focused: true,
    isCurrent: true,
    includeEmpty: true,
    maxColsPerRow: options.maxColsPerRow ?? 4,
    layerGapY: options.layerGapY ?? 260,
    subGapX: options.subGapX ?? options.gapX ?? 96,
    conflictGapX: options.conflictGapX ?? options.gapX ?? 96,
    conflictColsPerRow: options.conflictColsPerRow ?? options.conflictColumns,
  });
}

const EXPANDED_MAX_ROW_WIDTH = 2400;
const EXPANDED_GROUP_GAP_X = 220;
const EXPANDED_GROUP_GAP_Y = 240;

/**
 * Builds all main agents with all of their sub-agents and conflicts unfolded at once.
 * Each main agent stays in its own non-overlapping group and groups are separated by clear gaps.
 */
export function buildExpandedGraph(mainAgents = [], conflicts = [], options = {}) {
  const statusTones = options.statusTones ?? (options.filterMode === 'active' ? ACTIVE_MAIN_TONES : null);
  const list = sortMainAgentsForDisplay(filterMainAgentsForDisplay(mainAgents, statusTones));
  if (list.length === 0) return { nodes: [], edges: [] };

  const safeConflicts = Array.isArray(conflicts) ? conflicts : [];
  const groups = [];
  const maxColsPerRow = Math.max(1, Number(options.maxColsPerRow) || 3);
  const conflictColsPerRow = Math.max(1, Number(options.conflictColsPerRow) || 3);
  const layerGapY = Number(options.layerGapY) || 260;
  const maxRowWidth = Number(options.maxRowWidth) || EXPANDED_MAX_ROW_WIDTH;

  list.forEach((agent, index) => {
    const agentKey = String(agent?.id ?? `agent-${index}`);
    const related = matchRelatedConflicts(agent, safeConflicts);
    const { nodes, edges } = buildAgentGroupNodes(agent, related, {
      idPrefix: agentKey,
      focused: false,
      expandedAll: true,
      isCurrent: Boolean(options.currentAgentId && String(options.currentAgentId) === String(agent?.id)),
      maxColsPerRow,
      conflictColsPerRow,
      layerGapY,
      includeEmpty: false,
    });
    const bounds = getGraphBounds(nodes);
    if (!bounds) return;
    groups.push({ nodes, edges, bounds });
  });

  if (groups.length === 0) return { nodes: [], edges: [] };

  const rows = [];
  let row = null;
  for (const group of groups) {
    const groupWidth = group.bounds.width;
    if (!row || (row.groups.length > 0 && row.width + EXPANDED_GROUP_GAP_X + groupWidth > maxRowWidth)) {
      row = { groups: [], width: 0, height: 0 };
      rows.push(row);
    }
    row.width += row.groups.length > 0 ? EXPANDED_GROUP_GAP_X + groupWidth : groupWidth;
    row.height = Math.max(row.height, group.bounds.height);
    row.groups.push(group);
  }

  const totalWidth = rows.reduce((maxWidth, currentRow) => Math.max(maxWidth, currentRow.width), 0);
  const outputNodes = [];
  const outputEdges = [];
  let cursorY = 0;

  for (const currentRow of rows) {
    let cursorX = -totalWidth / 2 + (totalWidth - currentRow.width) / 2;
    for (const group of currentRow.groups) {
      const offsetX = cursorX - group.bounds.minX;
      const offsetY = cursorY - group.bounds.minY;
      group.nodes.forEach(node => {
        outputNodes.push({
          ...node,
          position: {
            x: node.position.x + offsetX,
            y: node.position.y + offsetY,
          },
        });
      });
      group.edges.forEach(edge => outputEdges.push(edge));
      cursorX += group.bounds.width + EXPANDED_GROUP_GAP_X;
    }
    cursorY += currentRow.height + EXPANDED_GROUP_GAP_Y;
  }

  return { nodes: outputNodes, edges: outputEdges };
}
