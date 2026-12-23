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
  const cardHeight = 136;
  const gapX = 52;
  const gapY = 44;
  const cols = 3;

  const nodes = list.map((agent, index) => {
    const col = index % cols;
    const row = Math.floor(index / cols);
    const x = col * (cardWidth + gapX);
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

/**
 * Builds focused flow graph for a single main agent and its downstream sub-agents & conflict sessions.
 */
export function buildFocusedFlowGraph(mainAgent, relatedConflicts = []) {
  if (!mainAgent) return { nodes: [], edges: [] };

  const nodes = [];
  const edges = [];

  // Root main agent node at top center (300, 0)
  const mainState = normalizeMainState(mainAgent);
  const tasks = mainAgent.context_packet?.tasks || mainAgent.tasks || [];
  const totalTasks = tasks.length;
  const runningTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'running').length;
  const doneTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'done').length;
  const failedTasks = tasks.filter(t => normalizeSubTaskState(t).tone === 'failed').length;

  nodes.push({
    id: 'main:' + mainAgent.id,
    type: 'mainAgentNode',
    position: { x: 300, y: 0 },
    data: {
      agent: mainAgent,
      stateInfo: mainState,
      subtaskStats: { total: totalTasks, running: runningTasks, done: doneTasks, failed: failedTasks },
      conflictCount: relatedConflicts.length,
      focused: true,
      isCurrent: true
    }
  });

  let currentY = 180;

  if (tasks.length === 0 && relatedConflicts.length === 0) {
    // Empty flow node
    nodes.push({
      id: 'empty:' + mainAgent.id,
      type: 'emptyFlowNode',
      position: { x: 300, y: currentY },
      data: { agent: mainAgent }
    });
    edges.push({
      id: `e-main-empty-${mainAgent.id}`,
      source: 'main:' + mainAgent.id,
      target: 'empty:' + mainAgent.id,
      type: 'smoothstep',
      animated: false
    });
  } else {
    // Layer 1: Sub-agents / tasks
    const subCols = 4;
    const subCardW = 280;
    const subCardH = 130;
    const subGapX = 40;
    const subRowGap = 168;

    tasks.forEach((task, idx) => {
      const col = idx % subCols;
      const row = Math.floor(idx / subCols);
      const startX = 50;
      const x = startX + col * (subCardW + subGapX);
      const y = currentY + row * subRowGap;

      const subState = normalizeSubTaskState(task);
      const taskId = task.id || `task-${idx}`;

      nodes.push({
        id: 'sub:' + taskId,
        type: 'subAgentNode',
        position: { x, y },
        data: {
          task,
          stateInfo: subState,
          parentAgent: mainAgent
        }
      });

      const isRunning = subState.tone === 'running';
      const isFailed = subState.tone === 'failed';
      edges.push({
        id: `e-main-sub-${taskId}`,
        source: 'main:' + mainAgent.id,
        target: 'sub:' + taskId,
        type: 'smoothstep',
        animated: isRunning,
        style: {
          stroke: isFailed ? '#ef4444' : (isRunning ? '#3b82f6' : '#94a3b8'),
          strokeWidth: isRunning ? 2.5 : 1.7
        }
      });
    });

    if (tasks.length > 0) {
      const totalSubRows = Math.ceil(tasks.length / subCols);
      currentY += totalSubRows * subRowGap + 40;
    }

    // Layer 2: Conflict sessions if any
    if (relatedConflicts.length > 0) {
      relatedConflicts.forEach((conf, idx) => {
        const x = 120 + idx * 340;
        const y = currentY;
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

        edges.push({
          id: `e-main-conf-${confId}`,
          source: 'main:' + mainAgent.id,
          target: 'conflict:' + confId,
          type: 'smoothstep',
          animated: confState.tone === 'running',
          style: { stroke: '#f59e0b', strokeWidth: 2 }
        });
      });
    }
  }

  return { nodes, edges };
}
