import React, { useCallback, useEffect, useRef, useState } from 'react'
import { createGlisse } from '/vendor/glisse.js'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createControls } from '/controls.js'
import { createJellyCollapse } from '/sheet-motion.js'
import { Review } from './review.jsx'
import { PeerReview } from './peer-review.jsx'

const glass = createGlisse(React, runtime, dom)
const { Button } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)
const JellyCollapse = createJellyCollapse(React)

const activeStatuses = new Set(['running', 'cancelling', 'delivering', 'discarding'])
const statusLabels = {
  draft: '草稿', running: '修改中', produced: '已产出待审', failed: '失败',
  cancelled: '已取消', accepted: '已接受', kept: '已保留', discarded: '已放弃',
  interrupted: '已中断', uncertain: '需核对', cancelling: '正在取消',
  delivering: '正在交付', discarding: '正在放弃',
}
const kindLabels = { add: '新增', modify: '修改', delete: '删除', rename: '重命名' }
function Patch({ file }) {
  if (file.binary) return <p>二进制差异无法预览</p>
  return <pre className="fp-patch">{file.patch.split('\n').map((line, i) => {
    const kind = line.startsWith('@@') ? 'range'
      : line.startsWith('+') && !line.startsWith('+++ ') ? 'added'
      : line.startsWith('-') && !line.startsWith('--- ') ? 'removed' : ''
    return <span key={i} className={kind}>{line}{'\n'}</span>
  })}</pre>
}

function CandidateSnapshot({ task, token, call }) {
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)

  async function inspect() {
    setPending(true)
    setResult(null)
    setError('')
    try {
      const data = await call('/changes/' + encodeURIComponent(task.id) + '/checks/snapshot', token)
      if (data.task_digest !== task.digest) throw new Error('任务已变化，请重新打开差异。')
      setResult(data)
    } catch (e) {
      setError(e.message || '无法核对快照。')
    } finally {
      setPending(false)
    }
  }

  return <section className="fp-snapshot" aria-label="候选快照">
    <Button size="sm" disabled={pending} onClick={inspect}>
      {pending ? '正在核对…' : '核对候选快照'}
    </Button>
    <span>仅核对内容与版本，未运行测试。</span>
    {result && <div role="status">
      本次核对了 {result.files} 个文件 · {result.revision ? '检查清单第 ' + result.revision + ' 版' : '尚未配置检查清单'}
      <details>
        <summary>快照 {result.snapshot.slice(0, 12)}</summary>
        <div>基准 <code>{result.head}</code></div>
        <div>候选 <code>{result.candidate}</code></div>
        <div>快照 <code>{result.snapshot}</code></div>
      </details>
    </div>}
    {error && <p className="fp-error" role="alert">{error}</p>}
  </section>
}

