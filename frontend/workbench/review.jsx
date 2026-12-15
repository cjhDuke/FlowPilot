import React, { useCallback, useEffect, useRef, useState } from 'react'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { Checklist } from './checklist.jsx'
import { createGlisse } from '/vendor/glisse.js'

const { Button } = createGlisse(React, runtime, dom)
const labels = {
  not_run: '未运行',
  running: '运行中',
  passed: '通过',
  failed: '失败',
  blocked: '环境阻塞',
  skipped: '已跳过',
  stale: '已过期',
}
const localTime = value => value ? new Date(value).toLocaleString('zh-CN', {hour12:false}) : '—'
const redact = (value) =>
  String(value || '')
    .replace(/(?:Bearer\s+)[A-Za-z0-9._~+/-]+/gi, 'Bearer [已脱敏]')
    .replace(/(?:api[_-]?key|token|password|secret)(\s*[:=]\s*)[^\s,;]+/gi, '$1[已脱敏]')
    .replace(/(?:[A-Z]:\\Users\\|\/home\/)[^\s\r\n]*/gi, '[本机路径已脱敏]')
    .slice(0, 12000)

export function Review({ task, token, call, onAccept, onRevised, readOnly = false, reviewable = true }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [preview, setPreview] = useState(null)
  const [manualNote, setManualNote] = useState({})
  const [feedback, setFeedback] = useState('')
  const [acceptConfirm, setAcceptConfirm] = useState(null)
  const requestNumber = useRef(0)
  const timer = useRef(null)
  const mounted = useRef(true)
  const active = useRef(true)
  const base = `/changes/${encodeURIComponent(task.id)}/checks`
  const load = useCallback(async () => {
    const current = ++requestNumber.current
    const next = await call(base, token)
    if (!mounted.current || current !== requestNumber.current) return null
    setData(next)
    return next
  }, [base, token, call])
  const poll = useCallback(async () => {
    clearTimeout(timer.current)
    if (!active.current) return
    try {
      const next = await load()
      if (active.current && next?.running) timer.current = setTimeout(poll, 1200)
    } catch (e) {
      if (active.current) setError(e.message)
    }
  }, [load])
  useEffect(() => {
    mounted.current = true
    active.current = true
    poll()
    return () => {
      active.current = false
      mounted.current = false
      requestNumber.current += 1
      clearTimeout(timer.current)
    }
  }, [poll])
  async function refreshNow() {
    setError('')
    await poll()
  }
  async function request(path, body) {
    setBusy(true)
    setError('')
    try {
      const result = await call(base + path, token, { method: 'POST', body: JSON.stringify(body) })
      const current = await load()
      if (current?.running) timer.current = setTimeout(poll, 1200)
      return result
    } catch (e) {
      setError(e.message || '操作失败')
      throw e
    } finally {
      setBusy(false)
    }
  }
  async function previewCheck(item) {
    try {
      const result = await request('/preview', { check_id: item.id })
      setPreview({ item, ...result })
    } catch {}
  }
  async function runCheck() {
    if (!preview) return
    try {
      setPreview(null)
      setAcceptConfirm(null)
      await request('/runs', {
        check_id: preview.item.id,
        confirmation: preview.confirmation,
        confirmed: true,
        request_id: crypto.randomUUID(),
      })
    } catch {}
  }
  async function record(item, status) {
    const note = (manualNote[item.id] || '').trim()
    if (!note) {
      setError('人工记录必须填写说明。')
      return
    }
    try {
      setAcceptConfirm(null)
      await request('/manual', {
        check_id: item.id,
        snapshot: data?.snapshot || '',
        request_id: crypto.randomUUID(),
        status,
        note,
      })
    } catch {}
  }
  async function accept() {
    if (!reviewable || !data?.eligible || !data.approval) return
    if (!acceptConfirm || acceptConfirm.approval !== data.approval) {
      setAcceptConfirm({ approval: data.approval })
      return
    }
    try {
      setAcceptConfirm(null)
      await onAccept(data.approval)
    } catch (e) {
      setAcceptConfirm(null)
      await load().catch(() => {})
      setError(e.message || '审批已失效，请重新加载后确认')
    }
  }
  async function revise() {
    const text = feedback.trim()
    if (!text) {
      setError('请填写退回修正反馈。')
      return
    }
    setBusy(true)
    setError('')
    try {
      const next = await call(`/changes/${encodeURIComponent(task.id)}/revise`, token, {
        method: 'POST',
        body: JSON.stringify({
          digest: task.digest,
          request_id: crypto.randomUUID(),
          confirmed: true,
          feedback: text,
        }),
      })
      setAcceptConfirm(null)
      setPreview(null)
      onRevised(next)
    } catch (e) {
      setError(e.message || '退回修正失败')
    } finally {
      setBusy(false)
    }
  }
  const items = data?.items || []
  const required = items.filter((item) => item.required)
  const passed = required.filter((item) => item.status === 'passed').length
  const firstFailedItem = items.find((item) => item.status === 'failed' || item.status === 'blocked')
  const firstFailedId = firstFailedItem?.id || ''
  const feedbackRef = useRef(null)
  return (
    <section className="fp-review" aria-label="完整验收审阅">
      <header className="fp-review-head">
        <div>
          <h3>完整验收</h3>
          <p>
            需求：{task.goal} {task.acceptance && <>· 验收要求：{task.acceptance}</>}
          </p>
        </div>
        <span>
          {readOnly
            ? '验收归档'
            : '清单第 ' + (data?.revision ?? '—') + ' 版 · 必选通过 ' + passed + '/' + required.length}
        </span>
      </header>
      <div className="fp-review-toolbar">
        <span>{readOnly ? '只读历史证据' : data?.running ? '检查执行中，完成后自动更新' : '接受前会再次核对版本与证据'}</span>
        <Button size="sm" disabled={busy} onClick={refreshNow}>
          刷新验收记录
        </Button>
      </div>
      {!readOnly && data && !data.enabled && <p role="status">已停用新增检查，已有证据仍需满足接受条件。</p>}
      {!readOnly && data?.reason && <p className="fp-review-reason">当前说明：{data.reason}</p>}
      {readOnly && !task.verified && <p>已保留历史，未通过本阶段验收。</p>}
      {readOnly && task.verified && task.review && (
        <p>
          交付到 {task.delivered} · 核验快照 <code>{task.review.snapshot}</code> · 使用第{' '}
          {task.review.revision} 版清单
        </p>
      )}
      {!readOnly && data && !required.length && (
        <>
          <p>展开清单，选一种检查方式。保存后就能在这里验证改动。</p>
          <Checklist repoId={task.repository_id} token={token} call={call} onSaved={refreshNow} />
        </>
      )}
  {!readOnly &&
        items.map((item) => {
          const isFailedOrBlocked = item.status === 'failed' || item.status === 'blocked'
          return (
          <article className="fp-review-item" key={item.id}>
            <div className="fp-review-title">
              <strong>{item.name || item.title || item.id}</strong>
              <span className="fp-check-status" data-status={item.status}>
                {labels[item.status] || item.status}
              </span>
            </div>
            <p>要求：{item.requirement || item.description || '未提供'}</p>
            <p>
              {{ test: '测试', build: '构建', manual: '人工' }[item.kind]} · {item.required ? '必选' : '可选'}
              {item.status !== 'passed' && (
                <> · 风险：{item.required ? '未通过前无法接受' : '未验证，请自行评估'}</>
              )}
            </p>
            {['blocked', 'failed'].includes(item.status) && <p>失败原因：{item.latest?.reason}</p>}
            {item.latest?.baseline && item.status !== 'stale' && (
              <div className="fp-check-compare">
                <span>基准 <b>{labels[item.latest.baseline.status]}</b></span>
                <span>候选 <b>{labels[item.latest.candidate?.status] || '—'}</b></span>
                <span>{item.latest.classification}</span>
              </div>
            )}
            {item.status === 'stale' && <p>快照、清单或运行环境已变化，请重新验证。</p>}
            <details open={item.id === firstFailedId}>
              <summary>
                查看记录 · {localTime(item.latest?.created)}
              </summary>
              {item.latest && (
                <>
                  <p>{item.latest.note || item.latest.reason}</p>
                  {item.latest.baseline && (
                    <p>
                      基准：{labels[item.latest.baseline.status]} · 候选：
                      {labels[item.latest.candidate?.status] || '—'} · 结果：{item.latest.classification || '—'}
                    </p>
                  )}
                  <h4>基准输出</h4>
                  <pre>{redact(item.latest.baseline?.output || '')}</pre>
                  <h4>候选输出</h4>
                  <pre>{redact(item.latest.candidate?.output || item.latest.output || '')}</pre>
                </>
              )}
            </details>
            {item.kind === 'manual' && (
              <div className="fp-review-manual">
                <textarea
                  aria-label={`${item.name || item.id} 人工记录`}
                  value={manualNote[item.id] || ''}
                  onChange={(e) => setManualNote({ ...manualNote, [item.id]: e.target.value })}
                  placeholder="记录人工检查步骤与观察结果"
                />
                <Button size="sm" disabled={busy || !data.enabled || data.running || !!preview} onClick={() => record(item, 'passed')}>
                  记录人工通过
                </Button>
                <Button size="sm" disabled={busy || !data.enabled || data.running || !!preview} onClick={() => record(item, 'failed')}>
                  记录人工失败
                </Button>
              </div>
            )}
            <div className="fp-review-actions">
              {isFailedOrBlocked && (
                <>
                  <Button
                    size="sm"
                    onClick={() => {
                      const diffEl = document.getElementById('fp-change-diff')
                      if (diffEl) {
                        diffEl.scrollIntoView({ behavior: 'smooth' })
                        const firstDetails = diffEl.querySelector('details')
                        if (firstDetails) firstDetails.open = true
                      }
                    }}
                  >
                    查看对应差异
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => {
                      if (feedbackRef.current) {
                        feedbackRef.current.scrollIntoView({ behavior: 'smooth' })
                        feedbackRef.current.focus()
                      }
                    }}
                  >
                    填写修正意见
                  </Button>
                </>
              )}
              {item.kind !== 'manual' && (
                <Button
                  size="sm"
                  disabled={busy || !data?.enabled || data.running || !!preview}
                  onClick={() => previewCheck(item)}
                >
                  预览检查
                </Button>
              )}
              <Button
                size="sm"
                disabled={busy || !data.enabled || data.running || !!preview || item.status === 'running'}
                onClick={() =>
                  request('/manual', {
                    check_id: item.id,
                    snapshot: data?.snapshot || '',
                    request_id: crypto.randomUUID(),
                    status: 'skipped',
                    note: '审阅者选择跳过此项',
                  }).catch(() => {})
                }
              >
                跳过此项
              </Button>
            </div>
          </article>
        )})}
      <details className="fp-review-history" open={readOnly}>
        <summary>证据历史（{data?.history?.length || 0}）</summary>
        {(data?.history || []).map((run) => (
          <article key={run.id}>
            <strong>
              {run.name} · {labels[run.status] || run.status}
            </strong>
            <p>
              {localTime(run.created)} · {run.note || run.reason || '无补充说明'}
            </p>
            <p>
              清单第 {run.revision} 版 · {run.requirement} · 快照 <code>{run.snapshot}</code>
            </p>
            {task.review?.runs?.includes(run.id) && <p>本次交付采用的证据</p>}
            {run.argv?.length > 0 && (
              <p>
                命令参数 <code>{redact(JSON.stringify(run.argv))}</code> · 目录 {run.cwd} · {run.timeout} 秒
              </p>
            )}
            {run.invalid_reason && <p>证据失效原因：{run.invalid_reason}</p>}
            {run.classification && <p>{run.classification}</p>}
            {run.baseline && (
              <p>
                基准：{labels[run.baseline.status]}（退出码 {run.baseline.exit_code ?? '—'}） · 候选：
                {labels[run.candidate?.status] || '—'}（退出码 {run.candidate?.exit_code ?? '—'}）
              </p>
            )}
            {run.baseline && (
              <p>
                基准 {run.head} · {run.baseline.reason} · {localTime(run.baseline.started)} 至 {localTime(run.baseline.ended)}
              </p>
            )}
            {run.candidate && (
              <p>
                候选 {run.commit} · {run.candidate.reason} · {localTime(run.candidate.started)} 至 {localTime(run.candidate.ended)}
              </p>
            )}
            {run.description && (
              <details>
                <summary>执行环境</summary>
                <p>程序 {run.description.program}</p>
                <p>基准目录 {run.baseline?.cwd}</p>
                <p>候选目录 {run.candidate?.cwd}</p>
                <p>{run.description.permissions}</p>
              </details>
            )}
            <h4>基准输出</h4>
            <pre>{redact(run.baseline?.output || '')}</pre>
            <h4>候选输出</h4>
            <pre>{redact(run.candidate?.output || '')}</pre>
          </article>
        ))}
      </details>
      {!readOnly && (
        <div className="fp-review-actions">
          <Button
            variant="filled"
            disabled={busy || !reviewable || !data?.eligible || !data?.approval || !!preview}
            onClick={accept}
          >
            {acceptConfirm?.approval === data?.approval ? '再次点击确认接受' : '接受并交付'}
          </Button>
          <label className="fp-review-feedback">
            退回修正反馈
            <textarea
              ref={feedbackRef}
              aria-label="退回修正反馈"
              value={feedback}
              onChange={(e) => setFeedback(e.target.value)}
              placeholder="说明需要修正的内容"
            />
          </label>
          <Button disabled={busy || data?.running || !!preview || !feedback.trim()} onClick={revise}>
            退回修正
          </Button>
        </div>
      )}
      {preview && (
        <div className="fp-review-preview" role="dialog" aria-label="执行检查前预览">
          <h4>执行前预览确认</h4>
          <p>检查：{preview.item.name || preview.item.id}</p>
          <p>要求：{preview.requirement || preview.item.requirement}</p>
          <p>
            基准版本：{preview.head}（运行一次） · 候选版本：{preview.candidate}（运行一次）
          </p>
          <p>
            程序绝对路径：<code>{preview.program}</code>
          </p>
          <p>参数（按顺序）：</p>
          <ol>
            {(preview.argv || []).slice(1).map((arg, i) => (
              <li key={i}>
                <code>{redact(arg)}</code>
              </li>
            ))}
          </ol>
          <p>
            权限：{preview.permissions} · 超时：{preview.timeout}s · 工作目录：
            <code>{redact(preview.cwd)}</code>
          </p>
          <p>确认后将基准版与候选版各运行一次，并产生可追溯证据。</p>
          <Button variant="filled" disabled={busy} onClick={runCheck}>
            确认并运行此检查
          </Button>
          <Button disabled={busy} onClick={() => setPreview(null)}>
            取消预览
          </Button>
        </div>
      )}
      {error && (
        <p className="fp-check-error" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}
