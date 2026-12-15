import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createGlisse } from '/vendor/glisse.js'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createControls } from '/controls.js'

const glass = createGlisse(React, runtime, dom)
const { Button } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)

const statusLabels = {
  draft: '草稿',
  paused_policy: '策略暂停',
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  interrupted: '已中断',
}

const statusTones = {
  draft: 'muted',
  paused_policy: 'warn',
  running: 'info',
  completed: 'ok',
  failed: 'danger',
  interrupted: 'warn',
}

const executorItems = [
  { value: 'codex', label: '本机 Codex' },
  { value: 'claude', label: 'Claude Code' },
  { value: 'aliyun', label: '阿里云 API' },
  { value: 'offline', label: '离线脚本' },
]

const fallbackModeItems = [
  { value: 'strict', label: '严格报错 (Strict)' },
  { value: 'fallback_offline', label: '降级至离线脚本' },
  { value: 'warn_only', label: '仅警告并继续' },
]

const concurrencyItems = [
  { value: '1', label: '1 个并发' },
  { value: '2', label: '2 个并发' },
  { value: '3', label: '3 个并发' },
  { value: '4', label: '4 个并发' },
]

const reworkRoundsItems = [
  { value: '1', label: '1 轮' },
  { value: '2', label: '2 轮' },
  { value: '3', label: '3 轮' },
  { value: '4', label: '4 轮' },
  { value: '5', label: '5 轮' },
]

