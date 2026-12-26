import React, { useEffect, useMemo, useRef, useState, useCallback } from 'react';
import * as runtime from 'react/jsx-runtime';
import * as dom from 'react-dom';
import { createGlisse } from '/vendor/glisse.js';
import { createControls } from '/controls.js';
import { createKanban } from '/kanban.js';
import { loadProfiles } from '/model-profiles.js';
import { useAnimatedPresence } from '/sheet-motion.js';
import {
  ReactFlow,
  Background,
  Position,
  MarkerType,
  useNodesState,
  useEdgesState,
  ReactFlowProvider,
} from '@xyflow/react';

import { TeamDrawer } from './team-drawer.jsx';
import { FocusWorkspace } from './focus-workspace.jsx';
import { DecisionGateBar, CollabMessageDrawer } from './collab-drawer.jsx';
import { createFlowNodeTypes } from './flow-nodes.jsx';
import { computeTopologyLayout } from './flow-layout.js';
import { Checklist } from './checklist.jsx';
import { Review } from './review.jsx';
import { Overview } from './overview.jsx';
import { Templates } from './templates.jsx';
import { Maintenance } from './maintenance.jsx';

const glass = createGlisse(React, runtime, dom);
const { Button, Input, SegmentedControl, Toolbar } = glass;
const { Choice } = createControls(React, glass, dom.createPortal, () => null);

