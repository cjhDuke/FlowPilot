import React, { useEffect, useRef, useState } from 'react'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createGlisse } from '/vendor/glisse.js'
import { createControls } from '/controls.js'
import { createJellyCollapse } from '/sheet-motion.js'
import { FlowWorkbench } from './flow-workbench.jsx'
import { Changes } from './changes.jsx'
import { Checklist } from './checklist.jsx'
import { Overview } from './overview.jsx'
import { Templates } from './templates.jsx'
import { Parallel } from './parallel.jsx'
import { Maintenance } from './maintenance.jsx'

const glass = createGlisse(React, runtime, dom)
const { Glass, Button, SegmentedControl } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)
const JellyCollapse = createJellyCollapse(React)

const API = '/api/workbench'
const labels = {
  draft: '草稿', running: '分析中', completed: '报告已生成',
  failed: '失败', interrupted: '已中断',
}
const examples = [
  ['这个项目是做什么的？', '请用新手能听懂的话介绍这个项目。它帮谁解决什么问题？请举一个使用例子，告诉我从哪里开始。'],
  ['怎么运行？', '请根据项目文件说明本地运行需要哪些工具、怎么启动，以及怎样确认启动成功。'],
  ['帮我排查问题', '请帮我分析下面的问题，找出相关文件并给出修复建议。遇到的问题是：'],
]

function shortName(root) {
  if (!root) return ''
  const parts = String(root).replace(/[\\/]+$/, '').split(/[\\/]/)
  return parts[parts.length - 1] || root
}

async function call(path, token, options = {}) {
  const res = await fetch(API + path, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { 'X-Workbench-Token': token } : {}),
      ...(options.headers || {}),
    },
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.detail || `请求失败（${res.status}）`)
  return data
}

function readUiSettings() {
  try {
    const raw = window.localStorage.getItem('flowpilot.uiSettings')
    if (raw) {
      const parsed = JSON.parse(raw)
      return {
        proMode: !!parsed.proMode,
        codeTool: ['codex', 'aliyun', 'hybrid'].includes(parsed.codeTool) ? parsed.codeTool : 'codex',
      }
    }
  } catch {}
  return { proMode: false, codeTool: 'codex' }
}

