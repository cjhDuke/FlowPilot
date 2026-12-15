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
  queued: '排队中',
  running: '审查中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  interrupted: '已中断',
}

const deliveryLabels = {
  pending: '待送达',
  returned: '结果已返回',
  delivery_failed: '转交失败',
  delivered: '已送达',
  unknown: '未知',
}

const verdictLabels = {
  approve: '通过',
  request_changes: '建议修改',
  comment: '评论',
  none: '无结论',
}

const severityLabels = {
  blocker: '阻塞',
  major: '严重',
  minor: '一般',
  question: '疑问',
}

const dispositionLabels = {
  pending: '待处理',
  accepted: '已采纳',
  rejected: '已拒绝',
  needs_clarification: '待确认',
}

const redact = (value) =>
  String(value || '')
    .replace(/(?:Bearer\s+)[A-Za-z0-9._~+/-]+/gi, 'Bearer [已脱敏]')
    .replace(/(?:api[_-]?key|token|password|secret)(\s*[:=]\s*)[^\s,;]+/gi, '$1[已脱敏]')
    .replace(/(?:[A-Z]:\\Users\\|\/home\/)[^\s\r\n]*/gi, '[本机路径已脱敏]')
    .slice(0, 12000)

function toReviewerList(raw) {
  if (!raw) return []
  if (Array.isArray(raw)) return raw
  if (typeof raw === 'object') return Object.values(raw)
  return []
}

