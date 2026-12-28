// frontend/collab-flow/index.jsx
import React, { useState, useEffect, useMemo, useRef, useCallback } from 'react';
import { createRoot } from 'react-dom/client';
import { ReactFlow, ReactFlowProvider, Controls, MiniMap, useNodesState, useEdgesState, useReactFlow } from '@xyflow/react';

import { normalizeMainState, normalizeSubTaskState, normalizeConflictState, subtaskTypeLabel, matchRelatedConflicts, buildOverviewGraph, buildFocusedFlowGraph, buildExpandedGraph, calculateInitialViewport, MAIN_AGENT_STATUS_FILTERS, ACTIVE_MAIN_TONES } from './layout.js';
import { MainAgentNode, SubAgentNode, ConflictAgentNode, EmptyFlowNode } from './nodes.jsx';
import { useAnimatedPresence } from '/sheet-motion.js';

const nodeTypes = {
  mainAgentNode: MainAgentNode,
  subAgentNode: SubAgentNode,
  conflictAgentNode: ConflictAgentNode,
  emptyFlowNode: EmptyFlowNode
};

const typeLabels = { main: '主 Agent', sub: '子 Agent', conflict: '冲突会话' };

const COMPACT_QUERY = '(max-width: 740px)';
const EMPTY_LIST = [];
const ALL_STATUS_FILTER_IDS = Object.freeze(MAIN_AGENT_STATUS_FILTERS.map(filter => filter.id));
const ACTIVE_STATUS_FILTER_IDS = Object.freeze(
  MAIN_AGENT_STATUS_FILTERS
    .filter(filter => filter.tones.every(tone => ACTIVE_MAIN_TONES.includes(tone)))
    .map(filter => filter.id)
);
const STATUS_FILTER_BY_TONE = new Map(
  MAIN_AGENT_STATUS_FILTERS.flatMap(filter => filter.tones.map(tone => [tone, filter.id]))
);

function nodeCardWidth(node) {
  if (node?.type === 'mainAgentNode') return 304;
  if (node?.type === 'conflictAgentNode') return 300;
  return 288;
}

function inspectorMeta(item, type) {
  if (!item) return [];
  const state = type === 'main' ? normalizeMainState(item)
    : type === 'sub' ? normalizeSubTaskState(item)
      : normalizeConflictState(item);
  const rows = [['状态', state.label]];
  if (type === 'sub') rows.push(['任务类型', subtaskTypeLabel(item)]);
  const executor = item.executor_name || item.executor_id || item.executor || item.cli_id;
  if (executor) rows.push(['执行器', executor]);
  const model = item.model || item.effective_model;
  if (model) rows.push(['模型', model]);
  const branch = item.branch || item.branch_name || item.pr_head_ref;
  if (branch) rows.push(['分支', [branch, item.base_branch].filter(Boolean).join(' → ')]);
  if (type === 'conflict' && (item.pr_number || item.pr)) rows.push(['PR', `#${item.pr_number || item.pr}`]);
  return rows;
}

