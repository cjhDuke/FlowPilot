import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createGlisse } from '/vendor/glisse.js'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createControls } from '/controls.js'

const glass = createGlisse(React, runtime, dom)
const { Button } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)

const statusLabels = {
  pending: '草稿',
  queued: '排队中',
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  interrupted: '已中断',
  paused_limit: '限额暂停',
}

const wsStatusLabels = {
  pending: '待命',
  queued: '排队中',
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  interrupted: '已中断',
}

const redact = (value) =>
  String(value || '')
    .replace(/(?:Bearer\s+)[A-Za-z0-9._~+/-]+/gi, 'Bearer [已脱敏]')
    .replace(/(?:api[_-]?key|token|password|secret)(\s*[:=]\s*)[^\s,;]+/gi, '$1[已脱敏]')
    .replace(/(?:[A-Z]:\\Users\\|\/home\/)[^\s\r\n]*/gi, '[本机路径已脱敏]')
    .slice(0, 12000)

export function Parallel({ token, call, repo, onOpenChange, onSwitchSingle }) {
  const [enabledResp, setEnabledResp] = useState({ enabled: true })
  const [plansResp, setPlansResp] = useState({ plans: [] })
  const [selectedPlanId, setSelectedPlanId] = useState('')
  const [planDetail, setPlanDetail] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')

  // New plan form state
  const [showCreateForm, setShowCreateForm] = useState(false)
  const [formGoal, setFormGoal] = useState('')
  const [formAcceptance, setFormAcceptance] = useState('')
  const [formTargetBranch, setFormTargetBranch] = useState('')
  const [formPlanningTool, setFormPlanningTool] = useState('codex')
  const [formDefaultExecutor, setFormDefaultExecutor] = useState('codex')
  const [formMaxRework, setFormMaxRework] = useState('3')
  const [formMaxParallel, setFormMaxParallel] = useState('2')
  const [creating, setCreating] = useState(false)

  // Edit plan draft state
  const [editGoal, setEditGoal] = useState('')
  const [editAcceptance, setEditAcceptance] = useState('')
  const [editInterfaceContract, setEditInterfaceContract] = useState('')
  const [editSerialNotes, setEditSerialNotes] = useState('')
  const [workstreamsDraft, setWorkstreamsDraft] = useState([])
  const [savingPlan, setSavingPlan] = useState(false)

  // Approval & start state
  const [confirmChecked, setConfirmChecked] = useState(false)
  const [confirmExternal, setConfirmExternal] = useState(false)
  const [approving, setApproving] = useState(false)
  const [starting, setStarting] = useState(false)

  // Rework state
  const [reworkWsKey, setReworkWsKey] = useState('')
  const [reworkSourceType, setReworkSourceType] = useState('check_failure')
  const [reworkReason, setReworkReason] = useState('')
  const [reworkCondition, setReworkCondition] = useState('')
  const [reworking, setReworking] = useState(false)

  // Accept/Abandon state
  const [acceptConfirm, setAcceptConfirm] = useState(false)
  const [acceptMode, setAcceptMode] = useState('all')
  const [accepting, setAccepting] = useState(false)
  const [abandonConfirm, setAbandonConfirm] = useState(false)
  const [abandoning, setAbandoning] = useState(false)

  const timerRef = useRef(null)
  const mountedRef = useRef(true)
  const repoId = repo?.id || repo

  const planningToolChoices = useMemo(() => [
    { value: 'offline', label: '离线规则' },
    { value: 'codex', label: 'Codex (GPT)' },
    { value: 'aliyun', label: '阿里云通义' },
  ], [])

  const executorChoices = useMemo(() => [
    { value: 'codex', label: 'Codex' },
    { value: 'claude', label: 'Claude' },
    { value: 'aliyun', label: '阿里云' },
    { value: 'offline', label: '离线脚本' },
  ], [])

  const modeChoices = useMemo(() => [
    { value: 'parallel', label: '并行执行' },
    { value: 'serial', label: '串行执行' },
  ], [])

  const maxReworkChoices = useMemo(() => [
    { value: '1', label: '1 轮' },
    { value: '2', label: '2 轮' },
    { value: '3', label: '3 轮' },
    { value: '4', label: '4 轮' },
    { value: '5', label: '5 轮' },
  ], [])

  const maxParallelChoices = useMemo(() => [
    { value: '1', label: '1 个' },
    { value: '2', label: '2 个' },
    { value: '3', label: '3 个' },
    { value: '4', label: '4 个' },
  ], [])

  const sourceTypeChoices = useMemo(() => [
    { value: 'check_failure', label: '检查失败 (check_failure)' },
    { value: 'peer_review', label: '同行审查 (peer_review)' },
    { value: 'conflict', label: '集成冲突 (conflict)' },
    { value: 'manual', label: '人工触发 (manual)' },
  ], [])

  const acceptModeChoices = useMemo(() => [
    { value: 'all', label: '全部集成改动 (all)' },
    { value: 'partial', label: '仅独立已验证子集 (partial)' },
  ], [])

  const loadParallelConfig = useCallback(async () => {
    if (!repoId) return
    try {
      const [enabledRes, plansRes] = await Promise.all([
        call(`/parallel/enabled?repository_id=${encodeURIComponent(repoId)}`, token).catch(() => ({ enabled: true })),
        call(`/parallel/plans?repository_id=${encodeURIComponent(repoId)}`, token).catch(() => ({ plans: [] })),
      ])
      if (!mountedRef.current) return
      setEnabledResp(enabledRes || { enabled: true })
      setPlansResp(plansRes || { plans: [] })
      if (plansRes?.plans?.length > 0 && !selectedPlanId) {
        setSelectedPlanId(plansRes.plans[0].id)
      }
    } catch (e) {
      if (mountedRef.current) setError(e.message || '加载并行开发配置失败')
    }
  }, [repoId, token, call, selectedPlanId])

  const loadPlanDetail = useCallback(async (planId) => {
    if (!planId) return null
    try {
      const res = await call(`/parallel/plans/${encodeURIComponent(planId)}`, token)
      if (!mountedRef.current) return null
      setPlanDetail(res)
      if (res) {
        setEditGoal(res.goal || '')
        setEditAcceptance(res.acceptance || '')
        setEditInterfaceContract(res.interface_contract || '')
        setEditSerialNotes(res.serial_notes || '')
        setWorkstreamsDraft(res.workstreams || [])
      }
      return res
    } catch (e) {
      if (mountedRef.current) setError(e.message || '加载方案详情失败')
      return null
    }
  }, [token, call])

  useEffect(() => {
    mountedRef.current = true
    loadParallelConfig()
    return () => {
      mountedRef.current = false
      clearTimeout(timerRef.current)
    }
  }, [loadParallelConfig])

  useEffect(() => {
    if (selectedPlanId) {
      loadPlanDetail(selectedPlanId)
    } else {
      setPlanDetail(null)
    }
  }, [selectedPlanId, loadPlanDetail])

  // Polling when plan has queued/running workstreams
  useEffect(() => {
    clearTimeout(timerRef.current)
    const wss = planDetail?.workstreams || []
    const hasActive = wss.some((w) => w.status === 'queued' || w.status === 'running')
    if (!hasActive || !selectedPlanId) return
    timerRef.current = setTimeout(() => {
      loadPlanDetail(selectedPlanId).catch(() => {})
    }, 2000)
    return () => clearTimeout(timerRef.current)
  }, [planDetail, selectedPlanId, loadPlanDetail])

  const plansList = plansResp.plans || []
  const isParallelEnabled = enabledResp.enabled !== false

  async function handleCreatePlan(e) {
    e.preventDefault()
    if (!repoId || !formGoal.trim()) {
      setError('请输入需求目标')
      return
    }
    setCreating(true)
    setError('')
    setSuccess('')
    try {
      const res = await call('/parallel/plans', token, {
        method: 'POST',
        body: JSON.stringify({
          repository_id: repoId,
          goal: formGoal,
          acceptance: formAcceptance,
          target_branch: formTargetBranch || undefined,
          planning_tool: formPlanningTool,
          default_executor: formDefaultExecutor,
          max_rework_rounds: parseInt(formMaxRework, 10) || 3,
          max_parallel: parseInt(formMaxParallel, 10) || 2,
        }),
      })
      setCreating(false)
      setShowCreateForm(false)
      setSuccess('成功创建并行规划方案')
      await loadParallelConfig()
      if (res?.id) {
        setSelectedPlanId(res.id)
      }
      if (res?.data?.recommend_single_agent && onSwitchSingle) {
        // Offer recommendation
      }
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '创建并行方案失败')
        setCreating(false)
      }
    }
  }

  async function handleSavePlan(e) {
    e.preventDefault()
    if (!selectedPlanId) return
    setSavingPlan(true)
    setError('')
    setSuccess('')
    try {
      const res = await call(`/parallel/plans/${encodeURIComponent(selectedPlanId)}`, token, {
        method: 'PUT',
        body: JSON.stringify({
          goal: editGoal,
          acceptance: editAcceptance,
          interface_contract: editInterfaceContract,
          serial_notes: editSerialNotes,
          workstreams: workstreamsDraft,
        }),
      })
      setSavingPlan(false)
      if (res?.approval_revoked) {
        setError('提示：需求变更已撤销旧批准，请重新批准，已有分支成果已保留')
      } else {
        setSuccess('方案修订保存成功')
      }
      await loadPlanDetail(selectedPlanId)
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '保存方案修订失败')
        setSavingPlan(false)
      }
    }
  }

  async function handleApprove() {
    if (!selectedPlanId || !planDetail) return
    if (!confirmChecked) {
      setError('请先勾选确认方案复选框')
      return
    }
    setApproving(true)
    setError('')
    setSuccess('')
    try {
      await call(`/parallel/plans/${encodeURIComponent(selectedPlanId)}/approve`, token, {
        method: 'POST',
        body: JSON.stringify({
          request_id: crypto.randomUUID(),
          approval_digest: planDetail.approval_digest || '',
          confirmed: true,
          allow_external: Boolean(confirmExternal),
        }),
      })
      setApproving(false)
      setSuccess('方案已成功批准')
      await loadPlanDetail(selectedPlanId)
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '批准方案失败')
        setApproving(false)
      }
    }
  }

  async function handleStart() {
    if (!selectedPlanId) return
    setStarting(true)
    setError('')
    setSuccess('')
    try {
      await call(`/parallel/plans/${encodeURIComponent(selectedPlanId)}/start`, token, {
        method: 'POST',
        body: JSON.stringify({}),
      })
      setStarting(false)
      setSuccess('已启动并行执行')
      await loadPlanDetail(selectedPlanId)
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '启动并行执行失败')
        setStarting(false)
      }
    }
  }

  async function handleToggleWorkstream(wsId) {
    if (!selectedPlanId || !wsId) return
    setError('')
    try {
      const res = await call(`/parallel/plans/${encodeURIComponent(selectedPlanId)}/workstreams/${encodeURIComponent(wsId)}/toggle`, token, {
        method: 'POST',
        body: JSON.stringify({}),
      })
      if (res?.affected_dependents?.length > 0) {
        setError(`注意：排除了此工作流，级联影响了下游：${res.affected_dependents.join(', ')}`)
      } else {
        setSuccess('工作流状态已切换')
      }
      await loadPlanDetail(selectedPlanId)
    } catch (err) {
      if (mountedRef.current) setError(err.message || '切换工作流失败')
    }
  }

  async function handleIntegrate() {
    if (!selectedPlanId) return
    setError('')
    setSuccess('')
    try {
      await call(`/parallel/plans/${encodeURIComponent(selectedPlanId)}/integrate`, token, {
        method: 'POST',
        body: JSON.stringify({}),
      })
      setSuccess('独立集成执行完毕')
      await loadPlanDetail(selectedPlanId)
    } catch (err) {
      if (mountedRef.current) setError(err.message || '独立集成失败')
    }
  }

  async function handleRework(e) {
    e.preventDefault()
    if (!selectedPlanId || !reworkReason.trim()) {
      setError('请输入返工原因')
      return
    }
    setReworking(true)
    setError('')
    setSuccess('')
    try {
      await call(`/parallel/plans/${encodeURIComponent(selectedPlanId)}/rework`, token, {
        method: 'POST',
        body: JSON.stringify({
          workstream_key: reworkWsKey || undefined,
          source_type: reworkSourceType,
          reason: reworkReason,
          reverify_condition: reworkCondition || undefined,
        }),
      })
      setReworking(false)
      setSuccess('已发起定向返工')
      setReworkReason('')
      setReworkCondition('')
      await loadPlanDetail(selectedPlanId)
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '发起定向返工失败')
        setReworking(false)
      }
    }
  }

  async function handleAccept(e) {
    e.preventDefault()
    if (!selectedPlanId) return
    if (!acceptConfirm) {
      setError('请勾选二次确认复选框')
      return
    }
    setAccepting(true)
    setError('')
    setSuccess('')
    try {
      await call(`/parallel/plans/${encodeURIComponent(selectedPlanId)}/accept`, token, {
        method: 'POST',
        body: JSON.stringify({ delivery_mode: acceptMode }),
      })
      setAccepting(false)
      setSuccess('已成功交付本地分支')
      await loadPlanDetail(selectedPlanId)
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '确认交付本地分支失败')
        setAccepting(false)
      }
    }
  }

  async function handleAbandon() {
    if (!selectedPlanId) return
    if (!abandonConfirm) {
      setError('请勾选放弃并清理二次确认框')
      return
    }
    setAbandoning(true)
    setError('')
    setSuccess('')
    try {
      await call(`/parallel/plans/${encodeURIComponent(selectedPlanId)}/abandon`, token, {
        method: 'POST',
        body: JSON.stringify({}),
      })
      setAbandoning(false)
      setSuccess('已放弃并清理全部工作区')
      setPlanDetail(null)
      await loadParallelConfig()
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '放弃并清理失败')
        setAbandoning(false)
      }
    }
  }

  const workstreams = planDetail?.workstreams || []
  const integrations = planDetail?.integrations || []
  const latestIntegration = integrations[0]
  const events = planDetail?.events || []
  const recommendSingle = planDetail?.data?.recommend_single_agent || false

  return (
    <div className="fp-parallel">
      {/* 1. 顶部方案栏 */}
      <div className="glass-card fp-parallel-header" style={{ marginBottom: 20, padding: 20 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
          <h2 style={{ margin: 0, fontSize: '1.25rem', fontWeight: 600 }}>🚀 多智能体并行开发与需求编排</h2>
          <div>
            <Button
              variant="primary"
              disabled={!isParallelEnabled}
              onClick={() => setShowCreateForm(true)}
            >
              ＋ 新建并行需求
            </Button>
          </div>
        </div>

        {!isParallelEnabled && (
          <div className="fp-limit-banner" style={{ background: 'rgba(239, 68, 68, 0.1)', border: '1px solid rgba(239, 68, 68, 0.3)', padding: 12, borderRadius: 8, marginBottom: 12, color: '#ef4444' }}>
            ⚠️ <strong>只读降级提示</strong>：当前环境变量 `FLOWPILOT_PARALLEL=0`，并行开发功能已降级关闭，写操作已禁用。
          </div>
        )}

        <div style={{ display: 'flex', gap: 16, alignItems: 'center', flexWrap: 'wrap' }}>
          <div style={{ minWidth: 280, flex: 1 }}>
            <label style={{ display: 'block', fontSize: '0.85rem', marginBottom: 6, opacity: 0.8 }}>选择已有并行方案</label>
            <Choice
              value={selectedPlanId}
              onChange={(val) => setSelectedPlanId(val)}
              options={plansList.map((p) => ({
                value: p.id,
                label: `[#${p.plan_revision || 1}] ${p.goal.slice(0, 40)} (${statusLabels[p.status] || p.status})`,
              }))}
            />
          </div>
          {plansList.length === 0 && (
            <div style={{ fontSize: '0.9rem', opacity: 0.7, padding: '8px 0' }}>暂无并行方案，请点击右上角新建。</div>
          )}
        </div>
      </div>

      {/* 新建并行需求弹窗/表单区域 */}
      {showCreateForm && (
        <div className="glass-card" style={{ marginBottom: 20, padding: 20, border: '1px solid rgba(59, 130, 246, 0.3)' }}>
          <h3 style={{ marginTop: 0, marginBottom: 16 }}>📝 创建新的并行需求方案</h3>
          <form onSubmit={handleCreatePlan}>
            <div style={{ marginBottom: 12 }}>
              <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>需求目标 (Goal)</label>
              <textarea
                value={formGoal}
                onChange={(e) => setFormGoal(e.target.value)}
                rows={3}
                style={{ width: '100%', padding: 8, borderRadius: 6, background: 'rgba(0,0,0,0.2)', border: '1px solid rgba(255,255,255,0.1)', color: 'inherit' }}
                placeholder="例如：重构用户认证并增加 OAuth2 登录支持..."
                required
              />
            </div>

            <div style={{ marginBottom: 12 }}>
              <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>验收标准 (Acceptance)</label>
              <textarea
                value={formAcceptance}
                onChange={(e) => setFormAcceptance(e.target.value)}
                rows={2}
                style={{ width: '100%', padding: 8, borderRadius: 6, background: 'rgba(0,0,0,0.2)', border: '1px solid rgba(255,255,255,0.1)', color: 'inherit' }}
                placeholder="例如：所有单元测试通过，登录接口返回有效 JWT..."
              />
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 16, marginBottom: 16 }}>
              <div>
                <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>目标分支 (可选)</label>
                <input
                  type="text"
                  value={formTargetBranch}
                  onChange={(e) => setFormTargetBranch(e.target.value)}
                  placeholder="自动生成或自定义分支名"
                  style={{ width: '100%', padding: 8, borderRadius: 6, background: 'rgba(0,0,0,0.2)', border: '1px solid rgba(255,255,255,0.1)', color: 'inherit' }}
                />
              </div>
              <div>
                <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>规划工具</label>
                <Choice value={formPlanningTool} onChange={setFormPlanningTool} options={planningToolChoices} />
              </div>
              <div>
                <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>默认执行器</label>
                <Choice value={formDefaultExecutor} onChange={setFormDefaultExecutor} options={executorChoices} />
              </div>
              <div>
                <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>返工轮次上限</label>
                <Choice value={formMaxRework} onChange={setFormMaxRework} options={maxReworkChoices} />
              </div>
              <div>
                <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>最大并行数</label>
                <Choice value={formMaxParallel} onChange={setFormMaxParallel} options={maxParallelChoices} />
              </div>
            </div>

            <div style={{ display: 'flex', gap: 12 }}>
              <Button variant="primary" type="submit" disabled={creating || !isParallelEnabled}>
                {creating ? '正在创建...' : '提交并生成方案'}
              </Button>
              <Button type="button" onClick={() => setShowCreateForm(false)}>取消</Button>
            </div>
          </form>
        </div>
      )}

      {error && (
        <div style={{ background: 'rgba(239, 68, 68, 0.1)', border: '1px solid rgba(239, 68, 68, 0.3)', padding: 12, borderRadius: 8, marginBottom: 16, color: '#ef4444' }}>
          {redact(error)}
        </div>
      )}
      {success && (
        <div style={{ background: 'rgba(16, 185, 129, 0.1)', border: '1px solid rgba(16, 185, 129, 0.3)', padding: 12, borderRadius: 8, marginBottom: 16, color: '#10b981' }}>
          {success}
        </div>
      )}

      {/* 2. 新建/编辑并行需求与方案区 */}
      {planDetail && (
        <>
          {recommendSingle && (
            <div className="glass-card" style={{ background: 'rgba(59, 130, 246, 0.1)', border: '1px solid rgba(59, 130, 246, 0.3)', padding: 16, borderRadius: 8, marginBottom: 20, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div>
                💡 <strong>智能建议</strong>：当前任务复杂度较低，规划引擎评估推荐采用单人修改模式以获得更高连贯性。
              </div>
              <Button variant="primary" onClick={() => onSwitchSingle?.({ goal: planDetail.goal, acceptance: planDetail.acceptance })}>
                改用单人修改
              </Button>
            </div>
          )}

          <div className="glass-card" style={{ marginBottom: 20, padding: 20 }}>
            <h3 style={{ marginTop: 0, marginBottom: 16 }}>📋 方案详情与工作流修订 (修订号: #{planDetail.plan_revision || 1})</h3>
            
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16, marginBottom: 16, fontSize: '0.9rem', opacity: 0.85 }}>
              <div><strong>基准提交 (Base Ref):</strong> {planDetail.base_ref || 'HEAD'}</div>
              <div><strong>目标分支:</strong> {planDetail.target_branch || '自动生成'}</div>
              <div><strong>当前状态:</strong> {statusLabels[planDetail.status] || planDetail.status}</div>
              <div><strong>方案摘要:</strong> 并行数上限 {planDetail.max_parallel || 2} | 返工上限 {planDetail.max_rework_rounds || 3}</div>
            </div>

            {planDetail.data?.warnings?.length > 0 && (
              <div style={{ background: 'rgba(245, 158, 11, 0.1)', border: '1px solid rgba(245, 158, 11, 0.3)', padding: 12, borderRadius: 8, marginBottom: 16, color: '#f59e0b' }}>
                ⚠️ <strong>静态文件范围重叠预警</strong>：
                <ul style={{ margin: '4px 0 0 20px' }}>
                  {planDetail.data.warnings.map((w, i) => <li key={i}>{w}</li>)}
                </ul>
              </div>
            )}

            <form onSubmit={handleSavePlan}>
              <div style={{ marginBottom: 12 }}>
                <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>编辑需求目标</label>
                <textarea
                  value={editGoal}
                  onChange={(e) => setEditGoal(e.target.value)}
                  rows={2}
                  style={{ width: '100%', padding: 8, borderRadius: 6, background: 'rgba(0,0,0,0.2)', border: '1px solid rgba(255,255,255,0.1)', color: 'inherit' }}
                />
              </div>

              <div style={{ marginBottom: 12 }}>
                <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>共享接口约定 (Interface Contract)</label>
                <textarea
                  value={editInterfaceContract}
                  onChange={(e) => setEditInterfaceContract(e.target.value)}
                  rows={2}
                  style={{ width: '100%', padding: 8, borderRadius: 6, background: 'rgba(0,0,0,0.2)', border: '1px solid rgba(255,255,255,0.1)', color: 'inherit' }}
                  placeholder="模块间共享的数据结构、API 路径或方法签名约定..."
                />
              </div>

              <div style={{ marginBottom: 16 }}>
                <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>不可并行说明 (Serial Notes)</label>
                <input
                  type="text"
                  value={editSerialNotes}
                  onChange={(e) => setEditSerialNotes(e.target.value)}
                  style={{ width: '100%', padding: 8, borderRadius: 6, background: 'rgba(0,0,0,0.2)', border: '1px solid rgba(255,255,255,0.1)', color: 'inherit' }}
                  placeholder="必须串行执行的部分说明..."
                />
              </div>

              <h4 style={{ marginBottom: 10 }}>Workstreams 列表配置</h4>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12, marginBottom: 16 }}>
                {workstreamsDraft.map((ws, idx) => (
                  <div key={ws.ws_key || idx} style={{ background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.1)', padding: 12, borderRadius: 8 }}>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12, marginBottom: 8 }}>
                      <div>
                        <label style={{ display: 'block', fontSize: '0.8rem', opacity: 0.7 }}>工作流 Key / 名称</label>
                        <input
                          type="text"
                          value={ws.name || ws.ws_key}
                          onChange={(e) => {
                            const updated = [...workstreamsDraft]
                            updated[idx] = { ...updated[idx], name: e.target.value }
                            setWorkstreamsDraft(updated)
                          }}
                          style={{ width: '100%', padding: 6, borderRadius: 4, background: 'rgba(0,0,0,0.2)', border: '1px solid rgba(255,255,255,0.1)', color: 'inherit' }}
                        />
                      </div>
                      <div>
                        <label style={{ display: 'block', fontSize: '0.8rem', opacity: 0.7 }}>执行器 (Executor)</label>
                        <Choice
                          value={ws.executor || 'codex'}
                          onChange={(val) => {
                            const updated = [...workstreamsDraft]
                            updated[idx] = { ...updated[idx], executor: val }
                            setWorkstreamsDraft(updated)
                          }}
                          options={executorChoices}
                        />
                      </div>
                      <div>
                        <label style={{ display: 'block', fontSize: '0.8rem', opacity: 0.7 }}>模式 (Mode)</label>
                        <Choice
                          value={ws.mode || 'parallel'}
                          onChange={(val) => {
                            const updated = [...workstreamsDraft]
                            updated[idx] = { ...updated[idx], mode: val }
                            setWorkstreamsDraft(updated)
                          }}
                          options={modeChoices}
                        />
                      </div>
                    </div>
                    <div style={{ marginBottom: 8 }}>
                      <label style={{ display: 'block', fontSize: '0.8rem', opacity: 0.7 }}>范围文件 (Scope Files, 逗号分隔)</label>
                      <input
                        type="text"
                        value={Array.isArray(ws.scope_files) ? ws.scope_files.join(', ') : (ws.scope_files || '')}
                        onChange={(e) => {
                          const updated = [...workstreamsDraft]
                          const files = e.target.value.split(',').map((s) => s.trim()).filter(Boolean)
                          updated[idx] = { ...updated[idx], scope_files: files }
                          setWorkstreamsDraft(updated)
                        }}
                        style={{ width: '100%', padding: 6, borderRadius: 4, background: 'rgba(0,0,0,0.2)', border: '1px solid rgba(255,255,255,0.1)', color: 'inherit' }}
                      />
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                      <Button
                        type="button"
                        onClick={() => {
                          const updated = workstreamsDraft.filter((_, i) => i !== idx)
                          setWorkstreamsDraft(updated)
                        }}
                      >
                        移除此 Workstream
                      </Button>
                      {idx > 0 && (
                        <Button
                          type="button"
                          onClick={() => {
                            const updated = [...workstreamsDraft]
                            const temp = updated[idx]
                            updated[idx] = updated[idx - 1]
                            updated[idx - 1] = temp
                            setWorkstreamsDraft(updated)
                          }}
                        >
                          与上一个合并/排序
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
                <Button
                  type="button"
                  onClick={() => {
                    const newKey = `ws_${Date.now()}`
                    setWorkstreamsDraft([...workstreamsDraft, { ws_key: newKey, name: '新子工作流', mode: 'parallel', executor: 'codex', scope_files: [] }])
                  }}
                >
                  ＋ 添加 Workstream
                </Button>
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                <Button variant="primary" type="submit" disabled={savingPlan || !isParallelEnabled}>
                  {savingPlan ? '保存中...' : '保存方案修订 (PUT)'}
                </Button>
              </div>
            </form>
          </div>

          {/* 3. 审批与并行启动区 */}
          <div className="glass-card" style={{ marginBottom: 20, padding: 20 }}>
            <h3 style={{ marginTop: 0, marginBottom: 14 }}>🛡️ 方案审批与并行启动</h3>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginBottom: 16 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={confirmChecked}
                  onChange={(e) => setConfirmChecked(e.target.checked)}
                />
                我已经仔细核对上述并行方案、静态文件范围与接口契约，确认无误。
              </label>

              <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={confirmExternal}
                  onChange={(e) => setConfirmExternal(e.target.checked)}
                />
                允许外发至外部大模型执行器（Codex/Claude/阿里云）处理。
              </label>
            </div>

            <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
              <Button
                variant="primary"
                disabled={approving || !confirmChecked || !isParallelEnabled}
                onClick={handleApprove}
              >
                {approving ? '批准中...' : '批准方案 (Approve)'}
              </Button>

              <Button
                variant="primary"
                disabled={starting || planDetail.status === 'running' || !isParallelEnabled}
                onClick={handleStart}
              >
                {starting ? '启动中...' : '▶ 启动并行执行 (Start)'}
              </Button>
            </div>
          </div>

          {/* 4. 工作流看板区 */}
          <div className="glass-card" style={{ marginBottom: 20, padding: 20 }}>
            <h3 style={{ marginTop: 0, marginBottom: 14 }}>📊 并行工作流看板 (Workstreams)</h3>
            <div className="fp-ws-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: 16 }}>
              {workstreams.map((ws) => (
                <div key={ws.ws_key || ws.id} className="glass-card fp-ws-card" style={{ padding: 16, background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.08)' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: '1rem' }}>{ws.name || ws.ws_key}</strong>
                    <span style={{
                      padding: '2px 8px', borderRadius: 4, fontSize: '0.75rem', fontWeight: 600,
                      background: ws.status === 'completed' ? 'rgba(16,185,129,0.2)' : ws.status === 'failed' ? 'rgba(239,68,68,0.2)' : 'rgba(59,130,246,0.2)',
                      color: ws.status === 'completed' ? '#10b981' : ws.status === 'failed' ? '#ef4444' : '#3b82f6',
                    }}>
                      {wsStatusLabels[ws.status] || ws.status || '待命'}
                    </span>
                  </div>

                  <div style={{ fontSize: '0.85rem', opacity: 0.8, display: 'flex', flexDirection: 'column', gap: 4, marginBottom: 12 }}>
                    <div><strong>Key:</strong> {ws.ws_key}</div>
                    <div><strong>执行器:</strong> {ws.executor || '默认'} ({ws.mode || 'parallel'})</div>
                    <div><strong>依赖:</strong> {Array.isArray(ws.depends_on) ? ws.depends_on.join(', ') : (ws.depends_on || '无')}</div>
                    <div><strong>候选提交:</strong> {ws.candidate_ref ? ws.candidate_ref.slice(0, 8) : '暂无'}</div>
                    <div><strong>重试次数:</strong> {ws.retry_count || 0}</div>
                    {ws.error && <div style={{ color: '#ef4444' }}><strong>错误:</strong> {redact(ws.error)}</div>}
                    <div><strong>范围文件:</strong> {Array.isArray(ws.scope_files) ? ws.scope_files.join(', ') : (ws.scope_files || '全量')}</div>
                  </div>

                  <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                    <Button
                      disabled={!isParallelEnabled}
                      onClick={() => handleToggleWorkstream(ws.ws_key || ws.id)}
                    >
                      {ws.excluded ? '纳入工作流' : '排除工作流'}
                    </Button>
                  </div>
                </div>
              ))}
            </div>
            {workstreams.length === 0 && (
              <div style={{ opacity: 0.7, textAlign: 'center', padding: 20 }}>暂无工作流数据。</div>
            )}
          </div>

          {/* 5. 独立集成、冲突诊断与 S3/S5 入口 */}
          <div className="glass-card" style={{ marginBottom: 20, padding: 20 }}>
            <h3 style={{ marginTop: 0, marginBottom: 14 }}>🔀 独立集成与冲突诊断</h3>
            <div style={{ display: 'flex', gap: 12, marginBottom: 16 }}>
              <Button variant="primary" disabled={!isParallelEnabled} onClick={handleIntegrate}>
                汇总到独立集成区 (Integrate)
              </Button>
            </div>

            {latestIntegration && latestIntegration.status === 'conflict' && (
              <div className="fp-conflict-box" style={{ background: 'rgba(239, 68, 68, 0.1)', border: '1px solid rgba(239, 68, 68, 0.3)', padding: 16, borderRadius: 8, marginBottom: 16 }}>
                <h4 style={{ margin: '0 0 8px 0', color: '#ef4444' }}>⚠️ 检测到集成冲突 (未静默覆盖任何代码)</h4>
                <div style={{ fontSize: '0.9rem', marginBottom: 8 }}>来源工作流: {latestIntegration.source_workstreams?.join(', ') || '未知'}</div>
                <div style={{ fontSize: '0.85rem' }}>
                  <strong>冲突文件列表:</strong>
                  <ul style={{ margin: '4px 0 0 20px' }}>
                    {(latestIntegration.conflict_files || []).map((f, i) => <li key={i}>{f}</li>)}
                  </ul>
                </div>
              </div>
            )}

            {planDetail.integration_change_id && (
              <div style={{ background: 'rgba(16, 185, 129, 0.05)', border: '1px solid rgba(16, 185, 129, 0.2)', padding: 16, borderRadius: 8, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
                <div>
                  <strong>集成候选哈希:</strong> {planDetail.integration_change_id.slice(0, 12)}
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <Button
                    variant="primary"
                    onClick={() => onOpenChange?.(planDetail.integration_change_id)}
                  >
                    打开集成差异、S3 独立测试与 S5 独立审查
                  </Button>
                </div>
              </div>
            )}
          </div>

          {/* 6. 定向有限返工区 */}
          <div className="glass-card" style={{ marginBottom: 20, padding: 20 }}>
            <h3 style={{ marginTop: 0, marginBottom: 14 }}>🔄 定向有限返工 (Rework)</h3>
            <div style={{ fontSize: '0.9rem', marginBottom: 12, opacity: 0.85 }}>
              当前返工进度: <strong>{planDetail.rework_round || 0}</strong> / {planDetail.max_rework_rounds || 3} 轮
            </div>

            {planDetail.status === 'paused_limit' && (
              <div className="fp-limit-banner" style={{ background: 'rgba(239, 68, 68, 0.1)', border: '1px solid rgba(239, 68, 68, 0.3)', padding: 12, borderRadius: 8, marginBottom: 16, color: '#ef4444' }}>
                🛑 <strong>限额停机横幅</strong>：已达到最大返工轮次上限，执行已暂停。错误信息：{redact(planDetail.error || '超过返工上限')}。请人工决策。
              </div>
            )}

            <form onSubmit={handleRework}>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 16, marginBottom: 12 }}>
                <div>
                  <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>归因工作流</label>
                  <Choice
                    value={reworkWsKey}
                    onChange={setReworkWsKey}
                    options={[
                      { value: '', label: '(尚待诊断 / 全局返工)' },
                      ...workstreams.map((w) => ({ value: w.ws_key, label: `${w.ws_key} - ${w.name || '工作流'}` })),
                    ]}
                  />
                </div>
                <div>
                  <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>来源类型</label>
                  <Choice
                    value={reworkSourceType}
                    onChange={setReworkSourceType}
                    options={sourceTypeChoices}
                  />
                </div>
              </div>

              <div style={{ marginBottom: 12 }}>
                <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>返工原因 (Reason)</label>
                <textarea
                  value={reworkReason}
                  onChange={(e) => setReworkReason(e.target.value)}
                  rows={2}
                  style={{ width: '100%', padding: 8, borderRadius: 6, background: 'rgba(0,0,0,0.2)', border: '1px solid rgba(255,255,255,0.1)', color: 'inherit' }}
                  placeholder="详细描述返工原因或测试失败点..."
                  required
                />
              </div>

              <div style={{ marginBottom: 16 }}>
                <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>重验条件 (Reverify Condition)</label>
                <input
                  type="text"
                  value={reworkCondition}
                  onChange={(e) => setReworkCondition(e.target.value)}
                  style={{ width: '100%', padding: 8, borderRadius: 6, background: 'rgba(0,0,0,0.2)', border: '1px solid rgba(255,255,255,0.1)', color: 'inherit' }}
                  placeholder="例如：运行 pnpm test 且无报错..."
                />
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                <Button variant="primary" type="submit" disabled={reworking || !isParallelEnabled}>
                  {reworking ? '发起中...' : '发起定向返工'}
                </Button>
              </div>
            </form>
          </div>

          {/* 7. 统一交付与清理区 */}
          <div className="glass-card" style={{ marginBottom: 20, padding: 20 }}>
            <h3 style={{ marginTop: 0, marginBottom: 14 }}>🏁 统一交付与清理</h3>
            
            <form onSubmit={handleAccept} style={{ marginBottom: 20, borderBottom: '1px solid rgba(255,255,255,0.08)', paddingBottom: 20 }}>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 16, marginBottom: 12 }}>
                <div>
                  <label style={{ display: 'block', marginBottom: 6, fontWeight: 500 }}>交付模式</label>
                  <Choice
                    value={acceptMode}
                    onChange={setAcceptMode}
                    options={acceptModeChoices}
                  />
                </div>
              </div>

              <div style={{ marginBottom: 12 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={acceptConfirm}
                    onChange={(e) => setAcceptConfirm(e.target.checked)}
                  />
                  我已确认合并所有集成测试结果，并准备好交付至本地分支。
                </label>
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                <Button variant="primary" type="submit" disabled={accepting || !acceptConfirm || !isParallelEnabled}>
                  {accepting ? '交付中...' : '确认交付本地分支 (Accept)'}
                </Button>
              </div>

              {planDetail.target_branch && planDetail.status === 'completed' && (
                <div style={{ marginTop: 12, padding: 12, background: 'rgba(16,185,129,0.1)', borderRadius: 6, fontSize: '0.85rem' }}>
                  <div><strong>目标分支:</strong> {planDetail.target_branch}</div>
                  <div><strong>之后引用 (After Ref):</strong> {planDetail.after_ref || 'N/A'}</div>
                  <div><strong>本地恢复命令:</strong> <code>{planDetail.recovery_hint || `git checkout ${planDetail.target_branch}`}</code></div>
                </div>
              )}
            </form>

            <div>
              <div style={{ marginBottom: 12 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', color: '#ef4444' }}>
                  <input
                    type="checkbox"
                    checked={abandonConfirm}
                    onChange={(e) => setAbandonConfirm(e.target.checked)}
                  />
                  勾选此项以确认放弃并彻底清理全部并行工作区（不可逆）。
                </label>
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                <Button
                  disabled={abandoning || !abandonConfirm || !isParallelEnabled}
                  onClick={handleAbandon}
                  style={{ background: '#ef4444', color: '#fff' }}
                >
                  {abandoning ? '清理中...' : '放弃并清理全部工作区 (Abandon)'}
                </Button>
              </div>
            </div>
          </div>

          {/* 8. 全链路审计时间线 */}
          <div className="glass-card" style={{ padding: 20 }}>
            <h3 style={{ marginTop: 0, marginBottom: 14 }}>📜 全链路审计时间线 (Events)</h3>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 300, overflowY: 'auto' }}>
              {events.map((ev, idx) => (
                <div key={idx} style={{ padding: '8px 12px', background: 'rgba(255,255,255,0.02)', borderRadius: 6, borderLeft: '3px solid #3b82f6', fontSize: '0.85rem' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', opacity: 0.7, marginBottom: 2 }}>
                    <span>{ev.type || ev.event || '事件'}</span>
                    <span>{ev.timestamp ? new Date(ev.timestamp).toLocaleString() : ''}</span>
                  </div>
                  <div>{ev.summary || ev.message || JSON.stringify(ev)}</div>
                </div>
              ))}
              {events.length === 0 && (
                <div style={{ opacity: 0.7, textAlign: 'center', padding: 10 }}>暂无审计事件。</div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
