import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createGlisse } from '/vendor/glisse.js'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createControls } from '/controls.js'
import { createJellyCollapse } from '/sheet-motion.js'

const glass = createGlisse(React, runtime, dom)
const { Button } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)
const JellyCollapse = createJellyCollapse(React)

const planStatusLabels = {
  draft: '草稿',
  planned: '已规划',
  approved: '已批准',
  running: '运行中',
  ready_to_integrate: '待集成',
  partial_failed: '部分失败',
  conflict: '集成冲突',
  verifying: '待验证',
  reworking: '返工中',
  pending_diagnosis: '待诊断',
  paused_limit: '已暂停',
  accepted: '已交付',
  partial_accepted: '部分交付',
  abandoned: '已放弃',
}

const planStatusTones = {
  draft: 'muted',
  planned: 'info',
  approved: 'ok',
  running: 'info',
  ready_to_integrate: 'ok',
  partial_failed: 'danger',
  conflict: 'danger',
  verifying: 'info',
  reworking: 'warn',
  pending_diagnosis: 'warn',
  paused_limit: 'warn',
  accepted: 'ok',
  partial_accepted: 'ok',
  abandoned: 'muted',
}

const wsStatusLabels = {
  pending: '待命',
  queued: '排队中',
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  interrupted: '已中断',
}

const wsStatusTones = {
  pending: 'muted',
  queued: 'info',
  running: 'info',
  completed: 'ok',
  failed: 'danger',
  interrupted: 'warn',
}

const executorLabels = {
  codex: '本机 Codex',
  'claude': 'Claude Code',
  aliyun: '阿里云',
  offline: '离线脚本',
}

const modeLabels = {
  parallel: '并行',
  serial: '串行',
}

const externalExecutors = ['codex', 'claude', 'aliyun']

const redact = (value) =>
  String(value || '')
    .replace(/(?:Bearer\s+)[A-Za-z0-9._~+/-]+/gi, 'Bearer [已脱敏]')
    .replace(/(?:api[_-]?key|token|password|secret)(\s*[:=]\s*)[^\s,;]+/gi, '$1[已脱敏]')
    .replace(/(?:[A-Z]:\\Users\\|\/home\/)[^\s\r\n]*/gi, '[本机路径已脱敏]')
    .slice(0, 12000)

const formatTime = (value) => {
  if (!value) return '时间未知'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString()
}

