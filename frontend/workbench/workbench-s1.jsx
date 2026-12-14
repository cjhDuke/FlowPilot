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
    <details>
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
            <p>过滤仅用于本地模拟服务，无法据此开启 Codex 直连。</p>
            <details>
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
    setMessage('正在检查隔离环境，等待异常退出与重启测试完成…')
    try {
      const evidence = await call('/tools/isolation-test', token, { method: 'POST' })
      if (evidence.approved !== false || !evidence.fresh_after_abort) throw Error('返回结果无效。')
      setMessage(
        '合成样本通过。输入只读，未选文件不可见，外网断开，进程已降权，未发现 Windows 互通入口，异常退出后工作目录已重建。尚未验证隔离环境内的 Codex，真实分析仍关闭。',
      )
    } catch (e) {
      setMessage(e.message)
    } finally {
      setRunning(false)
    }
  }
  return (
    <details>
      <summary>离线隔离自检</summary>
      <p>启动本机 WSL2 的 Ubuntu-24.04，仅测试临时样例。不会读取所选仓库或使用登录凭据。</p>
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
    [selectedTool, setSelectedTool] = useState(''),
    [ranges, setRanges] = useState({}),
    [task, setTask] = useState(null),
    [preview, setPreview] = useState(null)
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
    setSelectedTool(current => current || (toolInfo.ready || !aliyunInfo.ready
      ? 'codex' : toolInfo.launch === '可启动' ? 'codex_aliyun' : 'aliyun'))
    setRepoId((current) => (r.some((item) => item.id === current) ? current : r[0]?.id || ''))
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
    const original = [tag.textContent, footer.textContent]
    tag.textContent = '仓库分析'
    footer.textContent = '任务信息保存在本机。确认后会将预览内容发送至所选服务，不包含未提交修改。'
    return () => {
      tag.textContent = original[0]
      footer.textContent = original[1]
    }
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
  const missing = [
    !selected && '绑定仓库', selected?.error && '重新绑定有效仓库',
    selected && !files.length && '勾选至少一个文件', files.length > 40 && '将文件减少到 40 个以内',
    !goal.trim() && '填写任务目标', !acceptance.trim() && '填写验收要求',
    usesApi && !aliyun?.ready && '配置阿里云连接', bridgeBlocked && '选择可用的执行工具',
  ].filter(Boolean)
  function invalidatePreview() {
    setPreview(null)
    setConfirmed(false)
  }
  async function bind(e) {
    e?.preventDefault()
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
        acceptance,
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
      invalidatePreview()
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }
  const activeTask =
    (task && String(task.id) === String(initialTaskId) ? task : null) ||
    tasks.find((t) => String(t.id) === String(initialTaskId))
  return (
    <div className="fp-home fp-s1">
      <Button
        className="back"
        onClick={() => {
          if (initialTaskId) {
            setRetryTaskId('')
            location.hash = 'local'
          } else onHome()
        }}
      >
        ‹　{initialTaskId ? '返回本地仓库' : '返回项目任务'}
      </Button>
      <section className="intro">
        <div className="project">
          本地仓库 <span>S1</span>
        </div>
        <h1>仓库分析</h1>
        {!activeTask && (
          <>
            <form className="fp-prompt" onSubmit={bind}>
              <Glass className="prompt-surface" aria-hidden="true" />
              <label>
                仓库路径
                <input
                  aria-label="仓库路径"
                  value={path}
                  onChange={(e) => setPath(e.target.value)}
                  placeholder="输入本机 Git 仓库路径"
                />
              </label>
              <Button type="submit" disabled={!started || !token || busy || !path.trim()}>
                绑定仓库
              </Button>
            </form>
            {repos.length > 0 && (
              <label>
                当前仓库
                <Choice
                  aria-label="当前仓库"
                  placeholder="选择仓库"
                  items={repos.map((r) => ({ value: String(r.id), label: r.root }))}
                  value={repoId}
                  onValueChange={(value) => {
                    invalidatePreview()
                    setRepoId(value)
                    setFiles([])
                    setRanges({})
                  }}
                />
              </label>
            )}
            {selected && (
              <div className="repo-facts">
                <p>
                  <b>根目录</b>：{selected.root}
                </p>
                <p>
                  <b>分支</b>：{selected.branch || '分离头 / 未知'}　<b>HEAD</b>：{selected.head || '未知'}
                </p>
                <p>
                  <b>工作区变更</b>：{selected.changes?.join('、') || '无'}
                  {selected.error && <span role="alert">　{selected.error}</span>}
                </p>
                <p>仅分析 HEAD 中的文件，不包含未提交修改。已选 {files.length} / 40 项。</p>
                <p>执行工具　<strong>{toolNames[selectedTool]}</strong>　{usesApi
                  ? '确认外发后可能计费。可在下方切换工具。'
                  : tool?.ready ? '可预览并确认启动。' : '订阅直连不可用，目前只能本地预览。'}</p>
                <details>
                  <summary>选择分析文件</summary>
                  <div className="file-list">
                    {(selected.files || []).map((f) => (
                      <div className="file-option" key={f}>
                        <label>
                          <input
                            type="checkbox"
                            checked={files.includes(f)}
                            onChange={(e) => {
                              invalidatePreview()
                              setFiles(e.target.checked ? [...files, f] : files.filter((x) => x !== f))
                              if (!e.target.checked) setRanges(({ [f]: _removed, ...rest }) => rest)
                            }}
                          />
                          {f}
                        </label>
                        {usesApi && files.includes(f) && (
                          <input
                            type="text"
                            aria-label={'行号 ' + f}
                            placeholder="行号范围（留空为全文，如 40,509-513）"
                            value={ranges[f] || ''}
                            onChange={(e) => {
                              invalidatePreview()
                              setRanges({ ...ranges, [f]: e.target.value })
                            }}
                          />
                        )}
                      </div>
                    ))}
                  </div>
                </details>
                <Button onClick={() => unbind(selected.id)}>解除绑定</Button>
                <Changes key={repoId} token={token} repoId={repoId} call={call} />
              </div>
            )}
            <label>
              任务目标
              <textarea
                aria-label="任务目标"
                rows={3}
                value={goal}
                onChange={(e) => {
                  invalidatePreview()
                  setGoal(e.target.value)
                }}
                placeholder="描述希望分析的目标"
              />
            </label>
            <label>
              验收要求
              <textarea
                aria-label="验收要求"
                rows={2}
                required
                value={acceptance}
                onChange={(e) => {
                  invalidatePreview()
                  setAcceptance(e.target.value)
                }}
                placeholder="填写报告需要回答的问题和验收办法"
              />
            </label>
            <section className="tool-facts">
              <h2>工具状态</h2>
              <label>
                执行工具
                <Choice
                  aria-label="执行工具"
                  placeholder="正在检测可用工具…"
                  disabled={!started}
                  items={Object.entries(toolNames).map(([value,label]) => ({
                    value, label: value === 'codex' && !tool?.ready ? label + '（仅预览）' : label,
                  }))}
                  value={selectedTool}
                  onValueChange={(value) => {
                    invalidatePreview()
                    setSelectedTool(value)
                  }}
                />
              </label>
              {selectedTool === 'codex_aliyun' && <p>本机 Codex 运行临时会话，阿里云提供推理并按 API 计费。不会使用 Codex 订阅额度。{bridgeBlocked && '未找到可启动的 Codex，请选择阿里云模型。'}</p>}
              {usesApi ? (
                aliyun ? (
                  <dl>
                    <dt>模型</dt>
                    <dd>{aliyun.model || '未知'}</dd>
                    <dt>目的地</dt>
                    <dd>{aliyun.destination || '未知'}</dd>
                    <dt>允许启动</dt>
                    <dd>{aliyun.ready && !bridgeBlocked ? '是' : '否'}</dd>
                    {aliyun.reason && (
                      <>
                        <dt>原因</dt>
                        <dd>{aliyun.reason}</dd>
                      </>
                    )}
                  </dl>
                ) : (
                  <p>正在检测阿里云模型状态…</p>
                )
              ) : tool ? (
                <dl>
                  <dt>已安装</dt>
                  <dd>{tool.installed ? '是' : '否'}</dd>
                  <dt>版本</dt>
                  <dd>{tool.version || '未知'}</dd>
                  <dt>启动</dt>
                  <dd>{tool.launch || '未知'}</dd>
                  <dt>授权</dt>
                  <dd>{tool.auth || '未知'}</dd>
                  <dt>直连隔离</dt>
                  <dd>{tool.isolation || '未知'}</dd>
                  <dt>允许启动</dt>
                  <dd>{tool.ready ? '是' : '否'}</dd>
                  {tool.reason && (
                    <>
                      <dt>原因</dt>
                      <dd>{tool.reason}</dd>
                    </>
                  )}
                </dl>
              ) : (
                <p>正在检测工具状态…</p>
              )}
              {selectedTool === 'codex' ? (
                <>
                  {!tool?.ready && <p>{aliyun?.ready
                    ? '请选择「本机 Codex + 阿里云」或「阿里云模型」进行真实分析。'
                    : '当前库没有可用的阿里云连接。请在文档工作流中配置 aliyun 后刷新。隔离预览库不继承个人配置。'}</p>}
                  <TransportCheck token={token} />
                  <IsolationCheck token={token} />
                </>
              ) : (
                <p>可以在文件列表中指定行号。留空会提交该文件全文，预览不会调用模型。</p>
              )}
            </section>
            {missing.length > 0 && <p role="status">下一步　{missing.join('、')}</p>}
            <p role="alert">{error}</p>
            <Button
              variant="filled"
              disabled={
                !token ||
                busy ||
                !selected ||
                !!selected.error ||
                files.length === 0 ||
                files.length > 40 ||
                (usesApi && !aliyun?.ready) || bridgeBlocked ||
                !repoId ||
                !goal.trim() ||
                !acceptance.trim()
              }
              onClick={() => makePreview()}
            >
              预览任务与外发内容
            </Button>
          </>
        )}
      </section>
      {activeTask && (
        <article>
          <Glass className="sheet" aria-hidden="true" />
          <div className="project">
            任务　#{activeTask.id} <span className="status">{labels[activeTask.status]}</span>
          </div>
          <h1>{activeTask.goal}</h1>
          <p>
            仓库：{activeTask.root}　HEAD：{activeTask.head}
          </p>
          <p>文件：{activeTask.files?.join('、')}</p>
          {activeTask.ranges && Object.keys(activeTask.ranges).length > 0 && (
            <p>
              行号范围：
              {Object.entries(activeTask.ranges)
                .map(([f, r]) => `${f}：${r}`)
                .join('；')}
            </p>
          )}
          <p>验收要求：{activeTask.acceptance}</p>
          {preview?.id === activeTask.id && (
            <section>
              <h2>外发内容完整预览</h2>
              <p>
                请核对拟发送给 {toolNames[preview.tool]} {preview.model} 的内容（
                {preview.size} 字节）。确认在 10 分钟后失效。
              </p>
              {preview.tool !== 'codex' && (
                <p className="aliyun-warning">
                  阿里云调用可能产生费用；每次确认只调用一次，不会自动重试。返回结果需要人工核对。
                </p>
              )}
              <pre className="prompt-raw">{preview.prompt}</pre>
              <p>
                摘要：{preview.digest}　HEAD：{preview.head}　目的地：{preview.destination}
              </p>
              <label>
                <input type="checkbox" disabled={!preview.ready} checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
                我已核对完整原文，并允许外发
              </label>
              <Button variant="filled" disabled={!confirmed || !preview.ready || busy} onClick={send}>
                确认并启动
              </Button>
              <p role="alert">{error}</p>
              <p>
                启动前将复核权限。当前状态为{preview.ready ? '可启动' : '未就绪，禁止发送'}
                {preview.reason ? '：' + preview.reason : ''}
              </p>
              {!preview.ready && preview.tool === 'codex' && aliyun?.ready && (
                <Button onClick={() => {
                  invalidatePreview()
                  setSelectedTool(tool?.launch === '可启动' ? 'codex_aliyun' : 'aliyun')
                  location.hash = 'local'
                }}>返回并改用阿里云推理</Button>
              )}
            </section>
          )}
          {activeTask.attempts?.map((a) => (
            <section key={a.id}>
              <h2>
                尝试 #{a.number}　{labels[a.status]}
              </h2>
              <p>
                {a.started || '尚未开始'}
                {a.ended ? ' — ' + a.ended : ''}　工具：{toolNames[a.tool] || a.tool}
              </p>
              {a.error && <p role="alert">{a.error}</p>}
              <p>
                模型：{a.model || '未提供'}　用量：
                {a.usage
                  ? `输入 ${a.usage.prompt_tokens ?? '未知'} / 输出 ${a.usage.completion_tokens ?? '未知'} / 合计 ${a.usage.total_tokens ?? '未知'} tokens`
                  : '未提供'}
              </p>
              <p>本次提交版本　{a.head}</p>
              {a.report && (
                <>
                  <h3>{a.report.summary}</h3>
                  <p>引用范围已校验，请对照本次提交核实模型判断。</p>
                  <h3>引用依据</h3>
                  {a.report.references?.map((r, i) => (
                    <p key={i}>
                      {r.path}:{r.line}　{r.reason}
                    </p>
                  ))}
                  <h3>计划</h3>
                  <ul>
                    {a.report.plan?.map((x, i) => (
                      <li key={i}>{x}</li>
                    ))}
                  </ul>
                  <h3>检查</h3>
                  <ul>
                    {a.report.checks?.map((x, i) => (
                      <li key={i}>{x}</li>
                    ))}
                  </ul>
                  <h3>待确认</h3>
                  <ul>
                    {a.report.unknowns?.map((x, i) => (
                      <li key={i}>{x}</li>
                    ))}
                  </ul>
                </>
              )}
            </section>
          ))}
          {preview?.id !== activeTask.id && (
            <>
              <p role="alert">{error}</p>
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
            </>
          )}
        </article>
      )}
      {!started && error && <p role="alert">{error}</p>}
      {!activeTask && tasks.length > 0 && (
        <section>
          <h2>历史任务</h2>
          <Glass className="list">
            {tasks
              .filter((t) => !repoId || t.repository_id === repoId)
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
          </Glass>
        </section>
      )}
    </div>
  )
}