function CollabFlowInner({
  mainAgents = EMPTY_LIST,
  conflicts = EMPTY_LIST,
  overview = {},
  loading = false,
  refreshing = false,
  errors = [],
  currentAgentId = '',
  onOpenMainAgent,
  onOpenSubAgent,
  onOpenConflictSession,
  onOpenKanban,
  onOpenGit,
  onRefresh,
  onBackToConversation
}) {
  const { getViewport, setViewport } = useReactFlow();
  const rootRef = useRef(null);
  const [compactViewport, setCompactViewport] = useState(() => (
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia(COMPACT_QUERY).matches
      : false
  ));
  const [focusedAgentId, setFocusedAgentId] = useState('');
  const [isExpandedAll, setIsExpandedAll] = useState(false);
  const [selectedStatusFilterIds, setSelectedStatusFilterIds] = useState(() => [...ALL_STATUS_FILTER_IDS]);
  const [showMiniMap, setShowMiniMap] = useState(false);
  const [activeDrawer, setActiveDrawer] = useState(null);
  const lastDrawerRef = useRef(activeDrawer);
  if (activeDrawer) lastDrawerRef.current = activeDrawer;
  const displayedDrawer = activeDrawer || lastDrawerRef.current;
  const drawerMotion = useAnimatedPresence(React, Boolean(activeDrawer), { mode: 'drawer-right' });
  const [selectedInspectorItem, setSelectedInspectorItem] = useState(null);
  const [moreOpen, setMoreOpen] = useState(false);
  const moreMenuMotion = useAnimatedPresence(React, moreOpen, { mode: 'popover' });
  const moreRef = useRef(null);
  const [canvasSize, setCanvasSize] = useState({ width: 0, height: 0 });
  const [flowReady, setFlowReady] = useState(false);

  const overviewPositions = useRef({});
  const focusedPositions = useRef({});
  const returnView = useRef(null);
  const latestNodesRef = useRef([]);
  const isDraggingRef = useRef(false);
  const pendingFitRef = useRef(null);
  const hasInitialFitRef = useRef(false);
  const fitTimerRef = useRef(null);
  const viewModeRef = useRef('overview');
  const canvasSizeRef = useRef({ width: 0, height: 0 });

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return undefined;
    const query = window.matchMedia(COMPACT_QUERY);
    const handleChange = () => setCompactViewport(query.matches);
    handleChange();
    if (query.addEventListener) query.addEventListener('change', handleChange);
    else if (query.addListener) query.addListener(handleChange);
    return () => {
      if (query.removeEventListener) query.removeEventListener('change', handleChange);
      else if (query.removeListener) query.removeListener(handleChange);
    };
  }, []);

  const focusedAgent = useMemo(() => {
    if (!focusedAgentId) return null;
    return mainAgents.find(a => String(a.id) === String(focusedAgentId)) || null;
  }, [mainAgents, focusedAgentId]);

  useEffect(() => {
    if (focusedAgentId && !focusedAgent && !loading) {
      setFocusedAgentId('');
    }
  }, [focusedAgentId, focusedAgent, loading]);

  const selectedStatusKey = selectedStatusFilterIds.join(',');
  const selectedStatusTones = useMemo(() => MAIN_AGENT_STATUS_FILTERS
    .filter(filter => selectedStatusFilterIds.includes(filter.id))
    .flatMap(filter => filter.tones), [selectedStatusFilterIds]);
  const allStatusesSelected = selectedStatusFilterIds.length === ALL_STATUS_FILTER_IDS.length;
  const activePresetSelected = selectedStatusFilterIds.length === ACTIVE_STATUS_FILTER_IDS.length
    && ACTIVE_STATUS_FILTER_IDS.every(id => selectedStatusFilterIds.includes(id));
  const hasStatusFilter = !allStatusesSelected;
  const statusCounts = useMemo(() => {
    const counts = Object.fromEntries(MAIN_AGENT_STATUS_FILTERS.map(filter => [filter.id, 0]));
    (Array.isArray(mainAgents) ? mainAgents : []).forEach(agent => {
      const filterId = STATUS_FILTER_BY_TONE.get(normalizeMainState(agent).tone);
      if (filterId) counts[filterId] += 1;
    });
    return counts;
  }, [mainAgents]);

  const viewMode = focusedAgent ? 'focused' : (isExpandedAll ? 'expanded' : 'overview');
  const manualPosRef = focusedAgent ? focusedPositions : overviewPositions;

  // Build graph nodes & edges
  const { nodes: calculatedNodes, edges: calculatedEdges } = useMemo(() => {
    if (focusedAgent) {
      const related = matchRelatedConflicts(focusedAgent, conflicts);
      if (compactViewport) {
        return buildFocusedFlowGraph(focusedAgent, related, {
          maxColsPerRow: 1,
          conflictColumns: 1,
          gapX: 64,
          layerGapY: 224,
        });
      }
      return buildFocusedFlowGraph(focusedAgent, related);
    }
    if (isExpandedAll) {
      return buildExpandedGraph(mainAgents, conflicts, {
        statusTones: selectedStatusTones,
        currentAgentId,
        ...(compactViewport ? { maxColsPerRow: 1, conflictColsPerRow: 1, layerGapY: 224, maxRowWidth: 1 } : {}),
      });
    }
    return buildOverviewGraph(mainAgents, conflicts, {
      statusTones: selectedStatusTones,
      currentAgentId,
      ...(compactViewport ? { columns: 1, gapY: 56 } : {}),
    });
  }, [focusedAgent, isExpandedAll, mainAgents, conflicts, selectedStatusTones, currentAgentId, compactViewport]);

  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesStateChange] = useEdgesState([]);
  const calculatedNodesRef = useRef(calculatedNodes);
  calculatedNodesRef.current = calculatedNodes;

  useEffect(() => {
    const updatedNodes = calculatedNodes.map(node => {
      const manual = manualPosRef.current[node.id];
      const pos = manual || node.position;

      const extraData = {
        ...node.data,
        onOpenConversation: (agent) => {
          if (onOpenMainAgent) onOpenMainAgent(agent.id, agent.status !== 'needs_selection');
          else if (onBackToConversation) onBackToConversation(agent.id, agent.status !== 'needs_selection');
        },
        onOpenDetail: (item, type) => {
          setSelectedInspectorItem({ type, data: item });
          setActiveDrawer('inspector');
        }
      };

      return {
        ...node,
        position: pos,
        data: extraData
      };
    });

    latestNodesRef.current = updatedNodes;
    setNodes(updatedNodes);
    setEdges(calculatedEdges);
  }, [calculatedNodes, calculatedEdges, setNodes, setEdges, onOpenMainAgent, onBackToConversation]);

  const [layoutEpoch, setLayoutEpoch] = useState(0);

  // Keep manual drag positions available when the canvas is resized
  useEffect(() => {
    latestNodesRef.current = nodes;
  }, [nodes]);

  // Measure the real canvas container so the initial zoom adapts to the available space
  useEffect(() => {
    const element = rootRef.current;
    if (!element) return undefined;

    const measure = () => {
      const rect = element.getBoundingClientRect();
      const width = Math.round(rect.width);
      const height = Math.round(rect.height);
      setCanvasSize(prev => (prev.width === width && prev.height === height ? prev : { width, height }));
    };

    measure();
    window.addEventListener('resize', measure);
    if (typeof ResizeObserver === 'undefined') {
      return () => window.removeEventListener('resize', measure);
    }

    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, []);

  useEffect(() => {
    viewModeRef.current = viewMode;
    canvasSizeRef.current = canvasSize;
  }, [viewMode, canvasSize]);

  useEffect(() => () => {
    if (fitTimerRef.current) clearTimeout(fitTimerRef.current);
  }, []);

  // Fit the graph to the canvas. Narrow (compact) screens use a near 1:1 readable view
  // positioned below the toolbar; wider screens derive zoom from node estimates and canvas size.
  const fitCanvas = useCallback((duration = 0) => {
    if (!flowReady) return false;
    const currentNodes = calculatedNodesRef.current || [];
    if (!currentNodes.length && !(latestNodesRef.current || []).length) return false;

    if (compactViewport && currentNodes.length > 0) {
      const rootEl = rootRef.current;
      const flowEl = rootEl?.querySelector('.react-flow');
      const rect = flowEl?.getBoundingClientRect();
      if (rootEl && rect && rect.width > 40 && rect.height > 40) {
        let minX = Infinity;
        let minY = Infinity;
        let maxRight = -Infinity;
        currentNodes.forEach(node => {
          const w = nodeCardWidth(node);
          const pos = manualPosRef.current?.[node.id] || node.position;
          const x = Number(pos?.x) || 0;
          const y = Number(pos?.y) || 0;
          minX = Math.min(minX, x);
          minY = Math.min(minY, y);
          maxRight = Math.max(maxRight, x + w);
        });
        const graphWidth = Math.max(1, maxRight - minX);
        const sideMargin = 10;
        const fitZoom = (rect.width - sideMargin * 2) / graphWidth;
        const zoom = Math.min(1, Math.max(0.72, fitZoom));
        const toolbarEl = rootEl.querySelector('.cf-toolbar');
        let topOffset = 76;
        if (toolbarEl) {
          const toolbarRect = toolbarEl.getBoundingClientRect();
          topOffset = Math.round(toolbarRect.bottom - rect.top + 14);
        }
        topOffset = Math.max(24, Math.min(topOffset, Math.max(24, rect.height - 140)));
        const x = Math.round((rect.width - graphWidth * zoom) / 2 - minX * zoom);
        const y = Math.round(topOffset - minY * zoom);
        setViewport({ x, y, zoom }, { duration });
        hasInitialFitRef.current = true;
        return true;
      }
    }

    const sourceNodes = (latestNodesRef.current && latestNodesRef.current.length)
      ? latestNodesRef.current
      : currentNodes;
    const mode = viewModeRef.current;
    const maxZoom = mode === 'focused' ? 0.98 : (mode === 'expanded' ? 0.96 : 1.08);
    const viewport = calculateInitialViewport(sourceNodes, canvasSizeRef.current, {
      minZoom: 0.08,
      maxZoom,
    });
    if (!viewport.fitted) return false;

    setViewport({ x: viewport.x, y: viewport.y, zoom: viewport.zoom }, { duration });
    hasInitialFitRef.current = true;
    return true;
  }, [flowReady, compactViewport, setViewport, manualPosRef]);

  const scheduleFit = useCallback((duration, delay = 90) => {
    if (fitTimerRef.current) {
      clearTimeout(fitTimerRef.current);
      fitTimerRef.current = null;
    }
    fitTimerRef.current = setTimeout(() => {
      fitTimerRef.current = null;
      if (isDraggingRef.current) {
        pendingFitRef.current = duration;
        return;
      }
      fitCanvas(duration);
    }, delay);
  }, [fitCanvas]);

  const hasNodes = calculatedNodes.length > 0;
  const fitInputsRef = useRef('');

  // Re-fit on first data arrival, expand/focus/filter switches, re-layout and canvas resize.
  // On narrow screens only width changes trigger a re-fit so mobile URL-bar height jitter does not jump the view.
  useEffect(() => {
    if (!flowReady || !hasNodes) return undefined;
    if (canvasSize.width < 80 || canvasSize.height < 80) return undefined;

    const nextSignature = [
      viewMode,
      focusedAgentId,
      selectedStatusKey,
      layoutEpoch,
      compactViewport ? 'compact' : 'wide',
      Math.round(canvasSize.width),
      compactViewport ? '' : Math.round(canvasSize.height),
    ].join('|');
    if (nextSignature === fitInputsRef.current) return undefined;
    fitInputsRef.current = nextSignature;

    // Restore only when the previous graph and canvas still match.
    if (viewMode !== 'focused' && returnView.current) {
      const saved = returnView.current;
      returnView.current = null;
      if (saved.width === canvasSize.width && saved.height === canvasSize.height &&
          saved.nodes === JSON.stringify(calculatedNodesRef.current.map(n => n.id))) {
        setViewport(saved.viewport, { duration: 200 });
        return;
      }
    }
    const firstFit = !hasInitialFitRef.current;
    if (firstFit) {
      if (!fitCanvas(0)) scheduleFit(0, 24);
    } else {
      scheduleFit(280, 90);
    }

    return () => {
      if (fitTimerRef.current) {
        clearTimeout(fitTimerRef.current);
        fitTimerRef.current = null;
      }
    };
  }, [flowReady, hasNodes, viewMode, focusedAgentId, selectedStatusKey, layoutEpoch, canvasSize.width, canvasSize.height, compactViewport, scheduleFit]);

  const fitViewOptions = useMemo(() => ({
    padding: 40,
    minZoom: compactViewport ? 0.18 : 0.08,
    maxZoom: viewMode === 'focused' ? 0.98 : (viewMode === 'expanded' ? 0.96 : 1.08),
  }), [compactViewport, viewMode]);

  // Avoid jumping while a node is being dragged; defer any pending fit until drag ends
  const handleNodeDragStart = useCallback(() => {
    isDraggingRef.current = true;
  }, []);

  const handleNodeDragStop = useCallback((event, node) => {
    isDraggingRef.current = false;
    manualPosRef.current[node.id] = node.position;
    if (pendingFitRef.current !== null) {
      const duration = pendingFitRef.current;
      pendingFitRef.current = null;
      scheduleFit(duration, 60);
    }
  }, [scheduleFit, manualPosRef]);

  useEffect(() => {
    if (!moreOpen) return undefined;
    const handleOutside = event => {
      if (!moreRef.current?.contains(event.target)) setMoreOpen(false);
    };
    const handleKeyDown = event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setMoreOpen(false);
      }
    };
    document.addEventListener('pointerdown', handleOutside, true);
    document.addEventListener('keydown', handleKeyDown, true);
    return () => {
      document.removeEventListener('pointerdown', handleOutside, true);
      document.removeEventListener('keydown', handleKeyDown, true);
    };
  }, [moreOpen]);

  const returnToOverview = useCallback(() => {
    setActiveDrawer(null);
    setFocusedAgentId('');
  }, []);

  useEffect(() => {
    if (moreOpen || (!activeDrawer && !focusedAgent)) return;
    const onEscape = event => {
      if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return;
      if (event.target.closest?.('input, textarea, [contenteditable="true"], [role="dialog"]')) return;
      if (!rootRef.current?.getClientRects().length) return;
      if (event.target !== document.body && !rootRef.current.contains(event.target)) return;
      event.preventDefault();
      if (activeDrawer) setActiveDrawer(null);
      else returnToOverview();
    };
    document.addEventListener('keydown', onEscape);
    return () => document.removeEventListener('keydown', onEscape);
  }, [activeDrawer, focusedAgent, moreOpen, returnToOverview]);

  // Handle node click
  const handleNodeClick = useCallback((event, node) => {
    if (node.type === 'mainAgentNode') {
      const agentId = node.data?.agent?.id;
      if (!agentId) return;

      if (focusedAgent && String(focusedAgent.id) === String(agentId)) {
        returnToOverview();
      } else {
        returnView.current = hasInitialFitRef.current && !fitTimerRef.current ? {
          ...canvasSizeRef.current,
          nodes: JSON.stringify(calculatedNodesRef.current.map(n => n.id)),
          viewport: getViewport(),
        } : null;
        focusedPositions.current = {};
        setActiveDrawer(null);
        setFocusedAgentId(String(agentId));
      }
    } else if (node.type === 'subAgentNode') {
      setSelectedInspectorItem({
        type: 'sub',
        data: node.data?.task,
        parentAgent: node.data?.parentAgent,
      });
      setActiveDrawer('inspector');
    } else if (node.type === 'conflictAgentNode') {
      setSelectedInspectorItem({ type: 'conflict', data: node.data?.conflict });
      setActiveDrawer('inspector');
    }
  }, [focusedAgent, getViewport, returnToOverview]);

  const handlePaneClick = useCallback(() => {
    setMoreOpen(false);
    if (activeDrawer === 'inspector') {
      setActiveDrawer(null);
    }
  }, [activeDrawer]);

  const handleReLayout = useCallback(() => {
    manualPosRef.current = {};
    setNodes(prev => prev.map(n => {
      const calc = calculatedNodes.find(c => c.id === n.id);
      return calc ? { ...n, position: calc.position } : n;
    }));
    setLayoutEpoch(v => v + 1);
  }, [calculatedNodes, setNodes, manualPosRef]);

  const isExpandedOverview = isExpandedAll && !focusedAgent;

  const applyStatusSelection = useCallback((nextIds) => {
    const normalized = ALL_STATUS_FILTER_IDS.filter(id => nextIds.includes(id));
    if (normalized.length === selectedStatusFilterIds.length
        && normalized.every((id, index) => id === selectedStatusFilterIds[index])) return;
    overviewPositions.current = {};
    setSelectedStatusFilterIds(normalized);
  }, [selectedStatusFilterIds]);

  const handleStatusToggle = useCallback((id) => {
    const nextIds = selectedStatusFilterIds.includes(id)
      ? selectedStatusFilterIds.filter(currentId => currentId !== id)
      : [...selectedStatusFilterIds, id];
    applyStatusSelection(nextIds);
  }, [selectedStatusFilterIds, applyStatusSelection]);

  const handleShowAllStatuses = useCallback(() => {
    applyStatusSelection(ALL_STATUS_FILTER_IDS);
  }, [applyStatusSelection]);

  const handleExpandAllToggle = useCallback(() => {
    overviewPositions.current = {};
    setIsExpandedAll(expanded => !expanded);
  }, []);

  // Top status stats use the complete session list, independent of the active filter.
  const runningCount = statusCounts.running;
  const waitCount = statusCounts.user;
  const mergeCount = statusCounts.merge;
  const failedCount = statusCounts.failed;

  const totalSubtaskCount = useMemo(() => calculatedNodes.reduce((total, node) =>
    total + (node.type === 'mainAgentNode' ? node.data.subtaskStats?.total || 0 : 0), 0
  ), [calculatedNodes]);

  const expandButtonLabel = isExpandedOverview
    ? (allStatusesSelected ? '收起全部子 Agent' : '收起子 Agent')
    : (allStatusesSelected ? '展开全部子 Agent' : '展开子 Agent');
  const expandToggleTitle = isExpandedOverview
    ? (allStatusesSelected ? '收起全部子 Agent，恢复总览' : '收起子 Agent，恢复筛选总览')
    : (allStatusesSelected
      ? `展开全部子 Agent（共 ${totalSubtaskCount} 个）`
      : `展开当前筛选范围内的子 Agent（共 ${totalSubtaskCount} 个）`);

  // Timeline events collection
  const timelineEvents = useMemo(() => {
    const evs = [];
    mainAgents.forEach(a => {
      const tasks = Array.isArray(a.context_packet?.tasks)
        ? a.context_packet.tasks
        : (Array.isArray(a.tasks) ? a.tasks : []);
      if (tasks.length) {
        tasks.forEach(t => {
          const timestamp = t.updated || t.finished || t.started || t.created
            || t.updated_at || t.created_at || t.timestamp;
          if (!timestamp) return;
          evs.push({
            timestamp,
            title: t.title || t.name || '子任务事件',
            detail: t.error || t.result || t.status || t.instruction || '',
            agentId: a.id,
            agentTitle: a.requirement_title || a.title || `Agent #${a.id}`
          });
        });
      } else if (Array.isArray(a.events)) {
        a.events.forEach(ev => {
          evs.push({ ...ev, agentId: a.id, agentTitle: a.requirement_title || a.title || `Agent #${a.id}` });
        });
      } else if (Array.isArray(a.subtasks)) {
        a.subtasks.forEach(t => {
          if (t.updated_at || t.created_at || t.timestamp) {
            evs.push({
              timestamp: t.updated_at || t.created_at || t.timestamp,
              title: t.title || t.name || '子任务事件',
              detail: t.instruction || t.error || t.status || '',
              agentId: a.id,
              agentTitle: a.requirement_title || a.title || `Agent #${a.id}`
            });
          }
        });
      }
    });
    evs.sort((a, b) => new Date(b.timestamp || 0) - new Date(a.timestamp || 0));
    return evs.slice(0, 60);
  }, [mainAgents]);

  const overviewLabel = activePresetSelected ? '活跃总览' : hasStatusFilter ? '筛选总览' : '主 Agent 总览';
  const focusedTitle = focusedAgent && (focusedAgent.requirement_title || focusedAgent.title ||
    focusedAgent.goal || focusedAgent.name || `主 Agent #${focusedAgent.id}`);
  const showFilteredEmptyState = !loading && mainAgents.length > 0 && !focusedAgent && !hasNodes;

  const openFocusedConversation = () => {
    (onOpenMainAgent || onBackToConversation)?.(focusedAgent.id, focusedAgent.status !== 'needs_selection');
  };

  return (
    <div className="cf-root collab-page" ref={rootRef}>
      <div className="cf-canvas-container">
        {loading && mainAgents.length === 0 ? (
          <div className="cf-loading-card" role="status" aria-live="polite">
            <span className="cf-loading-spinner" aria-hidden="true" />
            <div className="cf-loading-title">正在加载协作工作台…</div>
            <p className="cf-loading-desc">正在汇总主 Agent、子任务和冲突会话。</p>
          </div>
        ) : null}

        {mainAgents.length === 0 && conflicts.length === 0 && !loading ? (
          <div className="cf-empty-card">
            <div className="cf-empty-icon" aria-hidden="true">
              <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <circle cx="6" cy="12" r="2.4" />
                <circle cx="18" cy="6" r="2.4" />
                <circle cx="18" cy="18" r="2.4" />
                <path d="M8.3 11.1 15.7 6.9M8.3 12.9l7.4 4.2" />
              </svg>
            </div>
            <div className="cf-empty-title">暂无主 Agent 会话</div>
            <p className="cf-empty-desc">从需求看板创建会话后，这里会展示协作流程。</p>
            {onOpenKanban && (
              <button type="button" className="cf-btn primary cf-empty-action" onClick={onOpenKanban}>
                打开需求看板
              </button>
            )}
          </div>
        ) : null}
        {showFilteredEmptyState ? (
          <div className="cf-empty-card" role="status" aria-live="polite">
            <div className="cf-empty-icon" aria-hidden="true">
              <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <path d="M4 6h16l-6 7v5l-4 2v-7L4 6Z" />
              </svg>
            </div>
            <div className="cf-empty-title">当前筛选条件下暂无对话</div>
            <p className="cf-empty-desc">调整上方状态筛选，或恢复全部状态查看所有主 Agent 会话。</p>
            <button type="button" className="cf-btn primary cf-empty-action" onClick={handleShowAllStatuses}>
              显示全部状态
            </button>
          </div>
        ) : null}

        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesStateChange}
          onNodeClick={handleNodeClick}
          onNodeDragStart={handleNodeDragStart}
          onNodeDragStop={handleNodeDragStop}
          onPaneClick={handlePaneClick}
          onInit={() => setFlowReady(true)}
          nodeTypes={nodeTypes}
          fitViewOptions={compactViewport
            ? { padding: 16, maxZoom: 1, minZoom: 0.18 }
            : fitViewOptions}
          minZoom={compactViewport ? 0.18 : 0.08}
          maxZoom={1.6}
          panOnDrag
          zoomOnScroll
          nodesDraggable
          elementsSelectable
        >
          <Controls position="bottom-right" />
          {showMiniMap && (
            <MiniMap
              position="bottom-right"
              zoomable
              pannable
              bgColor="transparent"
              maskColor="rgba(21, 36, 67, .07)"
              nodeColor="rgba(65, 118, 230, .55)"
              nodeStrokeColor="rgba(255, 255, 255, .9)"
              nodeStrokeWidth={2}
              nodeBorderRadius={5}
            />
          )}
        </ReactFlow>
      </div>

      <div className="cf-toolbar">
        <div className={`cf-glass-pill cf-top-left${focusedAgent ? ' cf-focus-nav' : ''}`}>
          {focusedAgent ? (
            <>
              <button type="button" className="cf-btn cf-back" onClick={returnToOverview}
                title={`返回${overviewLabel}（Esc）`} aria-label={`返回${overviewLabel}`} aria-keyshortcuts="Escape">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M20 12H4m7-7-7 7 7 7" />
                </svg>
                {overviewLabel}
              </button>
              <span className="cf-focused-title" title={focusedTitle}>
                {focusedTitle}
              </span>
              <button type="button" className="cf-btn cf-conversation" onClick={openFocusedConversation}>
                进入对话
              </button>
            </>
          ) : (
            <>
              <span className="cf-summary-text">
                主 Agent {mainAgents.length} · 运行 {runningCount} · 待办 {waitCount} · 待合并 {mergeCount} · 失败 {failedCount}
              </span>
              <div className="cf-status-filter" role="group" aria-label="主 Agent 状态筛选">
                <button
                  type="button"
                  className={`cf-btn cf-filter-preset ${allStatusesSelected ? 'active' : ''}`}
                  aria-pressed={allStatusesSelected}
                  onClick={handleShowAllStatuses}
                >
                  全部
                </button>
                <button
                  type="button"
                  className={`cf-btn cf-filter-preset ${activePresetSelected ? 'active' : ''}`}
                  aria-pressed={activePresetSelected}
                  onClick={() => applyStatusSelection(ACTIVE_STATUS_FILTER_IDS)}
                >
                  仅活跃
                </button>
                <div className="cf-status-checks">
                  {MAIN_AGENT_STATUS_FILTERS.map(filter => (
                    <label
                      key={filter.id}
                      className={`cf-status-check${selectedStatusFilterIds.includes(filter.id) ? ' is-checked' : ''}`}
                    >
                      <input
                        type="checkbox"
                        checked={selectedStatusFilterIds.includes(filter.id)}
                        onChange={() => handleStatusToggle(filter.id)}
                        aria-label={`按状态筛选：${filter.label}`}
                      />
                      <span className={`dot ${filter.id}`} aria-hidden="true" />
                      <span>{filter.label}</span>
                      <span className="cf-status-count">{statusCounts[filter.id] || 0}</span>
                    </label>
                  ))}
                </div>
              </div>
              <button
                type="button"
                className={`cf-btn cf-expand-toggle ${isExpandedOverview ? 'is-expanded' : ''}`}
                onClick={handleExpandAllToggle}
                title={expandToggleTitle}
                aria-pressed={isExpandedOverview}
              >
                {expandButtonLabel}
              </button>
            </>
          )}
        </div>

        <div className="cf-glass-pill cf-top-right" role="toolbar" aria-label="协作工作台操作">
          <button type="button" className="cf-icon-btn" onClick={handleReLayout} title="重新排版" aria-label="重新排版">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <rect x="3" y="3" width="7" height="7" rx="1.5" />
              <rect x="14" y="14" width="7" height="7" rx="1.5" />
              <path d="M10 6.5h4.5A1.5 1.5 0 0 1 16 8v6" />
            </svg>
          </button>
          <button type="button" className="cf-icon-btn" onClick={onRefresh} title="刷新" aria-label="刷新">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M20 11a8 8 0 1 0-2.3 5.7" />
              <path d="M20 4v7h-7" />
            </svg>
          </button>
          <button
            type="button"
            className={`cf-btn ${activeDrawer === 'timeline' ? 'active' : ''}`}
            aria-pressed={activeDrawer === 'timeline'}
            onClick={() => setActiveDrawer(activeDrawer === 'timeline' ? null : 'timeline')}
            title="时间线与日志"
          >
            时间线
          </button>
          <button
            type="button"
            className={`cf-btn ${activeDrawer === 'code' ? 'active' : ''}`}
            aria-pressed={activeDrawer === 'code'}
            onClick={() => setActiveDrawer(activeDrawer === 'code' ? null : 'code')}
            title="代码任务"
          >
            代码任务
          </button>
          <div className={`cf-more ${moreOpen ? 'open' : ''}`} ref={moreRef}>
            <button
              type="button"
              className="cf-icon-btn"
              aria-label="更多操作"
              title="更多操作"
              aria-expanded={moreOpen}
              aria-haspopup="menu"
              onClick={() => setMoreOpen(open => !open)}
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                <path d="M5 12h.01M12 12h.01M19 12h.01" />
              </svg>
            </button>
            {moreMenuMotion.present && (
              <div
                ref={moreMenuMotion.ref}
                className="cf-more-menu"
                role="menu"
                style={moreMenuMotion.exiting ? { pointerEvents: 'none' } : undefined}
              >
                <button
                  type="button"
                  role="menuitemcheckbox"
                  aria-checked={showMiniMap}
                  className={`cf-more-item ${showMiniMap ? 'active' : ''}`}
                  onClick={() => { setShowMiniMap(!showMiniMap); setMoreOpen(false); }}
                >
                  {showMiniMap ? '隐藏小地图' : '显示小地图'}
                </button>
                {onOpenKanban && (
                  <button
                    type="button"
                    role="menuitem"
                    className="cf-more-item"
                    onClick={() => { setMoreOpen(false); onOpenKanban(); }}
                  >
                    打开需求看板
                  </button>
                )}
                {onOpenGit && (
                  <button
                    type="button"
                    role="menuitem"
                    className="cf-more-item"
                    onClick={() => { setMoreOpen(false); onOpenGit(); }}
                  >
                    打开 Git 页
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {(refreshing || (!loading && errors.length > 0)) && (
        <div
          className={`cf-sync-chip${!refreshing && errors.length > 0 ? ' is-error' : ''}`}
          role="status"
          aria-live="polite"
          title={errors.length ? errors.join('；') : undefined}
        >
          {refreshing ? (
            <>
              <span className="cf-sync-spinner" aria-hidden="true" />
              更新中
            </>
          ) : '部分数据未刷新'}
        </div>
      )}

      {/* Bottom-Left Legend */}
      <div className="cf-glass-pill cf-bottom-left">
        <span className="cf-legend-item"><span className="dot running" /> 执行中</span>
        <span className="cf-legend-item"><span className="dot user" /> 等待用户</span>
        <span className="cf-legend-item"><span className="dot failed" /> 失败</span>
        <span className="cf-legend-item"><span className="dot blocked" /> 冲突</span>
        <span className="cf-legend-item"><span className="dot merge" /> 待合并</span>
        <span className="cf-legend-item"><span className="dot done" /> 已完成</span>
      </div>

      {drawerMotion.present && displayedDrawer && (
        <div
          ref={drawerMotion.ref}
          className="cf-drawer"
          style={drawerMotion.exiting ? { pointerEvents: 'none' } : undefined}
        >
          <div className="cf-drawer-header">
            <div className="cf-drawer-title">
              {displayedDrawer === 'inspector' && '节点详情'}
              {displayedDrawer === 'timeline' && '时间线'}
              {displayedDrawer === 'code' && '代码任务'}
            </div>
            <button type="button" className="cf-icon-btn" aria-label="关闭详情" onClick={() => setActiveDrawer(null)}>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
                <path d="M6 6l12 12M18 6 6 18" />
              </svg>
            </button>
          </div>
          <div className="cf-drawer-body">
            {displayedDrawer === 'inspector' && selectedInspectorItem && (() => {
              const item = selectedInspectorItem.data;
              const type = selectedInspectorItem.type;
              const description = item.instruction || item.description || item.branch_flow || item.prompt || '';
              const meta = inspectorMeta(item, type);
              const error = item.error || item.last_error;
              const outcome = item.result || item.summary || item.output;
              return (
                <div>
                  {type === 'main' && (
                    <div className="cf-drawer-action-row">
                      <button
                        type="button"
                        className="cf-btn primary cf-drawer-action"
                        onClick={() => {
                          if (onOpenMainAgent) onOpenMainAgent(item.id, item.status !== 'needs_selection');
                        }}
                      >
                        进入对话
                      </button>
                    </div>
                  )}

                  {type === 'conflict' && (
                    <div className="cf-drawer-action-row">
                      <button
                        type="button"
                        className="cf-btn primary cf-drawer-action"
                        onClick={() => {
                          if (onOpenConflictSession) onOpenConflictSession(item.id);
                        }}
                      >
                        打开冲突会话
                      </button>
                    </div>
                  )}

                  {type === 'sub' && item?.id && selectedInspectorItem.parentAgent?.id && onOpenSubAgent && (
                    <div className="cf-drawer-action-row">
                      <button
                        type="button"
                        className="cf-btn primary cf-drawer-action"
                        onClick={() => onOpenSubAgent(selectedInspectorItem.parentAgent.id, item.id)}
                      >
                        进入子会话
                      </button>
                    </div>
                  )}

                  <div className="cf-section-block">
                    <div className="cf-section-title">基本信息 · {typeLabels[type] || '节点'}</div>
                    <div className="cf-info-title">
                      {item.title || item.requirement_title || item.name || '详情'}
                    </div>
                    {description && <div className="cf-info-desc">{description}</div>}
                    {meta.length > 0 && (
                      <dl className="cf-meta-list">
                        {meta.map(([label, value]) => (
                          <div className="cf-meta-row" key={label}>
                            <dt>{label}</dt>
                            <dd>{value}</dd>
                          </div>
                        ))}
                      </dl>
                    )}
                  </div>

                  {error && (
                    <div className="cf-section-block">
                      <div className="cf-section-title cf-section-error">错误信息</div>
                      <div className="cf-code-block cf-code-error">{error}</div>
                    </div>
                  )}

                  {outcome && (
                    <div className="cf-section-block">
                      <div className="cf-section-title cf-section-success">结果与摘要</div>
                      <div className="cf-code-block cf-code-result">{outcome}</div>
                    </div>
                  )}
                </div>
              );
            })()}

            {displayedDrawer === 'timeline' && (
              <div>
                <div className="cf-section-block">
                  <div className="cf-section-title">近期事件（最近 {timelineEvents.length} 条）</div>
                  {timelineEvents.length === 0 ? (
                    <div className="cf-summary-list">
                      <div className="cf-summary-list-title">主 Agent 摘要</div>
                      {mainAgents.length === 0 ? (
                        <div className="cf-list-sub">暂无主 Agent 数据。</div>
                      ) : (
                        mainAgents.map((a, i) => (
                          <div key={i} className="cf-summary-row">
                            <span className="cf-summary-id">#{a.id}</span> {a.requirement_title || a.title || '主会话'}
                            <span className="cf-summary-state">{normalizeMainState(a).label}</span>
                          </div>
                        ))
                      )}
                    </div>
                  ) : (
                    timelineEvents.map((ev, idx) => (
                      <div className="cf-timeline-item" key={idx}>
                        <div className="cf-timeline-dot" />
                        <div className="cf-timeline-content">
                          <div className="cf-timeline-time">
                            <span className="cf-timeline-time-stamp">{ev.timestamp ? new Date(ev.timestamp).toLocaleTimeString() : '近期'}</span>
                            {ev.agentTitle && <span className="cf-timeline-agent" title={ev.agentTitle}>{ev.agentTitle}</span>}
                          </div>
                          <div className="cf-timeline-title" title={ev.title}>{ev.title}</div>
                          {ev.detail && <div className="cf-timeline-detail" title={ev.detail}>{ev.detail}</div>}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}

            {displayedDrawer === 'code' && (
              <div>
                <div className="cf-section-block">
                  <div className="cf-section-title">调度与任务统计</div>
                  <div className="cf-stat-grid">
                    <div className="cf-stat-card">
                      <div className="cf-stat-label">运行中</div>
                      <div className="cf-stat-value is-running">
                        {overview?.running_count ?? overview?.scheduler?.running_count ?? 0}
                      </div>
                    </div>
                    <div className="cf-stat-card">
                      <div className="cf-stat-label">排队中</div>
                      <div className="cf-stat-value is-queued">
                        {overview?.queued_count ?? overview?.scheduler?.queued_count ?? 0}
                      </div>
                    </div>
                    <div className="cf-stat-card">
                      <div className="cf-stat-label">收件箱</div>
                      <div className="cf-stat-value is-inbox">
                        {overview?.inbox?.length || 0}
                      </div>
                    </div>
                  </div>
                </div>

                {Array.isArray(overview?.projects) && overview.projects.length > 0 && (
                  <div className="cf-section-block">
                    <div className="cf-section-title">关联项目（{overview.projects.length}）</div>
                    <div className="cf-list-group">
                      {overview.projects.map((p, i) => (
                        <div key={i} className="cf-list-card">
                          <span className="cf-list-title">{p.name || p.title || p}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {(Array.isArray(overview?.queue) || Array.isArray(overview?.recent_results)) && (
                  <div className="cf-section-block">
                    <div className="cf-section-title">队列与最近结果</div>
                    <div className="cf-list-group">
                      {((overview?.queue || []).concat(overview?.recent_results || [])).slice(0, 10).map((item, i) => (
                        <div key={i} className="cf-list-card">
                          <div className="cf-list-title">{item.title || item.name || `任务 #${i + 1}`}</div>
                          <div className="cf-list-sub">{item.status || item.state || '处理中'}</div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export function mountCollabFlow(container, initialProps = {}) {
  if (!container) return null;
  const root = createRoot(container);

  function CollabFlowApp(props) {
    const [stateProps, setStateProps] = useState(props);

    useEffect(() => {
      container._updateCollabFlow = (nextProps) => {
        setStateProps(prev => ({ ...prev, ...nextProps }));
      };
    }, []);

    return (
      <ReactFlowProvider>
        <CollabFlowInner {...stateProps} />
      </ReactFlowProvider>
    );
  }

  root.render(<CollabFlowApp {...initialProps} />);

  return {
    update(nextProps) {
      if (container._updateCollabFlow) {
        container._updateCollabFlow(nextProps);
      } else {
        root.render(
          <ReactFlowProvider>
            <CollabFlowInner {...initialProps} {...nextProps} />
          </ReactFlowProvider>
        );
      }
    },
    unmount() {
      root.unmount();
    }
  };
}