export function Parallel({ token, call, repo, onOpenChange, onSwitchSingle }) {
  const [enabled, setEnabled] = useState(true)
  const [plans, setPlans] = useState([])
  const [selectedPlanId, setSelectedPlanId] = useState('')
  const [planDetail, setPlanDetail] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')

  const [showCreateForm, setShowCreateForm] = useState(false)
  const [formGoal, setFormGoal] = useState('')
  const [formAcceptance, setFormAcceptance] = useState('')
  const [formTargetBranch, setFormTargetBranch] = useState('')
  const [formPlanningTool, setFormPlanningTool] = useState('codex')
  const [formDefaultExecutor, setFormDefaultExecutor] = useState('codex')
  const [formMaxRework, setFormMaxRework] = useState('2')
  const [formMaxParallel, setFormMaxParallel] = useState('2')
  const [creating, setCreating] = useState(false)

  const [editGoal, setEditGoal] = useState('')
  const [editAcceptance, setEditAcceptance] = useState('')
  const [editInterfaceContract, setEditInterfaceContract] = useState('')
  const [editSerialNotes, setEditSerialNotes] = useState('')
  const [workstreamsDraft, setWorkstreamsDraft] = useState([])
  const [savingPlan, setSavingPlan] = useState(false)

  const [confirmChecked, setConfirmChecked] = useState(false)
  const [confirmExternal, setConfirmExternal] = useState(false)
  const [approving, setApproving] = useState(false)
  const [starting, setStarting] = useState(false)

  const [reworkWsId, setReworkWsId] = useState('')
  const [reworkSourceType, setReworkSourceType] = useState('manual')
  const [reworkReason, setReworkReason] = useState('')
  const [reworkCondition, setReworkCondition] = useState('')
  const [reworking, setReworking] = useState(false)

  const [integrating, setIntegrating] = useState(false)

  const [acceptConfirm, setAcceptConfirm] = useState(false)
  const [acceptMode, setAcceptMode] = useState('all')
  const [accepting, setAccepting] = useState(false)
  const [abandonConfirm, setAbandonConfirm] = useState(false)
  const [abandoning, setAbandoning] = useState(false)

  const timerRef = useRef(null)
  const mountedRef = useRef(true)
  const configReqRef = useRef(0)
  const detailReqRef = useRef(0)
  const repoId = repo?.id || repo || ''

  const planningToolItems = useMemo(() => [
    { value: 'offline', label: '离线规则' },
    { value: 'codex', label: '本机 Codex' },
    { value: 'aliyun', label: '在线 API' },
  ], [])

  const executorItems = useMemo(() => [
    { value: 'codex', label: '本机 Codex' },
    { value: 'claude', label: 'Claude Code' },
    { value: 'aliyun', label: '阿里云' },
    { value: 'offline', label: '离线脚本' },
  ], [])

  const modeItems = useMemo(() => [
    { value: 'parallel', label: '并行执行' },
    { value: 'serial', label: '串行执行' },
  ], [])

  const maxReworkItems = useMemo(() => [
    { value: '1', label: '1 轮' },
    { value: '2', label: '2 轮' },
    { value: '3', label: '3 轮' },
    { value: '4', label: '4 轮' },
    { value: '5', label: '5 轮' },
  ], [])

  const maxParallelItems = useMemo(() => [
    { value: '1', label: '1 个' },
    { value: '2', label: '2 个' },
    { value: '3', label: '3 个' },
    { value: '4', label: '4 个' },
  ], [])

  const sourceTypeItems = useMemo(() => [
    { value: 'manual', label: '人工触发' },
    { value: 'check_failure', label: '检查失败' },
    { value: 'peer_review', label: '独立审查' },
    { value: 'conflict', label: '集成冲突' },
  ], [])

  const acceptModeItems = useMemo(() => [
    { value: 'all', label: '全部交付' },
    { value: 'partial', label: '部分交付' },
  ], [])

  const isParallelEnabled = enabled !== false && planDetail?.enabled !== false
  const plansList = Array.isArray(plans) ? plans : []
  const plan = planDetail?.plan || null
  const workstreams = Array.isArray(planDetail?.workstreams) ? planDetail.workstreams : []
  const integrations = Array.isArray(planDetail?.integrations) ? planDetail.integrations : []
  const latestIntegration = integrations[0] || null
  const events = Array.isArray(planDetail?.events) ? planDetail.events : []
  const recommendSingle = Boolean(plan?.data?.recommend_single_agent)
  const warnings = Array.isArray(plan?.data?.warnings) ? plan.data.warnings : []
  const delivery = plan?.data?.delivery || null
  const hasExternalExecutors = workstreams.some(
    (ws) => ws.included && externalExecutors.includes(ws.executor),
  )
  const isDeliveredOrAbandoned = ['accepted', 'partial_accepted', 'abandoned'].includes(plan?.status)
  const isApproved = Boolean(plan?.approved_digest && plan.approved_digest === plan.approval_digest)

  const loadParallelConfig = useCallback(async () => {
    if (!repoId) {
      setPlans([])
      return
    }
    const reqId = ++configReqRef.current
    setLoading(true)
    try {
      const res = await call(`/parallel/plans?repository_id=${encodeURIComponent(repoId)}`, token)
      if (!mountedRef.current || reqId !== configReqRef.current) return
      const list = Array.isArray(res?.plans) ? res.plans : []
      setEnabled(res?.enabled !== false)
      setPlans(list)
      setSelectedPlanId((prev) => (
        prev && list.some((item) => item.id === prev) ? prev : (list[0]?.id || '')
      ))
    } catch (e) {
      if (mountedRef.current && reqId === configReqRef.current) {
        setPlans([])
        setError(e.message || '加载并行开发方案列表失败')
      }
    } finally {
      if (mountedRef.current && reqId === configReqRef.current) setLoading(false)
    }
  }, [repoId, token, call])

  const loadPlanDetail = useCallback(async (planId, options = {}) => {
    if (!planId) return null
    const reqId = ++detailReqRef.current
    try {
      const res = await call(`/parallel/plans/${encodeURIComponent(planId)}`, token)
      if (!mountedRef.current || reqId !== detailReqRef.current) return null
      setPlanDetail(res || null)
      if (res?.enabled === false) setEnabled(false)
      if (options.syncEdits && res?.plan) {
        const current = res.plan
        setEditGoal(current.goal || '')
        setEditAcceptance(current.acceptance || '')
        setEditInterfaceContract(current.interface_contract || '')
        setEditSerialNotes(current.serial_notes || '')
        setWorkstreamsDraft((Array.isArray(res.workstreams) ? res.workstreams : []).map((ws) => ({
          id: ws.id,
          key: ws.ws_key,
          ws_key: ws.ws_key,
          name: ws.name || '',
          goal: ws.goal || '',
          scope_files: Array.isArray(ws.scope_files) ? ws.scope_files : [],
          scope_files_text: (Array.isArray(ws.scope_files) ? ws.scope_files : []).join(', '),
          interface_notes: ws.interface_notes || '',
          depends_on: Array.isArray(ws.depends_on) ? ws.depends_on : [],
          depends_on_text: (Array.isArray(ws.depends_on) ? ws.depends_on : []).join(', '),
          mode: ws.mode || 'parallel',
          executor: ws.executor || 'codex',
        })))
      }
      return res
    } catch (e) {
      if (mountedRef.current && reqId === detailReqRef.current) {
        setError(e.message || '加载方案详情失败')
      }
      return null
    }
  }, [token, call])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      clearTimeout(timerRef.current)
    }
  }, [])

  useEffect(() => {
    clearTimeout(timerRef.current)
    setSelectedPlanId('')
    setPlanDetail(null)
    setPlans([])
    setEnabled(true)
    setError('')
    setSuccess('')
    setShowCreateForm(false)
    if (repoId) loadParallelConfig()
  }, [repoId, loadParallelConfig])

  useEffect(() => {
    clearTimeout(timerRef.current)
    detailReqRef.current += 1
    setConfirmChecked(false)
    setConfirmExternal(false)
    setAcceptConfirm(false)
    setAbandonConfirm(false)
    setReworkWsId('')
    setReworkReason('')
    setReworkCondition('')
    if (!selectedPlanId) {
      setPlanDetail(null)
      return
    }
    setPlanDetail(null)
    loadPlanDetail(selectedPlanId, { syncEdits: true })
  }, [selectedPlanId, loadPlanDetail])

  useEffect(() => {
    clearTimeout(timerRef.current)
    if (!selectedPlanId || !planDetail?.plan) return
    const activePlan = ['running', 'reworking'].includes(planDetail.plan.status)
    const activeWorkstream = (planDetail.workstreams || []).some(
      (ws) => ws.status === 'queued' || ws.status === 'running',
    )
    if (!activePlan && !activeWorkstream) return
    timerRef.current = setTimeout(() => {
      loadPlanDetail(selectedPlanId).catch(() => {})
    }, 2000)
    return () => clearTimeout(timerRef.current)
  }, [planDetail, selectedPlanId, loadPlanDetail])

  const updateDraft = (index, patch) => {
    setWorkstreamsDraft((prev) => prev.map((item, i) => (i === index ? { ...item, ...patch } : item)))
  }

  async function handleCreatePlan(e) {
    e.preventDefault()
    if (!repoId) {
      setError('请先绑定本地 Git 仓库')
      return
    }
    if (!formGoal.trim()) {
      setError('请输入需求目标')
      return
    }
    if (!isParallelEnabled) {
      setError('当前环境已暂停并行开发写入操作')
      return
    }
    setCreating(true)
    setError('')
    setSuccess('')
    try {
      const res = await call('/parallel/plans', token, {
        method: 'POST',
        body: JSON.stringify({
          repository_id: String(repoId),
          goal: formGoal.trim(),
          acceptance: formAcceptance.trim(),
          target_branch: formTargetBranch.trim(),
          planner_tool: formPlanningTool,
          default_executor: formDefaultExecutor,
          max_rework_rounds: Number(formMaxRework) || 2,
          max_parallel: Number(formMaxParallel) || 2,
        }),
      })
      if (!mountedRef.current) return
      setCreating(false)
      setShowCreateForm(false)
      setFormGoal('')
      setFormAcceptance('')
      setFormTargetBranch('')
      setSuccess('已生成并行方案，请核对工作流与审批信息')
      await loadParallelConfig()
      const newId = res?.plan?.id || ''
      if (newId) setSelectedPlanId(newId)
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '生成并行方案失败')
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
          workstreams: workstreamsDraft.map((w) => ({
            key: w.key || w.ws_key,
            name: w.name || w.ws_key,
            goal: (w.goal || editGoal || '子任务').trim(),
            scope_files: Array.isArray(w.scope_files) ? w.scope_files : [],
            interface_notes: w.interface_notes || '',
            depends_on: Array.isArray(w.depends_on) ? w.depends_on : [],
            mode: w.mode || 'parallel',
            executor: w.executor || 'codex',
          })),
        }),
      })
      if (!mountedRef.current) return
      setSavingPlan(false)
      if (res?.approval_revoked) {
        setError('提示：需求变更已撤销旧批准，请重新批准，已有分支成果已保留')
      } else {
        setSuccess('方案修订已保存')
      }
      await Promise.all([
        loadParallelConfig(),
        loadPlanDetail(selectedPlanId, { syncEdits: true }),
      ])
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '保存方案修订失败')
        setSavingPlan(false)
      }
    }
  }

  async function handleApprove() {
    if (!selectedPlanId || !plan) return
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
          approval_digest: plan.approval_digest,
          confirmed: true,
          allow_external: Boolean(confirmExternal),
        }),
      })
      if (!mountedRef.current) return
      setApproving(false)
      setSuccess('方案已批准，可以启动执行')
      await Promise.all([
        loadPlanDetail(selectedPlanId),
        loadParallelConfig(),
      ])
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
      if (!mountedRef.current) return
      setStarting(false)
      setSuccess('已启动并行执行')
      await Promise.all([
        loadPlanDetail(selectedPlanId),
        loadParallelConfig(),
      ])
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '启动并行执行失败')
        setStarting(false)
      }
    }
  }

  async function handleToggleWorkstream(ws) {
    if (!selectedPlanId || !ws?.id) return
    setError('')
    setSuccess('')
    try {
      const res = await call(
        `/parallel/plans/${encodeURIComponent(selectedPlanId)}/workstreams/${encodeURIComponent(ws.id)}/toggle`,
        token,
        {
          method: 'POST',
          body: JSON.stringify({
            included: !ws.included,
            reason: ws.included ? '用户手动排除' : '',
            cascade: false,
          }),
        },
      )
      if (!mountedRef.current) return
      await Promise.all([
        loadPlanDetail(selectedPlanId),
        loadParallelConfig(),
      ])
      if (res?.affected_dependents?.length > 0) {
        setError(`已排除该工作流，请检查受影响的下游工作流：${res.affected_dependents.join('、')}`)
      } else {
        setSuccess(ws.included ? '已排除工作流' : '已纳入工作流')
      }
    } catch (err) {
      if (mountedRef.current) setError(err.message || '切换工作流失败')
    }
  }

  async function handleIntegrate() {
    if (!selectedPlanId) return
    setIntegrating(true)
    setError('')
    setSuccess('')
    try {
      await call(`/parallel/plans/${encodeURIComponent(selectedPlanId)}/integrate`, token, {
        method: 'POST',
        body: JSON.stringify({}),
      })
      if (!mountedRef.current) return
      setIntegrating(false)
      setSuccess('已完成独立集成，请核对冲突与验收结果')
      await Promise.all([
        loadPlanDetail(selectedPlanId),
        loadParallelConfig(),
      ])
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '独立集成失败')
        setIntegrating(false)
      }
    }
  }

  async function handleRework(e) {
    e.preventDefault()
    if (!selectedPlanId) return
    if (!reworkReason.trim()) {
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
          workstream_id: reworkWsId,
          source_type: reworkSourceType,
          reason: reworkReason.trim(),
          reverify_condition: reworkCondition.trim(),
        }),
      })
      if (!mountedRef.current) return
      setReworking(false)
      setSuccess('已发起定向返工')
      setReworkReason('')
      setReworkCondition('')
      await Promise.all([
        loadPlanDetail(selectedPlanId),
        loadParallelConfig(),
      ])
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
        body: JSON.stringify({
          request_id: crypto.randomUUID(),
          confirmed: true,
          mode: acceptMode,
        }),
      })
      if (!mountedRef.current) return
      setAccepting(false)
      setAcceptConfirm(false)
      setSuccess('已交付到本地目标分支')
      await Promise.all([
        loadPlanDetail(selectedPlanId),
        loadParallelConfig(),
      ])
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '确认交付失败')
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
        body: JSON.stringify({
          request_id: crypto.randomUUID(),
          confirmed: true,
        }),
      })
      if (!mountedRef.current) return
      setAbandoning(false)
      setAbandonConfirm(false)
      setSuccess('已放弃方案并清理受管工作区')
      setPlanDetail(null)
      setSelectedPlanId('')
      await loadParallelConfig()
    } catch (err) {
      if (mountedRef.current) {
        setError(err.message || '放弃并清理失败')
        setAbandoning(false)
      }
    }
  }

  return (
    <div className="fp-parallel">
      <section className="glass-card fp-pl-header">
        <div className="fp-pl-bar">
          <div className="fp-pl-bar-main">
            <h2 className="fp-pl-title">并行开发</h2>
            <p className="fp-pl-subtitle">将需求拆分为多个独立工作流，分别执行后再统一集成与交付。</p>
          </div>
          <div className="fp-pl-bar-actions">
            <Button
              size="sm"
              onClick={() => {
                setError('')
                loadParallelConfig()
              }}
              disabled={loading || !repoId}
            >
              {loading ? '刷新中…' : '刷新'}
            </Button>
            {(plansList.length > 0 || showCreateForm) && (
              <Button
                variant="filled"
                size="sm"
                onClick={() => {
                  setError('')
                  setSuccess('')
                  setShowCreateForm((value) => !value)
                }}
                disabled={!isParallelEnabled && !showCreateForm}
              >
                {showCreateForm ? '收起新建表单' : '新建并行需求'}
              </Button>
            )}
          </div>
        </div>

        {!isParallelEnabled && (
          <div className="fp-pl-degrade" role="status">
            当前环境已通过 FLOWPILOT_PARALLEL=0 暂停并行开发，仅保留历史方案只读查看，写入操作已禁用。
          </div>
        )}

        {plansList.length > 0 && (
          <div className="fp-pl-plan-picker">
            <label className="fp-pl-label">已有方案</label>
            <Choice
              aria-label="已有方案"
              placeholder="选择并行方案"
              items={plansList.map((p) => ({
                value: p.id,
                label: `[修订 ${p.plan_revision || 1}] ${p.title || '未命名方案'} · ${planStatusLabels[p.status] || p.status}`,
              }))}
              value={selectedPlanId}
              onValueChange={(value) => {
                setError('')
                setSuccess('')
                setSelectedPlanId(value)
              }}
            />
          </div>
        )}
      </section>

      {error && <p className="fp-pl-error" role="alert">{error}</p>}
      {success && <p className="fp-pl-success" role="status">{success}</p>}

      {plansList.length === 0 && !showCreateForm && (
        <section className="glass-card fp-pl-empty">
          <h3>还没有并行方案</h3>
          <p>
            当需求可以拆成多个互不重叠的子任务时，并行开发能让多个工作流同时推进；
            每一步都可以先审核方案，再批准执行。
          </p>
          <ol className="fp-pl-empty-steps">
            <li>填写需求目标与验收标准，选择规划工具和默认执行器。</li>
            <li>生成方案后检查工作流拆分、文件范围与依赖关系，按需编辑。</li>
            <li>批准并启动执行，完成后汇总到独立集成区。</li>
            <li>核对集成差异与验收结果后，确认交付到目标分支。</li>
          </ol>
          {loading && <p className="fp-pl-subtle">正在加载已有方案…</p>}
          <div className="fp-pl-actions">
            <Button
              variant="filled"
              size="md"
              onClick={() => {
                setError('')
                setSuccess('')
                setShowCreateForm(true)
              }}
              disabled={!isParallelEnabled}
            >
              新建并行需求
            </Button>
          </div>
        </section>
      )}

      <JellyCollapse open={showCreateForm}>
        <section className="glass-card fp-pl-create">
          <div className="fp-pl-section-head">
            <h3>新建并行需求</h3>
            <Button
              size="sm"
              type="button"
              onClick={() => setShowCreateForm(false)}
              disabled={creating}
            >
              收起
            </Button>
          </div>
          <form onSubmit={handleCreatePlan}>
            <div className="fp-pl-field">
              <label className="fp-pl-label" htmlFor="fp-pl-goal">需求目标</label>
              <textarea
                id="fp-pl-goal"
                aria-label="需求目标"
                rows={3}
                value={formGoal}
                onChange={(e) => setFormGoal(e.target.value)}
                placeholder="例如：分别更新 alpha 与 beta 模块"
                required
              />
            </div>
            <div className="fp-pl-field">
              <label className="fp-pl-label" htmlFor="fp-pl-acceptance">验收标准</label>
              <textarea
                id="fp-pl-acceptance"
                aria-label="验收标准"
                rows={2}
                value={formAcceptance}
                onChange={(e) => setFormAcceptance(e.target.value)}
                placeholder="例如：模块测试通过且原有导出保持不变"
              />
            </div>
            <div className="fp-pl-form-grid">
              <div className="fp-pl-field">
                <label className="fp-pl-label" htmlFor="fp-pl-target">目标分支</label>
                <input
                  id="fp-pl-target"
                  aria-label="目标分支"
                  type="text"
                  value={formTargetBranch}
                  onChange={(e) => setFormTargetBranch(e.target.value)}
                  placeholder="留空将自动生成分支名"
                />
              </div>
              <div className="fp-pl-field">
                <label className="fp-pl-label">规划工具</label>
                <Choice
                  aria-label="规划工具"
                  items={planningToolItems}
                  value={formPlanningTool}
                  onValueChange={setFormPlanningTool}
                  disabled={!isParallelEnabled}
                />
              </div>
              <div className="fp-pl-field">
                <label className="fp-pl-label">默认执行器</label>
                <Choice
                  aria-label="默认执行器"
                  items={executorItems}
                  value={formDefaultExecutor}
                  onValueChange={setFormDefaultExecutor}
                  disabled={!isParallelEnabled}
                />
              </div>
              <div className="fp-pl-field">
                <label className="fp-pl-label">返工轮次上限</label>
                <Choice
                  aria-label="返工轮次上限"
                  items={maxReworkItems}
                  value={formMaxRework}
                  onValueChange={setFormMaxRework}
                  disabled={!isParallelEnabled}
                />
              </div>
              <div className="fp-pl-field">
                <label className="fp-pl-label">最大并行数</label>
                <Choice
                  aria-label="最大并行数"
                  items={maxParallelItems}
                  value={formMaxParallel}
                  onValueChange={setFormMaxParallel}
                  disabled={!isParallelEnabled}
                />
              </div>
            </div>
            <div className="fp-pl-actions">
              <Button
                variant="filled"
                size="md"
                type="submit"
                disabled={creating || !isParallelEnabled || !formGoal.trim()}
              >
                {creating ? '生成中…' : '生成并行方案'}
              </Button>
              <Button
                size="md"
                type="button"
                onClick={() => setShowCreateForm(false)}
                disabled={creating}
              >
                取消
              </Button>
            </div>
          </form>
        </section>
      </JellyCollapse>

      {selectedPlanId && !planDetail && (
        <p className="fp-pl-subtle">正在加载方案详情…</p>
      )}

      {selectedPlanId && planDetail && plan && (
        <>
          {recommendSingle && (
            <div className="fp-pl-recommend" role="status">
              <div>
                <strong>建议改用单人修改</strong>
                <p>{plan?.data?.single_agent_reason || '当前需求较直接，单人修改路径更简洁。'}</p>
              </div>
              {onSwitchSingle && (
                <Button
                  variant="filled"
                  size="sm"
                  onClick={() => onSwitchSingle({
                    goal: plan.goal || '',
                    acceptance: plan.acceptance || '',
                  })}
                >
                  改用单人修改
                </Button>
              )}
            </div>
          )}

          <section className="glass-card fp-pl-card fp-pl-overview">
            <div className="fp-pl-section-head">
              <div>
                <h3>{plan.title || '并行方案'}</h3>
                <p className="fp-pl-subtitle">{plan.goal}</p>
              </div>
              <span className="fp-pl-badge" data-tone={planStatusTones[plan.status] || 'info'}>
                {planStatusLabels[plan.status] || plan.status || '未知状态'}
              </span>
            </div>

            <div className="fp-pl-meta">
              <div>
                <span className="fp-pl-meta-label">修订号</span>
                <span className="fp-pl-meta-value">第 {plan.plan_revision || 1} 版</span>
              </div>
              <div>
                <span className="fp-pl-meta-label">基准提交</span>
                <span className="fp-pl-meta-value">
                  <code className="fp-pl-mono">{plan.base_commit ? plan.base_commit.slice(0, 8) : '暂无'}</code>
                </span>
              </div>
              <div>
                <span className="fp-pl-meta-label">目标分支</span>
                <span className="fp-pl-meta-value">{plan.target_branch || '自动生成'}</span>
              </div>
              <div>
                <span className="fp-pl-meta-label">并发上限</span>
                <span className="fp-pl-meta-value">{plan.max_parallel || 1} 个</span>
              </div>
              <div>
                <span className="fp-pl-meta-label">返工上限</span>
                <span className="fp-pl-meta-value">{plan.max_rework_rounds || 0} 轮</span>
              </div>
            </div>

            {plan.acceptance && (
              <p className="fp-pl-subtle">验收标准：{plan.acceptance}</p>
            )}
            {plan.error && (
              <p className="fp-pl-error" role="alert">{redact(plan.error)}</p>
            )}
            {warnings.length > 0 && (
              <div className="fp-pl-warnings">
                <strong>规划提示</strong>
                <ul>
                  {warnings.map((warning, index) => (
                    <li key={index}>{redact(warning)}</li>
                  ))}
                </ul>
              </div>
            )}

            <details className="fp-pl-edit">
              <summary>编辑方案与工作流</summary>
              <form onSubmit={handleSavePlan}>
                <div className="fp-pl-field">
                  <label className="fp-pl-label" htmlFor="fp-pl-edit-goal">方案目标</label>
                  <textarea
                    id="fp-pl-edit-goal"
                    aria-label="方案目标"
                    rows={2}
                    value={editGoal}
                    onChange={(e) => setEditGoal(e.target.value)}
                  />
                </div>
                <div className="fp-pl-field">
                  <label className="fp-pl-label" htmlFor="fp-pl-edit-acceptance">方案验收标准</label>
                  <textarea
                    id="fp-pl-edit-acceptance"
                    aria-label="方案验收标准"
                    rows={2}
                    value={editAcceptance}
                    onChange={(e) => setEditAcceptance(e.target.value)}
                  />
                </div>
                <div className="fp-pl-form-grid">
                  <div className="fp-pl-field">
                    <label className="fp-pl-label" htmlFor="fp-pl-edit-interface">接口约定</label>
                    <textarea
                      id="fp-pl-edit-interface"
                      aria-label="接口约定"
                      rows={2}
                      value={editInterfaceContract}
                      onChange={(e) => setEditInterfaceContract(e.target.value)}
                    />
                  </div>
                  <div className="fp-pl-field">
                    <label className="fp-pl-label" htmlFor="fp-pl-edit-serial">串行说明</label>
                    <textarea
                      id="fp-pl-edit-serial"
                      aria-label="串行说明"
                      rows={2}
                      value={editSerialNotes}
                      onChange={(e) => setEditSerialNotes(e.target.value)}
                    />
                  </div>
                </div>

                {workstreamsDraft.map((ws, index) => (
                  <div className="fp-pl-draft-item" key={ws.id || ws.key || ws.ws_key || index}>
                    <div className="fp-pl-draft-head">
                      <strong>{ws.key || ws.ws_key || `工作流 ${index + 1}`}</strong>
                      <Button
                        size="sm"
                        type="button"
                        disabled={!isParallelEnabled}
                        onClick={() => {
                          setWorkstreamsDraft((prev) => prev.filter((_, i) => i !== index))
                        }}
                      >
                        移除工作流
                      </Button>
                    </div>
                    <div className="fp-pl-form-grid">
                      <div className="fp-pl-field">
                        <label className="fp-pl-label">工作流名称</label>
                        <input
                          aria-label={`工作流 ${index + 1} 名称`}
                          type="text"
                          value={ws.name || ''}
                          onChange={(e) => updateDraft(index, { name: e.target.value })}
                        />
                      </div>
                      <div className="fp-pl-field">
                        <label className="fp-pl-label">执行器</label>
                        <Choice
                          aria-label={`工作流 ${index + 1} 执行器`}
                          items={executorItems}
                          value={ws.executor || 'codex'}
                          onValueChange={(value) => updateDraft(index, { executor: value })}
                          disabled={!isParallelEnabled}
                        />
                      </div>
                      <div className="fp-pl-field">
                        <label className="fp-pl-label">执行模式</label>
                        <Choice
                          aria-label={`工作流 ${index + 1} 执行模式`}
                          items={modeItems}
                          value={ws.mode || 'parallel'}
                          onValueChange={(value) => updateDraft(index, { mode: value })}
                          disabled={!isParallelEnabled}
                        />
                      </div>
                    </div>
                    <div className="fp-pl-field">
                      <label className="fp-pl-label">工作流目标</label>
                      <textarea
                        aria-label={`工作流 ${index + 1} 目标`}
                        rows={2}
                        value={ws.goal || ''}
                        onChange={(e) => updateDraft(index, { goal: e.target.value })}
                      />
                    </div>
                    <div className="fp-pl-form-grid">
                      <div className="fp-pl-field">
                        <label className="fp-pl-label">范围文件</label>
                        <input
                          aria-label={`工作流 ${index + 1} 范围文件`}
                          type="text"
                          value={ws.scope_files_text ?? (ws.scope_files || []).join(', ')}
                          placeholder="用逗号分隔，例如 alpha.js, beta.js"
                          onChange={(e) => updateDraft(index, {
                            scope_files_text: e.target.value,
                            scope_files: e.target.value.split(',').map((item) => item.trim()).filter(Boolean),
                          })}
                        />
                      </div>
                      <div className="fp-pl-field">
                        <label className="fp-pl-label">依赖工作流</label>
                        <input
                          aria-label={`工作流 ${index + 1} 依赖工作流`}
                          type="text"
                          value={ws.depends_on_text ?? (ws.depends_on || []).join(', ')}
                          placeholder="填写上游工作流 key，用逗号分隔"
                          onChange={(e) => updateDraft(index, {
                            depends_on_text: e.target.value,
                            depends_on: e.target.value.split(',').map((item) => item.trim()).filter(Boolean),
                          })}
                        />
                      </div>
                    </div>
                    <div className="fp-pl-field">
                      <label className="fp-pl-label">接口说明</label>
                      <input
                        aria-label={`工作流 ${index + 1} 接口说明`}
                        type="text"
                        value={ws.interface_notes || ''}
                        onChange={(e) => updateDraft(index, { interface_notes: e.target.value })}
                      />
                    </div>
                  </div>
                ))}

                <div className="fp-pl-actions">
                  <Button
                    size="sm"
                    type="button"
                    disabled={!isParallelEnabled}
                    onClick={() => {
                      const key = `ws_${Date.now()}`
                      setWorkstreamsDraft((prev) => [...prev, {
                        key,
                        ws_key: key,
                        name: '新工作流',
                        goal: '',
                        scope_files: [],
                        scope_files_text: '',
                        interface_notes: '',
                        depends_on: [],
                        depends_on_text: '',
                        mode: 'parallel',
                        executor: 'codex',
                      }])
                    }}
                  >
                    添加工作流
                  </Button>
                  <Button
                    variant="filled"
                    size="sm"
                    type="submit"
                    disabled={savingPlan || !isParallelEnabled}
                  >
                    {savingPlan ? '保存中…' : '保存方案修订'}
                  </Button>
                </div>
              </form>
            </details>
          </section>

          {!isDeliveredOrAbandoned && (
            <section className="glass-card fp-pl-card">
              <div className="fp-pl-section-head">
                <h3>审批与启动</h3>
                {isApproved && (
                  <span className="fp-pl-badge" data-tone="ok">已批准</span>
                )}
              </div>
              {isApproved && (
                <p className="fp-pl-status">当前修订已批准，可启动执行。</p>
              )}
              <div className="fp-pl-checks">
                <label className="fp-pl-check">
                  <input
                    type="checkbox"
                    checked={confirmChecked}
                    onChange={(e) => setConfirmChecked(e.target.checked)}
                  />
                  <span>我已核对方案、工作流范围与接口约定，确认无误</span>
                </label>
                {hasExternalExecutors && (
                  <label className="fp-pl-check">
                    <input
                      type="checkbox"
                      checked={confirmExternal}
                      onChange={(e) => setConfirmExternal(e.target.checked)}
                    />
                    <span>允许将必要内容发送给外部执行器处理</span>
                  </label>
                )}
              </div>
              <div className="fp-pl-actions">
                <Button
                  variant="filled"
                  size="sm"
                  onClick={handleApprove}
                  disabled={
                    approving
                    || !confirmChecked
                    || !isParallelEnabled
                    || !plan.approval_digest
                    || (hasExternalExecutors && !confirmExternal)
                  }
                >
                  {approving ? '批准中…' : '批准方案'}
                </Button>
                <Button
                  variant="filled"
                  size="sm"
                  onClick={handleStart}
                  disabled={
                    starting
                    || !isParallelEnabled
                    || !isApproved
                    || ['running', 'accepted', 'partial_accepted', 'abandoned', 'paused_limit'].includes(plan.status)
                  }
                >
                  {starting ? '启动中…' : '启动执行'}
                </Button>
              </div>
            </section>
          )}

          <section className="glass-card fp-pl-card">
            <div className="fp-pl-section-head">
              <h3>工作流看板</h3>
              <span className="fp-pl-subtle">共 {workstreams.length} 个工作流</span>
            </div>
            {workstreams.length === 0 ? (
              <p className="fp-pl-subtle">暂无工作流。</p>
            ) : (
              <div className="fp-ws-grid">
                {workstreams.map((ws) => (
                  <article key={ws.id || ws.ws_key} className="fp-ws-card">
                    <div className="fp-pl-ws-head">
                      <strong>{ws.name || ws.ws_key}</strong>
                      <span className="fp-pl-badge" data-tone={wsStatusTones[ws.status] || 'info'}>
                        {wsStatusLabels[ws.status] || ws.status || '未知状态'}
                      </span>
                    </div>
                    <div className="fp-pl-ws-meta">
                      <div className="fp-pl-kv">
                        <span>标识</span>
                        <code className="fp-pl-mono">{ws.ws_key}</code>
                      </div>
                      <div className="fp-pl-kv">
                        <span>执行器与模式</span>
                        <span>
                          {executorLabels[ws.executor] || ws.executor || '默认'}
                          {' · '}
                          {modeLabels[ws.mode] || ws.mode || '并行'}
                        </span>
                      </div>
                      <div className="fp-pl-kv">
                        <span>依赖</span>
                        <span>
                          {Array.isArray(ws.depends_on) && ws.depends_on.length
                            ? ws.depends_on.join('、')
                            : '无'}
                        </span>
                      </div>
                      <div className="fp-pl-kv">
                        <span>范围文件</span>
                        <span>
                          {Array.isArray(ws.scope_files) && ws.scope_files.length
                            ? ws.scope_files.join('、')
                            : '全量'}
                        </span>
                      </div>
                      <div className="fp-pl-kv">
                        <span>候选提交</span>
                        <code className="fp-pl-mono">
                          {ws.candidate_commit ? ws.candidate_commit.slice(0, 8) : '暂无'}
                        </code>
                      </div>
                      <div className="fp-pl-kv">
                        <span>执行记录</span>
                        <span>尝试 {ws.attempt || 0} 次 · 返工 {ws.rework_count || 0} 次</span>
                      </div>
                      {ws.exclude_reason && (
                        <div className="fp-pl-kv">
                          <span>排除原因</span>
                          <span>{redact(ws.exclude_reason)}</span>
                        </div>
                      )}
                      {ws.error && (
                        <p className="fp-pl-error" role="alert">{redact(ws.error)}</p>
                      )}
                    </div>
                    <div className="fp-pl-ws-actions">
                      <Button
                        variant={ws.included ? 'glass' : 'filled'}
                        size="sm"
                        disabled={!isParallelEnabled}
                        onClick={() => handleToggleWorkstream(ws)}
                      >
                        {ws.included ? '排除工作流' : '纳入工作流'}
                      </Button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>

          <section className="glass-card fp-pl-card">
            <div className="fp-pl-section-head">
              <h3>独立集成与验证</h3>
              {latestIntegration && (
                <span className="fp-pl-subtle">
                  第 {latestIntegration.round || 1} 轮 · {latestIntegration.status === 'conflict'
                    ? '存在冲突'
                    : latestIntegration.status === 'succeeded'
                      ? '集成成功'
                      : (latestIntegration.status || '待集成')}
                </span>
              )}
            </div>
            <div className="fp-pl-actions">
              <Button
                variant="filled"
                size="sm"
                onClick={handleIntegrate}
                disabled={integrating || !isParallelEnabled}
              >
                {integrating ? '集成中…' : '汇总到独立集成区'}
              </Button>
            </div>

            {latestIntegration && latestIntegration.status === 'conflict' && (
              <div className="fp-conflict-box" role="alert">
                <h4>检测到集成冲突，未静默覆盖任何代码</h4>
                {latestIntegration.diagnosis?.status && (
                  <p className="fp-pl-subtle">
                    诊断状态：{latestIntegration.diagnosis.status === 'conflict' ? '存在冲突' : latestIntegration.diagnosis.status}
                  </p>
                )}
                <div className="fp-pl-conflicts">
                  {(Array.isArray(latestIntegration.conflicts) ? latestIntegration.conflicts : []).map((conflict, index) => {
                    const matched = workstreams.find(
                      (ws) => ws.id === conflict.workstream_id || ws.ws_key === conflict.ws_key,
                    )
                    const source = conflict.ws_key || matched?.ws_key || conflict.workstream_id || '未知工作流'
                    return (
                      <div className="fp-pl-conflict-item" key={index}>
                        <div className="fp-pl-kv">
                          <span>来源工作流</span>
                          <span>{source}</span>
                        </div>
                        <div className="fp-pl-kv">
                          <span>冲突文件</span>
                          <code className="fp-pl-mono">{conflict.file || conflict.path || '未知文件'}</code>
                        </div>
                        {conflict.message && (
                          <p className="fp-pl-subtle">{redact(conflict.message)}</p>
                        )}
                      </div>
                    )
                  })}
                  {(!Array.isArray(latestIntegration.conflicts) || latestIntegration.conflicts.length === 0) && (
                    <p className="fp-pl-subtle">存在未列明细节的集成冲突，请查看审计记录。</p>
                  )}
                </div>
              </div>
            )}

            {plan.integration_change_id && (
              <div className="fp-pl-inline">
                <span>
                  集成候选：
                  <code className="fp-pl-mono">{plan.integration_change_id.slice(0, 12)}</code>
                </span>
                <Button
                  variant="filled"
                  size="sm"
                  onClick={() => onOpenChange?.(plan.integration_change_id)}
                >
                  查看集成差异与验收
                </Button>
              </div>
            )}
          </section>

          <section className="glass-card fp-pl-card">
            <div className="fp-pl-section-head">
              <h3>定向返工</h3>
              <span className="fp-pl-subtle">
                返工进度 {plan.rework_round || 0} / {plan.max_rework_rounds || 0}
              </span>
            </div>
            {plan.status === 'paused_limit' && (
              <div className="fp-limit-banner" role="alert">
                <strong>已达返工或时长上限，执行已暂停。</strong>
                <span>{redact(plan.error || '请人工核对后决定是否继续。')}</span>
              </div>
            )}
            <details className="fp-pl-edit">
              <summary>发起定向返工</summary>
              <form onSubmit={handleRework}>
                <div className="fp-pl-form-grid">
                  <div className="fp-pl-field">
                    <label className="fp-pl-label">归因工作流</label>
                    <Choice
                      aria-label="归因工作流"
                      items={[
                        { value: '', label: '尚待诊断，不指定工作流' },
                        ...workstreams.map((ws) => ({
                          value: ws.id,
                          label: `${ws.ws_key} · ${ws.name || '工作流'}`,
                        })),
                      ]}
                      value={reworkWsId}
                      onValueChange={setReworkWsId}
                      disabled={!isParallelEnabled}
                    />
                  </div>
                  <div className="fp-pl-field">
                    <label className="fp-pl-label">来源类型</label>
                    <Choice
                      aria-label="来源类型"
                      items={sourceTypeItems}
                      value={reworkSourceType}
                      onValueChange={setReworkSourceType}
                      disabled={!isParallelEnabled}
                    />
                  </div>
                </div>
                <div className="fp-pl-field">
                  <label className="fp-pl-label" htmlFor="fp-pl-rework-reason">返工原因</label>
                  <textarea
                    id="fp-pl-rework-reason"
                    aria-label="返工原因"
                    rows={2}
                    value={reworkReason}
                    onChange={(e) => setReworkReason(e.target.value)}
                    placeholder="说明测试失败点、审查意见或集成冲突原因"
                    required
                  />
                </div>
                <div className="fp-pl-field">
                  <label className="fp-pl-label" htmlFor="fp-pl-rework-condition">重验条件</label>
                  <input
                    id="fp-pl-rework-condition"
                    aria-label="重验条件"
                    type="text"
                    value={reworkCondition}
                    onChange={(e) => setReworkCondition(e.target.value)}
                    placeholder="例如：相关测试全部通过且集成无冲突"
                  />
                </div>
                <div className="fp-pl-actions">
                  <Button
                    variant="filled"
                    size="sm"
                    type="submit"
                    disabled={reworking || !isParallelEnabled || !reworkReason.trim()}
                  >
                    {reworking ? '发起中…' : '发起定向返工'}
                  </Button>
                </div>
              </form>
            </details>
          </section>

          <section className="glass-card fp-pl-card">
            <div className="fp-pl-section-head">
              <h3>交付与清理</h3>
            </div>

            {!isDeliveredOrAbandoned && (
              <form onSubmit={handleAccept}>
                <div className="fp-pl-form-grid">
                  <div className="fp-pl-field">
                    <label className="fp-pl-label">交付模式</label>
                    <Choice
                      aria-label="交付模式"
                      items={acceptModeItems}
                      value={acceptMode}
                      onValueChange={setAcceptMode}
                      disabled={!isParallelEnabled}
                    />
                  </div>
                </div>
                <label className="fp-pl-check">
                  <input
                    type="checkbox"
                    checked={acceptConfirm}
                    onChange={(e) => setAcceptConfirm(e.target.checked)}
                  />
                  <span>我确认已核对集成验证结果，并同意交付到目标分支</span>
                </label>
                <div className="fp-pl-actions">
                  <Button
                    variant="filled"
                    size="sm"
                    type="submit"
                    disabled={accepting || !acceptConfirm || !isParallelEnabled || !plan.integration_change_id}
                  >
                    {accepting ? '交付中…' : '确认交付'}
                  </Button>
                </div>
              </form>
            )}

            {['accepted', 'partial_accepted'].includes(plan.status) && delivery && (
              <div className="fp-pl-delivery">
                <h4>交付结果</h4>
                <div className="fp-pl-kv">
                  <span>目标分支</span>
                  <code className="fp-pl-mono">{delivery.target_branch || plan.target_branch}</code>
                </div>
                <div className="fp-pl-kv">
                  <span>交付后引用</span>
                  <code className="fp-pl-mono">{delivery.after_ref || '暂无'}</code>
                </div>
                <div className="fp-pl-kv">
                  <span>本地恢复命令</span>
                  <code className="fp-pl-mono">{delivery.recovery_hint || '暂无'}</code>
                </div>
              </div>
            )}

            {plan.status === 'abandoned' && (
              <p className="fp-pl-subtle">方案已放弃，受管工作区已清理。</p>
            )}

            {plan.status !== 'abandoned' && (
              <details className="fp-pl-danger">
                <summary>放弃并清理</summary>
                <label className="fp-pl-check">
                  <input
                    type="checkbox"
                    checked={abandonConfirm}
                    onChange={(e) => setAbandonConfirm(e.target.checked)}
                  />
                  <span>我确认放弃该方案，并清理全部受管工作区（不可逆，原工作目录不受影响）</span>
                </label>
                <div className="fp-pl-actions">
                  <Button
                    size="sm"
                    onClick={handleAbandon}
                    disabled={abandoning || !abandonConfirm || !isParallelEnabled}
                  >
                    {abandoning ? '清理中…' : '放弃并清理'}
                  </Button>
                </div>
              </details>
            )}
          </section>

          <details className="glass-card fp-pl-card fp-pl-events">
            <summary>审计记录（{events.length} 条）</summary>
            {events.length === 0 ? (
              <p className="fp-pl-subtle">暂无审计事件。</p>
            ) : (
              <div className="fp-pl-event-list">
                {events.map((ev, index) => (
                  <div className="fp-pl-event" key={ev.seq ?? index}>
                    <div className="fp-pl-event-head">
                      <span>{ev.event_type || '事件'}</span>
                      <span>{formatTime(ev.created)}</span>
                    </div>
                    <div>{ev.summary || '无摘要'}</div>
                    {ev.detail && (
                      <p className="fp-pl-subtle">{redact(ev.detail)}</p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </details>
        </>
      )}
    </div>
  )
}
