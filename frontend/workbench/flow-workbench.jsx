import React, { useEffect, useMemo, useRef, useState, useCallback } from 'react'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createGlisse } from '/vendor/glisse.js'
import { createControls } from '/controls.js'
import { 
  ReactFlow, 
  Background, 
  MiniMap,
  Controls, 
  Handle, 
  Position, 
  MarkerType,
  useNodesState,
  useEdgesState,
  ReactFlowProvider,
  useReactFlow 
  , useUpdateNodeInternals
} from '@xyflow/react'

import { Checklist } from './checklist.jsx'
import { Review } from './review.jsx'
import { PeerReview } from './peer-review.jsx'
import { Overview } from './overview.jsx'
import { Templates } from './templates.jsx'
import { Maintenance } from './maintenance.jsx'

const glass = createGlisse(React, runtime, dom)
const { Button } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)

// --- Custom Node Components (Defined at module top-level to prevent remounting) ---

function StartNode({ id, data }) {
  const updateNodeInternals = useUpdateNodeInternals()
  useEffect(() => updateNodeInternals(id), [id, data.inputPos, data.outputPos, updateNodeInternals])
  const { plan, onStartPlan } = data
  const baseCommitStr = plan?.base_commit ? plan.base_commit.slice(0, 7) : ''
  const sourceBranch = plan?.data?.source_branch || baseCommitStr || 'main'
  const targetBranch = plan?.target_branch || 'feature/integration'
  const wsCount = (plan?.workstreams || []).length
  const isPlanned = plan?.status === 'planned'

  return (
    <glass.Glass className="flow-node fw-start-node">
      <div className="fw-node-header">
        <span className="fw-node-badge fw-badge-start">🚀 启动节点</span>
        <span className={`fw-node-status ${plan?.status || 'draft'}`}>{plan?.status || 'draft'}</span>
      </div>
      <div className="fw-node-body">
        <div className="fw-node-title">{plan?.title || plan?.goal || '并行研发方案'}</div>
        <div className="fw-node-meta-grid">
          <div>基准: <code>{sourceBranch}</code></div>
          <div>目标: <code>{targetBranch}</code></div>
          <div>子任务: <b>{wsCount}</b> 个</div>
        </div>
        {isPlanned && (
          <div className="fw-node-actions" style={{ marginTop: 8 }}>
            <button 
              className="nodrag nopan fw-btn-primary"
              onClick={(e) => { e.stopPropagation(); onStartPlan && onStartPlan(plan.id) }}
            >
              🚀 启动执行流程图
            </button>
          </div>
        )}
      </div>
      <Handle type="source" position={data.outputPos || Position.Right} style={{ background: '#879ec1', width: 10, height: 10 }} />
    </glass.Glass>
  )
}

function AgentNode({ id, data }) {
  const updateNodeInternals = useUpdateNodeInternals()
  useEffect(() => updateNodeInternals(id), [id, data.inputPos, data.outputPos, updateNodeInternals])
  const { ws, cliAgents, onRetry, onSelectNode, isSelected } = data

  // Find CLI agent info
  const matchedCli = (cliAgents || []).find(c => c.id === ws.executor || c.name === ws.executor)
  const agentLabel = matchedCli?.name || ws.executor || 'Codex CLI'
  const status = ws.status || 'pending'

  // Micro steps derivation (5 steps)
  const defaultSteps = [
    { key: 'worktree', label: '建 Worktree' },
    { key: 'read', label: '读代码' },
    { key: 'coding', label: 'Agent 编码' },
    { key: 'lint', label: '变更自检' },
    { key: 'commit', label: '生成提交' },
  ]
  const microSteps = ws.data?.micro_steps || defaultSteps.map((s, idx) => {
    let st = 'pending'
    if (status === 'completed' || status === 'done') st = 'done'
    else if (status === 'running') st = idx === 2 ? 'running' : (idx < 2 ? 'done' : 'pending')
    else if (status === 'failed') st = idx === 2 ? 'failed' : 'pending'
    return { key: s.key || s, label: s.label || s, status: st }
  })

  const worktreeName = ws.worktree_path?.split(/[\\/]/).pop() || ws.data?.last_worktree_path?.split(/[\\/]/).pop() || '待建 Worktree'
  const scopeCount = (ws.scope_files || []).length
  const hasError = status === 'failed' || ws.error

  return (
    <glass.Glass
      className={`flow-node fw-agent-node ${isSelected ? 'selected' : ''} ${hasError ? 'has-error' : ''}`}
      onClick={(e) => { e.stopPropagation(); onSelectNode && onSelectNode(ws.id) }}
    >
      <Handle type="target" position={data.inputPos || Position.Left} style={{ background: '#879ec1', width: 10, height: 10 }} />
      <div className="fw-node-header">
        <span className="fw-node-badge fw-badge-agent">🤖 {agentLabel}</span>
        <span className={`fw-node-status-pill ${status}`}>{status}</span>
      </div>
      <div className="fw-node-body">
        <div className="fw-node-title" title={ws.name}>{ws.name || ws.ws_key || ws.id}</div>
        <div className="fw-node-desc" title={ws.goal}>{ws.goal || '无具体目标描述'}</div>

        {/* 5 步微流程进度条 */}
        <div className="fw-micro-steps nodrag">
          {microSteps.map((st, i) => {
            const stName = st.status === 'completed' ? 'done' : st.status
            return (
              <div key={i} className={`fw-micro-step ${stName}`} title={`${st.label}: ${stName}`}>
                <span className="dot"></span>
                <span className="lbl">{st.label}</span>
              </div>
            )
          })}
        </div>

        {/* 报错横幅 */}
        {hasError && (
          <div className="fw-node-error nodrag">
            <span>⚠️ {ws.error || '节点执行出错'}</span>
            <button 
              className="nodrag nopan fw-retry-btn"
              onClick={(e) => { e.stopPropagation(); onRetry && onRetry(ws.id) }}
            >
              重试
            </button>
          </div>
        )}

        <div className="fw-rf-foot">
          <span>🌿 {worktreeName}</span>
          <span>📁 {scopeCount} 文件</span>
        </div>
      </div>
      <Handle type="source" position={data.outputPos || Position.Right} style={{ background: '#879ec1', width: 10, height: 10 }} />
    </glass.Glass>
  )
}

