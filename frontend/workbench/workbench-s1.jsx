import React, { useEffect, useRef, useState } from 'react'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createGlisse } from '/vendor/glisse.js'
import { createControls } from '/controls.js'
import { Changes } from './changes.jsx'
import { Checklist } from './checklist.jsx'

const glass = createGlisse(React, runtime, dom)
const { Glass, Button, SegmentedControl } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)

const API = '/api/workbench'
const labels = {
  draft: '草稿', running: '分析中', completed: '报告已生成',
  failed: '失败', interrupted: '已中断',
}
const upIcon = (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 20V4m-7 7 7-7 7 7" />
  </svg>
)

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

export function Workbench({ initialTaskId, onHome, embedded = false }) {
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

  const [mode, setMode] = useState('analyze')
  const [prefill, setPrefill] = useState(null)
  const [filePickerOpen, setFilePickerOpen] = useState(false)
  const [fileSearch, setFileSearch] = useState('')
  const [advancedOpen, setAdvancedOpen] = useState(false)

  const [goal, setGoal] = useState('')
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

  async function load(t) {
    const [r, ts, toolInfo, aliyunInfo] = await Promise.all([
      call('/repositories', t),
      call('/tasks', t),
      call('/tools/codex', t),
      call('/tools/aliyun', t),
    ])
    setRepos(r)
    setTasks(ts)
    setTool(toolInfo)
    setAliyun(aliyunInfo)
    setSelectedTool((current) =>
      current || (toolInfo.ready || !aliyunInfo.ready
        ? 'codex'
        : toolInfo.launch === '可启动' ? 'codex_aliyun' : 'aliyun')
    )
    setRepoId((current) => (r.some((item) => String(item.id) === String(current)) ? current : r[0]?.id || ''))
    if (!r.length) setShowBind(true)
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
    { value: 'codex', label: `本机 Codex Agent${tool?.ready ? '' : '（未登录）'}` },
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

  async function pickFolder() {
    setError('')
    try {
      const res = await call('/repositories/pick', token, { method: 'POST' })
      if (res?.path) setPath(res.path)
      else if (res?.error) setError(res.error)
    } catch (e) {
      setError(e.message || '选择文件夹失败')
    }
  }

  async function bind(e) {
    e?.preventDefault()
    if (!path.trim()) return
    setBusy(true)
    setError('')
    try {
      const r = await call('/repositories', token, { method: 'POST', body: JSON.stringify({ path }) })
      await load(token)
      setRepoId(r.id)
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
            <summary>任务范围（{activeTask.files?.length || 0} 个文件）</summary>
            <div className="tech-details-body">
              <span>仓库：{activeTask.root}</span>
              <span>HEAD：{activeTask.head}</span>
              <span>文件：{activeTask.files?.join('、')}</span>
              <span>验收标准：{activeTask.acceptance}</span>
            </div>
          </details>

          {preview?.id === activeTask.id && (
            <section className="fp-sheet-card" style={{ marginTop: 4, background: '#f7faff' }}>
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
                  <Button
                    variant="filled"
                    size="md"
                    onClick={() => {
                      setPrefill({
                        goal: a.report.summary || activeTask.goal,
                        file: a.report.references?.[0]?.path || activeTask.files?.[0] || '',
                      })
                      setMode('changes')
                      setTask(null)
                      location.hash = 'local'
                    }}
                  >
                    按此分析去修改代码 ›
                  </Button>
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

  return (
    <div className="fp-home fp-s1">
      <div className="fp-wb-head">
        <h1>代码工作台</h1>
        {selected && (
          <div className="fp-wb-sub">
            <span>分支 {selected.branch || 'HEAD'}</span>
            <span>·</span>
            <span>未提交 {selected.changes?.length || 0} 项</span>
            <span>·</span>
            <span className={'fp-dot' + (currentToolReady ? '' : ' off')}>
              {currentToolReady ? '工具已就绪' : '需检查工具/密钥'}
            </span>
            <button type="button" className="fp-link-btn" onClick={() => setShowRepoDetails(!showRepoDetails)}>
              {showRepoDetails ? '收起详情' : '仓库详情'}
            </button>
          </div>
        )}
        {showRepoDetails && selected && (
          <div className="tech-details-body" style={{ textAlign: 'left', marginTop: 10 }}>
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
      </div>

      {/* Main Liquid Glass Card — 1:1 aesthetic with original FlowPilot Home */}
      <div className="fp-prompt fp-code-card">
        <Glass className="prompt-surface" aria-hidden="true" />

        <div className="card-head">
          <SegmentedControl
            className="task-modes"
            aria-label="工作模式"
            size="md"
            items={[
              { value: 'analyze', label: '分析规划' },
              { value: 'changes', label: '隔离修改' },
            ]}
            value={mode}
            onValueChange={setMode}
          />
          <div className="repo-switcher">
            {repos.length > 0 && (
              <Choice
                aria-label="当前仓库"
                placeholder="选择仓库"
                items={repos.map((r) => ({ value: String(r.id), label: shortName(r.root) }))}
                value={String(repoId)}
                onValueChange={(value) => {
                  setPreview(null)
                  setConfirmed(false)
                  setRepoId(value)
                  setFiles([])
                  setRanges({})
                }}
              />
            )}
            <Button size="md" onClick={() => setShowBind(!showBind)}>
              {repos.length > 0 ? '＋ 添加' : '＋ 绑定仓库'}
            </Button>
          </div>
        </div>

        {showBind && (
          <form className="bind-inline" onSubmit={bind}>
            <Button type="button" size="sm" onClick={pickFolder} disabled={!started || !token || busy}>
              选择文件夹
            </Button>
            <input
              aria-label="仓库路径"
              value={path}
              onChange={(e) => setPath(e.target.value)}
              placeholder="点击左侧选择文件夹，或粘贴本地 Git 仓库路径…"
            />
            <Button type="submit" variant="filled" size="sm" disabled={!started || !token || busy || !path.trim()}>
              绑定
            </Button>
          </form>
        )}

        {mode === 'analyze' ? (
          <>
            <textarea
              aria-label="分析目标"
              rows={2}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder={selected ? '输入你想在这个仓库里分析、排查或规划的问题…' : '请先在右上角绑定一个本地 Git 仓库…'}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                  e.preventDefault()
                  if (!e.repeat && selected && goal.trim() && (!requiresFiles || files.length > 0)) makePreview()
                }
              }}
            />

            {selected && (
              <div className="file-strip">
                <Button size="sm" onClick={() => setFilePickerOpen(!filePickerOpen)}>
                  {usesApi
                    ? `${filePickerOpen ? '收起文件' : `＋ 选择文件（已选 ${files.length}）`}`
                    : `${filePickerOpen ? '收起文件' : files.length ? `聚焦文件（已选 ${files.length}）` : '＋ 聚焦文件（可选，不选则自主探索全仓）'}`}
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

            {filePickerOpen && selected && (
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
            )}

            {advancedOpen && (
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
            )}

            <div className="fp-tools">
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
                }}
              />
              {usesApi && <Button size="md" onClick={openModelSettings}>模型设置</Button>}
              <Button size="md" onClick={() => setAdvancedOpen(!advancedOpen)}>
                {advancedOpen ? '收起高级' : '高级'}
              </Button>
              <Button
                className="chat-send"
                variant="filled"
                icon={upIcon}
                aria-label="预览并确认"
                title="生成预览并确认（Enter）"
                disabled={!started || !selected || !goal.trim() || (requiresFiles && !files.length) || busy}
                onClick={() => makePreview()}
              />
            </div>
          </>
        ) : (
          selected ? (
            <Changes
              key={repoId}
              token={token}
              repoId={repoId}
              call={call}
              files={selected.files || []}
              prefill={prefill}
              onOpenSettings={openModelSettings}
              embeddedCard
            />
          ) : (
            <p className="empty-hint">请先绑定一个本地 Git 仓库以开始隔离改代码。</p>
          )
        )}
      </div>

      {error && <p role="alert" className="fp-error">{error}</p>}

      {mode === 'analyze' && (
        <>
          <div className="fp-heading">
            <h2>近期分析任务</h2>
            <small>{repoTasks.length} 项</small>
          </div>
          {repoTasks.length === 0 ? (
            <p className="empty-hint">当前仓库还没有分析记录，输入问题开始第一条任务。</p>
          ) : (
            <div className="fp-rows">
              {repoTasks.map((t) => (
                <button
                  type="button"
                  key={t.id}
                  className="fp-row"
                  onClick={() => { location.hash = 'wt:' + encodeURIComponent(t.id) }}
                >
                  <span className="title">{t.goal}</span>
                  <span className="status">{labels[t.status] || t.status}</span>
                  <span className="row-arrow" aria-hidden="true">›</span>
                </button>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  )
}