// Native /api request adapter matching shell.js for direct Kanban reuse
async function apiRequest(path, method = 'GET', body, key) {
  const res = await fetch('/api' + path, {
    method,
    headers: {
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(key ? { Authorization: 'Bearer ' + key } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw Error(typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail || `HTTP ${res.status}`));
  }
  return res.status === 204 ? null : res.json();
}

const NativeKanban = createKanban(React, glass, apiRequest, Choice);

// Module-level nodeTypes & edge options matching original FlowPilot paper.css / ReactFlow
const nodeTypes = createFlowNodeTypes(glass, Choice);
const defaultEdgeOptions = {
  type: 'default',
  markerEnd: { type: MarkerType.ArrowClosed, color: '#6784ac', width: 13, height: 13 },
};
const fitViewOptions = { maxZoom: 1.22, padding: 0.09 };
const COMPACT_QUERY = '(max-width: 1024px)';

function matchesCompactViewport() {
  return typeof window !== 'undefined'
    && typeof window.matchMedia === 'function'
    && window.matchMedia(COMPACT_QUERY).matches;
}

const toolGlyph = (d) => (
  <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={d} />
  </svg>
);

// Module top-level FlowCanvasContent: prevents ReactFlow unmount/remount on parent polling
const FlowCanvasContent = React.memo(function FlowCanvasContent({
  plan,
  cliAgents,
  selectedNodeId,
  launching,
  verifying,
  confirming,
  posMapRef,
  handleLaunch,
  handleVerify,
  handleRework,
  handleConfirm,
  handleIterate,
  handleSelectNode,
  handleSelectSpecialNode,
  handleChangeAgentModel,
  handleOpenReport,
  handleConnect,
  handleAddWorkstream,
  ptySessions,
  handleOpenWorkspace,
  showToast,
}) {
  const rfInstanceRef = useRef(null);
  const containerRef = useRef(null);
  const lastFittedPlanIdRef = useRef(null);
  const layoutModeRef = useRef({ compact: null, planId: null });
  const [compactViewport, setCompactViewport] = useState(matchesCompactViewport);
  const lastCompactRef = useRef(compactViewport);
  const [zoomPct, setZoomPct] = useState(100);
  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState([]);
  const nodesRef = useRef(nodes);
  nodesRef.current = nodes;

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

  const { computedNodes, computedEdges } = useMemo(() => {
    if (!plan) return { computedNodes: [], computedEdges: [] };
    const nodesArr = [];
    const edgesArr = [];
    const wsList = Array.isArray(plan.workstreams) ? plan.workstreams : [];
    const status = plan.status || 'draft';
    const verification = plan.data?.verification || plan.verification;
    const pid = plan.id || 'default';
    const compact = Boolean(compactViewport);
    const suffix = compact ? ':compact' : '';
    const storeKey = `flowpilot.nodePos.${pid}${compact ? '.compact' : ''}`;

    // Load persisted positions from localStorage once per plan (separate namespaces for desktop vs compact)
    let storedPositions = {};
    try {
      const raw = window.localStorage.getItem(storeKey);
      if (raw) storedPositions = JSON.parse(raw) || {};
    } catch {}
    Object.entries(storedPositions).forEach(([nid, pos]) => {
      const k = `plan-${pid}${suffix}-${nid}`;
      if (!posMapRef.current[k] && pos && typeof pos.x === 'number' && typeof pos.y === 'number') {
        posMapRef.current[k] = pos;
      }
    });

    const { positions } = computeTopologyLayout(plan, { compact });
    const getPos = (nodeId, fallback) => posMapRef.current[`plan-${pid}${suffix}-${nodeId}`] || positions[nodeId] || fallback;

    const wsKeyMap = {};
    wsList.forEach((ws, idx) => {
      const key = ws.ws_key || ws.id || `idx_${idx}`;
      const nodeId = `node-ws-${key}`;
      wsKeyMap[key] = nodeId;
      if (ws.id) wsKeyMap[ws.id] = nodeId;
      if (ws.ws_key) wsKeyMap[ws.ws_key] = nodeId;
    });

    // 1. Assign Node (任务分配型)
    nodesArr.push({
      id: 'node-assign',
      type: 'assignNode',
      position: getPos('node-assign', { x: 60, y: 300 }),
      data: {
        plan,
        workstreams: wsList,
        launching,
        isSelected: selectedNodeId === 'node-assign',
        onSelectNode: () => handleSelectSpecialNode && handleSelectSpecialNode('assign'),
        onStartPlan: handleLaunch,
        onLaunch: handleLaunch,
        outputPos: Position.Right,
      },
    });

    // 2. Execute Nodes (任务执行型)
    const incomingTargets = new Set();
    wsList.forEach((ws) => {
      const deps = Array.isArray(ws.depends_on) ? ws.depends_on : [];
      deps.forEach((d) => incomingTargets.add(d));
    });

    wsList.forEach((ws, idx) => {
      const key = ws.ws_key || ws.id || `idx_${idx}`;
      const nodeId = wsKeyMap[key] || `node-ws-${key}`;
      const isSelected = selectedNodeId === key || selectedNodeId === ws.id;

      nodesArr.push({
        id: nodeId,
        type: 'executeNode',
        position: getPos(nodeId, { x: 430, y: 80 + idx * 250 }),
        data: {
          ws,
          cliAgents,
          isSelected,
          ptyState: ptySessions?.[ws.id] || null,
          onSelectNode: () => handleSelectNode(ws),
          onOpenWorkspace: handleOpenWorkspace,
          onChangeAgentModel: handleChangeAgentModel,
          onRetry: handleLaunch,
          inputPos: Position.Left,
          outputPos: Position.Right,
        },
      });

      const depends = Array.isArray(ws.depends_on) ? ws.depends_on : [];
      if (depends.length === 0) {
        edgesArr.push({
          id: `edge-assign-${nodeId}`,
          source: 'node-assign',
          target: nodeId,
          type: 'default',
          animated: status === 'running' || ws.status === 'running',
        });
      } else {
        let connectedAny = false;
        depends.forEach((dep) => {
          const upNodeId = wsKeyMap[dep];
          if (upNodeId) {
            connectedAny = true;
            edgesArr.push({
              id: `edge-${upNodeId}-${nodeId}`,
              source: upNodeId,
              target: nodeId,
              type: 'default',
              animated: ws.status === 'running',
            });
          }
        });
        if (!connectedAny) {
          edgesArr.push({
            id: `edge-assign-${nodeId}`,
            source: 'node-assign',
            target: nodeId,
            type: 'default',
            animated: ws.status === 'running',
          });
        }
      }
    });

    // 3. Verify Node (任务验收型：合并验收与交付确认)
    nodesArr.push({
      id: 'node-verify',
      type: 'verifyNode',
      position: getPos('node-verify', { x: 800, y: 300 }),
      data: {
        plan,
        workstreams: wsList,
        cliAgents,
        verifying,
        confirming,
        isSelected: selectedNodeId === 'node-verify',
        onSelectNode: () => handleSelectSpecialNode && handleSelectSpecialNode('verify'),
        onVerify: handleVerify,
        onRework: handleRework,
        onConfirm: handleConfirm,
        onIterate: handleIterate,
        onOpenReport: handleOpenReport,
        inputPos: Position.Left,
      },
    });

    const leafWsList = wsList.filter((ws) => {
      const k = ws.ws_key || ws.id;
      return !incomingTargets.has(k);
    });
    const targetWsForVerify = leafWsList.length > 0 ? leafWsList : wsList;

    if (targetWsForVerify.length > 0) {
      targetWsForVerify.forEach((ws) => {
        const k = ws.ws_key || ws.id;
        const nId = wsKeyMap[k];
        if (nId) {
          edgesArr.push({
            id: `edge-${nId}-verify`,
            source: nId,
            target: 'node-verify',
            type: 'default',
            animated: verifying,
          });
        }
      });
    } else {
      edgesArr.push({
        id: 'edge-assign-verify',
        source: 'node-assign',
        target: 'node-verify',
        type: 'default',
      });
    }

    // Rework Dashed Loop Edges
    if (verification && verification.passed === false && Array.isArray(verification.issues)) {
      verification.issues.forEach((issue, i) => {
        const targetKey = issue.workstream_key || wsList[0]?.ws_key || wsList[0]?.id;
        const targetNodeId = wsKeyMap[targetKey];
        if (targetNodeId) {
          edgesArr.push({
            id: `edge-rework-${i}`,
            source: 'node-verify',
            sourceHandle: 'rework-out',
            target: targetNodeId,
            targetHandle: 'rework-in',
            type: 'default',
            markerEnd: { type: MarkerType.ArrowClosed, color: '#ef4444', width: 13, height: 13 },
            animated: true,
            style: { stroke: '#ef4444', strokeDasharray: '6 4', strokeWidth: 1.8 },
            label: '返工',
            labelStyle: { fill: '#ef4444', fontWeight: 500, fontSize: 11 },
          });
        }
      });
    }

    return { computedNodes: nodesArr, computedEdges: edgesArr };
  }, [plan, cliAgents, selectedNodeId, launching, verifying, confirming, posMapRef, ptySessions, handleOpenWorkspace, handleLaunch, handleVerify, handleRework, handleConfirm, handleIterate, handleSelectNode, handleSelectSpecialNode, handleChangeAgentModel, handleOpenReport, compactViewport]);

  // Preserve live dragged positions during plan polling; reset positions when plan or viewport mode changes
  useEffect(() => {
    const prevMode = layoutModeRef.current;
    const nextMode = { compact: compactViewport, planId: plan?.id || null };
    const modeChanged = prevMode.compact !== nextMode.compact || prevMode.planId !== nextMode.planId;
    layoutModeRef.current = nextMode;
    const suffix = compactViewport ? ':compact' : '';
    setNodes((prevNodes) => {
      const prevMap = new Map(prevNodes.map((n) => [n.id, n]));
      return computedNodes.map((cn) => {
        const existing = prevMap.get(cn.id);
        const savedPos = plan?.id ? posMapRef.current[`plan-${plan.id}${suffix}-${cn.id}`] : null;
        return {
          ...cn,
          position: savedPos || (modeChanged ? cn.position : (existing?.position || cn.position)),
          selected: existing ? existing.selected : cn.selected,
        };
      });
    });
    setEdges(computedEdges);
  }, [computedNodes, computedEdges, plan?.id, posMapRef, setNodes, setEdges, compactViewport]);

  // Compact (<=740px) readable default view: zoom 1.0, centered single column, below the toolbar.
  const applyCompactViewport = useCallback((duration = 0) => {
    const rf = rfInstanceRef.current;
    const wrap = containerRef.current;
    if (!rf || !wrap) return;
    const flowEl = wrap.querySelector('.react-flow');
    const rect = flowEl?.getBoundingClientRect();
    if (!rect || rect.width < 40 || rect.height < 40) return;
    const currentNodes = nodesRef.current || [];
    if (!currentNodes.length) return;
    let minX = Infinity;
    let minY = Infinity;
    currentNodes.forEach((n) => {
      const x = Number(n.position?.x) || 0;
      const y = Number(n.position?.y) || 0;
      if (x < minX) minX = x;
      if (y < minY) minY = y;
    });
    if (!Number.isFinite(minX) || !Number.isFinite(minY)) return;
    const nodeEl = wrap.querySelector('.react-flow__node');
    const cardWidth = nodeEl?.offsetWidth || 304;
    const zoom = 1;
    const toolbarEl = wrap.querySelector('.canvas-tools');
    const toolbarRect = toolbarEl?.getBoundingClientRect();
    const toolbarBottom = toolbarRect ? toolbarRect.bottom - rect.top + 14 : 64;
    const topOffset = Math.max(16, Math.min(Math.round(toolbarBottom), Math.max(16, rect.height - 200)));
    const centeredX = Math.max(8, (rect.width - cardWidth * zoom) / 2);
    const x = Math.round(centeredX - minX * zoom);
    const y = Math.round(topOffset - minY * zoom);
    if (typeof rf.setViewport === 'function') {
      rf.setViewport({ x, y, zoom }, { duration });
    }
    setZoomPct(Math.round(zoom * 100));
  }, []);

  // Re-apply the readable compact view (or desktop fitView) when switching between narrow and wide modes
  useEffect(() => {
    if (lastCompactRef.current === compactViewport) return;
    lastCompactRef.current = compactViewport;
    lastFittedPlanIdRef.current = null;
  }, [compactViewport]);

  // Fit view ONCE when switching to a new plan; compact mode uses a readable zoom=1 viewport instead
  useEffect(() => {
    const pid = plan?.id || null;
    if (!pid) {
      lastFittedPlanIdRef.current = null;
      return undefined;
    }
    if (computedNodes.length === 0 || lastFittedPlanIdRef.current === pid) return undefined;
    let cancelled = false;
    let timer = 0;
    const run = () => {
      if (cancelled || lastFittedPlanIdRef.current === pid) return;
      lastFittedPlanIdRef.current = pid;
      if (compactViewport) applyCompactViewport(0);
      else rfInstanceRef.current?.fitView({ ...fitViewOptions, duration: 250 });
    };
    const raf = requestAnimationFrame(() => {
      timer = setTimeout(run, compactViewport ? 70 : 0);
    });
    return () => {
      cancelled = true;
      cancelAnimationFrame(raf);
      clearTimeout(timer);
    };
  }, [plan?.id, computedNodes.length, compactViewport, applyCompactViewport]);

  // Keep the compact view centered/readable after stage width changes (orientation, window resize)
  useEffect(() => {
    if (!compactViewport) return undefined;
    if (typeof window === 'undefined' || typeof ResizeObserver === 'undefined') return undefined;
    const wrap = containerRef.current;
    if (!wrap) return undefined;
    let lastWidth = wrap.getBoundingClientRect().width;
    let timer = 0;
    const settle = () => {
      timer = 0;
      const nextWidth = wrap.getBoundingClientRect().width;
      if (Math.abs(nextWidth - lastWidth) > 1) {
        lastWidth = nextWidth;
        applyCompactViewport(0);
      }
    };
    const observer = new ResizeObserver((entries) => {
      const nextWidth = entries[0]?.contentRect?.width ?? wrap.getBoundingClientRect().width;
      if (Math.abs(nextWidth - lastWidth) > 1) {
        if (timer) clearTimeout(timer);
        timer = setTimeout(settle, 160);
      }
    });
    observer.observe(wrap);
    return () => {
      if (timer) clearTimeout(timer);
      observer.disconnect();
    };
  }, [compactViewport, applyCompactViewport]);

  const handleNodesChange = useCallback((changes) => {
    onNodesChange(changes);
    if (!plan || !Array.isArray(changes)) return;
    const pid = plan.id;
    const suffix = compactViewport ? ':compact' : '';
    const prefix = `plan-${pid}${suffix}-`;
    changes.forEach((chg) => {
      if (chg.type === 'position' && chg.position) {
        posMapRef.current[`${prefix}${chg.id}`] = chg.position;
      }
    });
      try {
        const saved = Object.fromEntries(Object.entries(posMapRef.current).filter(([key]) => key.startsWith(prefix)).map(([key, value]) => [key.slice(prefix.length), value]));
        window.localStorage.setItem(`flowpilot.nodePos.${pid}${compactViewport ? '.compact' : ''}`, JSON.stringify(saved));
      } catch {}
  }, [onNodesChange, plan, posMapRef, compactViewport]);

  const handleFitCanvas = useCallback(() => {
    if (compactViewport) applyCompactViewport(250);
    else rfInstanceRef.current?.fitView({ ...fitViewOptions, duration: 250 });
  }, [compactViewport, applyCompactViewport]);

  const handleResetLayout = useCallback(() => {
    if (plan) {
      const pid = plan.id;
      const prefix = `plan-${pid}${compactViewport ? ':compact' : ''}-`;
      Object.keys(posMapRef.current).forEach((k) => {
        if (k.startsWith(prefix)) delete posMapRef.current[k];
      });
      try {
        window.localStorage.removeItem(`flowpilot.nodePos.${pid}${compactViewport ? '.compact' : ''}`);
      } catch {}
      const { positions } = computeTopologyLayout(plan, { compact: compactViewport });
      setNodes((prev) => prev.map((n) => (positions[n.id] ? { ...n, position: positions[n.id] } : n)));
    }
    requestAnimationFrame(() => {
      if (compactViewport) applyCompactViewport(300);
      else rfInstanceRef.current?.fitView({ ...fitViewOptions, duration: 300 });
    });
    showToast('已按拓扑层级整理画布布局');
  }, [plan, posMapRef, setNodes, showToast, compactViewport, applyCompactViewport]);

  const hasNodes = nodes.length > 0;
  const toolbarItems = useMemo(() => [
    [
      { label: '缩小', icon: toolGlyph('M5 12h14'), onSelect: () => rfInstanceRef.current?.zoomOut() },
      { label: `${zoomPct}%`, onSelect: () => rfInstanceRef.current?.zoomTo(1) },
      { label: '放大', icon: toolGlyph('M12 5v14M5 12h14'), onSelect: () => rfInstanceRef.current?.zoomIn() },
    ],
    [
      { label: '适应画布', icon: toolGlyph('M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5'), disabled: !hasNodes, onSelect: handleFitCanvas },
      { label: '整理布局', icon: toolGlyph('M4 6h16M4 12h10M4 18h14'), disabled: !hasNodes, onSelect: handleResetLayout },
    ],
  ], [zoomPct, hasNodes, handleFitCanvas, handleResetLayout]);

  return (
    <div ref={containerRef} className={`canvas-column fw-canvas-wrap ${compactViewport ? 'fw-compact' : ''}`}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        defaultEdgeOptions={defaultEdgeOptions}
        minZoom={0.1}
        maxZoom={2.5}
        nodesDraggable={true}
        nodesConnectable={true}
        elementsSelectable={true}
        onInit={(instance) => {
          rfInstanceRef.current = instance;
          const vp = instance.getViewport?.();
          if (vp?.zoom) setZoomPct(Math.round(vp.zoom * 100));
        }}
        onMove={(_, viewport) => {
          if (viewport && typeof viewport.zoom === 'number') {
            setZoomPct(Math.round(viewport.zoom * 100));
          }
        }}
        onNodesChange={handleNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={handleConnect}
        onPaneClick={() => {
          handleSelectNode(null);
          if (handleSelectSpecialNode) handleSelectSpecialNode(null);
        }}
        onNodeClick={(_, node) => {
          if ((node.type === 'executeNode' || node.type === 'agentNode') && node.data?.ws) {
            handleSelectNode(node.data.ws);
          } else if (node.type === 'assignNode' || node.type === 'startNode' || node.type === 'plannerNode') {
            if (handleSelectSpecialNode) handleSelectSpecialNode('assign');
          } else if (node.type === 'verifyNode' || node.type === 'confirmNode') {
            if (handleSelectSpecialNode) handleSelectSpecialNode('verify');
          }
        }}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          const agentId = e.dataTransfer.getData('text/plain');
          if (agentId && rfInstanceRef.current) {
            const flowPos = rfInstanceRef.current.screenToFlowPosition({ x: e.clientX, y: e.clientY });
            handleAddWorkstream(agentId, 'code', flowPos);
          }
        }}
      >
        <Background color="#cbd1df" gap={20} size={1.13} />
      </ReactFlow>

      <Toolbar className="canvas-tools" aria-label="画布工具" items={toolbarItems} />
    </div>
  );
});

export function FlowWorkbench({ token, repos = [], repoId, setRepoId, selected, call, load, onOpenSettings, proMode }) {
  const [plans, setPlans] = useState([]);
  const [planId, setPlanId] = useState('');
  const [plan, setPlan] = useState(null);
  const [cliAgents, setCliAgents] = useState([]);
  const [selectedNodeId, setSelectedNodeId] = useState(null);
  const [selectedWs, setSelectedWs] = useState(null);
  const [selectedSpecial, setSelectedSpecial] = useState(null); // null | 'assign' | 'verify'
  const [specialForm, setSpecialForm] = useState({
    goal: '',
    acceptance: '',
    planner_provider: 'auto',
    planner_model: '',
    verify_executor: '',
    verify_model: '',
    verify_prompt: '',
  });
  
  // UI states
  const [focusMode, setFocusMode] = useState(false);
  const [foldedRail, setFoldedRail] = useState(false);
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);

  // Team & Requirement drawer states
  const [teamDrawerOpen, setTeamDrawerOpen] = useState(false);
  const [reqDrawerOpen, setReqDrawerOpen] = useState(false);
  const [reqCount, setReqCount] = useState(0);
  const [activeRequirement, setActiveRequirement] = useState(null);
  
  // Bind folder modal states
  const [bindModalOpen, setBindModalOpen] = useState(false);
  const [bindFolderPath, setBindFolderPath] = useState('');
  const [pickingFolder, setPickingFolder] = useState(false);
  const bindModalMotion = useAnimatedPresence(React, bindModalOpen, { mode: 'cloth' });

  // Professional tool modals
  const [activeToolModal, setActiveToolModal] = useState(null); // 's3' | 's4' | 's7' | 's8'
  const lastToolModalRef = useRef(activeToolModal);
  if (activeToolModal) lastToolModalRef.current = activeToolModal;
  const displayedToolModal = activeToolModal || lastToolModalRef.current;
  const toolModalMotion = useAnimatedPresence(React, Boolean(activeToolModal), { mode: 'cloth' });
  const [reportModalOpen, setReportModalOpen] = useState(false);
  const lastReportPlanRef = useRef(null);
  if (reportModalOpen && plan) lastReportPlanRef.current = plan;
  const displayedReportPlan = (reportModalOpen && plan) ? plan : lastReportPlanRef.current;
  const reportModalMotion = useAnimatedPresence(React, Boolean(reportModalOpen && plan), { mode: 'cloth' });

  // Command bar states
  const [goalText, setGoalText] = useState('');
  const [criteriaText, setCriteriaText] = useState('');
  const [plannerProvider, setPlannerProvider] = useState('auto');
  const [plannerModel, setPlannerModel] = useState('');
  const [dispatching, setDispatching] = useState(false);
  const [launching, setLaunching] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [reworkFeedback, setReworkFeedback] = useState('');
  const goalInputRef = useRef(null);

  // Position map ref to persist node coordinates during plan polling/updates
  const posMapRef = useRef({});
  useEffect(() => {
    if (!plan?.id) return;
    try {
      const pid = plan.id;
      const desktop = JSON.parse(window.localStorage.getItem(`flowpilot.nodePos.${pid}`) || '{}');
      Object.entries(desktop).forEach(([nid, pos]) => {
        if (pos && typeof pos.x === 'number' && typeof pos.y === 'number') posMapRef.current[`plan-${pid}-${nid}`] = pos;
      });
      const compact = JSON.parse(window.localStorage.getItem(`flowpilot.nodePos.${pid}.compact`) || '{}');
      Object.entries(compact).forEach(([nid, pos]) => {
        if (pos && typeof pos.x === 'number' && typeof pos.y === 'number') posMapRef.current[`plan-${pid}:compact-${nid}`] = pos;
      });
    } catch {}
  }, [plan?.id]);

  // Auto rework setting synced from localStorage / window message
  const [autoRework, setAutoRework] = useState(() => {
    try {
      const raw = window.localStorage.getItem('flowpilot.uiSettings');
      if (raw) {
        const parsed = JSON.parse(raw);
        return !!parsed.autoRework;
      }
    } catch {}
    return false;
  });

  // Inspector states
  const [inspectorTab, setInspectorTab] = useState('logs'); // 'logs' | 'config' | 'diff'
  const [liveLogs, setLiveLogs] = useState('');
  const [nodeDiff, setNodeDiff] = useState('');
  const [configForm, setConfigForm] = useState({ name: '', brief: '', goal: '', task_kind: 'code', role: 'coding', executor: 'codex', model: '', scope_files: '' });

  const [toast, setToast] = useState(null);

  function showToast(msg, type = 'success') {
    setToast({ msg, type });
    setTimeout(() => setToast(null), 3500);
  }

  // Load plans and CLI agents
  const loadWorkspaceData = useCallback(async (probeAgents = false) => {
    if (!token) return;
    try {
      const plansUrl = repoId ? `/parallel/plans?repository_id=${encodeURIComponent(repoId)}` : '/parallel/plans';
      const agentsUrl = probeAgents ? '/cli-agents?probe=1' : '/cli-agents';
      const [plansRes, agentsRes] = await Promise.all([
        call(plansUrl, token).catch(() => ({ plans: [] })),
        call(agentsUrl, token).catch(() => ({ agents: [] })),
      ]);
      const plansList = Array.isArray(plansRes) ? plansRes : (Array.isArray(plansRes?.plans) ? plansRes.plans : []);
      const agentsList = Array.isArray(agentsRes) ? agentsRes : (Array.isArray(agentsRes?.agents) ? agentsRes.agents : []);
      setPlans(plansList);
      setCliAgents(agentsList);
      if (plansList.length > 0 && (!planId || !plansList.some(p => p.id === planId))) {
        setPlanId(plansList[0].id);
      } else if (plansList.length === 0) {
        setPlanId('');
        setPlan(null);
      }
    } catch (err) {
      console.error(err);
    }
  }, [token, repoId, planId, call]);

  useEffect(() => {
    loadWorkspaceData(false);
  }, [token, repoId]);

  // Load active plan detail
  const loadPlanDetail = useCallback(async (pid) => {
    if (!token || !pid) return;
    try {
      const detail = await call(`/parallel/plans/${pid}`, token);
      if (!detail) return;
      const base = detail.plan || detail;
      setPlan({
        ...base,
        workstreams: detail.workstreams ?? base.workstreams ?? [],
        integrations: detail.integrations ?? base.integrations ?? [],
        integration_change: detail.integration_change !== undefined ? detail.integration_change : null,
        events: detail.events ?? [],
      });
    } catch (err) {
      console.error(err);
    }
  }, [token, call]);

  useEffect(() => {
    if (planId) {
      loadPlanDetail(planId);
    }
  }, [planId, loadPlanDetail]);

  // Auto polling when running or reworking
  useEffect(() => {
    if (!plan || !['running', 'reworking'].includes(plan.status)) return;
    const timer = setInterval(() => {
      loadPlanDetail(plan.id);
    }, 2000);
    return () => clearInterval(timer);
  }, [plan, loadPlanDetail]);

  // P0-P1 Focus Workspace (PTY + Diff), Decision Gate & Collab Messages state
  const [focusWsId, setFocusWsId] = useState(null);
  const [collabDrawerOpen, setCollabDrawerOpen] = useState(false);
  const [ptySessions, setPtySessions] = useState({});
  const collabCall = useCallback((path, options) => call(path, token, options), [call, token]);
  const handleOpenWorkspace = useCallback((ws) => {
    const id = typeof ws === 'string' ? ws : (ws?.id || ws?.ws_key);
    if (id) setFocusWsId(id);
  }, []);

  useEffect(() => {
    if (!token) return;
    let active = true;
    const fetchSessions = async () => {
      try {
        const list = await call('/pty/sessions', token);
        if (!active || !Array.isArray(list)) return;
        const map = {};
        list.forEach((s) => { if (s?.workstream_id) map[s.workstream_id] = s; });
        setPtySessions(map);
      } catch {}
    };
    fetchSessions();
    const timer = setInterval(fetchSessions, 3000);
    return () => { active = false; clearInterval(timer); };
  }, [token, call]);

  // Ready primary agents count
  const readyPrimary = useMemo(() => {
    const mainIds = ['codex', 'claude', 'agy'];
    return mainIds.filter(id => {
      const a = cliAgents.find(ag => ag.id === id);
      return a && a.installed && a.enabled !== false;
    }).length;
  }, [cliAgents]);

  // Actions
  async function handleLaunch() {
    if (!plan) return;
    setLaunching(true);
    try {
      await call(`/parallel/plans/${plan.id}/launch`, token, { method: 'POST' });
      showToast('协作已成功启动');
      loadPlanDetail(plan.id);
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      setLaunching(false);
    }
  }

  async function handleVerify() {
    if (!plan) return;
    setVerifying(true);
    try {
      await call(`/parallel/plans/${plan.id}/verify`, token, { method: 'POST' });
      showToast('整合与验收扫描完成');
      loadPlanDetail(plan.id);
      try {
        const kanbanData = await call('/kanban', token).catch(() => ({}));
        const list = Array.isArray(kanbanData) ? kanbanData : (kanbanData.items || []);
        setReqCount(list.filter(i => i.status === 'backlog' || i.status === 'doing').length);
      } catch {}
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      setVerifying(false);
    }
  }

  async function handleRework() {
    if (!plan) return;
    try {
      await call(`/parallel/plans/${plan.id}/rework`, token, {
        method: 'POST',
        body: JSON.stringify({ feedback: reworkFeedback || '根据验收意见进行返工' })
      });
      showToast('已触发带反馈返工');
      setReworkFeedback('');
      loadPlanDetail(plan.id);
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  async function handleConfirm() {
    if (!plan) return;
    setConfirming(true);
    try {
      await call(`/parallel/plans/${plan.id}/confirm`, token, {
        method: 'POST',
        body: JSON.stringify({ confirmed: true, note: '用户确认交付' }),
      });
      showToast('交付确认成功，方案已归档');
      setReportModalOpen(false);
      loadPlanDetail(plan.id);
      try {
        const kanbanData = await call('/kanban', token).catch(() => ({}));
        const list = Array.isArray(kanbanData) ? kanbanData : (kanbanData.items || []);
        setReqCount(list.filter(i => i.status === 'backlog' || i.status === 'doing').length);
      } catch {}
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      setConfirming(false);
    }
  }

  const handleOpenReport = useCallback(() => {
    setReportModalOpen(true);
  }, []);

  async function handleIterate() {
    if (!plan) return;
    const feedback = window.prompt('请输入迭代意见：');
    if (!feedback) return;
    try {
      await call(`/parallel/plans/${plan.id}/iterate`, token, {
        method: 'POST',
        body: JSON.stringify({ feedback })
      });
      showToast('已发起新一轮迭代规划');
      loadPlanDetail(plan.id);
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  // Handle loading requirement from requirement drawer
  const handleLoadRequirement = useCallback((item) => {
    setActiveRequirement(item);
    setReqDrawerOpen(false);
    setPlanId('');
    setPlan(null);
    setSelectedWs(null);
    setSelectedNodeId(null);
    setGoalText(item.title || '');
    setCriteriaText(item.detail || '');
    if (goalInputRef.current) goalInputRef.current.focus();
    showToast('已载入需求，可直接点击生成规划');
  }, []);

  async function refreshReqCount() {
    try {
      const r = await fetch('/api/kanban');
      if (!r.ok) return;
      const data = await r.json();
      const list = Array.isArray(data) ? data : (data?.items || []);
      setReqCount(list.filter(i => i.status === 'backlog' || i.status === 'doing').length);
    } catch {}
  }

  async function handleDispatch(e) {
    e?.preventDefault();
    const goal = goalText.trim();
    if (!goal) {
      showToast('请输入研发目标', 'error');
      return;
    }
    if (!repoId) {
      showToast('请先选择或绑定一个本地项目', 'error');
      return;
    }
    setDispatching(true);
    try {
      const cliIds = new Set((cliAgents || []).map((a) => a.id));
      const isDirectTool = ['auto', 'offline', 'codex', 'claude', 'agy', 'aliyun'].includes(plannerProvider)
        || plannerProvider.startsWith('custom:')
        || cliIds.has(plannerProvider);
      const resolvedPlannerTool = isDirectTool ? plannerProvider : 'aliyun';
      const isCliProvider = cliIds.has(plannerProvider) && !['aliyun', 'offline'].includes(plannerProvider);
      const res = await call('/orchestrate/dispatch', token, {
        method: 'POST',
        body: JSON.stringify({
          repository_id: repoId,
          goal: goal,
          acceptance: criteriaText.trim(),
          requirement_id: activeRequirement?.id || '',
          target_branch: activeRequirement?.branch || '',
          planner_tool: resolvedPlannerTool,
          planner_provider: plannerProvider,
          planner_model: plannerModel,
          default_model: isCliProvider ? plannerModel : '',
          auto_route: true,
          auto_rework: autoRework,
        })
      });
      const nextPlanId = res?.plan_id || res?.plan?.id;
      showToast('流程图拆解生成成功！');
      setGoalText('');
      setCriteriaText('');
      setActiveRequirement(null);
      await loadWorkspaceData(false);
      if (nextPlanId) {
        setPlanId(nextPlanId);
        await loadPlanDetail(nextPlanId);
      }
      refreshReqCount();
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      setDispatching(false);
    }
  }

  // Robust Add Workstream (supports dropping / clicking)
  async function handleAddWorkstream(agentId, taskKind = 'code', customDropPos = null) {
    let currentPlan = plan;
    let targetPlanId = planId;

    try {
      if (!currentPlan) {
        if (!repoId) {
          showToast('请先选择或绑定一个本地项目', 'error');
          return;
        }
        const newPlanRes = await call('/parallel/plans', token, {
          method: 'POST',
          body: JSON.stringify({
            repository_id: repoId,
            goal: goalText.trim() || '自定义协作方案',
            planner_tool: ['auto', 'offline', 'codex', 'claude', 'agy', 'aliyun'].includes(plannerProvider) ? plannerProvider : 'auto',
            planner_provider: plannerProvider,
            planner_model: plannerModel,
          })
        });
        targetPlanId = newPlanRes?.id || newPlanRes?.plan_id;
        if (!targetPlanId) throw new Error('创建方案失败');
        setPlanId(targetPlanId);
        const detail = await call(`/parallel/plans/${targetPlanId}`, token);
        currentPlan = detail.plan || detail;
        currentPlan.workstreams = detail.workstreams ?? currentPlan.workstreams ?? [];
      }

      const wsList = [...(currentPlan.workstreams || [])];
      const newKey = `ws_${Date.now()}_${Math.random().toString(36).substr(2, 4)}`;
      const matchedAgent = (cliAgents || []).find(a => a.id === agentId);
      const newWs = {
        key: newKey,
        ws_key: newKey,
        name: `${matchedAgent?.name || (agentId === 'claude' ? 'Claude' : agentId === 'agy' ? 'Antigravity' : 'Codex')} 子任务`,
        brief: (goalText.trim() || '新增并行子任务').slice(0, 15),
        goal: goalText.trim() || '新增并行子任务',
        task_kind: taskKind,
        role_tag: taskKind === 'readonly' ? 'research' : 'coding',
        routing_reason: '手动快速添加节点',
        executor: agentId,
        model: matchedAgent?.default_model || '',
        mode: 'parallel',
        scope_files: [],
        depends_on: wsList.length > 0 ? [wsList[wsList.length - 1].ws_key] : [],
        interface_notes: ''
      };
      wsList.push(newWs);

      if (customDropPos) {
        const suffix = matchesCompactViewport() ? ':compact' : '';
        posMapRef.current[`plan-${currentPlan.id}${suffix}-node-ws-${newKey}`] = customDropPos;
      }

      await call(`/parallel/plans/${currentPlan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify({
          workstreams: wsList.map(w => ({
            key: w.ws_key || w.key,
            ws_key: w.ws_key || w.key,
            name: w.name,
            brief: w.brief || '',
            goal: w.goal,
            task_kind: w.task_kind || 'code',
            role_tag: w.role_tag || 'coding',
            routing_reason: w.routing_reason || '',
            executor: w.executor || 'codex',
            model: w.model || '',
            mode: w.mode || 'parallel',
            scope_files: Array.isArray(w.scope_files) ? w.scope_files : [],
            depends_on: Array.isArray(w.depends_on) ? w.depends_on : [],
            interface_notes: w.interface_notes || ''
          }))
        })
      });
      showToast('已添加新工作流节点');
      loadPlanDetail(currentPlan.id);
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  // Delete current selected node
  async function handleDeleteSelectedNode() {
    if (!plan || !selectedWs) return;
    const targetKey = selectedWs.ws_key || selectedWs.id;
    const wsList = (plan.workstreams || []).filter(w => (w.ws_key || w.id) !== targetKey);
    try {
      await call(`/parallel/plans/${plan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify({ workstreams: wsList })
      });
      showToast('节点已成功移除');
      setSelectedWs(null);
      setSelectedNodeId(null);
      loadPlanDetail(plan.id);
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  // Handle manual connection in React Flow
  async function handleConnect(connection) {
    if (!plan) return;
    const sourceNodeId = connection.source;
    const targetNodeId = connection.target;
    if (!sourceNodeId.startsWith('node-ws-') || !targetNodeId.startsWith('node-ws-')) return;

    const sourceWsKey = sourceNodeId.replace('node-ws-', '');
    const targetWsKey = targetNodeId.replace('node-ws-', '');

    const wsList = (plan.workstreams || []).map(w => {
      const wKey = w.ws_key || w.id;
      if (wKey === targetWsKey) {
        const currentDeps = Array.isArray(w.depends_on) ? w.depends_on : [];
        if (!currentDeps.includes(sourceWsKey)) {
          return { ...w, depends_on: [...currentDeps, sourceWsKey] };
        }
      }
      return w;
    });

    try {
      await call(`/parallel/plans/${plan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify({ workstreams: wsList })
      });
      showToast('连线依赖更新成功');
      loadPlanDetail(plan.id);
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  // Select execute node / workstream
  function handleSelectNode(wsObj) {
    if (!wsObj) {
      setSelectedNodeId(null);
      setSelectedWs(null);
      return;
    }
    const key = wsObj.ws_key || wsObj.id;
    setSelectedSpecial(null);
    setSelectedNodeId(key);
    setSelectedWs(wsObj);
    setConfigForm({
      name: wsObj.name || '',
      brief: wsObj.brief || '',
      goal: wsObj.goal || '',
      task_kind: wsObj.task_kind || 'code',
      role: wsObj.role_tag || wsObj.role || 'coding',
      executor: wsObj.executor || 'codex',
      model: wsObj.model || '',
      scope_files: (wsObj.scope_files || []).join(', ')
    });
  }

  // Select assign / verify special node
  const handleSelectSpecialNode = useCallback((kind) => {
    if (!kind || !plan) {
      setSelectedSpecial(null);
      return;
    }
    setSelectedWs(null);
    setSelectedSpecial(kind);
    setSelectedNodeId(kind === 'assign' ? 'node-assign' : 'node-verify');
    setSpecialForm({
      goal: plan.goal || '',
      acceptance: plan.acceptance || '',
      planner_provider: plan.data?.planner_provider || plan.planner_tool || 'auto',
      planner_model: plan.data?.planner_model || '',
      verify_executor: plan.data?.verify_executor || '',
      verify_model: plan.data?.verify_model || '',
      verify_prompt: plan.data?.verify_prompt || '',
    });
  }, [plan]);

  // Inline Agent & Model switcher on execute cards
  const handleUpdateWorkstreamAgentModel = useCallback(async (wsObj, nextExecutor, nextModel) => {
    if (!plan || !wsObj) return;
    const targetKey = wsObj.ws_key || wsObj.id;
    const updatedWsList = (plan.workstreams || []).map((w) => {
      const k = w.ws_key || w.id;
      const isTarget = k === targetKey;
      return {
        key: w.ws_key || w.key || w.id,
        ws_key: w.ws_key || w.key || w.id,
        name: w.name,
        brief: w.brief || '',
        goal: w.goal,
        task_kind: w.task_kind || 'code',
        role_tag: w.role_tag || 'coding',
        routing_reason: w.routing_reason || '',
        executor: isTarget ? nextExecutor : (w.executor || 'codex'),
        model: isTarget ? (nextModel || '') : (w.model || ''),
        mode: w.mode || 'parallel',
        scope_files: Array.isArray(w.scope_files) ? w.scope_files : [],
        depends_on: Array.isArray(w.depends_on) ? w.depends_on : [],
        interface_notes: w.interface_notes || '',
      };
    });
    setPlan((prev) => prev ? {
      ...prev,
      workstreams: (prev.workstreams || []).map((w) => ((w.ws_key || w.id) === targetKey ? { ...w, executor: nextExecutor, model: nextModel || '' } : w)),
    } : prev);
    if (selectedWs && (selectedWs.ws_key || selectedWs.id) === targetKey) {
      setConfigForm((prev) => ({ ...prev, executor: nextExecutor, model: nextModel || '' }));
    }
    try {
      await call(`/parallel/plans/${plan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify({ workstreams: updatedWsList }),
      });
      showToast(`已切换为 ${nextExecutor}${nextModel ? ` / ${nextModel}` : ''}`);
      loadPlanDetail(plan.id);
    } catch (err) {
      showToast(err.message || '切换 Agent/模型失败', 'error');
      loadPlanDetail(plan.id);
    }
  }, [plan, selectedWs, token, call, loadPlanDetail]);

  async function handleSaveSpecialConfig(e) {
    e.preventDefault();
    if (!plan || !selectedSpecial) return;
    try {
      const payload = selectedSpecial === 'assign'
        ? {
            goal: specialForm.goal,
            acceptance: specialForm.acceptance,
            planner_provider: specialForm.planner_provider,
            planner_model: specialForm.planner_model,
          }
        : {
            verify_executor: specialForm.verify_executor,
            verify_model: specialForm.verify_model,
            verify_prompt: specialForm.verify_prompt,
          };
      await call(`/parallel/plans/${plan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify(payload),
      });
      showToast(selectedSpecial === 'assign' ? '任务分配配置已保存' : '验收配置已保存');
      loadPlanDetail(plan.id);
    } catch (err) {
      showToast(err.message || '保存配置失败', 'error');
    }
  }

  // Fetch logs and diff when inspector tab changes
  useEffect(() => {
    if (!plan || !selectedWs || !token) return;
    const wsKey = selectedWs.ws_key || selectedWs.id;
    if (inspectorTab === 'logs') {
      call(`/parallel/plans/${plan.id}/workstreams/${wsKey}/logs?since=0`, token)
        .then(res => {
          const arr = Array.isArray(res?.logs) ? res.logs : [];
          if (arr.length > 0) {
            setLiveLogs(arr.map(item => `[${item.stream || 'out'}] ${item.line || ''}`).join('\n'));
          } else {
            setLiveLogs(typeof res?.logs === 'string' ? res.logs : (res?.output || '暂无实时日志'));
          }
        })
        .catch(() => setLiveLogs('获取日志失败'));
    } else if (inspectorTab === 'diff') {
      call(`/parallel/plans/${plan.id}/workstreams/${wsKey}/diff`, token)
        .then(res => setNodeDiff(res?.diff || '暂无代码变更'))
        .catch(() => setNodeDiff('获取 Diff 失败'));
    }
  }, [plan, selectedWs, inspectorTab, token, call]);

  async function handleSaveNodeConfig(e) {
    e.preventDefault();
    if (!plan || !selectedWs) return;
    const targetKey = selectedWs.ws_key || selectedWs.id;
    const updatedWsList = (plan.workstreams || []).map(w => {
      if ((w.ws_key || w.id) === targetKey) {
        return {
          ...w,
          key: w.ws_key || w.key || w.id,
          ws_key: w.ws_key || w.key || w.id,
          name: configForm.name,
          brief: configForm.brief,
          goal: configForm.goal,
          task_kind: configForm.task_kind,
          role_tag: configForm.role,
          executor: configForm.executor,
          model: configForm.model,
          scope_files: configForm.scope_files.split(',').map(s => s.trim()).filter(Boolean)
        };
      }
      return w;
    });
    try {
      await call(`/parallel/plans/${plan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify({ workstreams: updatedWsList })
      });
      showToast('节点配置保存成功');
      loadPlanDetail(plan.id);
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  // Handle Local Folder Pick
  async function handlePickFolder() {
    setPickingFolder(true);
    try {
      const res = await call('/repositories/pick', token, { method: 'POST' });
      if (res && res.path) {
        setBindFolderPath(res.path);
        showToast('成功获取本地文件夹路径');
      }
    } catch (err) {
      showToast(err.message || '选择文件夹失败', 'error');
    } finally {
      setPickingFolder(false);
    }
  }

  // Handle Confirm Bind Repository
  async function handleConfirmBind(e) {
    e.preventDefault();
    if (!bindFolderPath.trim()) {
      showToast('请输入或选择本地仓库路径', 'error');
      return;
    }
    try {
      const res = await call('/repositories', token, {
        method: 'POST',
        body: JSON.stringify({ path: bindFolderPath.trim() })
      });
      const newRepoId = res?.id || res?.repository_id;
      showToast('本地项目绑定成功');
      setBindModalOpen(false);
      setBindFolderPath('');
      if (load) load(token);
      await loadWorkspaceData(false);
      if (newRepoId) setRepoId(newRepoId);
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  // Listen for requirement dispatch messages from outer shell (Collaboration -> Kanban)
  useEffect(() => {
    const onMessage = (event) => {
      if (event.origin !== window.location.origin) return;
      if (event.data?.type === 'flowpilot:load-requirement' && event.data.requirement) {
        handleLoadRequirement(event.data.requirement);
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [handleLoadRequirement]);

  const kanbanModels = useMemo(() => {
    try {
      return loadProfiles(window.localStorage).profiles || [];
    } catch {
      return [];
    }
  }, [reqDrawerOpen, planId]);

  const providerOptions = useMemo(() => {
    const items = [{ value: 'auto', label: '自动智能路由' }];
    const seen = new Set(['auto']);
    (cliAgents || []).forEach((a) => {
      if (!a?.id || seen.has(a.id) || a.id === 'offline') return;
      seen.add(a.id);
      const statusSuffix = a.category === 'cli' && a.installed === false ? ' (未安装)' : '';
      items.push({ value: a.id, label: `${a.name || a.id}${statusSuffix}` });
    });
    (kanbanModels || []).forEach((p) => {
      const pid = p?.id || p?.provider;
      if (!pid || seen.has(pid)) return;
      seen.add(pid);
      items.push({ value: pid, label: p.name || pid });
    });
    if (!seen.has('offline')) {
      items.push({ value: 'offline', label: '离线规则规划' });
    }
    return items;
  }, [cliAgents, kanbanModels]);

  const getModelsForProvider = useCallback((providerId) => {
    const list = [{ value: '', label: '默认模型' }];
    const seen = new Set(['']);
    const pushModel = (m) => {
      const id = typeof m === 'string' ? m : (m?.id || m?.value || '');
      const label = typeof m === 'string' ? m : (m?.name || m?.label || id);
      if (id && !seen.has(id)) {
        seen.add(id);
        list.push({ value: id, label });
      }
    };
    const cli = (cliAgents || []).find((a) => a.id === providerId);
    if (cli && Array.isArray(cli.models)) {
      cli.models.forEach(pushModel);
    }
    const prof = (kanbanModels || []).find((p) => (p?.id || p?.provider) === providerId);
    if (prof && Array.isArray(prof.models)) {
      prof.models.forEach(pushModel);
    }
    return list;
  }, [cliAgents, kanbanModels]);

  const composerModelOptions = useMemo(() => {
    const opts = getModelsForProvider(plannerProvider);
    if (plannerModel && !opts.some((m) => m.value === plannerModel)) {
      opts.push({ value: plannerModel, label: plannerModel });
    }
    return opts;
  }, [plannerProvider, plannerModel, getModelsForProvider]);

  const executorOptions = useMemo(() => {
    const items = (cliAgents || []).map((a) => ({ value: a.id, label: a.name || a.id }));
    if (items.length === 0) {
      return [
        { value: 'codex', label: 'Codex CLI' },
        { value: 'claude', label: 'Claude Code CLI' },
        { value: 'agy', label: 'Antigravity CLI' },
      ];
    }
    return items;
  }, [cliAgents]);

  const verifyExecutorOptions = useMemo(() => [
    { value: '', label: '主工作台静态验收' },
    ...executorOptions.filter((item) => item.value !== 'offline'),
  ], [executorOptions]);

  const handleComposerProviderChange = useCallback((nextProvider) => {
    setPlannerProvider(nextProvider);
    const cli = (cliAgents || []).find((a) => a.id === nextProvider);
    if (cli && cli.default_model) {
      setPlannerModel(cli.default_model);
    } else {
      const prof = (kanbanModels || []).find((p) => (p?.id || p?.provider) === nextProvider);
      const firstModel = Array.isArray(prof?.models) && prof.models.length > 0
        ? (typeof prof.models[0] === 'string' ? prof.models[0] : (prof.models[0]?.id || ''))
        : '';
      setPlannerModel(firstModel || '');
    }
  }, [cliAgents, kanbanModels]);

  const repoOptions = (repos || []).map(r => {
  const folderName = r.root ? String(r.root).replace(/[\\/]+$/, '').split(/[\\/]/).pop() : '';
  return { value: String(r.id), label: r.name || folderName || r.root || String(r.id) };
});
  const planOptions = (plans || []).map(p => ({ value: p.id, label: p.title || p.goal || `方案 ${p.id}` }));

  return (
    <div className={`fw-app ${(selectedWs || selectedSpecial) ? 'has-detail' : ''} ${foldedRail ? 'folded' : ''} ${focusMode ? 'focus' : ''}`}>
      {toast && (
        <div className={`fw-toast ${toast.type}`} onClick={() => setToast(null)}>
          {toast.type === 'error' ? '警告: ' : '成功: '} {toast.msg}
        </div>
      )}

      {/* 1. Topbar */}
      <header className="top fw-topbar">
        <div className="fw-topbar-left flex items-center gap-3">
          <div className="tool-name flex items-center gap-2">
            <span className="font-bold text-sm">FlowPilot Studio</span>
            <div className="fw-topbar-choice fw-topbar-repo">
              <Choice
                value={repoId ? String(repoId) : ''}
                items={repoOptions}
                onValueChange={(val) => {
                  setRepoId(val);
                }}
                aria-label="项目选择器"
              />
            </div>
            <Button
              size="sm"
              aria-label="添加本地项目"
              onClick={() => setBindModalOpen(true)}
            >
              + 项目
            </Button>
            <div className="fw-topbar-choice fw-topbar-plan">
              <Choice
                value={planId}
                items={[...planOptions, { value: '__new_plan__', label: '新建方案' }]}
                onValueChange={(val) => {
                  if (val === '__new_plan__') {
                    setPlanId('');
                    setPlan(null);
                    setSelectedWs(null);
                    setSelectedNodeId(null);
                    if (goalInputRef.current) goalInputRef.current.focus();
                  } else {
                    setPlanId(val);
                  }
                }}
                aria-label="方案选择器"
              />
            </div>
            <Button
              size="sm"
              aria-label="新建协作方案"
              onClick={() => {
                setPlanId('');
                setPlan(null);
                setSelectedWs(null);
                setSelectedNodeId(null);
                if (goalInputRef.current) goalInputRef.current.focus();
              }}
            >
              新建
            </Button>
          </div>
        </div>

        {/* 4-state Progress Capsule */}
        <div className="switch-slot">
          <div className="fw-status-capsule">
            <span className={`cap-item ${plan?.status === 'draft' || plan?.status === 'planned' ? 'active' : ''}`}>1 规划中</span>
            <span className="sep">-</span>
            <span className={`cap-item ${['running', 'reworking'].includes(plan?.status) ? 'active' : ''}`}>2 执行中</span>
            <span className="sep">-</span>
            <span className={`cap-item ${plan?.status === 'ready_to_integrate' || plan?.status === 'verifying' ? 'active' : ''}`}>3 验收中</span>
            <span className="sep">-</span>
            <span className={`cap-item ${['accepted', 'completed'].includes(plan?.status) ? 'active' : ''}`}>4 待确认</span>
          </div>
        </div>

        <div className="studio-actions flex items-center gap-2">
          <Button
            size="sm"
            onClick={() => setReqDrawerOpen(true)}
            aria-label="需求池"
          >
            {reqCount > 0 ? `需求池 (${reqCount})` : '需求池'}
          </Button>

          <Button
            size="sm"
            onClick={() => setTeamDrawerOpen(true)}
            aria-label="Agent 团队配置"
          >
            团队 ({readyPrimary}/3 就绪)
          </Button>

          {/* Main CTA */}
          {(!plan || plan.status === 'draft' || plan.status === 'planned') && (
            <Button
              size="sm"
              variant="filled"
              disabled={launching}
              onClick={handleLaunch}
            >
              {launching ? '启动中...' : '一键启动协作'}
            </Button>
          )}
          {['running', 'reworking'].includes(plan?.status) && (
            <Button size="sm" variant="filled" disabled>
              协作执行中...
            </Button>
          )}
          {plan?.status === 'ready_to_integrate' && (
            <Button
              size="sm"
              variant="filled"
              disabled={verifying}
              onClick={handleVerify}
            >
              {verifying ? '验收中...' : '整合与验收'}
            </Button>
          )}
          {plan?.data?.verification?.passed === false && (
            <Button
              size="sm"
              onClick={handleRework}
            >
              一键返工
            </Button>
          )}
          {plan?.data?.verification && (
            <Button
              size="sm"
              onClick={() => setReportModalOpen(true)}
            >
              查看报告
            </Button>
          )}
          {plan?.data?.verification?.passed === true && plan?.status !== 'accepted' && plan?.status !== 'completed' && (
            <Button
              size="sm"
              variant="filled"
              disabled={confirming}
              onClick={handleConfirm}
            >
              {confirming ? '提交中...' : '确认交付'}
            </Button>
          )}

          {plan?.id && (
            <Button size="sm" onClick={() => setCollabDrawerOpen(true)}>
              协作消息
            </Button>
          )}

          {/* More Menu */}
          <div className="relative">
            <Button size="sm" onClick={() => setMoreMenuOpen(!moreMenuOpen)}>
              更多
            </Button>
            {moreMenuOpen && (
              <div className="fw-dropdown-menu glass-sheet">
                <button onClick={() => { setAutoRework(!autoRework); setMoreMenuOpen(false); showToast(`自动返工已${!autoRework ? '开启' : '关闭'}`); }}>
                  {autoRework ? '关闭自动返工' : '开启自动返工'}
                </button>
                <button onClick={() => { setFocusMode(!focusMode); setMoreMenuOpen(false); }}>
                  {focusMode ? '退出专注模式' : '专注模式'}
                </button>
                <button onClick={() => { setFoldedRail(!foldedRail); setMoreMenuOpen(false); }}>
                  {foldedRail ? '展开左侧栏' : '折叠左侧栏'}
                </button>
                <button onClick={() => {
                  const dataStr = 'data:text/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(plan || {}, null, 2));
                  const dlAnchor = document.createElement('a');
                  dlAnchor.setAttribute('href', dataStr);
                  dlAnchor.setAttribute('download', `flowpilot_plan_${plan?.id || 'export'}.json`);
                  document.body.appendChild(dlAnchor);
                  dlAnchor.click();
                  dlAnchor.remove();
                  setMoreMenuOpen(false);
                }}>
                  导出方案 JSON
                </button>
                <div className="menu-divider" />
                <button onClick={() => { setActiveToolModal('s3'); setMoreMenuOpen(false); }}>验收清单 S3</button>
                <button onClick={() => { setActiveToolModal('s4'); setMoreMenuOpen(false); }}>调度队列 S4</button>
                <button onClick={() => { setActiveToolModal('s7'); setMoreMenuOpen(false); }}>工作流模板 S7</button>
                <button onClick={() => { setActiveToolModal('s8'); setMoreMenuOpen(false); }}>系统维护 S8</button>
              </div>
            )}
          </div>
        </div>
      </header>

      {/* 2. Left Collapsible Agent Toolrail */}
      <aside className="rail fw-left-rail">
        <div className="section-title">
          <h2>主力三剑客</h2>
        </div>
        <div className="fw-cli-list">
          {['codex', 'claude', 'agy'].map(id => {
            const agent = cliAgents.find(a => a.id === id) || { id, name: id.toUpperCase(), installed: true };
            const isInstalled = agent.installed !== false;
            return (
              <div 
                key={id} 
                className="tool-btn" 
                draggable 
                onDragStart={(e) => e.dataTransfer.setData('text/plain', id)}
                onClick={() => handleAddWorkstream(id, 'code')}
                title="拖拽到画布或点击添加"
              >
                <i className={isInstalled ? 'installed' : ''} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="font-medium text-xs">{agent.name || id}</div>
                  <div className="text-muted text-[10px]">{isInstalled ? '已就绪' : '未安装'}</div>
                </div>
              </div>
            );
          })}
        </div>

        <div className="section-title" style={{ marginTop: 12 }}>
          <h2>快速添加</h2>
        </div>
        <Button size="sm" className="w-full" onClick={() => handleAddWorkstream('claude', 'readonly')}>
          + 只读调研/审查节点
        </Button>

        <div className="section-title" style={{ marginTop: 16 }}>
          <h2>更多 CLI 列表</h2>
        </div>
        <div className="fw-cli-list">
          {cliAgents.filter(a => !['codex', 'claude', 'agy'].includes(a.id)).map(a => (
            <div key={a.id} className="fw-cli-item" onClick={() => handleAddWorkstream(a.id, 'code')} style={{ cursor: 'pointer' }}>
              <span className="text-xs font-medium">{a.name || a.id}</span>
              <span className="text-[10px] text-muted">{a.installed ? '可用' : '未就绪'}</span>
            </div>
          ))}
          {cliAgents.filter(a => !['codex', 'claude', 'agy'].includes(a.id)).length === 0 && (
            <div className="text-muted text-xs">无其他自定义 CLI</div>
          )}
        </div>
      </aside>

      {/* 3. Middle React Flow Canvas & Command Bar */}
      <main className="studio fw-container">
        {plan?.id && (
          <DecisionGateBar
            planId={plan.id}
            workstreams={plan.workstreams || []}
            call={collabCall}
            onTakeover={handleOpenWorkspace}
          />
        )}
        <ReactFlowProvider>
          <FlowCanvasContent
          plan={plan}
          cliAgents={cliAgents}
          selectedNodeId={selectedNodeId}
          launching={launching}
          verifying={verifying}
          confirming={confirming}
          posMapRef={posMapRef}
          handleLaunch={handleLaunch}
          handleVerify={handleVerify}
          handleRework={handleRework}
          handleConfirm={handleConfirm}
          handleIterate={handleIterate}
          handleSelectNode={handleSelectNode}
          handleSelectSpecialNode={handleSelectSpecialNode}
          handleChangeAgentModel={handleUpdateWorkstreamAgentModel}
          handleOpenReport={handleOpenReport}
          handleConnect={handleConnect}
          handleAddWorkstream={handleAddWorkstream}
          ptySessions={ptySessions}
          handleOpenWorkspace={handleOpenWorkspace}
          showToast={showToast}
        />
        </ReactFlowProvider>

        {/* Minimal Floating Command Bar */}
        <div className="composer fw-command-bar">
          {activeRequirement && (
            <div className="fw-linked-req-bar">
              <span>关联需求: {activeRequirement.title}</span>
              {activeRequirement.branch && <span>分支: {activeRequirement.branch}</span>}
              <button
                type="button"
                className="fw-linked-req-dismiss"
                onClick={() => setActiveRequirement(null)}
                title="取消关联"
              >
                取消关联
              </button>
            </div>
          )}
          <form onSubmit={handleDispatch} className="flex items-center gap-2 w-full">
            <Input
              ref={goalInputRef}
              type="text"
              className="task-entry text-xs"
              placeholder="输入需求目标，自动拆解为多智能体协作流程图..."
              value={goalText}
              onChange={(e) => setGoalText(e.target.value)}
            />

            <div className="fw-composer-select">
              <Choice
                value={plannerProvider}
                items={providerOptions}
                onValueChange={handleComposerProviderChange}
                aria-label="供应商与规划器选择"
              />
            </div>

            <div className="fw-composer-select">
              <Choice
                value={plannerModel}
                items={composerModelOptions}
                onValueChange={setPlannerModel}
                aria-label="模型选择"
              />
            </div>

            <Button
              size="sm"
              variant="filled"
              disabled={dispatching}
              onClick={handleDispatch}
            >
              {dispatching ? '拆解中...' : '拆解生成流程图'}
            </Button>
          </form>
        </div>
      </main>

      {/* 4. Right Inspector Panel */}
      {selectedWs && (
        <aside className="inspector fw-inspector">
          <div className="fw-drawer-header">
            <h3>任务执行节点: {selectedWs.name || selectedWs.id}</h3>
            <button className="fw-drawer-close" onClick={() => handleSelectNode(null)}>×</button>
          </div>

          <div className="fw-inspector-tabs" style={{ marginBottom: 12 }}>
            <SegmentedControl
              aria-label="Inspector Tabs"
              items={[
                { value: 'logs', label: '日志' },
                { value: 'config', label: '配置' },
                { value: 'diff', label: 'Diff' }
              ]}
              value={inspectorTab}
              onValueChange={setInspectorTab}
              size="sm"
            />
          </div>

          <div className="fw-inspector-content">
            {inspectorTab === 'logs' && (
              <div className="fw-form-group">
                <label>实时执行日志</label>
                <pre className="fw-diff-box">{liveLogs || '暂无实时日志'}</pre>
              </div>
            )}

            {inspectorTab === 'config' && (
              <form onSubmit={handleSaveNodeConfig}>
                <div className="fw-form-group">
                  <label>流程名称</label>
                  <Input
                    value={configForm.name}
                    onChange={e => setConfigForm({ ...configForm, name: e.target.value })}
                  />
                </div>
                <div className="fw-form-group">
                  <label>简要任务介绍（不超过 15 字）</label>
                  <Input
                    value={configForm.brief}
                    maxLength={15}
                    placeholder="卡片上展示的简短说明（≤15字）"
                    onChange={e => setConfigForm({ ...configForm, brief: e.target.value })}
                  />
                </div>
                <div className="fw-form-group">
                  <label>需求提示词（驱动本机 CLI 执行）</label>
                  <textarea
                    className="fw-input"
                    rows={4}
                    value={configForm.goal}
                    onChange={e => setConfigForm({ ...configForm, goal: e.target.value })}
                  />
                </div>
                <div className="fw-form-group">
                  <label>任务类型</label>
                  <Choice
                    value={configForm.task_kind}
                    items={[
                      { value: 'code', label: '代码实现 (code)' },
                      { value: 'readonly', label: '只读调研 (readonly)' }
                    ]}
                    onValueChange={val => setConfigForm({ ...configForm, task_kind: val })}
                  />
                </div>
                <div className="fw-form-group">
                  <label>执行 Agent (本机 CLI)</label>
                  <Choice
                    value={configForm.executor}
                    items={executorOptions}
                    onValueChange={val => {
                      const nextAgent = (cliAgents || []).find(a => a.id === val);
                      setConfigForm({ ...configForm, executor: val, model: nextAgent?.default_model || '' });
                    }}
                  />
                </div>
                <div className="fw-form-group">
                  <label>执行模型</label>
                  <Choice
                    value={configForm.model}
                    items={(() => {
                      const list = getModelsForProvider(configForm.executor);
                      if (configForm.model && !list.some(m => m.value === configForm.model)) {
                        list.push({ value: configForm.model, label: configForm.model });
                      }
                      return list;
                    })()}
                    onValueChange={val => setConfigForm({ ...configForm, model: val })}
                  />
                  <Input
                    style={{ marginTop: 6 }}
                    value={configForm.model}
                    placeholder="也可直接输入自定义模型名（留空使用默认模型）"
                    onChange={e => setConfigForm({ ...configForm, model: e.target.value })}
                  />
                </div>
                <div className="fw-form-group">
                  <label>作用域文件 (逗号分隔)</label>
                  <Input
                    value={configForm.scope_files}
                    onChange={e => setConfigForm({ ...configForm, scope_files: e.target.value })}
                    placeholder="src/App.jsx, src/index.css"
                  />
                </div>
                <div className="flex gap-2 mt-3">
                  <Button size="sm" variant="filled">保存配置</Button>
                  <Button size="sm" type="button" className="fp-btn-danger" onClick={handleDeleteSelectedNode}>
                    删除此节点
                  </Button>
                </div>
              </form>
            )}

            {inspectorTab === 'diff' && (
              <div className="fw-form-group">
                <label>代码变更 Diff</label>
                <pre className="fw-diff-box">{nodeDiff || '暂无代码变更'}</pre>
              </div>
            )}
          </div>
        </aside>
      )}

      {!selectedWs && selectedSpecial && plan && (
        <aside className="inspector fw-inspector">
          <div className="fw-drawer-header">
            <h3>{selectedSpecial === 'assign' ? '任务分配节点配置' : '任务验收节点配置'}</h3>
            <button className="fw-drawer-close" onClick={() => setSelectedSpecial(null)}>×</button>
          </div>
          <div className="fw-inspector-content">
            <form onSubmit={handleSaveSpecialConfig}>
              {selectedSpecial === 'assign' ? (
                <>
                  <div className="fw-form-group">
                    <label>总需求提示词</label>
                    <textarea
                      className="fw-input"
                      rows={4}
                      value={specialForm.goal}
                      onChange={e => setSpecialForm({ ...specialForm, goal: e.target.value })}
                    />
                  </div>
                  <div className="fw-form-group">
                    <label>验收标准</label>
                    <textarea
                      className="fw-input"
                      rows={3}
                      value={specialForm.acceptance}
                      onChange={e => setSpecialForm({ ...specialForm, acceptance: e.target.value })}
                    />
                  </div>
                  <div className="fw-form-group">
                    <label>规划供应商 / CLI</label>
                    <Choice
                      value={specialForm.planner_provider}
                      items={providerOptions}
                      onValueChange={val => setSpecialForm({ ...specialForm, planner_provider: val })}
                    />
                  </div>
                  <div className="fw-form-group">
                    <label>规划模型</label>
                    <Input
                      value={specialForm.planner_model}
                      placeholder="留空使用默认模型"
                      onChange={e => setSpecialForm({ ...specialForm, planner_model: e.target.value })}
                    />
                  </div>
                </>
              ) : (
                <>
                  <div className="fw-form-group">
                    <label>验收提示词（驱动验收 CLI 检查产出）</label>
                    <textarea
                      className="fw-input"
                      rows={4}
                      placeholder="例如：检查所有子任务改动是否满足需求目标、有无遗漏边界条件和报错..."
                      value={specialForm.verify_prompt}
                      onChange={e => setSpecialForm({ ...specialForm, verify_prompt: e.target.value })}
                    />
                  </div>
                  <div className="fw-form-group">
                    <label>验收执行 Agent (本机 CLI)</label>
                    <Choice
                      value={specialForm.verify_executor}
                      items={verifyExecutorOptions}
                      onValueChange={val => {
                        const nextAgent = (cliAgents || []).find(a => a.id === val);
                        setSpecialForm({ ...specialForm, verify_executor: val, verify_model: nextAgent?.default_model || '' });
                      }}
                    />
                  </div>
                  {specialForm.verify_executor && (
                    <div className="fw-form-group">
                      <label>验收模型</label>
                      <Choice
                        value={specialForm.verify_model}
                        items={(() => {
                          const list = getModelsForProvider(specialForm.verify_executor);
                          if (specialForm.verify_model && !list.some(m => m.value === specialForm.verify_model)) {
                            list.push({ value: specialForm.verify_model, label: specialForm.verify_model });
                          }
                          return list;
                        })()}
                        onValueChange={val => setSpecialForm({ ...specialForm, verify_model: val })}
                      />
                    </div>
                  )}
                </>
              )}
              <div className="flex gap-2 mt-3">
                <Button size="sm" variant="filled">保存配置</Button>
                {selectedSpecial === 'verify' && (
                  <Button size="sm" type="button" onClick={handleOpenReport}>
                    查看整合报告
                  </Button>
                )}
              </div>
            </form>
          </div>
        </aside>
      )}

      {/* Team Drawer Modal */}
      <TeamDrawer
        open={teamDrawerOpen}
        onClose={() => setTeamDrawerOpen(false)}
        cliAgents={cliAgents}
        token={token}
        call={call}
        Choice={Choice}
        glass={glass}
        onRefresh={() => loadWorkspaceData(true)}
        onToast={showToast}
      />

      {/* Native Kanban Requirement Pool Overlay */}
      {reqDrawerOpen && (
        <div
          className="fw-kanban-backdrop"
          onClick={() => {
            setReqDrawerOpen(false);
            refreshReqCount();
          }}
        >
          <div className="fw-kanban-overlay" onClick={(e) => e.stopPropagation()}>
            <div className="fw-kanban-overlay-head">
              <h3>需求池（原生需求看板）</h3>
              <Button
                size="sm"
                onClick={() => {
                  setReqDrawerOpen(false);
                  refreshReqCount();
                }}
              >
                返回画布
              </Button>
            </div>
            <div className="fw-kanban-overlay-body">
              <NativeKanban models={kanbanModels} onDispatch={handleLoadRequirement} />
            </div>
          </div>
        </div>
      )}

      {/* Verification & Final Report Modal */}
      {reportModalMotion.present && displayedReportPlan && (() => {
        const activePlan = displayedReportPlan;
        const verification = activePlan.data?.verification || activePlan.verification || {};
        const fallbackSections = (activePlan.workstreams || [])
          .map((w) => {
            const txt = (w.data?.report_md || w.data?.summary || '').trim();
            return txt ? `## [${w.ws_key || w.id}] ${w.name}（${w.executor || 'agent'}）\n\n${txt}` : '';
          })
          .filter(Boolean)
          .join('\n\n---\n\n');
        const reportText = (verification.final_report || fallbackSections || '').trim();
        const isPassed = verification.passed === true;
        return (
          <div
            ref={reportModalMotion.backdropRef}
            className="fw-modal-backdrop"
            style={reportModalMotion.exiting ? { pointerEvents: 'none' } : undefined}
            onClick={() => setReportModalOpen(false)}
          >
            <div ref={reportModalMotion.ref} className="fw-kanban-overlay" style={{ width: 'min(980px, 92vw)', height: 'min(84vh, 820px)' }} onClick={(e) => e.stopPropagation()}>
              <div className="fw-kanban-overlay-head">
                <div>
                  <h3 style={{ margin: 0 }}>整合与验收报告：{activePlan.title || activePlan.goal}</h3>
                  {verification.summary && (
                    <div style={{ fontSize: 12, color: '#64748b', marginTop: 4 }}>{verification.summary}</div>
                  )}
                </div>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                  {reportText && (
                    <Button
                      size="sm"
                      onClick={() => {
                        navigator.clipboard?.writeText(reportText).then(
                          () => showToast('已复制整合报告到剪贴板'),
                          () => showToast('复制失败', 'error')
                        );
                      }}
                    >
                      复制报告
                    </Button>
                  )}
                  {reportText && (
                    <Button
                      size="sm"
                      onClick={() => {
                        const blob = new Blob([reportText], { type: 'text/markdown;charset=utf-8' });
                        const url = URL.createObjectURL(blob);
                        const a = document.createElement('a');
                        a.href = url;
                        a.download = `${(activePlan.title || 'report').replace(/[\\/:*?"<>|]+/g, '_')}.md`;
                        a.click();
                        setTimeout(() => URL.revokeObjectURL(url), 3000);
                      }}
                    >
                      导出 Markdown
                    </Button>
                  )}
                  {isPassed && activePlan.status !== 'accepted' && activePlan.status !== 'completed' && (
                    <Button size="sm" variant="filled" disabled={confirming} onClick={handleConfirm}>
                      {confirming ? '提交中...' : '确认交付'}
                    </Button>
                  )}
                  <Button size="sm" onClick={() => setReportModalOpen(false)}>关闭</Button>
                </div>
              </div>
              <div className="fw-kanban-overlay-body">
                {reportText ? (
                  <pre className="fw-report-body">{reportText}</pre>
                ) : (
                  <div style={{ padding: 24, color: '#64748b', fontSize: 13 }}>
                    <p>当前验收尚未汇总出 Markdown 报告，你可以点击各子任务节点查看实时日志，或点击下方「重新验收」重新汇总所有子任务输出。</p>
                    <Button size="sm" variant="filled" disabled={verifying} onClick={handleVerify}>
                      {verifying ? '验收中...' : '重新验收并汇总报告'}
                    </Button>
                  </div>
                )}
              </div>
            </div>
          </div>
        );
      })()}

      {/* Bind Local Project Modal */}
      {bindModalMotion.present && (
        <div
          ref={bindModalMotion.backdropRef}
          className="fw-modal-backdrop"
          style={bindModalMotion.exiting ? { pointerEvents: 'none' } : undefined}
          onClick={() => setBindModalOpen(false)}
        >
          <div ref={bindModalMotion.ref} className="fw-modal-card glass-sheet" onClick={e => e.stopPropagation()}>
            <div className="fw-drawer-header">
              <h3>绑定本地项目文件夹</h3>
              <button className="fw-drawer-close" onClick={() => setBindModalOpen(false)}>×</button>
            </div>
            <form onSubmit={handleConfirmBind} style={{ display: 'flex', flexDirection: 'column', gap: 14, marginTop: 12 }}>
              <div className="fw-form-group">
                <label>本地仓库绝对路径</label>
                <div className="flex gap-2">
                  <Input
                    value={bindFolderPath}
                    onChange={e => setBindFolderPath(e.target.value)}
                    placeholder="例如 C:\Projects\MyRepo 或 /home/user/project"
                  />
                  <Button
                    size="sm"
                    variant="filled"
                    disabled={pickingFolder}
                    onClick={handlePickFolder}
                    type="button"
                  >
                    {pickingFolder ? '选择中...' : '选择本地文件夹'}
                  </Button>
                </div>
              </div>
              <div className="flex justify-end gap-2 mt-4">
                <Button size="sm" onClick={() => setBindModalOpen(false)} type="button">取消</Button>
                <Button size="sm" variant="filled" type="submit">确认绑定</Button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Professional Tool Modals (S3, S4, S7, S8) */}
      {toolModalMotion.present && displayedToolModal && (
        <div
          ref={toolModalMotion.backdropRef}
          className="fw-modal-backdrop"
          style={toolModalMotion.exiting ? { pointerEvents: 'none' } : undefined}
          onClick={() => setActiveToolModal(null)}
        >
          <div ref={toolModalMotion.ref} className="fw-modal-card glass-sheet" style={{ width: '80vw', height: '80vh' }} onClick={e => e.stopPropagation()}>
            <div className="fw-drawer-header">
              <h3>
                {displayedToolModal === 's3' && '验收清单 (S3 Checklist)'}
                {displayedToolModal === 's4' && '调度与队列 (S4 Overview)'}
                {displayedToolModal === 's7' && '工作流模板 (S7 Templates)'}
                {displayedToolModal === 's8' && '系统维护 (S8 Maintenance)'}
              </h3>
              <button className="fw-drawer-close" onClick={() => setActiveToolModal(null)}>×</button>
            </div>
            <div style={{ flex: 1, overflow: 'auto', marginTop: 12 }}>
              {displayedToolModal === 's3' && <Checklist token={token} call={call} planId={planId} />}
              {displayedToolModal === 's4' && <Overview token={token} call={call} planId={planId} />}
              {displayedToolModal === 's7' && (
                <Templates token={token} call={call} onSelectTemplate={(tmpl) => {
                  if (tmpl?.goal) setGoalText(tmpl.goal);
                  setActiveToolModal(null);
                  showToast('已加载工作流模板');
                }} />
              )}
              {displayedToolModal === 's8' && <Maintenance token={token} call={call} />}
            </div>
          </div>
        </div>
      )}

      {/* L2 Focus Workspace Overlay (Portal to document.body to escape parent stacking context) */}
      {focusWsId && dom.createPortal(
        <FocusWorkspace
          wsId={focusWsId}
          planId={plan?.id}
          workstreams={plan?.workstreams || []}
          ptySessions={ptySessions}
          token={token}
          call={collabCall}
          Choice={Choice}
          onClose={() => setFocusWsId(null)}
          onOpenCollab={() => setCollabDrawerOpen(true)}
        />,
        document.body
      )}

      {/* Agent Collaboration Message Board Drawer */}
      {collabDrawerOpen && plan?.id && dom.createPortal(
        <CollabMessageDrawer
          planId={plan.id}
          workstreams={plan?.workstreams || []}
          call={collabCall}
          Choice={Choice}
          onClose={() => setCollabDrawerOpen(false)}
        />,
        document.body
      )}
    </div>
  );
}