export function Changes({ token, repoId, call, files = [], prefill = null, initialChangeId = '', onClearInitialChange, onChanged, onOpenSettings }) {
  const [index, setIndex] = useState({ enabled: true, items: [] })
  const [agentInfo, setAgentInfo] = useState({ ready: false, model: '' })
  const [codexInfo, setCodexInfo] = useState(null)
  const [executor, setExecutor] = useState('codex')
  const [targetFile, setTargetFile] = useState(files[0] || '')
  const [startLine, setStartLine] = useState('1')
  const [endLine, setEndLine] = useState('50')
  const [targetBranch, setTargetBranch] = useState('')
  const [advancedOpen, setAdvancedOpen] = useState(false)

  const [task, setTask] = useState(null)
  const [diff, setDiff] = useState([])
  const [diffError, setDiffError] = useState('')
  const reviewable = diff.length > 0 && !diffError && !diff.some((file) => file.binary)
  const [goal, setGoal] = useState(prefill?.goal || '')
  const [acceptance, setAcceptance] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState('')
  const [agentConfirmed, setAgentConfirmed] = useState(false)
  const [copied, setCopied] = useState(false)
  const requestEpoch = useRef(0)
  const pollTimer = useRef(null)
  const taskRequest = useRef(0)
  const initialTaskOpened = useRef('')
  const onChangedRef = useRef(onChanged)
  onChangedRef.current = onChanged

  useEffect(() => {
    if (prefill?.goal) setGoal(prefill.goal)
    if (prefill?.file) setTargetFile(prefill.file)
    if (prefill?.acceptance != null) setAcceptance(prefill.acceptance)
  }, [prefill])

  useEffect(() => {
    if (!targetFile && files.length > 0) setTargetFile(files[0])
  }, [files, targetFile])

  useEffect(() => {
    if (initialChangeId && initialChangeId !== initialTaskOpened.current && initialChangeId !== task?.id) {
      initialTaskOpened.current = initialChangeId
      loadTask(initialChangeId).catch((e) => setError(e.message))
    }
  }, [initialChangeId, task?.id])

  const refresh = useCallback(async () => {
    if (!token || !repoId) return
    const epoch = requestEpoch.current
    try {
      const data = await call('/changes', token)
      if (epoch !== requestEpoch.current) return
      const items = (data.items || []).filter((item) => String(item.repository_id) === String(repoId))
      setIndex({ enabled: data.enabled, items })
      if (data.agent) setAgentInfo(data.agent)
      if (data.codex) {
        setCodexInfo(data.codex)
        if (!data.codex.ready && data.agent?.ready) {
          setExecutor('aliyun')
        }
      }
      onChangedRef.current?.()
    } catch (e) {
      if (epoch === requestEpoch.current) setError(e.message)
    }
  }, [token, repoId, call])

  useEffect(() => {
    requestEpoch.current += 1
    refresh()
    return () => {
      requestEpoch.current += 1
      taskRequest.current += 1
      clearTimeout(pollTimer.current)
    }
  }, [refresh])

  const loadTask = useCallback(async (id) => {
    setConfirm('')
    const epoch = requestEpoch.current
    const request = ++taskRequest.current
    clearTimeout(pollTimer.current)
    const item = await call('/changes/' + encodeURIComponent(id), token)
    if (epoch !== requestEpoch.current || request !== taskRequest.current) return
    setTask(item)
    setDiffError('')
    setDiff([])
    if (item.candidate || item.status === 'produced' || item.status === 'accepted' || item.status === 'kept') {
      try {
        const result = await call('/changes/' + encodeURIComponent(id) + '/diff', token)
        if (epoch !== requestEpoch.current || request !== taskRequest.current) return
        setDiff(result.files || [])
      } catch (e) {
        if (epoch !== requestEpoch.current || request !== taskRequest.current) return
        setDiffError(e.message || '无法读取差异。')
      }
    }
    if (activeStatuses.has(item.status)) {
      pollTimer.current = setTimeout(() => {
        if (epoch === requestEpoch.current && request === taskRequest.current) {
          loadTask(id).catch((e) => setError(e.message))
        }
      }, 1200)
    }
    await refresh()
  }, [token, call, refresh])

  async function act(action, selected = task) {
    if (!selected) return
    if (['accept', 'keep', 'discard'].includes(action) && confirm !== action) {
      setConfirm(action)
      return
    }
    setBusy(true)
    setError('')
    try {
      const next = await call('/changes/' + encodeURIComponent(selected.id) + '/' + action, token, {
        method: 'POST',
        body: JSON.stringify({
          digest: selected.digest,
          request_id: crypto.randomUUID(),
          confirmed: true,
          allow_external: true,
        }),
      })
      setTask(next)
      setConfirm('')
      await loadTask(next.id)
    } catch (e) {
      setConfirm('')
      await loadTask(selected.id).catch(() => {})
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function acceptWithApproval(approval) {
    const selected = task
    if (!selected || !reviewable) throw new Error('差异未能完整读取，暂不能接受候选。')
    setBusy(true)
    setError('')
    try {
      const next = await call('/changes/' + encodeURIComponent(selected.id) + '/accept', token, {
        method: 'POST',
        body: JSON.stringify({ digest: selected.digest, approval, request_id: crypto.randomUUID(), confirmed: true }),
      })
      setTask(next)
      await loadTask(next.id)
    } catch (e) {
      await loadTask(selected.id).catch(() => {})
      throw e
    } finally { setBusy(false) }
  }

  function onRevised(next) {
    setAgentConfirmed(false)
    setConfirm('')
    setTask(next)
    loadTask(next.id).catch((e) => setError(e.message))
  }

  async function previewChanges(e) {
    e?.preventDefault()
    const isCodex = executor === 'codex'
    const isAliyun = executor === 'aliyun'
    if (!goal.trim() || (isAliyun && !targetFile.trim())) return
    setBusy(true)
    setError('')
    try {
      const body = isCodex
        ? {
            repository_id: repoId,
            goal,
            acceptance: acceptance.trim(),
            target: targetBranch.trim(),
            executor: 'codex',
          }
        : {
            repository_id: repoId,
            goal,
            acceptance: acceptance.trim(),
            target: targetBranch.trim(),
            executor,
            selection: { path: targetFile, start: Number(startLine) || 1, end: Number(endLine) || 50 },
          }
      const next = await call('/changes/preview', token, {
        method: 'POST',
        body: JSON.stringify(body),
      })
      setAgentConfirmed(false)
      setTask(next)
      await refresh()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  if (task) {
    return (
      <div className="fp-sheet-card" style={{ marginTop: 4 }}>
        <div className="fp-sheet-head">
          <Button size="sm" onClick={() => { setTask(null); setConfirm(''); setDiff([]); clearTimeout(pollTimer.current); initialTaskOpened.current = ''; onClearInitialChange?.(); refresh() }}>
            ‹ 返回修改表单
          </Button>
          <span className="status">{statusLabels[task.status] || task.status}</span>
        </div>

        <h2>{task.goal}</h2>

        <details className="tech-details">
          <summary>技术详情</summary>
          <div className="tech-details-body">
            <span>仓库：{task.root}</span>
            <span>起点分支：{task.branch} · HEAD {task.head?.slice(0, 12)}</span>
            <span>目标分支：{task.target} · 已交付：{task.delivered || '未交付'}</span>
            <span>候选提交：{task.candidate || '无'}</span>
            <span>未提交改动：{task.changes?.length || 0} 项（不会带入任务）</span>
            {task.usage && <span>用量：{task.usage.total_tokens ?? '未知'} tokens</span>}
            {task.agent?.messages && (
              <details>
                <summary>外发消息明细</summary>
                {task.agent.messages.map((m, i) => <pre className="prompt-raw" key={i}>{m.role}: {m.content}</pre>)}
              </details>
            )}
          </div>
        </details>

        {task.status === 'accepted' && (
          <div className="fp-accepted-card">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
              <span>本地分支：<code>{task.delivered || task.target}</code></span>
              <Button size="sm" onClick={() => {
                navigator.clipboard?.writeText(task.delivered || task.target).catch(() => {})
                setCopied(true)
                setTimeout(() => setCopied(false), 2000)
              }}>{copied ? '已复制' : '复制分支名'}</Button>
            </div>
            <div style={{ marginTop: 6 }}>
              <span>交付提交：<code>{task.candidate?.slice(0, 12) || '—'}</code></span>
            </div>
            <p style={{ marginTop: 8, fontSize: 13, color: '#314b77' }}>
              改动已保存到上述本地分支，尚未合入原分支，也尚未发布到线上网站。原工作区未提交内容未被覆盖。
            </p>
          </div>
        )}
        {task.status === 'draft' && (
          <>
            {task.feedback && <div className="fp-review-feedback-note"><strong>退回修正反馈</strong><p>{task.feedback}</p></div>}
            {task.executor === 'codex' ? (
              <p>你确认并开始修改后，才会调用本机 Codex。它将在独立隔离的 Git 工作树副本中修改代码，完成后你可以逐个查看文件改了什么。</p>
            ) : (
              <p>草稿会在独立 Git 工作区副本中修改 <code>{task.selection?.path}:{task.selection?.start}-{task.selection?.end}</code>（只替换选中行）。只有你确认并开始修改后，才会调用在线 API，不影响原仓库未提交代码。</p>
            )}
            <label className="confirm-check">
              <input type="checkbox" checked={agentConfirmed} onChange={(e) => setAgentConfirmed(e.target.checked)} />
              {task.executor === 'codex'
                ? '我已确认修改目标，允许本机 Codex Agent 在独立工作树中执行修改'
                : '我已确认目标文件与行范围，允许调用一次模型生成修改'}
            </label>
            <div className="sheet-actions">
              <Button variant="filled" disabled={busy || !agentConfirmed} onClick={() => act('attempts')}>
                确认并开始修改
              </Button>
              <Button disabled={busy} onClick={() => act('discard')}>
                {confirm === 'discard' ? '再次点击确认放弃' : '放弃草稿'}
              </Button>
            </div>
          </>
        )}

        {task.status === 'running' && (
          <div className="sheet-actions">
            <p>{task.executor === 'codex' ? '本机 Codex Agent 正在独立工作树中自主阅读并修改代码…' : '正在独立工作区生成修改…'}</p>
            <Button disabled={busy} onClick={() => act('cancel')}>取消</Button>
          </div>
        )}

        {task.status !== 'draft' && task.status !== 'running' && (
          <>
            {task.summary && (
              <div className="agent-summary" style={{ background: '#f7faff', padding: 12, borderRadius: 6, marginBottom: 14 }}>
                <p style={{ fontWeight: 500, margin: 0 }}>Agent 改动说明：</p>
                <p style={{ margin: '6px 0 0 0', whiteSpace: 'pre-wrap' }}>{task.summary}</p>
              </div>
            )}
            <h3>代码差异</h3>
            <div id="fp-change-diff">
              {diffError && <p role="alert" className="fp-error">差异未能读取：{diffError}</p>}
              {diff.length === 0 && task.status !== 'running' && <p>暂无可展示差异。</p>}
              {diff.map((file, i) => (
                <details key={i} open={diff.length === 1}>
                  <summary>{kindLabels[file.kind] || file.kind}：{file.path}</summary>
                  <Patch file={file} />
                </details>
              ))}
            </div>
          </>
        )}

        {task.status === 'produced' && reviewable && (
          <CandidateSnapshot key={task.digest} task={task} token={token} call={call} />
        )}
        {['produced', 'accepted', 'kept'].includes(task.status) && (
          <>
            <Review task={task} token={token} call={call} onAccept={acceptWithApproval} onRevised={onRevised} readOnly={task.status !== 'produced'} reviewable={reviewable} />
            <PeerReview task={task} token={token} call={call} readOnly={task.status !== 'produced'} onRevised={(next) => { setTask(next); setDiff([]); setDiffError(''); refresh() }} />
          </>
        )}
        {task.status === 'produced' && (
          <div className="sheet-actions">
            <Button disabled={!reviewable || busy} onClick={() => act('keep')}>
              {confirm === 'keep' ? '再次点击确认：保留分支' : '保留分支'}
            </Button>
            <Button disabled={busy} onClick={() => act('discard')}>
              {confirm === 'discard' ? '再次点击确认：放弃' : '放弃'}
            </Button>
          </div>
        )}

        {['failed', 'cancelled', 'interrupted'].includes(task.status) && (
          <div className="sheet-actions">
            <Button disabled={busy} onClick={() => act('discard')}>
              {confirm === 'discard' ? '再次点击确认放弃' : '放弃任务'}
            </Button>
          </div>
        )}

        {task.error && <p role="alert" className="fp-error">{task.error}</p>}
        {error && <p role="alert" className="fp-error">{error}</p>}
      </div>
    )
  }

  return (
    <>
      <textarea
        aria-label="修改目标"
        rows={2}
        value={goal}
        onChange={(e) => setGoal(e.target.value)}
        placeholder="例如“让手机上的导航栏可以折叠，电脑上的布局保持不变”…"
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
            e.preventDefault()
            const isAliyun = executor === 'aliyun'
            if (!e.repeat && goal.trim() && (!isAliyun || targetFile.trim())) previewChanges()
          }
        }}
      />

      {executor === 'aliyun' && (
        <div className="change-target-row">
          {files.length > 0 ? (
            <Choice
              aria-label="目标文件"
              placeholder="选择目标文件"
              items={files.map((f) => ({ value: f, label: f }))}
              value={targetFile || files[0]}
              onValueChange={setTargetFile}
            />
          ) : (
            <input
              aria-label="目标文件"
              value={targetFile}
              onChange={(e) => setTargetFile(e.target.value)}
              placeholder="输入文件相对路径"
            />
          )}
          <span className="line-box">
            行
            <input type="number" min="1" aria-label="起始行" value={startLine} onChange={(e) => setStartLine(e.target.value)} />
            –
            <input type="number" min="1" aria-label="结束行" value={endLine} onChange={(e) => setEndLine(e.target.value)} />
          </span>
        </div>
      )}

      <JellyCollapse open={advancedOpen}>
        <div className="adv-panel">
          <label>
            目标本地分支（留空自动生成）
            <input value={targetBranch} onChange={(e) => setTargetBranch(e.target.value)} placeholder="留空自动生成 flowpilot/change-xxxx" />
          </label>
          <label>
            验收要求（可选）
            <input value={acceptance} onChange={(e) => setAcceptance(e.target.value)} placeholder="留空使用默认验收标准" />
          </label>
        </div>
      </JellyCollapse>

      <div className="fp-tools">
        <Choice
          aria-label="执行者"
          items={[
            { value: 'codex', label: '本机 Codex' },
            { value: 'aliyun', label: `在线 API${agentInfo.model ? ' · ' + agentInfo.model : '（单段修改）'}` },
          ]}
          value={executor}
          onValueChange={setExecutor}
        />
        {executor === 'aliyun' && onOpenSettings && <Button size="md" onClick={onOpenSettings}>模型设置</Button>}
        {executor === 'codex' && codexInfo && !codexInfo.ready && (
          <span role="status" className="fp-tool-help">
            {codexInfo.reason || '尚未完成登录授权，请在终端完成本机 Codex 登录授权。不会静默切换到在线通道。'}
            <Button size="md" disabled={busy} onClick={refresh}>重新检测</Button>
          </span>
        )}
        <Button size="md" onClick={() => setAdvancedOpen(!advancedOpen)}>
          {advancedOpen ? '收起选项' : '更多选项'}
        </Button>
        <Button
          className="fp-preview-action"
          variant="filled"
          aria-label="生成修改预览"
          title="生成修改预览（Enter）"
          disabled={busy || !index.enabled || !goal.trim() || (executor === 'aliyun' && !targetFile.trim())}
          onClick={previewChanges}
        >预览修改</Button>
      </div>

      {error && <p role="alert" className="fp-error">{error}</p>}

      {index.items.length > 0 && (
        <div style={{ marginTop: 12 }}>
          <div className="fp-heading" style={{ marginTop: 14 }}>
            <h2>近期修改任务</h2>
            <small>{index.items.length} 项</small>
          </div>
          <div className="fp-rows">
            {index.items.map((item) => (
              <button
                type="button"
                className="fp-row"
                key={item.id}
                onClick={() => { setAgentConfirmed(false); loadTask(item.id).catch((e) => setError(e.message)) }}
              >
                <span className="title">{item.goal}</span>
                <span className="status">{statusLabels[item.status] || item.status}</span>
                <span className="row-arrow" aria-hidden="true">›</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </>
  )
}
