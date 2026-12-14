import React, { useCallback, useEffect, useRef, useState } from 'react'
import { createGlisse } from '/vendor/glisse.js'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createControls } from '/controls.js'

const glass = createGlisse(React, runtime, dom)
const { Button, Glass } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)
const activeStatuses = new Set(['running', 'cancelling', 'delivering', 'discarding'])
const statusLabels = {
  draft: '草稿', running: '执行中', produced: '已产出，未验证', failed: '失败',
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

export function Changes({ token, repoId, call, files = [], prefill = null }) {
  const [index, setIndex] = useState({ enabled: false, items: [] })
  const [agentInfo, setAgentInfo] = useState({ ready: true, model: 'aliyun-coder' })
  const [executor, setExecutor] = useState('aliyun')
  const [targetFile, setTargetFile] = useState(files[0] || '')
  const [startLine, setStartLine] = useState('1')
  const [endLine, setEndLine] = useState('50')
  const [targetBranch, setTargetBranch] = useState('')
  const [advancedOpen, setAdvancedOpen] = useState(false)

  const [task, setTask] = useState(null)
  const [diff, setDiff] = useState([])
  const [diffError, setDiffError] = useState('')
  const reviewable = diff.length > 0 && !diffError && !diff.some(file => file.binary)
  const [goal, setGoal] = useState(prefill?.goal || '')
  const [acceptance, setAcceptance] = useState('请根据目标完成修改并确保单测通过。')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState('')
  const [agentConfirmed, setAgentConfirmed] = useState(false)
  const requestEpoch = useRef(0)
  const pollTimer = useRef(null)
  const taskRequest = useRef(0)

  useEffect(() => {
    if (prefill?.goal) setGoal(prefill.goal)
    if (prefill?.file) setTargetFile(prefill.file)
  }, [prefill])

  useEffect(() => {
    if (!targetFile && files.length > 0) setTargetFile(files[0])
  }, [files, targetFile])

  const refresh = useCallback(async () => {
    if (!token || !repoId) return
    const epoch = requestEpoch.current
    try {
      const data = await call('/changes', token)
      if (epoch !== requestEpoch.current) return
      const items = (data.items || []).filter(item => String(item.repository_id) === String(repoId))
      setIndex({ enabled: data.enabled, items })
      if (data.agent) setAgentInfo(data.agent)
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

  const loadTask = useCallback(async id => {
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
        if (epoch === requestEpoch.current && request === taskRequest.current) loadTask(id).catch(e => setError(e.message))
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
      const endpointMap = { accept: 'accept', keep: 'keep', discard: 'discard' }
      const next = await call('/changes/' + encodeURIComponent(selected.id) + '/' + (endpointMap[action] || action), token, {
        method: 'POST',
        body: JSON.stringify({ digest: selected.digest, request_id: crypto.randomUUID(), confirmed: true, allow_external: true }),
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

  async function previewChanges(e) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const body = {
        repository_id: repoId,
        goal,
        acceptance,
        target: targetBranch.trim(),
        executor,
        selection: { path: targetFile, start: Number(startLine) || 1, end: Number(endLine) || 100 }
      }
      const next = await call('/changes/preview', token, {
        method: 'POST',
        body: JSON.stringify(body),
      })
      setTask(next)
      await refresh()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="fp-changes-container">
      {!task && (
        <form onSubmit={previewChanges} className="fp-changes-form">
          <h2>隔离改代码</h2>
          <label>
            修改目标
            <textarea required rows={3} value={goal} onChange={e => setGoal(e.target.value)} placeholder="描述具体需要修改实现什么..." />
          </label>

          <label>
            目标文件
            {files.length > 0 ? (
              <Choice
                aria-label="目标文件"
                items={files.map(f => ({ value: f, label: f }))}
                value={targetFile || files[0]}
                onValueChange={setTargetFile}
              />
            ) : (
              <input required value={targetFile} onChange={e => setTargetFile(e.target.value)} placeholder="输入相对路径" />
            )}
          </label>

          <div style={{ display: 'flex', gap: '12px' }}>
            <label style={{ flex: 1 }}>
              起始行号
              <input type="number" min="1" value={startLine} onChange={e => setStartLine(e.target.value)} />
            </label>
            <label style={{ flex: 1 }}>
              结束行号
              <input type="number" min="1" value={endLine} onChange={e => setEndLine(e.target.value)} />
            </label>
          </div>

          <details className="tech-details" open={advancedOpen} onToggle={e => setAdvancedOpen(e.target.open)}>
            <summary>高级选项（执行者与目标分支）</summary>
            <div style={{ padding: '8px 0', display: 'flex', flexDirection: 'column', gap: '8px' }}>
              <label>
                执行者
                <Choice
                  aria-label="执行者"
                  items={[{ value: 'aliyun', label: '阿里云 Agent' }, { value: 'offline', label: '离线离散' }]}
                  value={executor}
                  onValueChange={setExecutor}
                />
              </label>
              <label>
                目标本地分支（留空自动生成）
                <input value={targetBranch} onChange={e => setTargetBranch(e.target.value)} placeholder="例如 feature/fix-1" />
              </label>
            </div>
          </details>

          {error && <p role="alert">{error}</p>}
          <Button type="submit" variant="filled" size="lg" disabled={busy || !goal.trim() || !targetFile.trim()}>
            生成修改预览
          </Button>
        </form>
      )}

      {task && (
        <article className="fp-change-task-review">
          <Button onClick={() => setTask(null)} size="sm">‹ 返回重新修改</Button>
          <div className="project">
            修改任务 #{task.id?.slice(0, 8)} <span className="status">{statusLabels[task.status] || task.status}</span>
          </div>
          <h2>{task.goal}</h2>

          <details className="tech-details">
            <summary>技术详情</summary>
            <div style={{ fontSize: '13px', padding: '8px 0' }}>
              <p>仓库：{task.root}</p>
              <p>分支：{task.branch}　HEAD：<code>{task.head}</code></p>
              <p>目标分支：{task.target}　已交付：{task.delivered || '未交付'}</p>
              <p>候选 commit：<code>{task.candidate || '无'}</code></p>
              <p>工作区路径：{task.workspace || '无'}</p>
              <p>未提交变更数：{task.changes?.length || 0}（不会带入任务）</p>
              {task.usage && <p>用量：{task.usage.total_tokens ?? '未知'} tokens</p>}
              {task.agent?.messages && (
                <details>
                  <summary>外发消息明细</summary>
                  {task.agent.messages.map((m, i) => <pre key={i}>{m.role}: {m.content}</pre>)}
                </details>
              )}
            </div>
          </details>

          {task.status === 'draft' && (
            <section className="preview-card" style={{ background: 'rgba(255,255,255,0.7)', padding: '14px', borderRadius: '10px', margin: '12px 0' }}>
              <p>将在独立工作区执行修改，不影响原仓库未提交代码。目标位置：{task.selection?.path}:{task.selection?.start}-{task.selection?.end}（只替换选中行）。</p>
              {task.executor === 'aliyun' && (
                <label style={{ display: 'flex', alignItems: 'center', gap: '8px', margin: '10px 0' }}>
                  <input type="checkbox" checked={agentConfirmed} onChange={e => setAgentConfirmed(e.target.checked)} />
                  我已确认目标范围，允许调用一次模型生成修改
                </label>
              )}
              <div style={{ display: 'flex', gap: '10px' }}>
                <Button variant="filled" disabled={busy || (task.executor === 'aliyun' && !agentConfirmed)} onClick={() => act('attempts')}>
                  确认并开始修改
                </Button>
                <Button disabled={busy} onClick={() => act('discard')}>
                  {confirm === 'discard' ? '再次点击确认放弃' : '放弃草稿'}
                </Button>
              </div>
            </section>
          )}

          {task.status === 'running' && (
            <div style={{ margin: '12px 0' }}>
              <p>正在独立工作区生成修改…</p>
              <Button disabled={busy} onClick={() => act('cancel')}>取消任务</Button>
            </div>
          )}

          {task.status !== 'draft' && (
            <>
              <h3>文件 Diff 列表</h3>
              {diffError && <p role="alert">差异未能读取：{diffError}</p>}
              {diff.length === 0 && task.status !== 'running' && <p>暂无可展示的 Diff。</p>}
              {diff.map((file, i) => (
                <details key={i} open={diff.length === 1} className="diff-detail-box">
                  <summary>{kindLabels[file.kind] || file.kind}：{file.path}</summary>
                  <Patch file={file} />
                </details>
              ))}
            </>
          )}

          {task.status === 'produced' && (
            <div className="review-actions" style={{ display: 'flex', gap: '12px', marginTop: '20px' }}>
              <Button variant="filled" disabled={!reviewable || busy} onClick={() => act('accept')}>
                {confirm === 'accept' ? '请再次点击确认：接受并交付分支' : '接受并交付分支'}
              </Button>
              <Button disabled={!reviewable || busy} onClick={() => act('keep')}>
                {confirm === 'keep' ? '请再次点击确认：保留分支' : '保留分支'}
              </Button>
              <Button onClick={() => act('discard')}>
                {confirm === 'discard' ? '请再次点击确认：放弃' : '放弃'}
              </Button>
            </div>
          )}
          {['failed', 'cancelled', 'interrupted'].includes(task.status) && (
            <div style={{ marginTop: '12px' }}>
              <Button disabled={busy} onClick={() => act('discard')}>
                {confirm === 'discard' ? '再次点击确认放弃' : '放弃任务'}
              </Button>
            </div>
          )}
          {task.error && <p role="alert">{task.error}</p>}
          {error && <p role="alert">{error}</p>}
        </article>
      )}

      {!task && index.items.length > 0 && (
        <div style={{ marginTop: '20px' }}>
          <h3>近期修改任务</h3>
          <Glass className="list">
            {index.items.map(item => (
              <button className="fp-row row" key={item.id} onClick={() => { setAgentConfirmed(false); loadTask(item.id).catch(e => setError(e.message)) }}>
                <span className="title">{item.goal}</span>
                <span className="status">{statusLabels[item.status] || item.status}</span>
                <span aria-hidden="true">›</span>
              </button>
            ))}
          </Glass>
        </div>
      )}
    </section>
  )
}
