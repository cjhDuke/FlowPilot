// frontend/collab-flow/index.jsx
import React, { useState, useEffect, useMemo, useRef, useCallback } from 'react';
import { createRoot } from 'react-dom/client';
import { ReactFlow, ReactFlowProvider, Background, Controls, MiniMap, useNodesState, useEdgesState, useReactFlow } from '@xyflow/react';

import { normalizeMainState, normalizeSubTaskState, normalizeConflictState, matchRelatedConflicts, buildOverviewGraph, buildFocusedFlowGraph, buildExpandedGraph, calculateInitialViewport } from './layout.js';
import { MainAgentNode, SubAgentNode, ConflictAgentNode, EmptyFlowNode } from './nodes.jsx';

const nodeTypes = {
  mainAgentNode: MainAgentNode,
  subAgentNode: SubAgentNode,
  conflictAgentNode: ConflictAgentNode,
  emptyFlowNode: EmptyFlowNode
};

function CollabFlowInner({
  mainAgents = [],
  conflicts = [],
  overview = {},
  loading = false,
  errors = [],
  currentAgentId = '',
  onOpenMainAgent,
  onOpenConflictSession,
  onOpenKanban,
  onOpenGit,
  onRefresh,
  onBackToConversation
}) {
  const { setViewport } = useReactFlow();
  const rootRef = useRef(null);
  const [focusedAgentId, setFocusedAgentId] = useState('');
  const [isExpandedAll, setIsExpandedAll] = useState(false);
  const [filterMode, setFilterMode] = useState('all'); // 'all' | 'active'
  const [showMiniMap, setShowMiniMap] = useState(false);
  const [activeDrawer, setActiveDrawer] = useState(null); // 'inspector' | 'timeline' | 'code' | null
  const [selectedInspectorItem, setSelectedInspectorItem] = useState(null); // { type, data }
  const [canvasSize, setCanvasSize] = useState({ width: 0, height: 0 });
  const [flowReady, setFlowReady] = useState(false);

  const manualPosRef = useRef({});
  const latestNodesRef = useRef([]);
  const isDraggingRef = useRef(false);
  const pendingFitRef = useRef(null);
  const hasInitialFitRef = useRef(false);
  const fitTimerRef = useRef(null);
  const viewModeRef = useRef('overview');
  const canvasSizeRef = useRef({ width: 0, height: 0 });

  // Find currently focused agent
  const focusedAgent = useMemo(() => {
    if (!focusedAgentId) return null;
    return mainAgents.find(a => String(a.id) === String(focusedAgentId)) || null;
  }, [mainAgents, focusedAgentId]);

  useEffect(() => {
    if (focusedAgentId && !focusedAgent && !loading) {
      setFocusedAgentId('');
    }
  }, [focusedAgentId, focusedAgent, loading]);

  const viewMode = focusedAgent ? 'focused' : (isExpandedAll ? 'expanded' : 'overview');

  // Build graph nodes & edges
  const { nodes: calculatedNodes, edges: calculatedEdges } = useMemo(() => {
    if (focusedAgent) {
      const related = matchRelatedConflicts(focusedAgent, conflicts);
      return buildFocusedFlowGraph(focusedAgent, related);
    }
    if (isExpandedAll) {
      return buildExpandedGraph(mainAgents, conflicts, { filterMode, currentAgentId });
    }
    return buildOverviewGraph(mainAgents, conflicts, { filterMode, currentAgentId });
  }, [focusedAgent, isExpandedAll, mainAgents, conflicts, filterMode, currentAgentId]);

  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesStateChange] = useEdgesState([]);

  // Merge calculated positions with manual drag positions
  useEffect(() => {
    const updatedNodes = calculatedNodes.map(node => {
      const manual = manualPosRef.current[node.id];
      const pos = manual || node.position;

      // Inject callbacks into data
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

  const [layoutEpoch, setLayoutEpoch] = useState(0);

  // Fit using estimated node sizes and real canvas dimensions instead of a fixed maxZoom/padding
  const fitCanvas = useCallback((duration = 0) => {
    if (!flowReady) return false;
    const sourceNodes = latestNodesRef.current;
    if (!sourceNodes || sourceNodes.length === 0) return false;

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
  }, [flowReady, setViewport]);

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

  // Re-fit on first data arrival, expand/focus/filter switches, re-layout and canvas resize
  useEffect(() => {
    if (!flowReady || !hasNodes) return undefined;
    if (canvasSize.width < 80 || canvasSize.height < 80) return undefined;

    const firstFit = !hasInitialFitRef.current;
    scheduleFit(firstFit ? 0 : 280, firstFit ? 60 : 90);

    return () => {
      if (fitTimerRef.current) {
        clearTimeout(fitTimerRef.current);
        fitTimerRef.current = null;
      }
    };
  }, [flowReady, hasNodes, viewMode, focusedAgentId, filterMode, layoutEpoch, canvasSize.width, canvasSize.height, scheduleFit]);

  const fitViewOptions = useMemo(() => ({
    padding: 40,
    minZoom: 0.08,
    maxZoom: viewMode === 'focused' ? 0.98 : (viewMode === 'expanded' ? 0.96 : 1.08),
  }), [viewMode]);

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
  }, [scheduleFit]);

  // Handle node click
  const handleNodeClick = useCallback((event, node) => {
    if (node.type === 'mainAgentNode') {
      const agentId = node.data?.agent?.id;
      if (!agentId) return;

      if (focusedAgent && String(focusedAgent.id) === String(agentId)) {
        // Toggle back to overview
        setFocusedAgentId('');
        manualPosRef.current = {};
      } else {
        // Focus this agent
        setFocusedAgentId(String(agentId));
        manualPosRef.current = {};
      }
    } else if (node.type === 'subAgentNode') {
      setSelectedInspectorItem({ type: 'sub', data: node.data?.task });
      setActiveDrawer('inspector');
    } else if (node.type === 'conflictAgentNode') {
      setSelectedInspectorItem({ type: 'conflict', data: node.data?.conflict });
      setActiveDrawer('inspector');
    }
  }, [focusedAgent]);

  // Handle pane click
  const handlePaneClick = useCallback(() => {
    if (activeDrawer === 'inspector') {
      setActiveDrawer(null);
    }
  }, [activeDrawer]);

  // Re-layout action: reset manual dragged positions and re-fit smoothly
  const handleReLayout = useCallback(() => {
    manualPosRef.current = {};
    setNodes(prev => prev.map(n => {
      const calc = calculatedNodes.find(c => c.id === n.id);
      return calc ? { ...n, position: calc.position } : n;
    }));
    setLayoutEpoch(v => v + 1);
  }, [calculatedNodes, setNodes]);

  const isExpandedOverview = isExpandedAll && !focusedAgent;

  const handleFilterChange = useCallback((nextMode) => {
    manualPosRef.current = {};
    setFilterMode(nextMode);
  }, []);

  const handleExpandAllToggle = useCallback(() => {
    manualPosRef.current = {};
    if (isExpandedOverview) {
      setIsExpandedAll(false);
      return;
    }
    setFocusedAgentId('');
    setIsExpandedAll(true);
  }, [isExpandedOverview]);

  // Top status stats
  const runningCount = mainAgents.filter(a => normalizeMainState(a).tone === 'running').length;
  const waitCount = mainAgents.filter(a => normalizeMainState(a).tone === 'user').length;
  const failedCount = mainAgents.filter(a => normalizeMainState(a).tone === 'failed').length;

  const totalSubtaskCount = useMemo(() => mainAgents.reduce((total, agent) => {
    const tasks = Array.isArray(agent?.context_packet?.tasks)
      ? agent.context_packet.tasks
      : (Array.isArray(agent?.tasks) ? agent.tasks : []);
    return total + tasks.length;
  }, 0), [mainAgents]);

  const expandToggleTitle = isExpandedOverview
    ? '收起全部子 Agent，恢复总览'
    : `展开全部主 Agent 的子 Agent${totalSubtaskCount > 0 ? `（共 ${totalSubtaskCount} 个）` : ''}`;

  // Timeline events collection
  const timelineEvents = useMemo(() => {
    const evs = [];
    mainAgents.forEach(a => {
      if (Array.isArray(a.events)) {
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
    // Sort descending by timestamp/date if possible
    evs.sort((a, b) => new Date(b.timestamp || 0) - new Date(a.timestamp || 0));
    return evs.slice(0, 60);
  }, [mainAgents]);

  return (
    <div className="cf-root" ref={rootRef}>
      <div className="cf-canvas-container">
        {mainAgents.length === 0 && !loading ? (
          <div className="cf-empty-center-card" style={{
            position: 'absolute', top: '50%', left: '50%', transform: 'translate(-50%, -50%)',
            background: 'rgba(255, 255, 255, 0.9)', backdropFilter: 'blur(12px)',
            padding: '32px', borderRadius: '16px', boxShadow: '0 10px 25px rgba(0,0,0,0.08)',
            textAlign: 'center', zIndex: 10, border: '1px solid rgba(226, 232, 240, 0.8)'
          }}>
            <div style={{ fontSize: '36px', marginBottom: '12px' }}>✨</div>
            <div style={{ fontSize: '18px', fontWeight: 700, color: '#0f172a', marginBottom: '8px' }}>暂无主 Agent 会话</div>
            <div style={{ fontSize: '13px', color: '#64748b', marginBottom: '20px' }}>点击下方按钮打开需求看板开始创建与管理协作流</div>
            {onOpenKanban && (
              <button 
                onClick={onOpenKanban}
                style={{
                  background: '#2563eb', color: '#fff', border: 'none', padding: '10px 20px',
                  borderRadius: '8px', fontWeight: 600, cursor: 'pointer', boxShadow: '0 4px 12px rgba(37,99,235,0.2)'
                }}
              >
                打开需求看板
              </button>
            )}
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
          fitViewOptions={fitViewOptions}
          minZoom={0.08}
          maxZoom={1.6}
          panOnDrag
          zoomOnScroll
          nodesDraggable
          elementsSelectable
        >
          <Background gap={24} size={1.2} />
          <Controls position="bottom-right" />
          {showMiniMap && <MiniMap position="bottom-right" zoomable pannable />}
        </ReactFlow>
      </div>

      <div className="cf-top-bar">
        {/* Top-Left Glass Pill */}
        <div className="cf-glass-pill cf-top-left">
          {focusedAgent ? (
            <>
              <button 
                className="cf-btn primary"
                onClick={() => { setFocusedAgentId(''); manualPosRef.current = {}; }}
              >
                ← 返回全部主 Agent
              </button>
              <span className="cf-focused-title" title={focusedAgent.requirement_title || focusedAgent.title}>
                {focusedAgent.requirement_title || focusedAgent.title || `主 Agent #${focusedAgent.id}`}
              </span>
              <button
                className="cf-btn cf-expand-toggle"
                onClick={handleExpandAllToggle}
                title={expandToggleTitle}
              >
                展开全部子 Agent
              </button>
              <button 
                className="cf-btn"
                onClick={() => onOpenMainAgent && onOpenMainAgent(focusedAgent.id, focusedAgent.status !== 'needs_selection')}
              >
                进入对话
              </button>
            </>
          ) : (
            <>
              <span className="cf-summary-text">
                主 Agent {mainAgents.length} · 运行中 {runningCount} · 待办 {waitCount} · 失败 {failedCount}
              </span>
              <div className="cf-filter-group">
                <button
                  className={`cf-btn ${filterMode === 'all' ? 'active' : ''}`}
                  onClick={() => handleFilterChange('all')}
                >
                  全部
                </button>
                <button
                  className={`cf-btn ${filterMode === 'active' ? 'active' : ''}`}
                  onClick={() => handleFilterChange('active')}
                >
                  仅活跃
                </button>
              </div>
              <button
                className={`cf-btn cf-expand-toggle ${isExpandedOverview ? 'is-expanded' : ''}`}
                onClick={handleExpandAllToggle}
                title={expandToggleTitle}
                aria-pressed={isExpandedOverview}
              >
                {isExpandedOverview ? '收起子 Agent' : '展开全部子 Agent'}
              </button>
            </>
          )}
        </div>

        {/* Top-Right Glass Pill */}
        <div className="cf-glass-pill cf-top-right">
          <button className="cf-btn" onClick={handleReLayout} title="重新排版">
            重新排版
          </button>
          <button className="cf-btn" onClick={onRefresh} title="刷新">
            刷新
          </button>
          <button
            className={`cf-btn ${showMiniMap ? 'active' : ''}`}
            onClick={() => setShowMiniMap(!showMiniMap)}
            title="切换小地图"
          >
            小地图
          </button>
          <button
            className={`cf-btn ${activeDrawer === 'timeline' ? 'active' : ''}`}
            onClick={() => setActiveDrawer(activeDrawer === 'timeline' ? null : 'timeline')}
            title="时间线与日志"
          >
            时间线
          </button>
          <button
            className={`cf-btn ${activeDrawer === 'code' ? 'active' : ''}`}
            onClick={() => setActiveDrawer(activeDrawer === 'code' ? null : 'code')}
            title="代码任务"
          >
            代码任务
          </button>
          {onOpenKanban && (
            <button className="cf-btn" onClick={onOpenKanban} title="Kanban 看板">
              看板
            </button>
          )}
          {onOpenGit && (
            <button className="cf-btn" onClick={onOpenGit} title="Git 冲突">
              Git
            </button>
          )}
        </div>
      </div>

      {/* Bottom-Left Legend */}
      <div className="cf-glass-pill cf-bottom-left">
        <span>图例: </span>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', marginLeft: '6px' }}><span className="dot running" /> 执行中</span>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', marginLeft: '10px' }}><span className="dot user" /> 等待用户</span>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', marginLeft: '10px' }}><span className="dot failed" /> 失败</span>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', marginLeft: '10px' }}><span className="dot done" /> 已完成</span>
      </div>

      {/* Right Drawer (Inspector / Timeline / Code Tasks) */}
      {activeDrawer && (
        <div className="cf-drawer">
          <div className="cf-drawer-header">
            <div className="cf-drawer-title">
              {activeDrawer === 'inspector' && '节点详情与日志'}
              {activeDrawer === 'timeline' && '并行时间线与交互事件'}
              {activeDrawer === 'code' && '代码任务与项目概览'}
            </div>
            <button className="cf-icon-btn" onClick={() => setActiveDrawer(null)}>✕</button>
          </div>
          <div className="cf-drawer-body">
            {activeDrawer === 'inspector' && selectedInspectorItem && (
              <div>
                {selectedInspectorItem.type === 'main' && (
                  <div style={{ marginBottom: '16px' }}>
                    <button 
                      className="cf-btn primary"
                      style={{ width: '100%', justifyContent: 'center', padding: '10px', fontWeight: 600 }}
                      onClick={() => {
                        const item = selectedInspectorItem.data;
                        if (onOpenMainAgent) onOpenMainAgent(item.id, item.status !== 'needs_selection');
                      }}
                    >
                      进入对话
                    </button>
                  </div>
                )}

                {selectedInspectorItem.type === 'conflict' && (
                  <div style={{ marginBottom: '16px' }}>
                    <button 
                      className="cf-btn primary"
                      style={{ width: '100%', justifyContent: 'center', padding: '10px', fontWeight: 600, background: '#d97706' }}
                      onClick={() => {
                        const item = selectedInspectorItem.data;
                        if (onOpenConflictSession) onOpenConflictSession(item.id);
                      }}
                    >
                      打开冲突会话
                    </button>
                  </div>
                )}

                <div className="cf-section-block">
                  <div className="cf-section-title">基本信息 ({selectedInspectorItem.type})</div>
                  <div style={{ fontWeight: 650, fontSize: '15px', marginBottom: '8px' }}>
                    {selectedInspectorItem.data.title || selectedInspectorItem.data.requirement_title || selectedInspectorItem.data.name || '详情'}
                  </div>
                  <div style={{ fontSize: '13px', color: '#475569', lineHeight: '1.5' }}>
                    {selectedInspectorItem.data.instruction || selectedInspectorItem.data.description || selectedInspectorItem.data.branch_flow || selectedInspectorItem.data.prompt || '暂无详细说明。'}
                  </div>
                </div>

                {(selectedInspectorItem.data.error || selectedInspectorItem.data.last_error) && (
                  <div className="cf-section-block">
                    <div className="cf-section-title" style={{ color: '#dc2626' }}>错误信息</div>
                    <div className="cf-code-block" style={{ background: '#fef2f2', color: '#991b1b', border: '1px solid #fca5a5' }}>
                      {selectedInspectorItem.data.error || selectedInspectorItem.data.last_error}
                    </div>
                  </div>
                )}

                {(selectedInspectorItem.data.result || selectedInspectorItem.data.summary || selectedInspectorItem.data.output) && (
                  <div className="cf-section-block">
                    <div className="cf-section-title" style={{ color: '#16a34a' }}>结果与摘要</div>
                    <div style={{ fontSize: '13px', color: '#1e293b', background: '#f0fdf4', padding: '10px', borderRadius: '8px', border: '1px solid #bbf7d0' }}>
                      {selectedInspectorItem.data.result || selectedInspectorItem.data.summary || selectedInspectorItem.data.output}
                    </div>
                  </div>
                )}

                <div className="cf-section-block">
                  <details>
                    <summary style={{ cursor: 'pointer', fontSize: '13px', fontWeight: 600, color: '#475569', outline: 'none' }}>
                      查看原始 JSON 数据
                    </summary>
                    <pre className="cf-code-block" style={{ marginTop: '8px' }}>
                      {JSON.stringify(selectedInspectorItem.data, null, 2)}
                    </pre>
                  </details>
                </div>
              </div>
            )}

            {activeDrawer === 'timeline' && (
              <div>
                <div className="cf-section-block">
                  <div className="cf-section-title">近期代理事件流 (最近 {timelineEvents.length} 条)</div>
                  {timelineEvents.length === 0 ? (
                    <div style={{ padding: '16px', background: '#f8fafc', borderRadius: '8px', marginBottom: '12px' }}>
                      <div style={{ fontSize: '13px', fontWeight: 600, color: '#0f172a', marginBottom: '4px' }}>主 Agent 摘要列表</div>
                      {mainAgents.length === 0 ? (
                        <div style={{ fontSize: '12px', color: '#64748b' }}>暂无主 Agent 数据。</div>
                      ) : (
                        mainAgents.map((a, i) => (
                          <div key={i} style={{ fontSize: '12px', color: '#475569', padding: '6px 0', borderBottom: '1px solid #e2e8f0' }}>
                            <span style={{ fontWeight: 600, color: '#2563eb' }}>#{a.id}</span> {a.requirement_title || a.title || '主会话'} ({a.status || '空闲'})
                          </div>
                        ))
                      )}
                    </div>
                  ) : (
                    timelineEvents.map((ev, idx) => (
                      <div className="cf-timeline-item" key={idx}>
                        <div className="cf-timeline-dot" style={{ background: '#3b82f6' }} />
                        <div className="cf-timeline-content">
                          <div className="cf-timeline-time">{ev.timestamp ? new Date(ev.timestamp).toLocaleTimeString() : '近期'} · {ev.agentTitle}</div>
                          <div style={{ fontWeight: 600 }}>{ev.title}</div>
                          {ev.detail && <div style={{ color: '#64748b', fontSize: '12px', marginTop: '2px' }}>{ev.detail}</div>}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}

            {activeDrawer === 'code' && (
              <div>
                <div className="cf-section-block">
                  <div className="cf-section-title">系统调度与代码任务统计</div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '8px', marginBottom: '16px' }}>
                    <div style={{ background: '#f8fafc', padding: '10px', borderRadius: '8px', border: '1px solid #e2e8f0', textAlign: 'center' }}>
                      <div style={{ fontSize: '10px', color: '#64748b' }}>运行中</div>
                      <div style={{ fontSize: '16px', fontWeight: 700, color: '#2563eb' }}>
                        {overview?.running_count ?? overview?.scheduler?.running_count ?? 0}
                      </div>
                    </div>
                    <div style={{ background: '#f8fafc', padding: '10px', borderRadius: '8px', border: '1px solid #e2e8f0', textAlign: 'center' }}>
                      <div style={{ fontSize: '10px', color: '#64748b' }}>排队中</div>
                      <div style={{ fontSize: '16px', fontWeight: 700, color: '#d97706' }}>
                        {overview?.queued_count ?? overview?.scheduler?.queued_count ?? 0}
                      </div>
                    </div>
                    <div style={{ background: '#f8fafc', padding: '10px', borderRadius: '8px', border: '1px solid #e2e8f0', textAlign: 'center' }}>
                      <div style={{ fontSize: '10px', color: '#64748b' }}>收件箱</div>
                      <div style={{ fontSize: '16px', fontWeight: 700, color: '#16a34a' }}>
                        {overview?.inbox?.length || 0}
                      </div>
                    </div>
                  </div>
                </div>

                {Array.isArray(overview?.projects) && overview.projects.length > 0 && (
                  <div className="cf-section-block">
                    <div className="cf-section-title">关联项目 ({overview.projects.length})</div>
                    {overview.projects.map((p, i) => (
                      <div key={i} style={{ background: '#f8fafc', padding: '8px 10px', borderRadius: '6px', marginBottom: '6px', border: '1px solid #e2e8f0', fontSize: '12px' }}>
                        <span style={{ fontWeight: 600 }}>{p.name || p.title || p}</span>
                      </div>
                    ))}
                  </div>
                )}

                {(Array.isArray(overview?.queue) || Array.isArray(overview?.recent_results)) && (
                  <div className="cf-section-block">
                    <div className="cf-section-title">队列与最近结果</div>
                    {((overview?.queue || []).concat(overview?.recent_results || [])).slice(0, 10).map((item, i) => (
                      <div key={i} style={{ background: '#f8fafc', padding: '8px 10px', borderRadius: '6px', marginBottom: '6px', border: '1px solid #e2e8f0', fontSize: '12px' }}>
                        <div style={{ fontWeight: 600, color: '#0f172a' }}>{item.title || item.name || `任务 #${i+1}`}</div>
                        <div style={{ color: '#64748b', fontSize: '11px' }}>{item.status || item.state || '处理中'}</div>
                      </div>
                    ))}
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
    
    // Expose update method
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