export function PeerReview({ task, token, call, onRevised, readOnly = false }) {
  const [reviewersResp, setReviewersResp] = useState(null)
  const [listResp, setListResp] = useState({ enabled: true, reviews: [], has_unresolved_blockers: false })
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')

  const [selectedTool, setSelectedTool] = useState('')
  const [questions, setQuestions] = useState('')
  const [previewData, setPreviewData] = useState(null)
  const [previewing, setPreviewing] = useState(false)
  const [confirmExternal, setConfirmExternal] = useState(false)
  const [starting, setStarting] = useState(false)

  const [findingNotes, setFindingNotes] = useState({})
  const [actionBusy, setActionBusy] = useState(false)
  const [reviseNote, setReviseNote] = useState('')
  const [reviseExecutor, setReviseExecutor] = useState('')
  const [revising, setRevising] = useState(false)
  const [redelivering, setRedelivering] = useState({})

  const timerRef = useRef(null)
  const mountedRef = useRef(true)
  const changeId = task?.id

  const reviewersList = useMemo(() => toReviewerList(reviewersResp?.reviewers), [reviewersResp])
  const reviews = listResp.reviews || []

  const loadReviews = useCallback(async () => {
    if (!changeId) return null
    const data = await call(`/changes/${encodeURIComponent(changeId)}/peer-reviews`, token)
    if (mountedRef.current && data) {
      setListResp(data)
    }
    return data
  }, [changeId, token, call])

  const loadAll = useCallback(async () => {
    if (!changeId) return
    setLoading(true)
    try {
      const [revs, list] = await Promise.all([
        readOnly ? Promise.resolve(null) : call('/tools/reviewers', token).catch(() => ({ enabled: true, reviewers: {} })),
        call(`/changes/${encodeURIComponent(changeId)}/peer-reviews`, token).catch(() => ({ enabled: true, reviews: [], has_unresolved_blockers: false })),
      ])
      if (!mountedRef.current) return
      if (revs) setReviewersResp(revs)
      if (list) setListResp(list)
      setError('')
    } catch (e) {
      if (mountedRef.current) setError(e.message || '加载独立审查记录失败')
    } finally {
      if (mountedRef.current) setLoading(false)
    }
  }, [changeId, token, call, readOnly])

  useEffect(() => {
    mountedRef.current = true
    loadAll()
    return () => {
      mountedRef.current = false
      clearTimeout(timerRef.current)
    }
  }, [loadAll])

  useEffect(() => {
    clearTimeout(timerRef.current)
    const hasActive = reviews.some((r) => r.status === 'queued' || r.status === 'running')
    if (!hasActive || !changeId) return
    timerRef.current = setTimeout(() => {
      loadReviews().catch(() => {})
    }, 1500)
    return () => clearTimeout(timerRef.current)
  }, [reviews, changeId, loadReviews])

  useEffect(() => {
    if (reviewersList.length > 0 && !selectedTool) {
      const readyCross = reviewersList.find((r) => r.ready && r.cross_tool)
      const readyAny = reviewersList.find((r) => r.ready)
      setSelectedTool((readyCross || readyAny || reviewersList[0]).id)
    }
  }, [reviewersList, selectedTool])

  async function handlePreview() {
    if (!changeId || !selectedTool) return
    setPreviewing(true)
    setError('')
    setSuccess('')
    try {
      const res = await call(`/changes/${encodeURIComponent(changeId)}/peer-reviews/preview`, token, {
        method: 'POST',
        body: JSON.stringify({ reviewer_tool: selectedTool, questions }),
      })
      setPreviewData(res)
      setConfirmExternal(false)
    } catch (e) {
      setError(e.message || '生成交接包预览失败')
    } finally {
      setPreviewing(false)
    }
  }

  async function handleStart() {
    if (!changeId || !previewData) return
    const reviewId = previewData.id || previewData.review_id
    if (previewData.allow_external_required && !confirmExternal) {
      setError('请先确认外部审查数据发送范围')
      return
    }
    setStarting(true)
    setError('')
    setSuccess('')
    try {
      await call(`/changes/${encodeURIComponent(changeId)}/peer-reviews/${encodeURIComponent(reviewId)}/start`, token, {
        method: 'POST',
        body: JSON.stringify({
          request_id: crypto.randomUUID(),
          confirmation: previewData.confirmation,
          confirmed: true,
          allow_external: Boolean(previewData.allow_external_required && confirmExternal),
        }),
      })
      setPreviewData(null)
      setConfirmExternal(false)
      setSuccess('已提交独立只读审查队列')
      await loadReviews()
    } catch (e) {
      setError(e.message || '发起独立审查失败')
    } finally {
      setStarting(false)
    }
  }

  async function handleRedeliver(reviewId) {
    if (!changeId || !reviewId) return
    setRedelivering((prev) => ({ ...prev, [reviewId]: true }))
    setError('')
    setSuccess('')
    try {
      await call(`/changes/${encodeURIComponent(changeId)}/peer-reviews/${encodeURIComponent(reviewId)}/redeliver`, token, {
        method: 'POST',
        body: JSON.stringify({ request_id: crypto.randomUUID() }),
      })
      setSuccess('已仅重试转交并送达审查结果（未重跑审查器）')
      await loadReviews()
    } catch (e) {
      setError(e.message || '重试转交失败')
    } finally {
      setRedelivering((prev) => ({ ...prev, [reviewId]: false }))
    }
  }

  async function handleFindingDecision(reviewId, findingId, disposition) {
    const rationale = (findingNotes[findingId] || '').trim()
    if ((disposition === 'rejected' || disposition === 'needs_clarification') && !rationale) {
      setError('拒绝或标记待确认时请先填写理由，保留分歧依据。')
      return
    }
    setActionBusy(true)
    setError('')
    setSuccess('')
    try {
      await call(
        `/changes/${encodeURIComponent(changeId)}/peer-reviews/${encodeURIComponent(reviewId)}/findings/${encodeURIComponent(findingId)}`,
        token,
        {
          method: 'POST',
          body: JSON.stringify({ disposition, rationale }),
        }
      )
      setSuccess('审查意见处置已保存')
      await loadReviews()
    } catch (e) {
      setError(e.message || '保存处置失败')
    } finally {
      setActionBusy(false)
    }
  }

  async function handleHandoffRevise(reviewId) {
    if (!changeId || !reviewId || !task?.digest) return
    setRevising(true)
    setError('')
    setSuccess('')
    try {
      const nextTask = await call(
        `/changes/${encodeURIComponent(changeId)}/peer-reviews/${encodeURIComponent(reviewId)}/handoff-revise`,
        token,
        {
          method: 'POST',
          body: JSON.stringify({
            request_id: crypto.randomUUID(),
            digest: task.digest,
            confirmed: true,
            extra_note: reviseNote,
            executor: reviseExecutor,
          }),
        }
      )
      setReviseNote('')
      setSuccess('已汇总采纳意见并退回开发修正')
      if (onRevised && nextTask) onRevised(nextTask)
    } catch (e) {
      setError(e.message || '退回修正失败')
    } finally {
      setRevising(false)
    }
  }

  if (!task) return null

  const reviewerItems = reviewersList.length > 0
    ? reviewersList.map((r) => ({
        value: r.id,
        label: `${r.label || r.id} · ${r.ready ? '就绪' : '未就绪'}`,
      }))
    : [{ value: 'aliyun', label: '阿里云模型（跨工具只读审查）' }]

  const selectedMeta = reviewersList.find((r) => r.id === selectedTool)
  const executorItems = [
    { value: '', label: `保持原开发执行器（${task.executor || 'codex'}）` },
    { value: 'codex', label: '切换至本机 Codex（新会话）' },
    { value: 'aliyun', label: '切换至阿里云模型（新会话）' },
  ]

  return (
    <section className="fp-peer-review" aria-label="跨 Agent 独立审查与可追踪交接">
      <header className="fp-review-head">
        <div>
          <h3>独立审查与交接</h3>
          <p>按需委派第二个独立只读 Agent 审查当前候选快照，逐条处置意见并追踪交接。</p>
        </div>
        <Button size="sm" disabled={loading} onClick={loadAll}>
          {loading ? '刷新中…' : '刷新审查'}
        </Button>
      </header>

      {listResp.has_unresolved_blockers && (
        <div className="fp-stale-banner fp-blocker-banner" role="alert">
          存在未处理的阻塞级（blocker）独立审查意见，建议逐条处置后再决定是否接受变更。
        </div>
      )}

      {error && <p className="fp-error" role="alert">{redact(error)}</p>}
      {success && <p className="fp-success" role="status">{success}</p>}

      {!readOnly && listResp.enabled !== false && (
        <div className="fp-peer-init">
          <div className="fp-peer-row">
            <Choice
              aria-label="选择独立审查工具"
              items={reviewerItems}
              value={selectedTool || reviewerItems[0].value}
              onValueChange={(val) => { setSelectedTool(val); setPreviewData(null) }}
            />
            <Button size="sm" disabled={previewing || !selectedTool || (selectedMeta && !selectedMeta.ready)} onClick={handlePreview}>
              {previewing ? '生成交接包…' : '预览交接包'}
            </Button>
          </div>
          {selectedMeta && !selectedMeta.ready && (
            <p className="fp-peer-hint">{selectedMeta.reason || '所选审查工具尚未就绪。'}</p>
          )}
          <textarea
            aria-label="待审查者回答的问题"
            className="fp-peer-textarea"
            value={questions}
            onChange={(e) => setQuestions(e.target.value)}
            placeholder="可选：向独立审查者提出需要重点核查的问题…"
          />

          {previewData && (
            <div className="fp-peer-preview">
              <h4>交接包核对</h4>
              <p>外发去向：{previewData.destination}</p>
              <p>权限边界：{previewData.package?.allowed_operations}</p>
              <p>
                绑定快照：<code>{String(previewData.snapshot || '').slice(0, 12)}</code> ·
                变更文件 {previewData.package?.diff_files?.length || 0} 个 ·
                {previewData.cross_tool ? '跨工具独立审查' : '同工具独立会话（不替代跨工具验收）'}
              </p>
              <details>
                <summary>查看完整交接 Diff 与独立开发者说明</summary>
                <h5>开发者说明（后置核对项）</h5>
                <pre>{redact(previewData.package?.dev_summary || '')}</pre>
                <h5>变更 Diff</h5>
                <pre>{redact(previewData.package?.diff || '')}</pre>
              </details>
              {previewData.allow_external_required && (
                <label className="fp-peer-check">
                  <input
                    type="checkbox"
                    checked={confirmExternal}
                    onChange={(e) => setConfirmExternal(e.target.checked)}
                  />
                  <span>我已核对交接包内容与只读约束，同意发送给该独立审查器</span>
                </label>
              )}
              <div className="fp-peer-actions">
                <Button
                  size="sm"
                  variant="filled"
                  disabled={starting || (previewData.allow_external_required && !confirmExternal)}
                  onClick={handleStart}
                >
                  {starting ? '正在发起…' : '确认发起独立审查'}
                </Button>
                <Button size="sm" onClick={() => setPreviewData(null)}>取消预览</Button>
              </div>
            </div>
          )}
        </div>
      )}

      {reviews.length === 0 ? (
        <p className="fp-peer-empty">尚未发起独立审查（按需开启，不阻塞正常 S3 验收）。</p>
      ) : (
        <div className="fp-peer-list">
          {reviews.map((rev) => {
            const canDecide = !readOnly && !rev.stale && rev.delivery_status === 'delivered'
            return (
              <article key={rev.id} className="fp-peer-card">
                {rev.stale && (
                  <div className="fp-stale-banner" role="status">
                    已过期 · 适用于旧快照 <code>{String(rev.applies_to_snapshot || '').slice(0, 12)}</code>，当前候选已变更
                  </div>
                )}
                <div className="fp-peer-card-head">
                  <strong>
                    {rev.reviewer_tool} · {rev.cross_tool ? '跨工具' : '同工具对照'}
                  </strong>
                  <span>
                    {statusLabels[rev.status] || rev.status} · 交接：{deliveryLabels[rev.delivery_status] || rev.delivery_status} · 结论：{verdictLabels[rev.verdict] || rev.verdict}
                  </span>
                </div>
                <p className="fp-peer-meta">
                  模型：{rev.reviewer_model || '未知'} ·
                  用量：{rev.usage?.total_tokens != null ? `${rev.usage.total_tokens} tokens` : '用量未知'} ·
                  耗时：{rev.duration_ms ? `${(rev.duration_ms / 1000).toFixed(1)}s` : '—'}
                </p>
                {rev.error && <p className="fp-error">{redact(rev.error)}</p>}
                {rev.delivery_status === 'delivery_failed' && !readOnly && (
                  <div className="fp-peer-actions">
                    <Button size="sm" variant="filled" disabled={!!redelivering[rev.id]} onClick={() => handleRedeliver(rev.id)}>
                      {redelivering[rev.id] ? '正在重试转交…' : '仅重试转交（不重跑审查）'}
                    </Button>
                  </div>
                )}
                {rev.summary && <p className="fp-peer-summary">{rev.summary}</p>}
                {rev.missed_requirements?.length > 0 && (
                  <div className="fp-peer-missed">
                    <strong>疑似漏测需求：</strong>
                    <ul>
                      {rev.missed_requirements.map((m, idx) => <li key={idx}>{m}</li>)}
                    </ul>
                  </div>
                )}
                {rev.dev_summary_check && <p className="fp-peer-meta">开发者说明核对：{rev.dev_summary_check}</p>}

                {rev.findings?.length > 0 && (
                  <div className="fp-finding-list">
                    {rev.findings.map((f) => (
                      <div key={f.id} className="fp-finding">
                        <div className="fp-finding-head">
                          <span className="fp-severity" data-severity={f.severity}>
                            {severityLabels[f.severity] || f.severity}
                          </span>
                          <strong>{f.title}</strong>
                          <span className="fp-finding-loc">
                            {f.path}{f.line_start ? `:${f.line_start}${f.line_end && f.line_end !== f.line_start ? '-' + f.line_end : ''}` : ''}
                          </span>
                          <span className="fp-finding-state">{dispositionLabels[f.disposition] || f.disposition}</span>
                        </div>
                        <p><strong>依据：</strong>{f.evidence}</p>
                        <p><strong>影响：</strong>{f.impact}</p>
                        <p><strong>建议：</strong>{f.suggestion}</p>
                        {f.rationale && <p className="fp-finding-rationale"><strong>负责人理由：</strong>{f.rationale}</p>}
                        {canDecide && (
                          <div className="fp-finding-controls">
                            <input
                              type="text"
                              aria-label={`${f.title} 处置理由`}
                              value={findingNotes[f.id] ?? f.rationale ?? ''}
                              onChange={(e) => setFindingNotes((prev) => ({ ...prev, [f.id]: e.target.value }))}
                              placeholder="填写处置理由（拒绝或待确认时必填）"
                            />
                            <Button size="sm" disabled={actionBusy} onClick={() => handleFindingDecision(rev.id, f.id, 'accepted')}>采纳</Button>
                            <Button size="sm" disabled={actionBusy} onClick={() => handleFindingDecision(rev.id, f.id, 'rejected')}>拒绝</Button>
                            <Button size="sm" disabled={actionBusy} onClick={() => handleFindingDecision(rev.id, f.id, 'needs_clarification')}>待确认</Button>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {canDecide && (
                  <div className="fp-peer-revise">
                    <Choice
                      aria-label="选择退回修正执行器"
                      items={executorItems}
                      value={reviseExecutor}
                      onValueChange={setReviseExecutor}
                    />
                    <input
                      type="text"
                      aria-label="退回修正补充说明"
                      value={reviseNote}
                      onChange={(e) => setReviseNote(e.target.value)}
                      placeholder="可选：补充退回修正要求"
                    />
                    <Button size="sm" variant="filled" disabled={revising} onClick={() => handleHandoffRevise(rev.id)}>
                      {revising ? '正在退回…' : '汇总已采纳意见并退回修正'}
                    </Button>
                  </div>
                )}

                {rev.events?.length > 0 && (
                  <details className="fp-peer-events">
                    <summary>交接追踪记录（{rev.events.length} 条）</summary>
                    <ul>
                      {rev.events.map((ev) => (
                        <li key={ev.seq}>
                          #{ev.seq} {ev.event_type} · {ev.actor} → {ev.target || 'workbench'} · 确认：{ev.ack_status}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </article>
            )
          })}
        </div>
      )}
    </section>
  )
}