export function Workbench({ initialTaskId, onHome, embedded = false }) {
  const [uiSettings, setUiSettings] = useState(readUiSettings)
  const proMode = uiSettings.proMode
  const [token, setToken] = useState('')
  const [repos, setRepos] = useState([])
  const [repoId, setRepoId] = useState('')
  const [path, setPath] = useState('')
  const [showBind, setShowBind] = useState(false)
  const [showRepoDetails, setShowRepoDetails] = useState(false)
  const [tasks, setTasks] = useState([])
  const [tool, setTool] = useState(null)
  const [aliyun, setAliyun] = useState(null)
  const [selectedTool, setSelectedTool] = useState('')
  const [ranges, setRanges] = useState({})
  const [task, setTask] = useState(null)
  const [preview, setPreview] = useState(null)
  const [changeItems, setChangeItems] = useState([])
  const [openChangeId, setOpenChangeId] = useState('')

  const [mode, setMode] = useState('analyze')
  const [prefill, setPrefill] = useState(null)
  const [filePickerOpen, setFilePickerOpen] = useState(false)
  const [fileSearch, setFileSearch] = useState('')
  const [advancedOpen, setAdvancedOpen] = useState(false)

  const [goal, setGoal] = useState('')
  const goalInput = useRef(null)
  const [files, setFiles] = useState([])
  const [acceptance, setAcceptance] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [started, setStarted] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [retryTaskId, setRetryTaskId] = useState('')
  const [retrySnapshot, setRetrySnapshot] = useState(null)
  const [diag, setDiag] = useState(null)
  const expectedTaskNavigation = useRef(null)
  const draftsRef = useRef({})

  useEffect(() => {
    const sync = (next) => {
      const resolved = next ? {
        proMode: !!next.proMode,
        codeTool: ['codex', 'aliyun', 'hybrid'].includes(next.codeTool) ? next.codeTool : 'codex',
      } : readUiSettings()
      setUiSettings(resolved)
      setSelectedTool(resolved.codeTool === 'hybrid' ? 'codex_aliyun' : resolved.codeTool)
    }
    const onMsg = (e) => {
      if (e.data?.type === 'fp-ui-settings') sync(e.data.settings)
    }
    const onStorage = (e) => {
      if (!e || e.key === 'flowpilot.uiSettings') sync()
    }
    window.addEventListener('message', onMsg)
    window.addEventListener('storage', onStorage)
    return () => {
      window.removeEventListener('message', onMsg)
      window.removeEventListener('storage', onStorage)
    }
  }, [])

  useEffect(() => {
    if (!proMode && ['overview', 'parallel', 'templates', 'maintenance'].includes(mode)) {
      setMode('analyze')
    }
  }, [proMode, mode])

  async function load(t) {
    const [r, ts, changesData] = await Promise.all([
      call('/repositories', t),
      call('/tasks', t),
      call('/changes', t).catch(() => ({ items: [] })),
    ])
    setRepos(r)
    setTasks(ts)
    setChangeItems(changesData?.items || [])
    setRepoId((current) => (r.some((item) => String(item.id) === String(current)) ? current : r[0]?.id || ''))
    if (!r.length) setShowBind(true)
    setStarted(true)

    Promise.all([
      call('/tools/codex', t).catch(() => null),
      call('/tools/aliyun', t).catch(() => null),
    ]).then(([toolInfo, aliyunInfo]) => {
      if (!toolInfo || !aliyunInfo) return
      setTool(toolInfo)
      setAliyun(aliyunInfo)
      setSelectedTool((current) =>
        current || (toolInfo.ready || !aliyunInfo.ready
          ? 'codex'
          : toolInfo.launch === '可启动' ? 'codex_aliyun' : 'aliyun')
      )
    }).catch(() => {})
  }

  useEffect(() => {
    let active = true
    ;(async () => {
      try {
        const s = await call('/session')
        if (!active) return
        setToken(s.token)
        await load(s.token)
        setStarted(true)
      } catch (e) {
        if (active) setError(e.message)
      }
    })()
    return () => { active = false }
  }, [])

  useEffect(() => {
    const ownNavigation = expectedTaskNavigation.current === initialTaskId
    expectedTaskNavigation.current = null
    if (!ownNavigation) {
      setPreview(null)
      setConfirmed(false)
    }
    if (!initialTaskId) {
      setTask(null)
      if (token) call('/tasks', token).then(setTasks).catch((e) => setError(e.message))
      return
    }
    if (!token) return
    let active = true
    let timer
    async function fetchTask() {
      try {
        const item = await call('/tasks/' + encodeURIComponent(initialTaskId), token)
        if (!active) return
        setTask(item)
        if (item.status === 'running') timer = setTimeout(fetchTask, 2000)
      } catch (e) {
        if (active) setError(e.message)
      }
    }
    fetchTask()
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [token, initialTaskId, task?.status === 'running'])

  const selected = repos.find((r) => String(r.id) === String(repoId))
  const usesApi = selectedTool === 'aliyun' || selectedTool === 'codex_aliyun'
  const requiresFiles = usesApi
  const toolItems = [
    { value: 'codex', label: `本机 Codex${tool?.ready ? '' : tool?.auth === '未登录' ? '（未登录）' : '（未就绪）'}` },
    { value: 'aliyun', label: `在线 API${aliyun?.model ? ' · ' + aliyun.model : '（阿里云）'}` },
    ...(selectedTool === 'codex_aliyun' ? [{ value: 'codex_aliyun', label: `Codex + 阿里云${aliyun?.model ? ' · ' + aliyun.model : ''}` }] : []),
  ]
  const currentToolReady =
    selectedTool === 'codex' ? !!tool?.ready
      : selectedTool === 'codex_aliyun' ? (tool?.launch === '可启动' && !!aliyun?.ready)
        : !!aliyun?.ready

  function openModelSettings() {
    if (embedded && window.parent && window.parent !== window) {
      window.parent.postMessage({ type: 'fp-open-key' }, window.location.origin)
    } else {
      window.location.href = '/'
    }
  }

  async function refreshTools() {
    setBusy(true)
    setError('')
    try {
      const [local, online] = await Promise.all([call('/tools/codex', token), call('/tools/aliyun', token)])
      setTool(local)
      setAliyun(online)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function pickFolder() {
    setError('')
    try {
      const res = await call('/repositories/pick', token, { method: 'POST' })
      if (res?.path) { setPath(res.path); await bind(null, res.path) }
      else if (res?.error) setError(res.error)
    } catch (e) {
      setError(e.message || '选择文件夹失败')
    }
  }

  async function bind(e, folder = path) {
    e?.preventDefault()
    if (!folder.trim()) return
    setBusy(true)
    setError('')
    try {
      const r = await call('/repositories', token, { method: 'POST', body: JSON.stringify({ path: folder }) })
      await load(token)
      setRepoId(r.id)
      setPrefill(null)
      setShowRepoDetails(false)
      setFiles([])
      setRanges({})
      setRetryTaskId('')
      setPath('')
      setShowBind(false)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function unbind(id) {
    setBusy(true)
    setError('')
    try {
      await call('/repositories/' + encodeURIComponent(id), token, { method: 'DELETE' })
      await load(token)
      setFiles([])
      setRanges({})
      setRetryTaskId('')
      setShowRepoDetails(false)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function runDiag() {
    setBusy(true)
    setError('')
    try {
      setDiag(await call('/tools/codex/check', token, { method: 'POST' }))
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function makePreview(taskId = retryTaskId) {
    if (busy) return
    if (!selected || !goal.trim() || (requiresFiles && !files.length)) {
      if (!selected) setError('请先绑定本地 Git 仓库')
      else if (requiresFiles && !files.length) { setFilePickerOpen(true); setError('请至少选择一个要分析的文件') }
      else setError('请先输入分析目标')
      return
    }
    setBusy(true)
    setError('')
    try {
      const request = {
        repository_id: repoId,
        goal,
        files,
        acceptance: acceptance.trim(),
        tool: selectedTool,
        ranges: Object.fromEntries(
          files
            .filter((f) => usesApi && (ranges[f] || '').trim())
            .map((f) => [f, ranges[f].trim()])
        ),
      }
      const sameAsRetry =
        taskId && retrySnapshot && JSON.stringify(request) === JSON.stringify(retrySnapshot)
      const p = await call('/tasks/preview', token, {
        method: 'POST',
        body: JSON.stringify({ ...request, ...(sameAsRetry ? { task_id: taskId } : {}) }),
      })
      setRetryTaskId('')
      setRetrySnapshot(null)
      setPreview({ ...p, request_id: crypto.randomUUID(), tool: p.tool ?? selectedTool })
      setConfirmed(false)
      setFilePickerOpen(false)
      const t = await call('/tasks/' + encodeURIComponent(p.id), token)
      setTask(t)
      expectedTaskNavigation.current = p.id
      location.hash = 'wt:' + encodeURIComponent(p.id)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function send() {
    if (!preview || !preview.ready || !confirmed || preview.id !== initialTaskId) return
    setBusy(true)
    setError('')
    try {
      await call('/tasks/' + encodeURIComponent(preview.id) + '/attempts', token, {
        method: 'POST',
        body: JSON.stringify({
          request_id: preview.request_id,
          confirmation: preview.confirmation,
          confirmed: true,
          allow_external: true,
        }),
      })
      setPreview(null)
      setTask(await call('/tasks/' + encodeURIComponent(preview.id), token))
      await load(token)
    } catch (e) {
      setPreview(null)
      setConfirmed(false)
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const activeTask =
    (task && String(task.id) === String(initialTaskId) ? task : null) ||
    tasks.find((t) => String(t.id) === String(initialTaskId))
  const filteredFiles = (selected?.files || []).filter((f) =>
    f.toLowerCase().includes(fileSearch.toLowerCase())
  )
  const repoTasks = tasks.filter((t) => !selected || String(t.repository_id) === String(selected.id))
  const repoChanges = selected ? changeItems.filter((c) => String(c.repository_id) === String(selected.id)) : []
  const combinedRecent = [...repoTasks.map((t) => ({ ...t, _type: 'analyze' })), ...repoChanges.map((c) => ({ ...c, _type: 'change' }))]
    .sort((a, b) => {
      const ta = new Date(a.updated_at || a.created_at || 0).getTime()
      const tb = new Date(b.updated_at || b.created_at || 0).getTime()
      if (ta !== tb) return tb - ta
      return 0
    })
  const changeStatusLabels = {
    draft: '待确认', produced: '等你验收', accepted: '已接受', kept: '已保留',
    failed: '失败', cancelled: '已取消', interrupted: '已中断', discarded: '已放弃',
  }

  if (activeTask) {
    return (
      <div className="fp-home fp-s1">
        <div className="fp-sheet-card">
          <div className="fp-sheet-head">
            <Button
              size="md"
              onClick={() => {
                setRetryTaskId('')
                setPreview(null)
                location.hash = 'local'
              }}
            >
              ‹ 返回代码工作台
            </Button>
            <span className="status">{labels[activeTask.status] || activeTask.status}</span>
          </div>

          <h2>{activeTask.goal}</h2>
          <details className="tech-details">
            <summary>任务范围（{activeTask.files?.length ? activeTask.files.length + ' 个文件' : '整个项目'}）</summary>
            <div className="tech-details-body">
              <span>仓库：{activeTask.root}</span>
              <span>HEAD：{activeTask.head}</span>
              <span>文件：{activeTask.files?.join('、')}</span>
              <span>验收标准：{activeTask.acceptance}</span>
            </div>
          </details>

          {preview?.id === activeTask.id && (
            <section className="fp-sheet-card" style={{ marginTop: 4 }}>
              <h3>确认本次发送范围</h3>
              <p>{preview.destination || '本机受控只读分析'} · 共 {preview.size} 字节</p>
              {activeTask.tool === 'codex' && !activeTask.files?.length && (
                <p>探索范围：自主探索全仓（独立只读工作树）</p>
              )}
              {activeTask.files?.length > 0 && (
                <p>优先关注文件：{activeTask.files.join(', ')}</p>
              )}
              {!preview.ready && <p role="alert" className="fp-error">{preview.reason || '当前工具不可用'}</p>}
              <details className="tech-details">
                <summary>查看完整发送正文</summary>
                <pre className="prompt-raw">{preview.prompt}</pre>
              </details>
              <label className="confirm-check">
                <input
                  type="checkbox"
                  disabled={!preview.ready}
                  checked={confirmed}
                  onChange={(e) => setConfirmed(e.target.checked)}
                />
                我已核对发送范围，确认开始分析
              </label>
              <div className="sheet-actions">
                <Button variant="filled" disabled={!confirmed || !preview.ready || busy} onClick={send}>
                  确认并开始分析
                </Button>
              </div>
              {error && <p role="alert" className="fp-error">{error}</p>}
            </section>
          )}

          {activeTask.attempts?.map((a) => (
            <section key={a.id} style={{ borderTop: '1px solid var(--line)', paddingTop: 14 }}>
              <div className="fp-sheet-head">
                <h3>第 #{a.number} 次分析 · {labels[a.status] || a.status}</h3>
                {a.report && (
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <Button
                      variant="filled"
                      size="md"
                      onClick={() => {
                        const selectedFiles = a.report.references?.map((r) => r.path).filter(Boolean) || []
                        const firstFile = selectedFiles[0] || activeTask.files?.[0] || ''
                        const selectedPlan = (a.report.plan || []).map((item, idx) => `${idx + 1}. ${item}`).join('\n')
                        const enhancedGoal = `${activeTask.goal}\n\n实施计划：\n${selectedPlan}`
                        setPrefill({
                          goal: enhancedGoal,
                          file: firstFile,
                          acceptance: activeTask.acceptance || a.report.checks?.join('；') || '',
                        })
                        setOpenChangeId('')
                        setMode('changes')
                        setTask(null)
                        location.hash = 'local'
                      }}
                    >
                      按此分析去修改代码 ›
                    </Button>
                    <Button
                      size="md"
                      onClick={() => {
                        setGoal('')
                        setTask(null)
                        setPreview(null)
                        location.hash = 'local'
                      }}
                    >
                      继续提问
                    </Button>
                  </div>
                )}
              </div>
              {a.error && <p role="alert" className="fp-error">{a.error}</p>}
              {a.usage?.total_tokens != null && <p style={{ fontSize: 12, color: 'var(--muted)' }}>用量：{a.usage.total_tokens} tokens</p>}
              {a.report && (
                <>
                  <p style={{ marginTop: 8, fontWeight: 500 }}>{a.report.summary}</p>
                  {a.report.references?.length > 0 && (
                    <>
                      <h3>代码依据</h3>
                      <ul>
                        {a.report.references.map((r, i) => (
                          <li key={i}><code>{r.path}:{r.line}</code> — {r.reason}</li>
                        ))}
                      </ul>
                    </>
                  )}
                  <h3>实施计划</h3>
                  <ul>{a.report.plan?.map((x, i) => <li key={i}>{x}</li>)}</ul>
                  <h3>验收检查</h3>
                  <ul>{a.report.checks?.map((x, i) => <li key={i}>{x}</li>)}</ul>
                  {a.report.unknowns?.length > 0 && (
                    <>
                      <h3>待核实事项</h3>
                      <ul>{a.report.unknowns.map((x, i) => <li key={i}>{x}</li>)}</ul>
                    </>
                  )}
                </>
              )}
            </section>
          ))}

          {preview?.id !== activeTask.id && (
            <div className="sheet-actions" style={{ marginTop: 6 }}>
              <Button
                disabled={busy || activeTask.status === 'running'}
                onClick={() => {
                  setRetryTaskId(activeTask.id)
                  setRetrySnapshot({
                    repository_id: activeTask.repository_id,
                    goal: activeTask.goal,
                    files: activeTask.files || [],
                    acceptance: activeTask.acceptance || '',
                    tool: activeTask.tool || 'codex',
                    ranges: activeTask.ranges || {},
                  })
                  setTask(null)
                  setGoal(activeTask.goal)
                  setRepoId(activeTask.repository_id)
                  setAcceptance(activeTask.acceptance || '')
                  setFiles(activeTask.files || [])
                  setRanges(activeTask.ranges || {})
                  setSelectedTool(activeTask.tool || 'codex')
                  setPreview(null)
                  setConfirmed(false)
                  location.hash = 'local'
                }}
              >
                重新预览 / 重试
              </Button>
            </div>
          )}
        </div>
      </div>
    )
  }

  if (!initialTaskId && !task) {
    return (
      <FlowWorkbench
        token={token}
        repos={repos}
        repoId={repoId}
        setRepoId={setRepoId}
        selected={selected}
        call={call}
        load={load}
        onOpenSettings={openModelSettings}
        proMode={proMode}
      />
    )
  }

  return (
    <div className="fp-home fp-s1">
      <div className="fp-wb-head">
            <h1>代码工作台</h1>
            {proMode && (
              <p className="fp-purpose">
                {!selected ? '选一个电脑上的代码项目，让 AI 帮你看懂它、找问题或修改功能。你可以先看改动和测试结果，再决定是否采用。'
                  : mode === 'analyze' ? '先问 AI 项目怎么运行、哪里出了问题（只读分析，不改代码）。看完建议后再决定要不要修改。'
                    : mode === 'overview' ? '查看所有任务与调度队列的总览，掌握运行中、排队中和近期结果。'
                      : mode === 'parallel' ? '把需求拆成多个独立工作流并行开发，审核方案后独立集成并确认交付。'
                        : mode === 'templates' ? '复用经过验证的开发规范与项目策略，一句话启动标准化流程，不静默升级权限。'
                          : mode === 'maintenance' ? '系统维护、数据流透明说明与脱敏诊断包导出。'
                          : '说清想改什么，AI 会在独立副本里修改。你可以看改动和测试结果，再决定是否接受。'}
              </p>
            )}
            {selected && (
              <div className="fp-wb-sub">
                {proMode && <span>当前分支 {selected.branch || 'HEAD'}</span>}
                {proMode && !!selected.changes?.length && <span>有 {selected.changes.length} 项未提交，本次不包含</span>}
                <button type="button" className="fp-link-btn" onClick={() => setShowRepoDetails(!showRepoDetails)}>
                  {showRepoDetails ? '收起设置' : '项目设置'}
                </button>
                {proMode && (
                  <button type="button" className="fp-link-btn" onClick={() => setMode(mode === 'maintenance' ? 'analyze' : 'maintenance')}>
                    {mode === 'maintenance' ? '返回分析' : '维护与诊断'}
                  </button>
                )}
              </div>
            )}
            {!selected && proMode && (
              <div className="fp-wb-sub">
                <button type="button" className="fp-link-btn" onClick={() => setMode(mode === 'maintenance' ? 'analyze' : 'maintenance')}>
                  {mode === 'maintenance' ? '返回主视图' : '维护与诊断'}
                </button>
              </div>
            )}
            <JellyCollapse open={Boolean(showRepoDetails && selected)}>
              {selected && (
                <div className="tech-details-body" style={{ textAlign: 'left', marginTop: 10 }}>
                  <span>当前分支：{selected.branch || 'HEAD'}</span>
                  <span>根目录：{selected.root}</span>
                  <span>HEAD：{selected.head || '未知'}</span>
                  <span>变更：{selected.changes?.join('、') || '无'}</span>
                  {selected.error && <span className="fp-error">{selected.error}</span>}
                  <Checklist key={selected.id} repoId={selected.id} token={token} call={call} />
                  <div style={{ marginTop: 6 }}>
                    <Button size="sm" onClick={() => unbind(selected.id)} disabled={busy}>解除绑定</Button>
                  </div>
                </div>
              )}
            </JellyCollapse>
          </div>

      {/* Main Liquid Glass Card — 1:1 aesthetic with original FlowPilot Home */}
      <div className="fp-prompt fp-code-card">
        <Glass className="prompt-surface" aria-hidden="true" />

        <div className="card-head">
          <SegmentedControl
            className="task-modes"
            aria-label="工作模式"
            size="md"
            items={proMode ? [
              { value: 'analyze', label: '先问问题' },
              { value: 'changes', label: '直接改代码' },
              { value: 'overview', label: '任务总览' },
              { value: 'parallel', label: '并行开发' },
              { value: 'templates', label: '模板' },
            ] : [
              { value: 'analyze', label: '问代码' },
              { value: 'changes', label: '改代码' },
            ]}
            value={mode}
            onValueChange={(value) => {
              if (value === 'overview') {
                setMode(value)
                setError('')
                return
              }
              if (value === 'changes' && mode === 'analyze' && goal.trim() && !prefill) {
                setPrefill({ goal: goal.trim(), acceptance: acceptance.trim() })
              }
              setMode(value)
              setError('')
            }}
          />
          <div className="repo-switcher">
            {repos.length > 0 && (
              <Choice
                aria-label="当前仓库"
                placeholder="选择仓库"
                items={repos.map((r) => ({ value: String(r.id), label: shortName(r.root), title: r.root }))}
                value={String(repoId)}
                onValueChange={(value) => {
                  if (repoId) {
                    draftsRef.current[String(repoId)] = { goal, acceptance, files, ranges }
                  }
                  const cached = draftsRef.current[String(value)] || { goal: '', acceptance: '', files: [], ranges: {} }
                  setGoal(cached.goal)
                  setAcceptance(cached.acceptance)
                  setFiles(cached.files)
                  setRanges(cached.ranges)
                  setPreview(null)
                  setConfirmed(false)
                  setRepoId(value)
                  setPrefill(null)
                  setShowRepoDetails(false)
                  setRetryTaskId('')
                  setError('')
                  setShowBind(false)
                }}
              />
            )}
            {repos.length > 0 && (
              <Button size="md" onClick={() => setShowBind(!showBind)}>
                {showBind ? '取消添加' : '＋ 添加项目'}
              </Button>
            )}
          </div>
        </div>

        {(!selected || showBind) && (
          <div className="fp-empty-guide">
            {!selected && (
              <p style={{ margin: '0 0 10px', fontSize: 14, color: 'var(--muted)' }}>
                请选择包含 Git 历史的项目根目录（通常包含 .git 文件夹）。选到普通文件夹时不会自动初始化仓库。
              </p>
            )}
            <form className="bind-inline" onSubmit={bind}>
              <Button type="button" variant="filled" size="sm" onClick={pickFolder} disabled={!started || !token || busy}>
                选择项目文件夹
              </Button>
              <input
                aria-label="仓库路径"
                value={path}
                onChange={(e) => setPath(e.target.value)}
                placeholder="或粘贴本地 Git 项目路径"
              />
              <Button type="submit" size="sm" disabled={!started || !token || busy || !path.trim()}>
                绑定
              </Button>
            </form>
          </div>
        )}

        {mode === 'overview' ? (
          <Overview
            token={token}
            call={call}
            onOpenProject={(rid) => {
              setRepoId(rid)
              setMode('analyze')
            }}
            onOpenTask={(rid, tid) => {
              setRepoId(rid)
              setMode('analyze')
              location.hash = 'wt:' + encodeURIComponent(tid)
            }}
            onOpenChange={(rid, cid) => {
              setRepoId(rid)
              setOpenChangeId(cid)
              setMode('changes')
            }}
          />
        ) : mode === 'analyze' ? (
          <>
            <textarea
              ref={goalInput}
              aria-label="分析目标"
              rows={2}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder={selected ? '直接描述你想了解的事，例如“登录后为什么又回到首页？”' : '选择上方的项目文件夹后，在这里提问…'}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                  e.preventDefault()
                  if (!e.repeat && selected && goal.trim() && (!requiresFiles || files.length > 0)) makePreview()
                }
              }}
            />

            {proMode && selected && !goal.trim() && (
              <div className="fp-starters" aria-label="示例问题">
                {examples.map(([label, text]) => (
                  <button type="button" key={label} onClick={() => {
                    setGoal(text)
                    goalInput.current?.focus()
                  }}>{label}</button>
                ))}
              </div>
            )}
            {selected && (requiresFiles || advancedOpen || files.length > 0) && (
              <div className="file-strip">
                <Button size="sm" onClick={() => setFilePickerOpen(!filePickerOpen)}>
                  {usesApi
                    ? `${filePickerOpen ? '收起文件' : `＋ 选择文件（已选 ${files.length}）`}`
                    : `${filePickerOpen ? '收起文件' : files.length ? `聚焦文件（已选 ${files.length}）` : '＋ 指定重点文件（可选）'}`}
                </Button>
                {files.slice(0, 4).map((f) => (
                  <span className="file-chip" key={f} title={f}>
                    <span>{shortName(f)}</span>
                    <button
                      type="button"
                      aria-label={'移除 ' + f}
                      onClick={() => {
                        setFiles(files.filter((x) => x !== f))
                        setRanges(({ [f]: _, ...rest }) => rest)
                      }}
                    >
                      ×
                    </button>
                  </span>
                ))}
                {files.length > 4 && <span className="file-chip">+{files.length - 4}</span>}
              </div>
            )}

            <JellyCollapse open={Boolean(filePickerOpen && selected && (requiresFiles || advancedOpen || files.length > 0))}>
              <div className="file-drawer">
                <div className="file-drawer-top">
                  <input
                    type="text"
                    value={fileSearch}
                    onChange={(e) => setFileSearch(e.target.value)}
                    placeholder="搜索文件名快速勾选…"
                  />
                  {files.length > 0 && (
                    <Button size="sm" onClick={() => { setFiles([]); setRanges({}) }}>清空</Button>
                  )}
                </div>
                <div className="file-list">
                  {filteredFiles.map((f) => (
                    <div className="file-option" key={f}>
                      <label>
                        <input
                          type="checkbox"
                          checked={files.includes(f)}
                          onChange={(e) => {
                            setFiles(e.target.checked ? [...files, f] : files.filter((x) => x !== f))
                            if (!e.target.checked) setRanges(({ [f]: _, ...rest }) => rest)
                          }}
                        />
                        <span>{f}</span>
                      </label>
                      {usesApi && files.includes(f) && (
                        <input
                          type="text"
                          className="range-input"
                          aria-label={'行号 ' + f}
                          placeholder="行号如 1-50"
                          value={ranges[f] || ''}
                          onChange={(e) => setRanges({ ...ranges, [f]: e.target.value })}
                        />
                      )}
                    </div>
                  ))}
                  {filteredFiles.length === 0 && <span style={{ fontSize: 12, color: 'var(--muted)' }}>没有匹配文件</span>}
                </div>
              </div>
            </JellyCollapse>

            <JellyCollapse open={advancedOpen}>
              <div className="adv-panel">
                <label>
                  验收要求（可选，留空自动补全）
                  <input
                    aria-label="验收要求"
                    value={acceptance}
                    onChange={(e) => setAcceptance(e.target.value)}
                    placeholder="例如：指出代码位置与依据，给出回归测试建议"
                  />
                </label>
                <div className="adv-meta">
                  <span>Codex：{tool?.version || '未安装'} · {tool?.auth || '未核验'} · {tool?.isolation || '未通过'}</span>
                  <Button size="sm" onClick={runDiag} disabled={busy || !token}>检测 App Server</Button>
                </div>
                {diag && <div className="adv-meta">诊断结果：{diag.report_valid ? '通信正常' : (diag.reason || '异常')}</div>}
              </div>
            </JellyCollapse>

            {selected && started && !currentToolReady && (
              <div className="fp-tool-help" role="status">
                <span>{usesApi ? '在线 API 未就绪。不会静默切换到其他外发通道，请检查模型设置或重新检测。'
                  : tool?.auth === '未登录' ? '使用本机 Codex 前，尚未完成登录授权（请在终端运行 codex login）。不会静默切换到其他外发通道。'
                  : tool?.reason || '请先检查本机 Codex 是否已安装并登录。不会静默切换到其他外发通道。'}</span>
                {usesApi && <Button size="sm" onClick={openModelSettings}>模型设置</Button>}
                <button type="button" className="fp-link-btn" disabled={busy} onClick={refreshTools}>重新检测</button>
              </div>
            )}
            <div className="fp-tools">
              {proMode && (
                <Choice
                  aria-label="执行工具"
                  placeholder="选择执行方式"
                  disabled={!started}
                  items={toolItems}
                  value={selectedTool}
                  onValueChange={(value) => {
                    setPreview(null)
                    setConfirmed(false)
                    setSelectedTool(value)
                    setFilePickerOpen(false)
                  }}
                />
              )}
              {proMode && usesApi && <Button size="md" onClick={openModelSettings}>模型设置</Button>}
              {proMode && (
                <Button size="md" onClick={() => { setAdvancedOpen(!advancedOpen); if (!requiresFiles) setFilePickerOpen(false) }}>
                  {advancedOpen ? '收起选项' : '更多选项'}
                </Button>
              )}
              <Button
                className="fp-preview-action"
                variant="filled"
                aria-label="预览并确认"
                title="生成预览并确认（Enter）"
                disabled={!started || !selected || !goal.trim() || (requiresFiles && !files.length) || busy}
                onClick={() => makePreview()}
              >预览问题</Button>
            </div>
          </>
        ) : mode === 'parallel' ? (
          selected ? (
            <Parallel
              token={token}
              call={call}
              repo={selected}
              onOpenChange={(cid) => { setOpenChangeId(cid); setMode('changes') }}
              onSwitchSingle={(draft) => { setPrefill(draft); setMode('changes') }}
            />
          ) : (
            <p className="empty-hint">请先绑定一个本地 Git 仓库以开始并行开发。</p>
          )
        ) : mode === 'templates' ? (
          selected ? (
            <Templates
              token={token}
              call={call}
              repo={selected}
              onOpenParallel={() => setMode('parallel')}
              onOpenChange={(cid) => { setOpenChangeId(cid); setMode('changes') }}
              onOpenTask={(tid) => { setMode('analyze'); location.hash = 'wt:' + encodeURIComponent(tid) }}
            />
          ) : (
            <p className="empty-hint">请先绑定一个本地 Git 仓库以使用工作流模板。</p>
          )
        ) : mode === 'maintenance' ? (
          <Maintenance
            token={token}
            call={call}
            onBack={() => setMode('analyze')}
          />
        ) : (
          selected ? (
            <Changes
              key={repoId}
              token={token}
              repoId={repoId}
              call={call}
              files={selected.files || []}
              prefill={prefill}
              initialChangeId={openChangeId}
              onClearInitialChange={() => setOpenChangeId('')}
              onChanged={() => token && call('/changes', token).then((d) => setChangeItems(d.items || [])).catch(() => {})}
              onOpenSettings={openModelSettings}
              proMode={proMode}
              defaultExecutor={uiSettings.codeTool === 'aliyun' ? 'aliyun' : 'codex'}
              embeddedCard
            />
          ) : (
            <p className="empty-hint">请先绑定一个本地 Git 仓库以开始隔离改代码。</p>
          )
        )}
      </div>

      {error && <p role="alert" className="fp-error">{error}</p>}

      {mode === 'analyze' && selected && combinedRecent.length > 0 && (
        <>
          <div className="fp-heading">
            <h2>最近任务</h2>
            <small>{combinedRecent.length} 项</small>
          </div>
          <div className="fp-rows">
            {(proMode ? combinedRecent : combinedRecent.slice(0, 5)).map((item) => {
              const isChange = item._type === 'change'
              const statusText = isChange
                ? (changeStatusLabels[item.status] || item.status)
                : (item.status === 'completed' ? '已有分析' : (labels[item.status] || item.status))
              const hintText = isChange
                ? (item.status === 'produced' ? '查看改动 ›' : item.status === 'accepted' ? '查看交付 ›' : '查看 ›')
                : '查看建议 ›'
              return (
                <button
                  type="button"
                  key={(isChange ? 'c-' : 't-') + item.id}
                  className="fp-row"
                  onClick={() => {
                    if (isChange) {
                      setOpenChangeId(item.id)
                      setMode('changes')
                    } else {
                      location.hash = 'wt:' + encodeURIComponent(item.id)
                    }
                  }}
                >
                  <span className="fp-kind-tag">{isChange ? '副本修改' : '只读分析'}</span>
                  <span className="title">{item.goal}</span>
                  <span className="status">{statusText}</span>
                  <span className="row-arrow" aria-hidden="true">{hintText}</span>
                </button>
              )
            })}
          </div>
        </>
      )}
    </div>
  )
}