export function Templates({ token, call, repo, onOpenParallel, onOpenChange, onOpenTask }) {
  const [enabled, setEnabled] = useState(true)
  const [templates, setTemplates] = useState([])
  const [selectedKey, setSelectedKey] = useState('')
  const [templateDetail, setTemplateDetail] = useState(null)
  const [exportJson, setExportJson] = useState('')
  const [importInput, setImportInput] = useState('')
  const [importResult, setImportResult] = useState('')

  const [policyData, setPolicyData] = useState(null)
  const [policySaving, setPolicySaving] = useState(false)
  const [policyForm, setPolicyForm] = useState({
    allowed_executors: ['codex', 'claude', 'aliyun', 'offline'],
    role_bindings: { planner: 'codex', developer: 'codex', reviewer: 'codex', verifier: 'codex' },
    max_concurrency: 2,
    max_rework_rounds: 2,
    allow_external: true,
    forbid_upgrade: false,
    require_verified_model: true,
    fallback_mode: 'strict',
    project_params: { test_command: '' },
  })

  const [goal, setGoal] = useState('')
  const [acceptance, setAcceptance] = useState('')
  const [previewing, setPreviewing] = useState(false)
  const [activeRun, setActiveRun] = useState(null)
  const [runtimeGraph, setRuntimeGraph] = useState(null)
  const [runs, setRuns] = useState([])
  const [selectedRunId, setSelectedRunId] = useState('')

  const [confirmChecked, setConfirmChecked] = useState(false)
  const [allowExternal, setAllowExternal] = useState(true)
  const [starting, setStarting] = useState(false)
  const [retryings, setRetryings] = useState(false)

  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')

  const mountedRef = useRef(true)
  const repoId = repo?.id || repo || ''

  const loadTemplates = useCallback(async () => {
    if (!repoId) return
    setLoading(true)
    setError('')
    try {
      const res = await call('/templates', token)
      if (!mountedRef.current) return
      setEnabled(res?.enabled !== false)
      const list = Array.isArray(res?.templates) ? res.templates : []
      setTemplates(list)
      if (!selectedKey && list.length > 0) {
        setSelectedKey(list[0].template_key || '')
      }
    } catch (e) {
      if (mountedRef.current) {
        setError(e.message || '加载模板列表失败')
      }
    } finally {
      if (mountedRef.current) setLoading(false)
    }
  }, [repoId, token, call, selectedKey])

  const loadPolicy = useCallback(async () => {
    if (!repoId) return
    try {
      const res = await call(`/repositories/${encodeURIComponent(repoId)}/policy`, token)
      if (!mountedRef.current || !res) return
      setPolicyData(res)
      if (res.policy_override) {
        setPolicyForm({
          allowed_executors: Array.isArray(res.policy_override.allowed_executors)
            ? res.policy_override.allowed_executors
            : ['codex', 'claude', 'aliyun', 'offline'],
          role_bindings: res.policy_override.role_bindings || { planner: 'codex', developer: 'codex', reviewer: 'codex', verifier: 'codex' },
          max_concurrency: Number(res.policy_override.max_concurrency) || 2,
          max_rework_rounds: Number(res.policy_override.max_rework_rounds) || 2,
          allow_external: res.policy_override.allow_external !== false,
          forbid_upgrade: Boolean(res.policy_override.forbid_upgrade),
          require_verified_model: res.policy_override.require_verified_model !== false,
          fallback_mode: res.policy_override.fallback_mode || 'strict',
          project_params: res.project_params || { test_command: '' },
        })
      } else if (res.project_params) {
        setPolicyForm((prev) => ({
          ...prev,
          project_params: res.project_params,
        }))
      }
    } catch (e) {
      // ignore policy load error gracefully
    }
  }, [repoId, token, call])

  const loadRuns = useCallback(async () => {
    if (!repoId) return
    try {
      const res = await call(`/workflows?repository_id=${encodeURIComponent(repoId)}`, token)
      if (!mountedRef.current) return
      if (res?.runs) {
        setRuns(Array.isArray(res.runs) ? res.runs : [])
      }
    } catch (e) {
      // ignore
    }
  }, [repoId, token, call])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    if (repoId) {
      loadTemplates()
      loadPolicy()
      loadRuns()
    }
  }, [repoId, loadTemplates, loadPolicy, loadRuns])

  useEffect(() => {
    if (!selectedKey) {
      setTemplateDetail(null)
      setExportJson('')
      return
    }
    let active = true
    call(`/templates/${encodeURIComponent(selectedKey)}`, token)
      .then((res) => {
        if (!active || !mountedRef.current) return
        setTemplateDetail(res)
      })
      .catch(() => {})

    call(`/templates/${encodeURIComponent(selectedKey)}/export`, token)
      .then((res) => {
        if (!active || !mountedRef.current) return
        setExportJson(JSON.stringify(res, null, 2))
      })
      .catch(() => {})

    return () => {
      active = false
    }
  }, [selectedKey, token, call])

  async function handleSavePolicy(e) {
    e.preventDefault()
    if (!repoId) return
    setPolicySaving(true)
    setError('')
    setSuccess('')
    try {
      await call(`/repositories/${encodeURIComponent(repoId)}/policy`, token, {
        method: 'PUT',
        body: JSON.stringify(policyForm),
      })
      if (!mountedRef.current) return
      setSuccess('项目策略已成功保存')
      await loadPolicy()
    } catch (e) {
      if (mountedRef.current) {
        setError(e.message || '保存项目策略失败')
      }
    } finally {
      if (mountedRef.current) setPolicySaving(false)
    }
  }

  async function handleImportJson(e) {
    e.preventDefault()
    if (!importInput.trim()) return
    setError('')
    setImportResult('')
    try {
      let parsed = JSON.parse(importInput)
      const res = await call('/templates/import', token, {
        method: 'POST',
        body: JSON.stringify(parsed),
      })
      if (!mountedRef.current) return
      setImportResult(`导入成功: ${res?.template_key || '模板已更新'}`)
      setImportInput('')
      await loadTemplates()
    } catch (e) {
      if (mountedRef.current) {
        setError(e.message || '导入模板失败 (JSON解析或后端拦截)')
      }
    }
  }

  async function handlePreviewWorkflow(e) {
    e.preventDefault()
    if (!repoId) return
    setPreviewing(true)
    setError('')
    setSuccess('')
    try {
      const res = await call('/workflows/preview', token, {
        method: 'POST',
        body: JSON.stringify({
          repository_id: String(repoId),
          template_key: selectedKey || '',
          goal: goal.trim(),
          acceptance: acceptance.trim(),
        }),
      })
      if (!mountedRef.current) return
      setActiveRun(res?.run || null)
      setRuntimeGraph(res?.runtime_graph || null)
      setSuccess('已成功预览工作流策略与方案')
      await loadRuns()
    } catch (e) {
      if (mountedRef.current) {
        setError(e.message || '预览工作流失败')
      }
    } finally {
      if (mountedRef.current) setPreviewing(false)
    }
  }

  async function handleStartWorkflow() {
    if (!activeRun?.id) return
    if (!confirmChecked) {
      setError('请先勾选确认框以核对生效策略与执行范围')
      return
    }
    setStarting(true)
    setError('')
    setSuccess('')
    try {
      const res = await call(`/workflows/${encodeURIComponent(activeRun.id)}/start`, token, {
        method: 'POST',
        body: JSON.stringify({
          confirmed: true,
          approval_digest: activeRun.approval_digest,
          allow_external: Boolean(allowExternal),
          request_id: crypto.randomUUID(),
        }),
      })
      if (!mountedRef.current) return
      setActiveRun(res?.run || null)
      setRuntimeGraph(res?.runtime_graph || null)
      setSuccess('工作流已成功启动运行')
      await loadRuns()
    } catch (e) {
      if (mountedRef.current) {
        setError(e.message || '启动工作流失败')
      }
    } finally {
      if (mountedRef.current) setStarting(false)
    }
  }

  async function handleRetryWorkflow() {
    if (!activeRun?.id) return
    setRetryings(true)
    setError('')
    setSuccess('')
    try {
      const res = await call(`/workflows/${encodeURIComponent(activeRun.id)}/retry`, token, {
        method: 'POST',
        body: JSON.stringify({
          confirmed: true,
          request_id: crypto.randomUUID(),
        }),
      })
      if (!mountedRef.current) return
      setActiveRun(res?.run || null)
      setRuntimeGraph(res?.runtime_graph || null)
      setSuccess('工作流已按原权限成功重试')
      await loadRuns()
    } catch (e) {
      if (mountedRef.current) {
        setError(e.message || '重试工作流失败')
      }
    } finally {
      if (mountedRef.current) setRetryings(false)
    }
  }

  async function loadRunDetail(runId) {
    if (!runId) return
    setSelectedRunId(runId)
    setError('')
    try {
      const res = await call(`/workflows/${encodeURIComponent(runId)}`, token)
      if (!mountedRef.current) return
      setActiveRun(res?.run || null)
      setRuntimeGraph(res?.runtime_graph || null)
    } catch (e) {
      if (mountedRef.current) {
        setError(e.message || '加载运行详情失败')
      }
    }
  }

  const sourceLabels = {
    default: '系统默认',
    template_default: '模板默认',
    template_ver: '模板版本',
    repo_override: '项目覆盖',
    run_override: '本次指定',
    template_lock: '模板锁定',
  }
  const sourceLabel = (src) => {
    if (!src) return '系统默认'
    if (typeof src === 'string') return sourceLabels[src] || src
    if (typeof src === 'object') {
      const vals = [...new Set(Object.values(src).map((v) => sourceLabels[v] || String(v)))]
      return vals.join(' / ') || '系统默认'
    }
    return String(src)
  }
  const policySources = activeRun?.data?.policy_sources || {}
  const toolProbes = activeRun?.data?.tool_probes || {}
  const selectedTemplateObj = templates.find((t) => t.template_key === selectedKey) || null
  const latestVersion = templateDetail?.latest?.version || selectedTemplateObj?.latest_version || 1
  const runVersion = activeRun?.template_version || 1
  const isTemplateOutdated = Number(latestVersion) > Number(runVersion)

  return (
    <div className="fp-templates">
      {/* 1. 顶部标题与一键开跑区 */}
      <section className="glass-card fp-tpl-header">
        <div className="fp-tpl-bar">
          <div className="fp-tpl-bar-main">
            <h2 className="fp-tpl-title">工作流模板与策略调度</h2>
            <p className="fp-tpl-subtitle">选择内置或自定义模板，设定目标与验收要求，一键预览并执行受策略强管控的工作流。</p>
          </div>
          <div className="fp-tpl-actions">
            <Button size="sm" onClick={loadTemplates} disabled={loading || !repoId}>
              {loading ? '刷新中…' : '刷新模板'}
            </Button>
          </div>
        </div>

        {!enabled && (
          <div className="fp-tpl-degrade" role="status">
            当前服务未启用模板后端功能，部分写入操作受限。
          </div>
        )}

        {/* 模板卡片网格 */}
        <div className="fp-tpl-grid">
          {/* 自动推荐卡片 */}
          <div
            className={`fp-tpl-card ${!selectedKey ? 'active' : ''}`}
            onClick={() => setSelectedKey('')}
          >
            <div className="fp-tpl-card-top">
              <span className="fp-pl-badge" data-tone="info">智能推荐</span>
              <span className="fp-tpl-version">自动</span>
            </div>
            <h3>自动推荐模板</h3>
            <p className="fp-tpl-desc">根据您的目标与仓库特征由系统自动选择或合成最优模板。</p>
          </div>

          {templates.map((t) => {
            const isSelected = selectedKey === t.template_key
            return (
              <div
                key={t.template_key}
                className={`fp-tpl-card ${isSelected ? 'active' : ''}`}
                onClick={() => setSelectedKey(t.template_key)}
              >
                <div className="fp-tpl-card-top">
                  <span className="fp-pl-badge" data-tone={t.is_builtin ? 'ok' : 'warn'}>
                    {t.is_builtin ? '内置' : '自定义'}
                  </span>
                  <span className="fp-tpl-version">{t.latest_version || 'v1'}</span>
                </div>
                <h3>{t.name || t.template_key}</h3>
                <p className="fp-tpl-desc">{t.description || '无简短说明'}</p>
                <div className="fp-tpl-meta-foot">
                  <span>类别: {t.category || '通用'}</span>
                </div>
              </div>
            )
          })}
        </div>

        {/* 一句话目标输入与预览 */}
        <form onSubmit={handlePreviewWorkflow} className="fp-tpl-preview-form">
          <div className="fp-tpl-field">
            <label className="fp-tpl-label" htmlFor="fp-tpl-goal-input">工作流目标</label>
            <textarea
              id="fp-tpl-goal-input"
              aria-label="工作流目标"
              rows={2}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder="请输入本次工作流的目标描述，例如：为用户中心增加头像裁剪并校验测试覆盖率"
              required
            />
          </div>
          <div className="fp-tpl-field">
            <label className="fp-tpl-label" htmlFor="fp-tpl-acc-input">可选验收说明</label>
            <textarea
              id="fp-tpl-acc-input"
              aria-label="验收说明"
              rows={2}
              value={acceptance}
              onChange={(e) => setAcceptance(e.target.value)}
              placeholder="例如：需通过单元测试且无控制台报错"
            />
          </div>
          <div className="fp-tpl-form-actions">
            <Button variant="filled" size="md" type="submit" disabled={previewing || !goal.trim() || !repoId}>
              {previewing ? '正在生成方案与策略…' : '预览策略与方案'}
            </Button>
          </div>
        </form>
      </section>

      {error && <p className="fp-pl-error" role="alert">{error}</p>}
      {success && <p className="fp-pl-success" role="status">{success}</p>}

      {/* 2. 当前预览与生效策略透明面板 */}
      {activeRun && (
        <section className="glass-card fp-tpl-panel">
          <div className="fp-tpl-section-head">
            <h3>运行预览与生效策略透明面板</h3>
            <span className="fp-pl-badge" data-tone={statusTones[activeRun.status] || 'muted'}>
              {statusLabels[activeRun.status] || activeRun.status}
            </span>
          </div>

          <div className="fp-tpl-meta-row">
            <div>
              <span className="fp-pl-meta-label">模板名称</span>
              <span className="fp-pl-meta-value">{activeRun.template_key || '自动推荐'}</span>
            </div>
            <div>
              <span className="fp-pl-meta-label">冻结版本号</span>
              <span className="fp-pl-meta-value">{runVersion}</span>
            </div>
            <div>
              <span className="fp-pl-meta-label">调度模式</span>
              <span className="fp-pl-meta-value">{activeRun.dispatch_mode || '标准调度'}</span>
            </div>
          </div>

          {isTemplateOutdated && (
            <div className="fp-tpl-notice">
              提示：模板已有新版 {templateDetail?.latest_version}，本次运行保持历史快照 {runVersion} 不变。
            </div>
          )}

          {activeRun.dispatch_rationale && (
            <div className="fp-tpl-rationale">
              <strong>调度理由：</strong> {activeRun.dispatch_rationale}
            </div>
          )}

          {/* 生效策略与来源表 */}
          <h4 className="fp-tpl-subhead">生效策略与来源明细</h4>
          <div className="fp-tpl-policy-grid">
            <div className="fp-tpl-policy-item">
              <span className="fp-pl-meta-label">角色映射</span>
              <span className="fp-pl-meta-value">
                {JSON.stringify(activeRun.resolved_policy?.role_bindings || policyForm.role_bindings)}
              </span>
              <span className="fp-pl-badge" data-tone="muted">{sourceLabel(policySources.role_bindings)}</span>
            </div>
            <div className="fp-tpl-policy-item">
              <span className="fp-pl-meta-label">最大并发</span>
              <span className="fp-pl-meta-value">
                {activeRun.resolved_policy?.max_concurrency ?? policyForm.max_concurrency}
              </span>
              <span className="fp-pl-badge" data-tone="muted">{sourceLabel(policySources.max_concurrency)}</span>
            </div>
            <div className="fp-tpl-policy-item">
              <span className="fp-pl-meta-label">返工轮次</span>
              <span className="fp-pl-meta-value">
                {activeRun.resolved_policy?.max_rework_rounds ?? policyForm.max_rework_rounds}
              </span>
              <span className="fp-pl-badge" data-tone="muted">{sourceLabel(policySources.max_rework_rounds)}</span>
            </div>
            <div className="fp-tpl-policy-item">
              <span className="fp-pl-meta-label">外发与模型核验</span>
              <span className="fp-pl-meta-value">
                外发: {activeRun.resolved_policy?.allow_external ? '允许' : '禁止'} | 禁止升级: {activeRun.resolved_policy?.forbid_upgrade ? '是' : '否'} | 降级: {activeRun.resolved_policy?.fallback_mode || 'pause'}
              </span>
              <span className="fp-pl-badge" data-tone="muted">{sourceLabel(policySources.allow_external)}</span>
            </div>
          </div>

          {/* 工具探测摘要 */}
          <div className="fp-tpl-probes">
            <h4 className="fp-tpl-subhead">工具探测与额度摘要</h4>
            <div className="fp-tpl-probe-row">
              {Object.keys(toolProbes).length > 0 ? Object.entries(toolProbes).map(([k, p]) => (
                <span key={k}>
                  <strong>{k}</strong>：{p?.ready ? '就绪' : '不可用'} · 额度：{p?.quota === 'local' ? '本地' : '未知'} · 模型核验：{p?.model_verification === 'verified' ? '已核验' : '未核验'}
                </span>
              )) : (
                <span>额度状态: <code>未知</code>（未公开额度均按未知展示）</span>
              )}
            </div>
          </div>

          {/* 若 status === 'paused_policy' */}
          {activeRun.status === 'paused_policy' && (
            <div className="fp-limit-banner">
              <strong>策略检查未通过（已暂停）</strong>
              {Array.isArray(activeRun.data?.constraints_check?.violations) && activeRun.data.constraints_check.violations.length > 0 ? (
                <ul>
                  {activeRun.data.constraints_check.violations.map((v, i) => (
                    <li key={i}>{typeof v === 'string' ? v : (v?.message || v?.code || JSON.stringify(v))}</li>
                  ))}
                </ul>
              ) : (
                <p>存在违规限制或未满足的策略约束，请调整项目策略后重试。</p>
              )}
            </div>
          )}

          {/* 若 status === 'draft' */}
          {activeRun.status === 'draft' && (
            <div className="fp-tpl-start-box">
              <label className="fp-pl-check">
                <input
                  type="checkbox"
                  checked={confirmChecked}
                  onChange={(e) => setConfirmChecked(e.target.checked)}
                />
                <span>我已核对上述生效策略与执行范围，确认无误。</span>
              </label>
              <label className="fp-pl-check">
                <input
                  type="checkbox"
                  checked={allowExternal}
                  onChange={(e) => setAllowExternal(e.target.checked)}
                />
                <span>允许外发执行器（如 Claude / 阿里云 API）。</span>
              </label>
              <div className="fp-tpl-actions-right">
                <Button
                  variant="filled"
                  size="md"
                  onClick={handleStartWorkflow}
                  disabled={starting || !confirmChecked}
                >
                  {starting ? '正在启动…' : '确认并启动工作流'}
                </Button>
              </div>
            </div>
          )}

          {/* 真实事件运行图 */}
          {runtimeGraph?.nodes && (
            <div className="fp-tpl-graph-section">
              <h4 className="fp-tpl-subhead">真实事件运行图 (Runtime Graph)</h4>
              <div className="fp-tpl-graph">
                {Object.values(runtimeGraph.nodes).map((node) => (
                  <div key={node.id || node.key} className="fp-tpl-node">
                    <div className="fp-tpl-node-head">
                      <strong>{node.name || node.id}</strong>
                      <span className="fp-pl-badge" data-tone={node.status === 'completed' ? 'ok' : 'info'}>
                        {node.status || 'pending'}
                      </span>
                    </div>
                    <p>角色: {node.role || 'executor'} | 状态摘要: {node.summary || '就绪'}</p>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 交付产物区 */}
          {activeRun.data?.deliverables && (
            <div className="fp-tpl-deliverables">
              <h4 className="fp-tpl-subhead">交付产物与检查清单</h4>
              <pre>{JSON.stringify(activeRun.data.deliverables, null, 2)}</pre>
            </div>
          )}

          {/* 联动按钮 */}
          <div className="fp-tpl-links">
            {activeRun.linked_kind === 'parallel_plan' && (
              <Button size="sm" onClick={() => onOpenParallel?.()}>
                前往并行开发查看
              </Button>
            )}
            {activeRun.linked_kind === 'change' && (
              <Button size="sm" onClick={() => onOpenChange?.(activeRun.linked_id)}>
                前往代码审查/变更查看
              </Button>
            )}
            {activeRun.id && (
              <Button
                variant="filled"
                size="sm"
                onClick={handleRetryWorkflow}
                disabled={retryings}
              >
                {retryings ? '重试中…' : '按原权限重试'}
              </Button>
            )}
          </div>
        </section>
      )}

      {/* 3. 项目策略配置 (默认折叠) */}
      <details className="fp-tpl-details">
        <summary>项目策略配置 (Policy Override)</summary>
        <form onSubmit={handleSavePolicy} className="fp-tpl-detail-form">
          <div className="fp-tpl-form-grid">
            <div className="fp-tpl-field">
              <label className="fp-tpl-label">Planner 执行器</label>
              <Choice
                aria-label="Planner 执行器"
                items={executorItems}
                value={policyForm.role_bindings.planner}
                onValueChange={(val) => setPolicyForm((prev) => ({
                  ...prev,
                  role_bindings: { ...prev.role_bindings, planner: val },
                }))}
              />
            </div>
            <div className="fp-tpl-field">
              <label className="fp-tpl-label">Developer 执行器</label>
              <Choice
                aria-label="Developer 执行器"
                items={executorItems}
                value={policyForm.role_bindings.developer}
                onValueChange={(val) => setPolicyForm((prev) => ({
                  ...prev,
                  role_bindings: { ...prev.role_bindings, developer: val },
                }))}
              />
            </div>
            <div className="fp-tpl-field">
              <label className="fp-tpl-label">Reviewer 执行器</label>
              <Choice
                aria-label="Reviewer 执行器"
                items={executorItems}
                value={policyForm.role_bindings.reviewer}
                onValueChange={(val) => setPolicyForm((prev) => ({
                  ...prev,
                  role_bindings: { ...prev.role_bindings, reviewer: val },
                }))}
              />
            </div>
            <div className="fp-tpl-field">
              <label className="fp-tpl-label">Verifier 执行器</label>
              <Choice
                aria-label="Verifier 执行器"
                items={executorItems}
                value={policyForm.role_bindings.verifier}
                onValueChange={(val) => setPolicyForm((prev) => ({
                  ...prev,
                  role_bindings: { ...prev.role_bindings, verifier: val },
                }))}
              />
            </div>
          </div>

          <div className="fp-tpl-form-grid" style={{ marginTop: '12px' }}>
            <div className="fp-tpl-field">
              <label className="fp-tpl-label">最大并发数</label>
              <Choice
                aria-label="最大并发数"
                items={concurrencyItems}
                value={String(policyForm.max_concurrency)}
                onValueChange={(val) => setPolicyForm((prev) => ({ ...prev, max_concurrency: Number(val) }))}
              />
            </div>
            <div className="fp-tpl-field">
              <label className="fp-tpl-label">最大返工轮次</label>
              <Choice
                aria-label="最大返工轮次"
                items={reworkRoundsItems}
                value={String(policyForm.max_rework_rounds)}
                onValueChange={(val) => setPolicyForm((prev) => ({ ...prev, max_rework_rounds: Number(val) }))}
              />
            </div>
            <div className="fp-tpl-field">
              <label className="fp-tpl-label">降级模式</label>
              <Choice
                aria-label="降级模式"
                items={fallbackModeItems}
                value={policyForm.fallback_mode}
                onValueChange={(val) => setPolicyForm((prev) => ({ ...prev, fallback_mode: val }))}
              />
            </div>
          </div>

          <div className="fp-tpl-checks" style={{ marginTop: '12px' }}>
            <label className="fp-pl-check">
              <input
                type="checkbox"
                checked={policyForm.allow_external}
                onChange={(e) => setPolicyForm((prev) => ({ ...prev, allow_external: e.target.checked }))}
              />
              <span>允许外发调用</span>
            </label>
            <label className="fp-pl-check">
              <input
                type="checkbox"
                checked={policyForm.forbid_upgrade}
                onChange={(e) => setPolicyForm((prev) => ({ ...prev, forbid_upgrade: e.target.checked }))}
              />
              <span>禁止自动升级模型</span>
            </label>
            <label className="fp-pl-check">
              <input
                type="checkbox"
                checked={policyForm.require_verified_model}
                onChange={(e) => setPolicyForm((prev) => ({ ...prev, require_verified_model: e.target.checked }))}
              />
              <span>要求可核验模型</span>
            </label>
          </div>

          <div className="fp-tpl-field" style={{ marginTop: '12px' }}>
            <label className="fp-tpl-label" htmlFor="fp-test-cmd">项目验证命令 (test_command)</label>
            <input
              id="fp-test-cmd"
              aria-label="项目验证命令"
              type="text"
              value={policyForm.project_params?.test_command || ''}
              onChange={(e) => setPolicyForm((prev) => ({
                ...prev,
                project_params: { ...prev.project_params, test_command: e.target.value },
              }))}
              placeholder="例如：pnpm test 或 pytest"
            />
          </div>

          <div className="fp-tpl-form-actions" style={{ marginTop: '12px' }}>
            <Button variant="filled" size="sm" type="submit" disabled={policySaving}>
              {policySaving ? '保存中…' : '保存项目策略'}
            </Button>
          </div>
        </form>
      </details>

      {/* 4. 模板管理与脱敏导入导出 (默认折叠) */}
      <details className="fp-tpl-details">
        <summary>模板管理与脱敏导入导出</summary>
        <div className="fp-tpl-import-export">
          <div className="fp-tpl-field">
            <label className="fp-tpl-label">当前选中模板脱敏 JSON 导出</label>
            <textarea
              aria-label="模板脱敏JSON导出"
              rows={4}
              value={exportJson}
              readOnly
              placeholder="请先选择一个模板以查看其脱敏 JSON"
            />
          </div>
          <form onSubmit={handleImportJson} className="fp-tpl-field" style={{ marginTop: '12px' }}>
            <label className="fp-tpl-label" htmlFor="fp-tpl-import-box">粘贴 JSON 导入模板</label>
            <textarea
              id="fp-tpl-import-box"
              aria-label="粘贴JSON导入模板"
              rows={4}
              value={importInput}
              onChange={(e) => setImportInput(e.target.value)}
              placeholder="请在此粘贴要导入的模板 JSON 对象..."
            />
            {importResult && <p className="fp-pl-success">{importResult}</p>}
            <div className="fp-tpl-form-actions" style={{ marginTop: '8px' }}>
              <Button variant="filled" size="sm" type="submit" disabled={!importInput.trim()}>
                导入模板
              </Button>
            </div>
          </form>
        </div>
      </details>

      {/* 5. 历史运行记录 */}
      <section className="glass-card fp-tpl-history">
        <h3>历史运行记录</h3>
        {runs.length === 0 ? (
          <p className="fp-pl-subtle">暂无历史运行记录。</p>
        ) : (
          <div className="fp-tpl-run-list">
            {runs.map((r) => (
              <div
                key={r.id}
                className={`fp-tpl-run-item ${selectedRunId === r.id ? 'active' : ''}`}
                onClick={() => loadRunDetail(r.id)}
              >
                <div className="fp-tpl-run-top">
                  <strong>{r.template_key || '默认模板'}</strong>
                  <span className="fp-pl-badge" data-tone={statusTones[r.status] || 'muted'}>
                    {statusLabels[r.status] || r.status}
                  </span>
                </div>
                <p className="fp-tpl-run-goal">{r.goal || '无目标说明'}</p>
                <span className="fp-pl-subtle">ID: {r.id.slice(0, 8)}…</span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
