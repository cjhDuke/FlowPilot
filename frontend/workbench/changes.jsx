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
const kinds = Object.keys(kindLabels)

function Patch({ file }) {
  if (file.binary) return <p>二进制差异无法预览</p>
  return <pre className="fp-patch">{file.patch.split('\n').map((line, i) => {
    const kind = line.startsWith('@@') ? 'range'
      : line.startsWith('+') && !line.startsWith('+++ ') ? 'added'
      : line.startsWith('-') && !line.startsWith('--- ') ? 'removed' : ''
    return <span key={i} className={kind}>{line}{'\n'}</span>
  })}</pre>
}

export function Changes({ token, repoId, call }) {
  const [index, setIndex] = useState({ enabled: false, items: [] })
  const [agentInfo, setAgentInfo] = useState({ ready: false, reason: '' })
  const [executor, setExecutor] = useState('offline')
  const [selection, setSelection] = useState({ path: '', start: '', end: '' })
  const [agentConfirmed, setAgentConfirmed] = useState(false)
  const [open, setOpen] = useState(false)
  const [task, setTask] = useState(null)
  const [diff, setDiff] = useState([])
  const [diffError, setDiffError] = useState('')
  const reviewable = diff.length > 0 && !diffError && !diff.some(file => file.binary)
  const [goal, setGoal] = useState('')
  const [acceptance, setAcceptance] = useState('')
  const [target, setTarget] = useState('')
  const [ops, setOps] = useState([{ kind: 'modify', path: '', content: '' }])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState('')
  const requestEpoch = useRef(0)
  const pollTimer = useRef(null)
  const taskRequest = useRef(0)

  const refresh = useCallback(async () => {
    if (!token || !repoId) return
    const epoch = requestEpoch.current
    try {
      const data = await call('/changes', token)
      if (epoch !== requestEpoch.current) return
      const items = (data.items || []).filter(item => String(item.repository_id) === String(repoId))
      setIndex({ enabled: data.enabled, items })
      setAgentInfo(data.agent || { ready: false, reason: 'Agent 状态不可用' })
      if (!data.enabled && !items.length) setOpen(false)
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
    setAgentConfirmed(false)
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
        setDiffError(e.message || '无法读取差异，暂时不能接受或保留成果。')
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
    if (!index.enabled || !selected) return
    if (['accept', 'keep', 'discard'].includes(action) && confirm !== action) {
      setConfirm(action)
      return
    }
    if (['accept', 'keep'].includes(action) && !reviewable) return
    setBusy(true)
    setError('')
    try {
      const next = await call('/changes/' + encodeURIComponent(selected.id) + '/' + action, token, {
        method: 'POST',
        body: JSON.stringify({ digest: selected.digest, request_id: crypto.randomUUID(), confirmed: true, ...(action === 'attempts' && selected.executor === 'aliyun' ? { allow_external: true } : {}) }),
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

  async function preview(e) {
    e.preventDefault()
    setBusy(true)
    setError('')
    const fileOps = ops.map(op => ({
      kind: op.kind,
      path: op.path,
      ...(op.kind === 'rename'
        ? { to: op.to }
        : op.kind === 'add' || op.kind === 'modify' ? { content: op.content } : {}),
    }))
    try {
      const body = executor === 'aliyun'
        ? { repository_id: repoId, goal, acceptance, target, executor: 'aliyun', selection: { path: selection.path, start: Number(selection.start), end: Number(selection.end) } }
        : { repository_id: repoId, goal, acceptance, target, ops: fileOps }
      const next = await call('/changes/preview', token, {
        method: 'POST',
        body: JSON.stringify(body),
      })
      setTask(next)
      setAgentConfirmed(false)
      await refresh()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  if (!index.enabled && !index.items.length) return null

  return (
    <section className="fp-changes">
      <Button disabled={busy} onClick={() => { setOpen(!open); setTask(null); setConfirm(''); setDiff([]); taskRequest.current += 1; clearTimeout(pollTimer.current) }} aria-expanded={open}>
        修改任务 {index.items.length ? `(${index.items.length})` : ''}
      </Button>
      {open && (
        <div className="fp-changes-body">
          {!task && <p>{executor === 'offline' ? '手动填写文件内容，不调用真实 Agent。' : '仅在预览并确认外发后调用一次模型。'}修改将在独立工作区生成。</p>}
          {!task && index.enabled && (
            <form onSubmit={preview}>
              <label>任务目标<textarea required value={goal} onChange={e => setGoal(e.target.value)} /></label>
              <label>验收要求<textarea required value={acceptance} onChange={e => setAcceptance(e.target.value)} /></label>
              <label>目标本地分支<input required value={target} onChange={e => setTarget(e.target.value)} placeholder="分支短名" /></label>
              <Choice aria-label="执行者" items={[{value:'offline',label:'手动离线'},{value:'aliyun',label:'阿里云代码修改 Agent'}]} value={executor} onValueChange={setExecutor} />
              {executor === 'aliyun' && <section className="fp-agent-selection">
                <p>{agentInfo.ready ? `Agent 已就绪${agentInfo.model ? `：${agentInfo.model}` : ''}` : `Agent 不可用：${agentInfo.reason || '未就绪'}`}</p>
                <label>相对路径<input required value={selection.path} onChange={e => setSelection(current => ({...current,path:e.target.value}))} /></label>
                <label>起始行号<input required type="number" min="1" step="1" value={selection.start} onChange={e => setSelection(current => ({...current,start:e.target.value}))} /></label>
                <label>结束行号<input required type="number" min="1" step="1" value={selection.end} onChange={e => setSelection(current => ({...current,end:e.target.value}))} /></label>
              </section>}
              {executor === 'offline' && <>
              <h3>文件操作</h3>
              {ops.map((op, i) => (
                <div className="fp-change-op" key={i}>
                  <Choice
                    aria-label={`操作类型 ${i + 1}`}
                    items={kinds.map(value => ({ value, label: kindLabels[value] }))}
                    value={op.kind}
                    onValueChange={kind => setOps(current => current.map((x, n) => n === i ? { ...x, kind } : x))}
                  />
                  <label>路径<input required value={op.path} onChange={e => setOps(current => current.map((x, n) => n === i ? { ...x, path: e.target.value } : x))} /></label>
                  {op.kind === 'rename' && <label>新路径<input required value={op.to || ''} onChange={e => setOps(current => current.map((x, n) => n === i ? { ...x, to: e.target.value } : x))} /></label>}
                  {(op.kind === 'add' || op.kind === 'modify') && (
                    <label>完整新文本<textarea required value={op.content || ''} onChange={e => setOps(current => current.map((x, n) => n === i ? { ...x, content: e.target.value } : x))} /></label>
                  )}
                  {ops.length > 1 && <Button type="button" onClick={() => setOps(current => current.filter((_, n) => n !== i))}>移除此文件</Button>}
                </div>
              ))}
              <Button type="button" onClick={() => setOps(current => [...current, { kind: 'modify', path: '', content: '' }])}>添加文件</Button>
              </>}
              <Button type="submit" variant="filled" disabled={busy || !index.enabled || (executor === 'aliyun' && (!agentInfo.ready || !selection.path.trim() || !Number.isInteger(Number(selection.start)) || Number(selection.start)<1 || !Number.isInteger(Number(selection.end)) || Number(selection.end)<Number(selection.start)))}>预览任务</Button>
            </form>
          )}
          {task && (
            <article className="fp-change-task">
              <div className="project" title={task.id}>修改任务 #{task.id.slice(0,8)} <span className="status">{statusLabels[task.status] || task.status}</span></div>
              <h2>{task.goal}</h2>
              <p className="fp-location">仓库　{task.root}</p>
              {task.workspace && <p className="fp-location">工作区　{task.workspace}</p>}
              <p>起点　<strong>{task.branch}</strong>　<code title={task.head}>{task.head.slice(0,12)}</code></p>
              <p>目标　<strong>{task.target}</strong>　{task.target_old ? '快进自 ' + task.target_old.slice(0,12) : '新建本地分支'}</p>
              {task.candidate && <p>候选　<code title={task.candidate}>{task.candidate.slice(0,12)}</code></p>}
              {task.delivered && <p>已交付分支　{task.delivered}</p>}
              <details className="local-changes">
                <summary>原仓库有 {task.changes?.length || 0} 条本地变化，这些未提交修改不会带入任务</summary>
                <pre>{task.changes?.join('\n') || '无'}</pre>
              </details>
              <p>验收要求：{task.acceptance}</p>
              {task.executor === 'aliyun' && <section className="fp-agent-draft">
                <h3>阿里云代码修改 Agent</h3>
                <p>执行者：阿里云代码修改 Agent　模型：{task.agent?.model || '未提供'}</p>
                <p>目标位置：{task.selection?.path}:{task.selection?.start}-{task.selection?.end}（只替换选中行）</p>
                <p>一次调用，可能计费。最多输出 {task.agent.max_tokens} tokens，无重试、无工具。请求发出后取消仍可能计费。</p>
                {task.agent?.destination && <p>目的地：{task.agent.destination}</p>}
                <details open={task.status === 'draft'}>
                  <summary>外发消息</summary>
                  {task.agent?.messages?.map((message,i) => <div key={i}><strong>{message.role}</strong><pre>{message.content}</pre></div>)}
                </details>
                {task.usage && <p>用量　{task.usage.total_tokens ?? '未知'} tokens（输入 {task.usage.prompt_tokens ?? '未知'}，输出 {task.usage.completion_tokens ?? '未知'}）</p>}
                {task.status === 'draft' && <label className="fp-agent-confirm"><input type="checkbox" checked={agentConfirmed} onChange={e => setAgentConfirmed(e.target.checked)} />我已检查上述消息、目标行及一次调用说明，确认启动</label>}
              </section>}
              <p>验证证据：未验证（没有可核实的测试证据）</p>
              {task.status === 'produced' && <p>保留将新建 codex/keep-{task.id} 分支；接受或保留后会清理干净的任务工作区。</p>}
              {task.error && <p role="alert">{task.error}</p>}
              {task.status === 'draft' && task.ops?.map((op, i) => (
                <section className="fp-change-op-detail" key={i}>
                  <h3>{kindLabels[op.kind] || op.kind}：{op.path}{op.to ? ` → ${op.to}` : ''}</h3>
                  {op.sha256 && <p>原文件 SHA-256　{op.sha256}</p>}
                  {(op.kind === 'add' || op.kind === 'modify') && <><h4>完整新文本</h4><pre>{op.content ?? '未提供'}</pre></>}
                </section>
              ))}
              {task.extras?.length > 0 && <p>额外文件：{task.extras.join('、')}</p>}
              {diffError && <p role="alert">差异未能读取：{diffError} 接受和保留已禁用。</p>}
              {diff.map((file, i) => (
                <details key={i} open={diff.length === 1}>
                  <summary>{kindLabels[file.kind] || file.kind}：{file.path}{file.to ? ` → ${file.to}` : ''}{file.binary ? '（二进制，无法预览）' : ''}</summary>
                  <Patch file={file}/>
                </details>
              ))}
              <p>已接受或保留的任务仍可从列表回看。稍后处理会返回任务列表。</p>
              <Button disabled={busy} onClick={() => { setTask(null); setConfirm(''); setDiff([]); taskRequest.current += 1; clearTimeout(pollTimer.current); refresh() }}>稍后处理 / 返回列表</Button>
              {confirm && <p className="aliyun-warning" role="alert">{confirm === 'discard'
                ? '确认放弃本次成果并清理本任务工作区？'
                : '确认将未验证的候选提交交付到本地分支 ' + (confirm === 'keep' ? 'codex/keep-' + task.id : task.target) + '？'}</p>}
              {index.enabled && (
                <div className="fp-change-actions">
                  {task.status === 'draft' && <Button disabled={busy || (task.executor === 'aliyun' && !agentConfirmed)} onClick={() => act('attempts')}>{task.executor === 'aliyun' ? '启动阿里云 Agent' : '启动离线样本'}</Button>}
                  {['failed', 'cancelled', 'interrupted'].includes(task.status) && <p>如需重试，请重新预览并创建新任务。</p>}
                  {task.status === 'running' && <Button disabled={busy} onClick={() => act('cancel')}>取消</Button>}
                  {task.status === 'produced' && <>
                    <Button variant="filled" disabled={busy || !reviewable} onClick={() => act('accept')}>{confirm === 'accept' ? '再次确认接受' : '接受成果'}</Button>
                    <Button disabled={busy || !reviewable} onClick={() => act('keep')}>{confirm === 'keep' ? '再次确认保留' : '保留为成果分支'}</Button>
                    <Button disabled={busy} onClick={() => act('discard')}>{confirm === 'discard' ? '再次确认：放弃' : '放弃成果'}</Button>
                  </>}
                  {['draft', 'failed', 'cancelled', 'interrupted'].includes(task.status) && <Button disabled={busy} onClick={() => act('discard')}>{confirm === 'discard' ? '再次确认：放弃' : '放弃任务'}</Button>}
                </div>
              )}
            </article>
          )}
          {!task && (
            <Glass className="list">
              {index.items.map(item => (
                <button className="fp-row row" key={item.id} onClick={() => loadTask(item.id).catch(e => setError(e.message))}>
                  <span>{item.goal}<small>{item.executor === 'aliyun' ? `阿里云 Agent · ${item.usage?.total_tokens ?? item.usage?.total ?? '用量待回传'}` : '手动离线'}</small></span><span className="status">{statusLabels[item.status] || item.status}</span>
                </button>
              ))}
            </Glass>
          )}
          <p role="alert">{error}</p>
        </div>
      )}
    </section>
  )
}