function IntegrateNode({ id, data }) {
  const updateNodeInternals = useUpdateNodeInternals()
  useEffect(() => updateNodeInternals(id), [id, data.inputPos, data.outputPos, updateNodeInternals])
  const { plan, onIntegrate, onAccept, loadingIntegrate } = data
  const workstreams = plan?.workstreams || []
  const total = workstreams.length
  const completed = workstreams.filter(w => w.status === 'completed' || w.status === 'done').length
  const allCompleted = total > 0 && completed === total
  const hasIntegration = !!plan?.integration_change
  const conflictCount = plan?.integration_change?.conflicts?.length || 0

  return (
    <glass.Glass className="flow-node fw-integrate-node">
      <Handle type="target" position={data.inputPos || Position.Left} style={{ background: '#879ec1', width: 10, height: 10 }} />
      <div className="fw-node-header">
        <span className="fw-node-badge fw-badge-integrate">🎯 汇合集成</span>
        <span className={`fw-node-status ${allCompleted ? 'completed' : 'pending'}`}>{completed}/{total} 完成</span>
      </div>
      <div className="fw-node-body">
        <div className="fw-node-title">并行成果自动合并</div>
        <div className="fw-node-meta-grid">
          <div>就绪节点: <b>{completed}</b> / {total}</div>
          {conflictCount > 0 && (
            <div className="fw-conflict-badge">⚠️ 冲突文件: {conflictCount}</div>
          )}
        </div>

        <div className="fw-node-actions" style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 8 }}>
          {allCompleted && !hasIntegration && (
            <button 
              className="nodrag nopan fw-btn-primary"
              disabled={loadingIntegrate}
              onClick={(e) => { e.stopPropagation(); onIntegrate && onIntegrate() }}
            >
              {loadingIntegrate ? '集成合并中...' : '🔀 一键合并集成'}
            </button>
          )}
          {hasIntegration && (
            <button 
              className="nodrag nopan fw-btn-success"
              onClick={(e) => { e.stopPropagation(); onAccept && onAccept() }}
            >
              ✅ 应用到主项目
            </button>
          )}
        </div>
      </div>
    </glass.Glass>
  )
}

const nodeTypes = {
  startNode: StartNode,
  agentNode: AgentNode,
  integrateNode: IntegrateNode,
}

function getHandlePosition(source, target) {
  const dx = target.x - source.x
  const dy = target.y - source.y
  if (Math.abs(dx) < 100 && Math.abs(dy) > 100) return dy > 0 ? Position.Bottom : Position.Top
  return dx < 0 ? Position.Left : Position.Right
}

// --- Main FlowWorkbench Component ---

