import React, { useEffect, useRef, useState } from 'react'
import { createGlisse } from '/vendor/glisse.js'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createControls } from '/controls.js'
import { Changes } from './changes.jsx'

const glass = createGlisse(React, runtime, dom)
const { Glass, Button } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)
const toolNames = { codex: '本机 Codex', codex_aliyun: '本机 Codex + 阿里云', aliyun: '阿里云模型' }
const labels = {
  draft: '草稿',
  running: '分析中',
  completed: '报告已生成',
  failed: '失败',
  interrupted: '已中断',
}
const API = '/api/workbench'

function TransportCheck({ token }) {
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  async function check() {
    setBusy(true)
    setResult(null)
    setError('')
    try {
      const data = await call('/tools/codex/check', token, { method: 'POST' })
      if (!data.environment_empty || !data.report_valid || data.ready !== false ||
          !Array.isArray(data.audit?.tools) || data.isolated?.matched !== true ||
          data.isolated.extra !== false || data.isolated.tools?.length !== 0)
        throw Error('无法核实检测结果。')
      setResult(data.audit)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <details className="tech-details">
      <summary>Codex App Server 接入检测</summary>
      <p>创建临时会话，用合成文本和本地模拟服务验证报告返回过程。不会提交项目内容。</p>
      <Button disabled={!token || busy} onClick={check}>
        检测接入
      </Button>
      <div role="status">
        {busy && '正在核对会话环境和请求内容…'}
        {error}
        {result && (
          <>
            <p>模拟报告校验通过。离线过滤后只保留合成正文，工具数为 0。</p>
            <details className="tech-details">
              <summary>查看过滤前的请求（{result.tools.length} 个工具）</summary>
              <p>{result.extra ? '包含附加内容。' : ''}{result.reason}</p>
              {result.tools.length > 0 && <code>{result.tools.join(' · ')}</code>}
            </details>
          </>
        )}
      </div>
    </details>
  )
}

function IsolationCheck({ token }) {
  const [running, setRunning] = useState(false)
  const [message, setMessage] = useState('')
  async function check() {
    setRunning(true)
    setMessage('正在检查隔离环境…')
    try {
      const evidence = await call('/tools/isolation-test', token, { method: 'POST' })
      if (evidence.approved !== false || !evidence.fresh_after_abort) throw Error('返回结果无效。')
      setMessage('合成样本通过。输入只读，未选文件不可见，外网断开，进程已降权。')
    } catch (e) {
      setMessage(e.message)
    } finally {
      setRunning(false)
    }
  }
  return (
    <details className="tech-details">
      <summary>离线隔离自检</summary>
      <Button disabled={running || !token} onClick={check}>
        运行隔离自检
      </Button>
      <p role="status">{message}</p>
    </details>
  )
}

async function call(path, token, options = {}) {
  let response
  try {
    response = await fetch(API + path, {
      ...options,
      credentials: 'same-origin',
      headers: {
        ...(options.body ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { 'X-Workbench-Token': token } : {}),
        ...options.headers,
      },
    })
  } catch {
    throw Error('无法连接工作台服务，请确认 FlowPilot 正在运行。')
  }
  const body = await response.json().catch(() => ({}))
  if (!response.ok)
    throw Error(
      (Array.isArray(body.detail) ? '请检查必填项和文件数量。' : body.detail) ||
        `请求失败（${response.status}）`,
    )
  return body
}

export function Workbench({ initialTaskId = '', onHome }) {
  const [token, setToken] = useState(''),
    [repos, setRepos] = useState([]),
    [repoId, setRepoId] = useState(''),
    [path, setPath] = useState(''),
    [tasks, setTasks] = useState([]),
    [tool, setTool] = useState(null),
    [aliyun, setAliyun] = useState(null),
    [selectedTool, setSelectedTool] = useState('aliyun'),
    [ranges, setRanges] = useState({}),
    [task, setTask] = useState(null),
    [preview, setPreview] = useState(null),
    [mode, setMode] = useState('analyze'), // 'analyze' or 'changes'
    [showBindForm, setShowBindForm] = useState(false),
    [fileSearch, setFileSearch] = useState(''),
    [prefill, setPrefill] = useState(null)

  const [goal, setGoal] = useState(''),
    [files, setFiles] = useState([]),
    [acceptance, setAcceptance] = useState(''),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [started, setStarted] = useState(false),
    [confirmed, setConfirmed] = useState(false),
    [retryTaskId, setRetryTaskId] = useState(''),
    [retrySnapshot, setRetrySnapshot] = useState(null)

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
    setSelectedTool(current => current || (aliyunInfo.ready ? 'aliyun' : toolInfo.ready ? 'codex' : 'aliyun'))
    setRepoId((current) => (r.some((item) => String(item.id) === String(current)) ? current : r[0]?.id || ''))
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
    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    const tag = document.querySelector('.demo'),
      footer = document.querySelector('footer')
    if (tag) tag.textContent = '开发工作台'
    if (footer) footer.textContent = '本地优先 · 仅发送你确认的内容，不改动原仓库未提交代码。'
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
      if (token)
        call('/tasks', token)
          .then(setTasks)
          .catch((e) => setError(e.message))
    }
    if (!token || !initialTaskId) return
    let active = true,
      timer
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
  const bridgeBlocked = selectedTool === 'codex_aliyun' && tool?.launch !== '可启动'

  async function pickFolder() {
    try {
      const res = await call('/repositories/pick', token, { method: 'POST' })
      if (res && res.path) {
        setPath(res.path)
      }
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
      setShowBindForm(false)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function unbind(id) {
    setBusy(true)
    try {
      await call('/repositories/' + encodeURIComponent(id), token, { method: 'DELETE' })
      setRepos(await call('/repositories', token))
      setRepoId('')
      setFiles([])
      setRanges({})
      setRetryTaskId('')
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function makePreview(taskId = retryTaskId) {
    setBusy(true)
    setError('')
    try {
      const request = {
        repository_id: repoId,
        goal,
        files,
        acceptance: acceptance.trim() || '自动补全验收：请详细分析所选文件并回答目标问题。',
        tool: selectedTool,
        ranges: Object.fromEntries(
          files
            .filter((f) => usesApi && (ranges[f] || '').trim())
            .map((f) => [f, ranges[f].trim()]),
        ),
      }
      const sameAsRetry =
        taskId && retrySnapshot &&
        JSON.stringify(request) === JSON.stringify(retrySnapshot)
      const p = await call('/tasks/preview', token, {
        method: 'POST',
        body: JSON.stringify({ ...request, ...(sameAsRetry ? { task_id: taskId } : {}) }),
      })
      setRetryTaskId('')
      setRetrySnapshot(null)
      setPreview({ ...p, request_id: crypto.randomUUID(), tool: p.tool ?? selectedTool })
      setConfirmed(false)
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

  const filteredFiles = (selected?.files || []).filter(f => f.toLowerCase().includes(fileSearch.toLowerCase()))

  return (
    <div className="fp-home fp-s1 fp-workbench-root">
      <header className="fp-wb-topbar">
        <div className="repo-bar">
          {selected ? (
            <div className="repo-summary-line">
              <span className="label">当前仓库：</span>
              <div className="repo-choice-wrap" style={{ display: 'inline-block', minWidth: 200 }}>
                <Choice
                  aria-label="当前仓库"
                  placeholder="选择仓库"
                  items={repos.map((r) => ({ value: String(r.id), label: r.root }))}
                  value={String(repoId)}
                  onValueChange={(value) => {
                    setPreview(null)
                    setConfirmed(false)
                    setRepoId(value)
                    setFiles([])
                    setRanges({})
                  }}
                />
              </div>
              <Button onClick={() => setShowBindForm(!showBindForm)} size="sm">＋ 添加项目</Button>
            </div>
          ) : (
            <div className="repo-empty-card">
              <p>尚未绑定本地 Git 仓库，请添加项目开始工作：</p>
              <Button onClick={pickFolder} variant="filled" size="sm">选择文件夹</Button>
              <form onSubmit={bind} style={{ marginTop: '8px', display: 'flex', gap: '8px' }}>
                <input
                  aria-label="仓库路径"
                  value={path}
                  onChange={(e) => setPath(e.target.value)}
                  placeholder="或手动输入本机 Git 仓库路径"
                  style={{ flex: 1, padding: '6px 10px' }}
                />
                <Button type="submit" disabled={!token || busy || !path.trim()} size="sm">确认绑定</Button>
              </form>
            </div>
          )}

          {showBindForm && selected && (
            <div className="bind-dropdown-form" style={{ marginTop: '10px', padding: '10px', background: 'rgba(255,255,255,0.6)', borderRadius: '8px' }}>
              <div style={{ display: 'flex', gap: '8px', marginBottom: '8px' }}>
                <Button onClick={pickFolder} size="sm">选择文件夹</Button>
                <input
                  aria-label="仓库路径"
                  value={path}
                  onChange={(e) => setPath(e.target.value)}
                  placeholder="输入本机 Git 仓库路径"
                  style={{ flex: 1, padding: '4px 8px' }}
                />
                <Button type="submit" disabled={!token || busy || !path.trim()} onClick={bind} size="sm">绑定</Button>
              </div>
            </div>
          )}
        </div>

        {selected && (
          <div className="status-capsule-row" style={{ display: 'flex', alignItems: 'center', gap: '12px', margin: '8px 0', flexWrap: 'wrap' }}>
            <span className="status-pill">分支：{selected.branch || 'HEAD'}</span>
            <span className="status-pill">未提交改动：{selected.changes?.length || 0}</span>
            <span className="status-pill ready">● {tool?.ready || aliyun?.ready ? 'Codex/阿里云就绪' : '本地离线就绪'}</span>

            <details className="tech-details" style={{ marginLeft: 'auto' }}>
              <summary>仓库详情</summary>
              <div style={{ padding: '8px 0', fontSize: '13px' }}>
                <p><b>根目录</b>：{selected.root}</p>
                <p><b>HEAD 哈希</b>：{selected.head || '未知'}</p>
                <p><b>具体变更</b>：{selected.changes?.join('、') || '无'}</p>
                {selected.error && <p role="alert">{selected.error}</p>}
                <Button onClick={() => unbind(selected.id)} size="sm" style={{ marginTop: '4px' }}>解除绑定</Button>
              </div>
            </details>
          </div>
        )}

        <div className="mode-tabs" style={{ display: 'flex', gap: '8px', margin: '12px 0', borderBottom: '1px solid rgba(0,0,0,0.1)', paddingBottom: '8px' }}>
          <Button
            variant={mode === 'analyze' ? 'filled' : 'ghost'}
            onClick={() => { setMode('analyze'); if (initialTaskId) { location.hash = 'local'; } }}
          >
            分析与规划
          </Button>
          <Button
            variant={mode === 'changes' ? 'filled' : 'ghost'}
            onClick={() => setMode('changes')}
          >
            隔离改代码
          </Button>
        </div>
      </header>

      {mode === 'changes' ? (
        <Changes token={token} repoId={repoId} call={call} files={selected?.files || []} prefill={prefill} />
      ) : activeTask ? (
        <article className="fp-report-card">
          <Button
            className="back"
            onClick={() => {
              setRetryTaskId('')
              location.hash = 'local'
            }}
          >
            ‹ 返回分析与规划
          </Button>
          <div className="project">
            任务 #{activeTask.id} <span className="status">{labels[activeTask.status]}</span>
          </div>
          <h1>{activeTask.goal}</h1>
          <p>仓库：{activeTask.root}　HEAD：{activeTask.head}</p>
          <p>文件：{activeTask.files?.join('、')}</p>
          <p>验收要求：{activeTask.acceptance}</p>

          {preview?.id === activeTask.id && (
            <section className="preview-card" style={{ background: 'rgba(255,255,255,0.7)', padding: '16px', borderRadius: '12px', margin: '16px 0' }}>
              <h2>预览并确认外发内容</h2>
              <p>拟发送给 {toolNames[preview.tool]} ({preview.size} 字节)。</p>
              <pre className="prompt-raw" style={{ maxHeight: '200px', overflow: 'auto', background: '#f4f6f8', padding: '8px', borderRadius: '6px' }}>{preview.prompt}</pre>
              <label style={{ display: 'flex', alignItems: 'center', gap: '8px', margin: '12px 0' }}>
                <input type="checkbox" disabled={!preview.ready} checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
                我已核对内容，允许外发并开始分析
              </label>
              <Button variant="filled" disabled={!confirmed || !preview.ready || busy} onClick={send}>
                确认并开始分析
              </Button>
              <p role="alert">{error}</p>
            </section>
          )}

          {activeTask.attempts?.map((a) => (
            <section key={a.id} className="attempt-report" style={{ marginTop: '20px' }}>
              <h2>尝试 #{a.number} — {labels[a.status] || a.status}</h2>
              {a.report && (
                <>
                  <div style={{ margin: '12px 0', display: 'flex', justifyContent: 'flex-end' }}>
                    <Button
                      variant="filled"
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
                  </div>
                  <h3>{a.report.summary}</h3>
                  {a.report.references?.length > 0 && (
                    <>
                      <h3>代码依据</h3>
                      <ul>
                        {a.report.references.map((r, i) => (
                          <li key={i}><code>{r.path}:{r.line}</code> — {r.note}</li>
                        ))}
                      </ul>
                    </>
                  )}
                  <h3>计划</h3>
                  <ul>{a.report.plan?.map((x, i) => <li key={i}>{x}</li>)}</ul>
                  <h3>检查</h3>
                  <ul>{a.report.checks?.map((x, i) => <li key={i}>{x}</li>)}</ul>
                </>
              )}
            </section>
          ))}

          {preview?.id !== activeTask.id && (
            <div style={{ marginTop: '20px' }}>
              <Button
                disabled={busy || activeTask.status === 'running'}
                onClick={() => {
                  setRetryTaskId(activeTask.id)
                  setRetrySnapshot({
                    repository_id: activeTask.repository_id,
                    goal: activeTask.goal,
                    files: activeTask.files || [],
                    acceptance: activeTask.acceptance || '',
                    tool: activeTask.tool || 'aliyun',
                    ranges: activeTask.ranges || {},
                  })
                  setTask(null)
                  setGoal(activeTask.goal)
                  setRepoId(activeTask.repository_id)
                  setAcceptance(activeTask.acceptance || '')
                  setFiles(activeTask.files || [])
                  setRanges(activeTask.ranges || {})
                  setSelectedTool(activeTask.tool || 'aliyun')
                  setPreview(null)
                  setConfirmed(false)
                  location.hash = 'local'
                }}
              >
                重新预览 / 重试
              </Button>
            </div>
          )}
        </article>
      ) : (
        <div className="analyze-form-container">
          <form className="fp-prompt fp-analyze-prompt" onSubmit={(e) => { e.preventDefault(); if (selected && goal.trim() && files.length > 0) makePreview() }}>
            <Glass className="prompt-surface" aria-hidden="true" />
            <textarea
              aria-label="希望在这个项目里了解或分析什么"
              rows={3}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder="希望在这个项目里了解或分析什么？（必填，Enter 预览 / Shift+Enter 换行）"
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  if (selected && goal.trim() && files.length > 0) makePreview()
                }
              }}
            />

            <div className="file-selection-section" style={{ margin: '12px 0' }}>
              <div style={{ display: 'flex', gap: '8px', alignItems: 'center', marginBottom: '8px' }}>
                <input
                  type="text"
                  placeholder="搜索文件名快速勾选..."
                  value={fileSearch}
                  onChange={(e) => setFileSearch(e.target.value)}
                  style={{ flex: 1, padding: '4px 8px', borderRadius: '4px', border: '1px solid rgba(0,0,0,0.15)' }}
                />
                <span className="status-pill">已选 {files.length} / 40</span>
              </div>
              <div className="file-list" style={{ maxHeight: '150px', overflowY: 'auto', background: 'rgba(255,255,255,0.5)', padding: '8px', borderRadius: '6px' }}>
                {filteredFiles.map((f) => (
                  <div className="file-option" key={f} style={{ display: 'flex', alignItems: 'center', gap: '8px', margin: '4px 0' }}>
                    <label style={{ display: 'flex', alignItems: 'center', gap: '6px', flex: 1, cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={files.includes(f)}
                        onChange={(e) => {
                          setFiles(e.target.checked ? [...files, f] : files.filter((x) => x !== f))
                        }}
                      />
                      <span>{f}</span>
                    </label>
                  </div>
                ))}
                {filteredFiles.length === 0 && <p style={{ fontSize: '13px', color: '#666' }}>没有匹配的文件</p>}
              </div>
            </div>

            <details className="tech-details" style={{ margin: '12px 0' }}>
              <summary>高级选项（验收要求、执行工具与行号范围）</summary>
              <div style={{ padding: '8px 0', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <label>
                  验收要求（可选，留空自动补全）
                  <textarea
                    rows={2}
                    value={acceptance}
                    onChange={(e) => setAcceptance(e.target.value)}
                    placeholder="填写报告需要回答的问题"
                  />
                </label>
                <label>
                  执行工具
                  <Choice
                    aria-label="执行工具"
                    items={Object.entries(toolNames).map(([value, label]) => ({ value, label }))}
                    value={selectedTool}
                    onValueChange={setSelectedTool}
                  />
                </label>
                <TransportCheck token={token} />
                <IsolationCheck token={token} />
              </div>
            </details>

            {error && <p role="alert">{error}</p>}
            <Button
              type="submit"
              variant="filled"
              size="lg"
              disabled={!selected || !goal.trim() || files.length === 0 || busy}
            >
              预览并确认
            </Button>
          </form>

          <section className="history-tasks" style={{ marginTop: '24px' }}>
            <h2>当前仓库历史任务</h2>
            <Glass className="list">
              {tasks
                .filter((t) => !repoId || String(t.repository_id) === String(repoId))
                .map((t) => (
                  <button
                    className="fp-row row"
                    key={t.id}
                    onClick={() => {
                      setPreview(null)
                      location.hash = 'wt:' + encodeURIComponent(t.id)
                    }}
                  >
                    <span className="title">{t.goal}</span>
                    <span className="status">{labels[t.status]}</span>　›
                  </button>
                ))}
              {tasks.filter((t) => !repoId || String(t.repository_id) === String(repoId)).length === 0 && (
                <p style={{ padding: '12px', fontSize: '14px' }}>暂无历史任务</p>
              )}
            </Glass>
          </section>
        </div>
      )}
    </div>
  )
}