function FlowWorkbenchInner({ token, repos, repoId, setRepoId, selected, call, load, onOpenSettings, proMode }) {
  // Bind repo state
  const [bindPath, setBindPath] = useState('')
  const [bindLoading, setBindLoading] = useState(false)
  const [bindError, setBindError] = useState('')
  const [showBindPanel, setShowBindPanel] = useState(false)

  // Plans & active plan state
  const [plans, setPlans] = useState([])
  const [activePlanId, setActivePlanId] = useState('')
  const [plan, setPlan] = useState(null)
  const [loadingPlan, setLoadingPlan] = useState(false)
  const [loadingIntegrate, setLoadingIntegrate] = useState(false)

  // Goal & generation
  const [goalInput, setGoalInput] = useState('')
  const [generating, setGenerating] = useState(false)

  // CLI available agents
  const [cliAgents, setCliAgents] = useState([])
  const [cliDrawerOpen, setCliDrawerOpen] = useState(false)
  const [customCliName, setCustomCliName] = useState('')
  const [customCliCmd, setCustomCliCmd] = useState('')
  const [customCliArgs, setCustomCliArgs] = useState('')
  const [customCliType, setCustomCliType] = useState('stdin')

  // Selection & subview
  const [selectedNodeId, setSelectedNodeId] = useState(null) // 'start', 'integrate', or workstream id
  const [activeSubview, setActiveSubview] = useState(null) // 'checklist' | 'overview' | 'templates' | 'maintenance'
  const [view, setView] = useState('0')
  const [folded, setFolded] = useState(false)
  const [focusMode, setFocusMode] = useState(false)
  const [feedback, setFeedback] = useState('')
  const [zoom, setZoom] = useState(1)
  const [diffText, setDiffText] = useState('')
  const [selectedEdgeId, setSelectedEdgeId] = useState(null)

  // Positions reference to keep user dragged node positions
  const positionsRef = useRef({})

  // Polling ref for running plan
  const pollTimerRef = useRef(null)

  // React Flow nodes & edges state
  const [nodes, setNodes, handleNodesChange] = useNodesState([])
  const [edges, setEdges, onEdgesChange] = useEdgesState([])
  const { fitView, zoomIn, zoomOut, zoomTo, screenToFlowPosition } = useReactFlow()

  // Repo choices
  const repoChoices = useMemo(() => [
    ...(repos || []).map((r) => ({
      value: r.id,
      label: r.name || r.root?.split(/[\\/]/).pop() || r.id,
    })),
    { value: '__add__', label: '＋ 添加本地项目' },
  ], [repos])

  const currentRepoChoice = repoId && repoChoices.some(c => c.value === repoId) ? repoId : (repos?.[0]?.id || '__add__')

  useEffect(() => {
    if (!repoId && repos && repos.length > 0) {
      setRepoId(repos[0].id)
    }
  }, [repoId, repos, setRepoId])

  useEffect(() => {
    if (token) fetchCliAgents()
  }, [token])

  useEffect(() => {
    if (!repoId || repoId === '__add__' || !token) {
      setPlans([])
      setActivePlanId('')
      setPlan(null)
      return
    }
    fetchPlans()
  }, [repoId, token])

  async function fetchPlans() {
    try {
      const res = await call(`/parallel/plans?repository_id=${repoId}`, token)
      const list = res?.plans || res || []
      setPlans(list)
      if (list.length > 0 && !activePlanId) {
        setActivePlanId(list[0].id)
      } else if (list.length === 0) {
        setActivePlanId('')
        setPlan(null)
      }
    } catch (e) {
      console.error('Failed to load plans:', e)
    }
  }

  async function fetchCliAgents(probe = false) {
    try {
      const res = await call(probe ? '/cli-agents?probe=1' : '/cli-agents', token)
      setCliAgents(res?.agents || res || [])
    } catch (e) {
      console.error('Failed to load CLI agents:', e)
    }
  }

  // Load single plan detail
  useEffect(() => {
    if (!activePlanId || !token) {
      setPlan(null)
      return
    }
    loadPlanDetail(activePlanId)
  }, [activePlanId, token])

  async function loadPlanDetail(id, resetPositions = false) {
    try {
      setLoadingPlan(true)
      const res = await call(`/parallel/plans/${id}`, token)
      const merged = mergePlanPayload(res, null)
      setPlan(merged)
      if (resetPositions) {
        positionsRef.current = {}
      }
    } catch (e) {
      console.error('Failed to load plan detail:', e)
    } finally {
      setLoadingPlan(false)
    }
  }

  function mergePlanPayload(res, prev = null) {
    if (!res) return prev
    const base = res.plan || res
    return {
      ...(prev || {}),
      ...base,
      workstreams: res.workstreams ?? base.workstreams ?? prev?.workstreams ?? [],
      integrations: res.integrations ?? base.integrations ?? prev?.integrations ?? [],
      integration_change: res.integration_change !== undefined ? res.integration_change : (prev?.integration_change ?? null),
      events: res.events ?? prev?.events ?? [],
    }
  }

  // Polling if plan is running
  useEffect(() => {
    if (pollTimerRef.current) clearInterval(pollTimerRef.current)
    const isRunning = plan && (
      plan.status === 'approved' || 
      plan.status === 'running' || 
      plan.status === 'reworking' ||
      (plan.workstreams || []).some(w => w.status === 'queued' || w.status === 'running')
    )

    if (isRunning && activePlanId) {
      pollTimerRef.current = setInterval(() => {
        loadPlanDetail(activePlanId, false)
      }, 1500)
    }

    return () => {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current)
    }
  }, [plan?.status, activePlanId, plan?.workstreams])

  // Build React Flow nodes & edges from plan workstreams
  useEffect(() => {
    if (!plan) {
      setNodes([])
      setEdges([])
      return
    }

    const workstreams = plan.workstreams || []
    
    // Layout computation
    const startX = 60
    const startY = 120
    const nodeWidth = 320
    const nodeHeight = 220
    const xGap = 100
    const yGap = 40

    // Build dependency map
    const newNodes = []
    const newEdges = []

    // 1. Start Node
    const startPos = positionsRef.current['start'] || { x: startX, y: startY + nodeHeight }
    newNodes.push({
      id: 'start',
      type: 'startNode',
      position: startPos,
      data: { plan, onStartPlan: handleStartPlan },
    })

    // 2. Agent Nodes layout (simple layering or vertical stack based on depends_on)
    // Compute columns
    const levels = {}
    function getLevel(wsKey, visited = new Set()) {
      if (visited.has(wsKey)) return 0
      visited.add(wsKey)
      const ws = workstreams.find(w => (w.key || w.ws_key || w.id) === wsKey)
      if (!ws || !ws.depends_on || ws.depends_on.length === 0) return 0
      const parentLevels = ws.depends_on.map(pKey => getLevel(pKey, visited))
      return Math.max(...parentLevels) + 1
    }

    workstreams.forEach((ws, idx) => {
      const wsKey = ws.key || ws.ws_key || ws.id
      const lvl = getLevel(wsKey)
      if (!levels[lvl]) levels[lvl] = []
      levels[lvl].push(ws)
    })

    // Place nodes
    Object.keys(levels).forEach(lvlStr => {
      const lvl = parseInt(lvlStr, 10)
      const group = levels[lvl]
      group.forEach((ws, idxInGroup) => {
        const wsKey = ws.key || ws.ws_key || ws.id
        const defaultX = startX + nodeWidth + xGap + lvl * (nodeWidth + xGap)
        const defaultY = startY + idxInGroup * (nodeHeight + yGap)
        const pos = positionsRef.current[wsKey] || { x: defaultX, y: defaultY }

        newNodes.push({
          id: wsKey,
          type: 'agentNode',
          position: pos,
          data: {
            ws,
            cliAgents,
            onRetry: handleRetryWs,
            onSelectNode: (id) => setSelectedNodeId(id),
            isSelected: selectedNodeId === wsKey,
          },
        })

        // Edges from dependencies
        if (ws.depends_on && ws.depends_on.length > 0) {
          ws.depends_on.forEach(parentKey => {
            newEdges.push({
              id: `edge-${parentKey}-${wsKey}`,
              source: parentKey,
              target: wsKey,
              type: 'default',
              animated: ws.status === 'running',
              style: { stroke: '#6784ac', strokeWidth: 1.8 },
              markerEnd: { type: MarkerType.ArrowClosed, color: '#6784ac' },
            })
          })
        } else {
          // Default edge from start node to root agent nodes
          newEdges.push({
            id: `edge-start-${wsKey}`,
            source: 'start',
            target: wsKey,
            type: 'default',
            animated: ws.status === 'running',
            style: { stroke: '#6784ac', strokeWidth: 1.8 },
            markerEnd: { type: MarkerType.ArrowClosed, color: '#6784ac' },
          })
        }
      })
    })

    // 3. Integrate Node
    const maxLvl = Math.max(0, ...Object.keys(levels).map(Number))
    const integrateX = startX + nodeWidth + xGap + (maxLvl + 1) * (nodeWidth + xGap)
    const integrateY = startY
    const integratePos = positionsRef.current['integrate'] || { x: integrateX, y: integrateY }

    newNodes.push({
      id: 'integrate',
      type: 'integrateNode',
      position: integratePos,
      data: {
        plan,
        onIntegrate: handleIntegratePlan,
        onAccept: handleAcceptPlan,
        loadingIntegrate,
      },
    })

    // Edges from all leaf workstreams to integrate node
    workstreams.forEach(ws => {
      const wsKey = ws.key || ws.ws_key || ws.id
      newEdges.push({
        id: `edge-${wsKey}-integrate`,
        source: wsKey,
        target: 'integrate',
        type: 'default',
        animated: false,
        style: { stroke: '#6784ac', strokeWidth: 1.8 },
        markerEnd: { type: MarkerType.ArrowClosed, color: '#6784ac' },
      })
    })

    // Keep each node's handles facing the nearest connected node. React Flow
    // recalculates anchor geometry after these positions change.
    const byId = new Map(newNodes.map(node => [node.id, node]))
    for (const node of newNodes) {
      const incoming = newEdges.filter(edge => edge.target === node.id).map(edge => byId.get(edge.source)).filter(Boolean)
      const outgoing = newEdges.filter(edge => edge.source === node.id).map(edge => byId.get(edge.target)).filter(Boolean)
      const average = list => list.length ? list.reduce((acc, item) => ({ x: acc.x + item.position.x / list.length, y: acc.y + item.position.y / list.length }), { x: 0, y: 0 }) : null
      const from = average(incoming)
      const to = average(outgoing)
      node.data = { ...node.data, inputPos: from ? getHandlePosition(node.position, from) : Position.Left, outputPos: to ? getHandlePosition(node.position, to) : Position.Right }
    }

    setNodes(newNodes)
    setEdges(newEdges)
  }, [plan, cliAgents, selectedNodeId, loadingIntegrate])

  // Node changes handler & remember positions
  const onNodesChange = useCallback((changes) => {
    for (const change of changes) {
      if (change.type === 'position' && change.position) {
        positionsRef.current[change.id] = change.position
      }
    }
    handleNodesChange(changes)
  }, [handleNodesChange])

  // Connect handler: drag from agentNode right handle to agentNode left handle -> updates depends_on
  const onConnect = useCallback(async (params) => {
    const { source, target } = params
    if (source === 'start' || target === 'integrate' || source === target) return

    // Add source to target's depends_on
    if (!plan) return
    const workstreams = plan.workstreams || []
    const targetWs = workstreams.find(w => (w.key || w.ws_key || w.id) === target)
    if (!targetWs) return

    const currentDeps = targetWs.depends_on || []
    if (currentDeps.includes(source)) return

    const updatedDeps = [...currentDeps, source]
    const updatedWorkstreams = workstreams.map(w => {
      const wKey = w.key || w.ws_key || w.id
      if (wKey === target) {
        return { ...w, depends_on: updatedDeps }
      }
      return w
    })

    const payloadPayload = { workstreams: toSpecPayload(updatedWorkstreams) }

    try {
      const res = await call(`/parallel/plans/${plan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify(payloadPayload),
      })
      setPlan(mergePlanPayload(res, plan))
    } catch (e) {
      console.error('Failed to update depends_on on connect:', e)
    }
  }, [plan, token])

  // Edges delete handler: remove dependency
  const onEdgesDelete = useCallback(async (deletedEdges) => {
    if (!plan) return
    let changed = false
    const workstreams = plan.workstreams || []
    const updatedWorkstreams = workstreams.map(w => {
      const wKey = w.key || w.ws_key || w.id
      const currentDeps = w.depends_on || []
      const newDeps = currentDeps.filter(pKey => !deletedEdges.some(e => e.source === pKey && e.target === wKey))
      if (newDeps.length !== currentDeps.length) {
        changed = true
        return { ...w, depends_on: newDeps }
      }
      return w
    })

    if (!changed) return

    const payloadPayload = { workstreams: toSpecPayload(updatedWorkstreams) }

    try {
      const res = await call(`/parallel/plans/${plan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify(payloadPayload),
      })
      setPlan(mergePlanPayload(res, plan))
    } catch (e) {
      console.error('Failed to update depends_on on edge delete:', e)
    }
  }, [plan, token])

  function toSpecPayload(list) {
    return (list || []).map(w => ({
      key: w.key || w.ws_key || w.id,
      name: w.name || w.title || w.ws_key || 'workstream',
      goal: w.goal || '',
      scope_files: w.scope_files || [],
      interface_notes: w.interface_notes || '',
      depends_on: w.depends_on || [],
      mode: w.mode === 'serial' ? 'serial' : 'parallel',
      executor: w.executor || 'offline',
    }))
  }

  async function savePlan(workstreams = plan?.workstreams || []) {
    if (!plan) return
    const res = await call(`/parallel/plans/${plan.id}`, token, {
      method: 'PUT', body: JSON.stringify({ workstreams: toSpecPayload(workstreams) }),
    })
    setPlan(mergePlanPayload(res, plan))
    setFeedback('已保存画布编排')
  }

  async function validatePlan() {
    try {
      const res = await call(`/parallel/plans/${plan.id}/validate`, token, { method: 'POST' })
      setFeedback(res?.message || '工作流校验通过')
    } catch (err) { setFeedback(err.message || '校验失败') }
  }

  async function handleCanvasDrop(event) {
    event.preventDefault()
    const agentId = event.dataTransfer.getData('flow-agent')
    if (!agentId || !plan) return
    const agent = cliAgents.find(item => item.id === agentId)
    const position = screenToFlowPosition({ x: event.clientX, y: event.clientY })
    const key = `ws-${Date.now().toString(36)}`
    const next = [...(plan.workstreams || []), { key, name: `${agent?.name || agentId} 任务`, goal: '', scope_files: [], depends_on: [], mode: 'parallel', executor: agentId, position }]
    await savePlan(next)
    positionsRef.current[key] = position
    setSelectedNodeId(key)
  }

  function exportPlan() {
    const blob = new Blob([JSON.stringify({ ...plan, positions: positionsRef.current }, null, 2)], { type: 'application/json' })
    const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = `${plan?.title || 'flow'}.json`; link.click(); URL.revokeObjectURL(link.href)
  }

  async function importPlan(file) {
    try {
      const data = JSON.parse(await file.text())
      if (!Array.isArray(data.workstreams)) throw new Error('JSON 中缺少 workstreams')
      await savePlan(data.workstreams)
      positionsRef.current = data.positions || {}
      await loadPlanDetail(plan.id)
      setFeedback('已导入 JSON')
    } catch (err) { setFeedback(`导入失败：${err.message}`) }
  }

  // Plan actions
  async function handleStartPlan(planId) {
    try {
      await call(`/parallel/plans/${planId}/approve`, token, {
        method: 'POST',
        body: JSON.stringify({
          request_id: crypto.randomUUID(),
          approval_digest: plan?.approval_digest || '',
          confirmed: true,
          allow_external: true,
        }),
      })
      const res = await call(`/parallel/plans/${planId}/start`, token, { method: 'POST' })
      setPlan(prev => mergePlanPayload(res, prev))
      await loadPlanDetail(planId, false)
    } catch (e) {
      console.error('Failed to start plan:', e)
      alert('启动流程失败: ' + (e.message || e))
    }
  }

  async function handleRetryWs(wsId) {
    if (!plan) return
    try {
      const res = await call(`/parallel/plans/${plan.id}/workstreams/${wsId}/retry`, token, { method: 'POST' })
      setPlan(mergePlanPayload(res, plan))
    } catch (e) {
      console.error('Failed to retry workstream:', e)
      alert('重试节点失败: ' + (e.message || e))
    }
  }

  async function handleIntegratePlan() {
    if (!plan) return
    try {
      setLoadingIntegrate(true)
      const res = await call(`/parallel/plans/${plan.id}/integrate`, token, { method: 'POST' })
      setPlan(mergePlanPayload(res, plan))
    } catch (e) {
      console.error('Failed to integrate:', e)
      alert('一键合并集成失败: ' + (e.message || e))
    } finally {
      setLoadingIntegrate(false)
    }
  }

  async function handleAcceptPlan() {
    if (!plan) return
    try {
      const res = await call(`/parallel/plans/${plan.id}/accept`, token, { method: 'POST', body: JSON.stringify({ request_id: crypto.randomUUID(), confirmed: true, mode: 'all' }) })
      setPlan(mergePlanPayload(res, plan))
      alert('已成功应用到主项目！')
    } catch (e) {
      console.error('Failed to accept plan:', e)
      alert('应用到主项目失败: ' + (e.message || e))
    }
  }

  async function handleGeneratePlan() {
    if (!goalInput.trim() || !repoId || repoId === '__add__') return
    try {
      setGenerating(true)
      const res = await call(`/parallel/plans/generate`, token, {
        method: 'POST',
        body: JSON.stringify({
          repository_id: repoId,
          goal: goalInput.trim(),
        }),
      })
      await fetchPlans()
      if (res?.id || res?.plan?.id) {
        setActivePlanId(res.id || res.plan.id)
      }
      setGoalInput('')
    } catch (e) {
      console.error('Failed to generate plan, falling back to offline skeleton:', e)
      // Fallback offline skeleton
      try {
        const fallbackRes = await call(`/parallel/plans`, token, {
          method: 'POST',
          body: JSON.stringify({
            repository_id: repoId,
            title: goalInput.trim(),
            goal: goalInput.trim(),
            workstreams: [
              { key: 'feat-1', name: '核心功能实现', goal: goalInput.trim(), executor: 'offline', scope_files: [] }
            ]
          }),
        })
        await fetchPlans()
        if (fallbackRes?.id) setActivePlanId(fallbackRes.id)
      } catch (err) {
        alert('生成流程图失败: ' + (err.message || err))
      }
    } finally {
      setGenerating(false)
    }
  }

  async function handleAddNode(executor = cliAgents[0]?.id || 'offline', position = null) {
    if (!plan) return
    const newWsKey = `ws-${Date.now().toString().slice(-4)}`
    const newWorkstreams = [
      ...(plan.workstreams || []),
      {
        key: newWsKey,
        name: '新并行任务',
        goal: '请在此输入子任务目标',
        scope_files: [],
        depends_on: [],
        mode: 'parallel',
        executor,
      }
    ]

    try {
      const res = await call(`/parallel/plans/${plan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify({
          ...plan,
          workstreams: toSpecPayload(newWorkstreams),
        }),
      })
      setPlan(mergePlanPayload(res, plan))
      if (position) positionsRef.current[newWsKey] = position
      setSelectedNodeId(newWsKey)
    } catch (e) {
      console.error('Failed to add node:', e)
    }
  }

  async function handleAutoLayout() {
    positionsRef.current = {}
    if (activePlanId) {
      loadPlanDetail(activePlanId, true)
    }
  }

  // Plan choices
  const planChoices = useMemo(() => [
    ...(plans || []).map(p => ({
      value: p.id,
      label: p.title || p.goal || `方案 ${p.id.slice(0, 6)}`,
    })),
    { value: '__new__', label: '＋ 新建流程图' },
  ], [plans])

  const toolChoices = [
    { value: 'checklist', label: '检查清单 (Checklist)' },
    { value: 'review', label: '独立审查 (Review)' },
    { value: 'peer-review', label: '协作审查 (Peer Review)' },
    { value: 'overview', label: '项目总览 (Overview)' },
    { value: 'templates', label: '任务模板 (Templates)' },
    { value: 'maintenance', label: '项目维护 (Maintenance)' },
  ]

  // Bind repo submit
  async function handleBindRepo(e) {
    e.preventDefault()
    if (!bindPath.trim()) return
    try {
      setBindLoading(true)
      setBindError('')
      const res = await call('/repos/bind', token, {
        method: 'POST',
        body: JSON.stringify({ path: bindPath.trim() }),
      })
      await load(token)
      if (res?.id) {
        setRepoId(res.id)
      }
      setShowBindPanel(false)
      setBindPath('')
    } catch (err) {
      setBindError(err.message || '绑定仓库失败')
    } finally {
      setBindLoading(false)
    }
  }

  return (
    <div className={`fw-app${selectedNodeId || cliDrawerOpen ? ' has-detail' : ''}${folded ? ' folded' : ''}${focusMode ? ' focus' : ''}`}>
      <header className="top">
        <glass.Toolbar className="tool-name" aria-label="FlowPilot 工作流" items={[
          <glass.Button key="rail" aria-label={folded ? '展开工具栏' : '收起工具栏'} onClick={() => focusMode ? (setFocusMode(false), setFolded(false)) : setFolded(!folded)}>{folded ? '☰' : '☷'} 工具</glass.Button>,
          <glass.ToolbarTitle key="title" title={plan?.title || repos?.find(item => item.id === repoId)?.name || 'FlowPilot'} />,
        ]} />
        <div className="switch-slot"><glass.SegmentedControl className="studio-switch" size="lg" aria-label="工作台视图" items={[{ value: '0', label: '流程' }, { value: '1', label: '协作' }, { value: '2', label: '结果' }]} value={view} onValueChange={setView} /></div>
        <glass.Toolbar className="studio-actions" aria-label="工作流操作" items={[
          <glass.Button key="details" onClick={() => { setCliDrawerOpen(false); setSelectedNodeId(selectedNodeId ? null : 'overview') }}>详情</glass.Button>,
          <glass.Menu key="menu" className="bar-menu" aria-label="更多操作" items={[
            { label: '校验工作流', onSelect: validatePlan, disabled: !plan },
            { label: '重新加载', onSelect: () => { fetchPlans(); activePlanId && loadPlanDetail(activePlanId) } },
            { label: '导入 JSON', onSelect: () => document.getElementById('fw-import-json')?.click(), disabled: !plan },
            { label: '导出 JSON', onSelect: exportPlan, disabled: !plan },
            { label: focusMode ? '退出专注模式' : '专注模式', onSelect: () => { setFocusMode(!focusMode); setFolded(!focusMode) } },
            { label: 'CLI 代理管理', onSelect: () => setCliDrawerOpen(true) },
            { label: '验收清单 (S3)', onSelect: () => setActiveSubview('checklist') },
            { label: '独立审查 (S5)', onSelect: () => setActiveSubview('review') },
            { label: '调度队列 (S4)', onSelect: () => setActiveSubview('overview') },
            { label: '工作流模板 (S7)', onSelect: () => setActiveSubview('templates') },
            { label: '维护诊断 (S8)', onSelect: () => setActiveSubview('maintenance') },
          ]} />,
          <glass.Button key="save" aria-label="保存画布" disabled={!plan} onClick={() => savePlan()}>保存</glass.Button>,
          <glass.Button key="run" variant="filled" tint="#17181c" disabled={!plan || plan.status === 'running'} onClick={() => handleStartPlan(plan.id)}>{plan?.status === 'running' ? '执行中' : '运行'}</glass.Button>,
        ]} />
        <input id="fw-import-json" type="file" accept=".json" hidden onChange={event => { if (event.target.files?.[0]) importPlan(event.target.files[0]); event.target.value = '' }} />
      </header>
      <aside className="rail">
        <section className="navigation">
          <h2>仓库与计划</h2>
          <Choice aria-label="选择仓库" items={repoChoices} value={currentRepoChoice} onValueChange={val => val === '__add__' ? setShowBindPanel(true) : setRepoId(val)} />
          <Choice aria-label="历史计划" items={planChoices} value={activePlanId || '__new__'} onValueChange={async val => {
            if (val !== '__new__') { setActivePlanId(val); return }
            if (!repoId || repoId === '__add__') return
            try { const res = await call('/parallel/plans', token, { method: 'POST', body: JSON.stringify({ repository_id: repoId, title: '新建并行研发流程', goal: '', workstreams: [] }) }); await fetchPlans(); if (res?.id) setActivePlanId(res.id) } catch (err) { setFeedback(err.message || '新建流程失败') }
          }} />
          <button className="fw-btn-secondary" onClick={async () => { if (!repoId || repoId === '__add__') return; try { const res = await call('/parallel/plans', token, { method: 'POST', body: JSON.stringify({ repository_id: repoId, title: '空白流程', goal: '', workstreams: [] }) }); await fetchPlans(); if (res?.id) setActivePlanId(res.id) } catch (err) { setFeedback(err.message || '新建流程失败') } }}>＋ 新建空白流程</button>
          {showBindPanel && <form onSubmit={handleBindRepo}><input className="fw-bind-input" value={bindPath} onChange={e => setBindPath(e.target.value)} placeholder="本地仓库路径" /><button className="fw-btn-primary">绑定</button>{bindError && <p>{bindError}</p>}</form>}
        </section>
        <section className="palette"><div className="section-title"><h2>CLI 工具库</h2><glass.Button size="sm" onClick={() => fetchCliAgents(true)}>刷新探测</glass.Button><glass.Button size="sm" onClick={() => setCliDrawerOpen(true)}>＋ 自定义</glass.Button></div>
          <div className="tools">{cliAgents.map(agent => <button key={agent.id} className="tool-btn" draggable onDragStart={e => { e.dataTransfer.setData('flow-agent', agent.id); e.dataTransfer.effectAllowed = 'move' }} onClick={() => handleAddNode(agent.id)}><i className={agent.installed ? 'installed' : ''} /><span>{agent.name}</span></button>)}</div>
        </section>
      </aside>
      {/* Canvas Viewport with React Flow */}
      <main className="studio">


      {/* Bind Repo Panel Overlay */}
      {showBindPanel && (
        <div className="fw-bind-banner">
          <span>📂 绑定本地仓库目录：</span>
          <form onSubmit={handleBindRepo} style={{ display: 'flex', gap: 8, flex: 1 }}>
            <input
              type="text"
              className="fw-bind-input"
              placeholder="例如：C:\Projects\MyRepo 或绝对路径"
              value={bindPath}
              onChange={(e) => setBindPath(e.target.value)}
            />
            <button type="submit" className="fw-btn-primary" disabled={bindLoading}>
              {bindLoading ? '绑定中...' : '确认绑定'}
            </button>
            <button type="button" className="fw-btn-secondary" onClick={() => setShowBindPanel(false)}>
              取消
            </button>
          </form>
          {bindError && <span style={{ color: '#dc2626' }}>{bindError}</span>}
        </div>
      )}

      {/* Subview modal / overlay if activeSubview is set */}
      {activeSubview && (
        <div className="fw-subview-overlay">
          <div className="fw-subview-header">
            <button className="fw-btn-secondary" onClick={() => setActiveSubview(null)}>
              ‹ 返回流程图
            </button>
            <h3 style={{ margin: 0, fontSize: 16 }}>
              {activeSubview === 'checklist' && '检查清单 (Checklist)'}
              {activeSubview === 'review' && '独立审查 (Review)'}
              {activeSubview === 'peer-review' && '协作审查 (Peer Review)'}
              {activeSubview === 'overview' && '项目总览 (Overview)'}
              {activeSubview === 'templates' && '任务模板 (Templates)'}
              {activeSubview === 'maintenance' && '项目维护 (Maintenance)'}
            </h3>
          </div>
          <div className="fw-subview-content">
            {activeSubview === 'checklist' && <Checklist token={token} repoId={repoId} call={call} />}
            {activeSubview === 'review' && <Review token={token} repoId={repoId} call={call} planId={plan?.id} />}
            {activeSubview === 'peer-review' && <PeerReview token={token} repoId={repoId} call={call} planId={plan?.id} />}
            {activeSubview === 'overview' && <Overview token={token} repoId={repoId} call={call} />}
            {activeSubview === 'templates' && <Templates token={token} repoId={repoId} call={call} />}
            {activeSubview === 'maintenance' && <Maintenance token={token} repoId={repoId} call={call} />}
          </div>
        </div>
      )}

      {/* Canvas Viewport with React Flow */}
      {view === '1' && <section className="agent-board"><div className="agents-grid">{(plan?.workstreams || []).map(ws => <article className="agent-card" key={ws.id || ws.key}><h3>{ws.name || ws.key}</h3><p>{ws.goal}</p><span className={`fw-node-status-pill ${ws.status || 'pending'}`}>{ws.status || 'pending'}</span><div className="fw-micro-steps">{(ws.data?.micro_steps || [{ label:'建 Worktree' },{ label:'读代码' },{ label:'Agent 编码' },{ label:'变更自检' },{ label:'生成提交' }]).map((step,i)=><span className={`fw-micro-step ${step.status || ''}`} key={i}>{step.label}</span>)}</div></article>)}</div></section>}
      {view === '2' && <section className="summary"><h2>{plan?.title || '执行结果'}</h2><p>{(plan?.workstreams || []).filter(ws => ['completed','done'].includes(ws.status)).length} / {(plan?.workstreams || []).length} 个任务完成</p><glass.Progress value={(plan?.workstreams || []).filter(ws => ['completed','done'].includes(ws.status)).length} max={Math.max(1,(plan?.workstreams || []).length)} /><div className="timeline">{(plan?.events || []).map((event,index)=><button key={event.id || index} onClick={()=>setSelectedNodeId(event.workstream_id || null)}>{event.message || event.event || event.type}</button>)}</div>{plan?.integration_change?.diff && <pre className="fw-diff-box">{plan.integration_change.diff}</pre>}<button className="fw-btn-primary" onClick={handleAcceptPlan}>应用到主项目</button></section>}
      <div className="canvas-column" style={{ display: view === '0' ? undefined : 'none' }}><div className="fw-canvas-viewport canvas" onDragOver={e => e.preventDefault()} onDrop={handleCanvasDrop}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onConnect={onConnect}
          onEdgesDelete={onEdgesDelete}
          onNodeClick={(_, node) => {
            setCliDrawerOpen(false)
            if (node.id === '__start__') setSelectedNodeId('start')
            else if (node.id === '__integrate__') setSelectedNodeId('integrate')
            else setSelectedNodeId(node.id)
          }}
          onPaneClick={() => {
            setSelectedNodeId(null)
            setCliDrawerOpen(false)
          }}
          nodeTypes={nodeTypes}
          onMove={(_, viewport) => setZoom(viewport.zoom)}
          fitViewOptions={{ padding: 0.2, duration: 300 }}
          minZoom={0.3}
          maxZoom={1.8}
          deleteKeyCode={['Backspace', 'Delete']}
        >
          <Background color="#cbd1df" gap={20} size={1.13} />
          <MiniMap style={{ width: 124, height: 76 }} pannable zoomable nodeColor="#639079" nodeBorderRadius={10} maskColor="rgba(235,237,247,.72)" />
          <div className="canvas-tools"><glass.Toolbar aria-label="画布控制" items={[
            <glass.Button key="minus" aria-label="缩小" onClick={zoomOut}>−</glass.Button>,
            <glass.Button key="zoom" aria-label="重置缩放" onClick={() => zoomTo(1)}>{Math.round(zoom * 100)}%</glass.Button>,
            <glass.Button key="plus" aria-label="放大" onClick={zoomIn}>＋</glass.Button>,
            <glass.Button key="fit" onClick={() => fitView({ padding: 0.2 })}>适应画布</glass.Button>,
            <glass.Button key="layout" onClick={handleAutoLayout}>自动布局</glass.Button>,
          ]} /></div>
        </ReactFlow>
      </div></div>

      <section className="composer">
        <glass.Input
          className="task-entry"
          placeholder="描述研发需求，让 AI 一键生成多 Agent 研发流程图"
          value={goalInput}
          onChange={(event) => setGoalInput(event.target.value)}
          onKeyDown={(event) => { if (event.key === 'Enter') handleGeneratePlan() }}
        />
        <glass.Button variant="filled" disabled={generating || !goalInput.trim()} onClick={handleGeneratePlan}>
          {generating ? 'AI 生成中...' : 'AI 生成流程图'}
        </glass.Button>
      </section>
      </main>

      {/* Right Drawer (Inspector / CLI Manager) */}
      {(selectedNodeId || cliDrawerOpen) && (
        <aside className="inspector fw-drawer">
          <div className="fw-drawer-header">
            <h3>
              {cliDrawerOpen ? '⚡ CLI Agent 管理与探测' : (
                selectedNodeId === 'start' ? '🚀 启动节点详情' :
                selectedNodeId === 'integrate' ? '🎯 汇合集成详情' :
                `🤖 节点配置: ${selectedNodeId}`
              )}
            </h3>
            <button 
              className="fw-drawer-close"
              onClick={() => { setCliDrawerOpen(false); setSelectedNodeId(null); }}
            >
              ✕
            </button>
          </div>

          <div className="fw-drawer-body">
            {cliDrawerOpen && (
              <CliManager
                token={token}
                cliAgents={cliAgents}
                fetchCliAgents={fetchCliAgents}
                call={call}
              />
            )}

            {!cliDrawerOpen && selectedNodeId === 'start' && plan && (
              <div className="fw-drawer-section">
                <h4>启动方案信息</h4>
                <p><b>标题:</b> {plan.title}</p>
                <p><b>状态:</b> {plan.status}</p>
                <p><b>目标分支:</b> {plan.target_branch}</p>
                <p><b>子任务数:</b> {(plan.workstreams || []).length}</p>
                {plan.status === 'planned' && (
                  <button className="fw-btn-primary" onClick={() => handleStartPlan(plan.id)}>
                    🚀 启动执行流程图
                  </button>
                )}
              </div>
            )}

            {!cliDrawerOpen && selectedNodeId === 'integrate' && plan && (
              <div className="fw-drawer-section">
                <h4>汇合集成与审查</h4>
                <div style={{ marginBottom: 16 }}>
                  <Review token={token} repoId={repoId} call={call} planId={plan.id} />
                </div>
                <div>
                  <PeerReview token={token} repoId={repoId} call={call} planId={plan.id} />
                </div>
              </div>
            )}

            {!cliDrawerOpen && selectedNodeId === 'overview' && plan && (
              <div className="fw-drawer-section queue-body">
                <h3>{plan.title || plan.goal || '执行概览'}</h3>
                <glass.Progress value={(plan.workstreams || []).filter(w => ['completed','done'].includes(w.status)).length} max={Math.max(1,(plan.workstreams || []).length)} />
                <p>{(plan.workstreams || []).filter(w => ['completed','done'].includes(w.status)).length} / {(plan.workstreams || []).length} 个 Agent 已完成</p>
                <div className="timeline">{(plan.events || []).map((event,index)=><button key={event.id || index} onClick={()=>setSelectedNodeId(event.workstream_id || null)}>{event.message || event.event || event.type}</button>)}</div>
                {(plan.workstreams || []).map(ws=><button className="planned-node" key={ws.id || ws.key} onClick={()=>setSelectedNodeId(ws.key || ws.id)}>{ws.name || ws.key} · {ws.status || 'pending'}</button>)}
              </div>
            )}

            {!cliDrawerOpen && selectedNodeId && !['start', 'integrate', 'overview'].includes(selectedNodeId) && plan && (
              <NodeInspector
                token={token}
                plan={plan}
                wsId={selectedNodeId}
                cliAgents={cliAgents}
                call={call}
                onUpdatePlan={(updated) => setPlan(updated)}
                onClose={() => setSelectedNodeId(null)}
              />
            )}
          </div>
        </aside>
      )}
      {feedback && <div className="feedback" role="status" onClick={() => setFeedback('')}>{feedback}</div>}
    </div>
  )
}

// --- CLI Manager Component inside Drawer ---
function CliManager({ token, cliAgents, fetchCliAgents, call }) {
  const [customName, setCustomName] = useState('')
  const [customCmd, setCustomCmd] = useState('')
  const [customArgs, setCustomArgs] = useState('')
  const [customType, setCustomType] = useState('stdin')

  async function handleAddCustomCli(e) {
    e.preventDefault()
    if (!customName.trim() || !customCmd.trim()) return
    try {
      await call('/cli-agents/custom', token, {
        method: 'POST',
        body: JSON.stringify({
          id: customName.trim().toLowerCase().replace(/\s+/g, '-'),
          name: customName.trim(),
          command: customCmd.trim(),
          args: customArgs.trim().split(/\s+/).filter(Boolean),
          io_type: customType,
        }),
      })
      setCustomName('')
      setCustomCmd('')
      setCustomArgs('')
      fetchCliAgents(true)
    } catch (err) {
      alert('添加自定义 CLI 失败: ' + (err.message || err))
    }
  }

  async function handleDeleteCustomCli(id) {
    try {
      await call(`/cli-agents/custom/${id}`, token, { method: 'DELETE' })
      fetchCliAgents(true)
    } catch (err) {
      alert('删除失败: ' + (err.message || err))
    }
  }

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
        <span>已探测到系统中的 CLI 工具：</span>
        <button className="fw-btn-secondary" onClick={() => fetchCliAgents(true)}>
          🔄 重新探测
        </button>
      </div>
      <div className="fw-cli-list">
        {(cliAgents || []).map(agent => (
          <div key={agent.id} className="fw-cli-item">
            <div>
              <span className={`fw-dot ${agent.installed ? 'installed' : 'missing'}`}></span>
              <b>{agent.name}</b> <code>{agent.command}</code>
              {agent.version && <span className="fw-version"> v{agent.version}</span>}
            </div>
            {agent.is_custom && (
              <button className="fw-btn-danger-sm" onClick={() => handleDeleteCustomCli(agent.id)}>删除</button>
            )}
          </div>
        ))}
      </div>

      <h4 style={{ marginTop: 24 }}>添加自定义 CLI</h4>
      <form onSubmit={handleAddCustomCli} style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <input
          type="text"
          className="fw-topbar-input"
          placeholder="名称 (例如: My Custom Agent)"
          value={customName}
          onChange={(e) => setCustomName(e.target.value)}
        />
        <input
          type="text"
          className="fw-topbar-input"
          placeholder="命令可执行文件 (例如: python, myagent)"
          value={customCmd}
          onChange={(e) => setCustomCmd(e.target.value)}
        />
        <input
          type="text"
          className="fw-topbar-input"
          placeholder="默认参数 (空格分隔)"
          value={customArgs}
          onChange={(e) => setCustomArgs(e.target.value)}
        />
        <button type="submit" className="fw-btn-primary">添加 CLI</button>
      </form>
    </div>
  )
}

// --- Node Inspector Component ---
function NodeInspector({ token, plan, wsId, cliAgents, call, onUpdatePlan, onClose }) {
  const ws = (plan.workstreams || []).find(w => (w.key || w.ws_key || w.id) === wsId) || {}

  const [name, setName] = useState(ws.name || ws.ws_key || '')
  const [goal, setGoal] = useState(ws.goal || '')
  const [executor, setExecutor] = useState(ws.executor || 'offline')
  const [interfaceNotes, setInterfaceNotes] = useState(ws.interface_notes || '')
  const [scopeFilesStr, setScopeFilesStr] = useState((ws.scope_files || []).join('\n'))
  const [diffText, setDiffText] = useState('')
  const [loadingDiff, setLoadingDiff] = useState(false)

  useEffect(() => {
    setName(ws.name || ws.ws_key || '')
    setGoal(ws.goal || '')
    setExecutor(ws.executor || 'offline')
    setInterfaceNotes(ws.interface_notes || '')
    setScopeFilesStr((ws.scope_files || []).join('\n'))
    fetchDiff()
  }, [wsId, plan])

  async function fetchDiff() {
    if (!ws.id && !ws.key) return
    try {
      setLoadingDiff(true)
      const res = await call(`/parallel/plans/${plan.id}/workstreams/${ws.id || ws.key}/diff`, token)
      setDiffText(res?.diff || res?.text || JSON.stringify(res, null, 2))
    } catch (e) {
      setDiffText('暂无代码 Diff 或未生成')
    } finally {
      setLoadingDiff(false)
    }
  }

  const executorChoices = [
    ...(cliAgents || []).map(c => ({ value: c.id, label: `${c.name} (${c.command})` })),
    { value: 'offline', label: 'Offline / 内置模拟器' }
  ]

  async function handleSave() {
    const scope_files = scopeFilesStr.split('\n').map(s => s.trim()).filter(Boolean)
    const updatedWorkstreams = (plan.workstreams || []).map(w => {
      const wKey = w.key || w.ws_key || w.id
      if (wKey === wsId) {
        return {
          ...w,
          name,
          goal,
          executor,
          interface_notes: interfaceNotes,
          scope_files,
        }
      }
      return w
    })

    const payload = {
      workstreams: updatedWorkstreams.map(w => ({
        key: w.key || w.ws_key || w.id,
        name: w.name || w.title || 'workstream',
        goal: w.goal || '',
        scope_files: w.scope_files || [],
        interface_notes: w.interface_notes || '',
        depends_on: w.depends_on || [],
        mode: w.mode === 'serial' ? 'serial' : 'parallel',
        executor: w.executor || 'offline',
      })),
    }

    try {
      const res = await call(`/parallel/plans/${plan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
      onUpdatePlan(res.plan ? mergePlanPayload(res, plan) : { ...plan, workstreams: updatedWorkstreams })
      alert('保存成功！')
    } catch (e) {
      alert('保存节点配置失败: ' + (e.message || e))
    }
  }

  async function handleDeleteNode() {
    if (!confirm('确定删除该子任务节点吗？')) return
    const updatedWorkstreams = (plan.workstreams || []).filter(w => (w.key || w.ws_key || w.id) !== wsId)
    const payload = {
      ...plan,
      workstreams: updatedWorkstreams.map(w => ({
        key: w.key || w.ws_key || w.id,
        name: w.name || w.title || 'workstream',
        goal: w.goal || '',
        scope_files: w.scope_files || [],
        interface_notes: w.interface_notes || '',
        depends_on: (w.depends_on || []).filter(d => d !== wsId),
        mode: w.mode || 'parallel',
        executor: w.executor || 'offline',
      })),
    }

    try {
      const res = await call(`/parallel/plans/${plan.id}`, token, {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
      onUpdatePlan(res.plan ? mergePlanPayload(res, plan) : { ...plan, workstreams: updatedWorkstreams })
      onClose()
    } catch (e) {
      alert('删除节点失败: ' + (e.message || e))
    }
  }

  function mergePlanPayload(res, prev = null) {
    if (!res) return prev
    const base = res.plan || res
    return {
      ...(prev || {}),
      ...base,
      workstreams: res.workstreams ?? base.workstreams ?? prev?.workstreams ?? [],
      integrations: res.integrations ?? base.integrations ?? prev?.integrations ?? [],
      integration_change: res.integration_change !== undefined ? res.integration_change : (prev?.integration_change ?? null),
      events: res.events ?? prev?.events ?? [],
    }
  }

  return (
    <div className="fw-node-inspector">
      <div className="fw-form-group">
        <label>任务名称 (Name)</label>
        <input 
          type="text" 
          className="fw-topbar-input" 
          value={name} 
          onChange={(e) => setName(e.target.value)} 
        />
      </div>

      <div className="fw-form-group">
        <label>执行目标 (Goal)</label>
        <textarea 
          className="fw-topbar-input" 
          rows={3} 
          value={goal} 
          onChange={(e) => setGoal(e.target.value)} 
        />
      </div>

      <div className="fw-form-group">
        <label>执行器 CLI (Executor)</label>
        <Choice
          items={executorChoices}
          value={executor}
          onValueChange={(val) => setExecutor(val)}
        />
      </div>

      <div className="fw-form-group">
        <label>关联范围文件 (Scope Files, 每行一个)</label>
        <textarea 
          className="fw-topbar-input" 
          rows={3} 
          value={scopeFilesStr} 
          onChange={(e) => setScopeFilesStr(e.target.value)} 
        />
      </div>

      <div className="fw-form-group">
        <label>接口契约说明 (Interface Notes)</label>
        <input 
          type="text" 
          className="fw-topbar-input" 
          value={interfaceNotes} 
          onChange={(e) => setInterfaceNotes(e.target.value)} 
        />
      </div>

      <div style={{ display: 'flex', gap: 10, marginTop: 16 }}>
        <button className="fw-btn-primary" onClick={handleSave} style={{ flex: 1 }}>
          保存更改
        </button>
        <button className="fw-btn-danger" onClick={handleDeleteNode}>
          删除节点
        </button>
      </div>

      <div style={{ marginTop: 24 }}>
        <h4>代码变更 Diff</h4>
        <pre className="fw-diff-box">
          {loadingDiff ? '加载中...' : diffText}
        </pre>
      </div>
    </div>
  )
}

export function FlowWorkbench({ token, repos, repoId, setRepoId, selected, call, load, onOpenSettings, proMode }) {
  return (
    <ReactFlowProvider>
      <FlowWorkbenchInner token={token} repos={repos} repoId={repoId} setRepoId={setRepoId} selected={selected} call={call} load={load} onOpenSettings={onOpenSettings} proMode={proMode} />
    </ReactFlowProvider>
  )
}
