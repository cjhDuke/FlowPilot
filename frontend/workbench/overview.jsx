import React, { useCallback, useEffect, useRef, useState } from 'react'
import { createGlisse } from '/vendor/glisse.js'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createControls } from '/controls.js'

const glass = createGlisse(React, runtime, dom)
const { Button } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)

const statusLabels = {
  draft: '草稿', running: '运行中', queued: '排队中', produced: '等你验收',
  failed: '失败', cancelled: '已取消', accepted: '已接受', kept: '已保留',
  discarded: '已放弃', interrupted: '中断待恢复', uncertain: '状态未知（可能仍在运行）',
  cancel_uncertain: '取消状态未知', cancelling: '正在取消', delivering: '正在交付',
  pending_confirm: '待确认',
}

const kindLabels = {
  read: '只读分析', modify: '副本修改', check: '自动检查', add: '新增', delete: '删除', rename: '重命名', peer_review: '独立审查', workstream: '并行工作流'
}

export function Overview({ token, call, onOpenProject, onOpenTask, onOpenChange }) {
  const [overviewData, setOverviewData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [handoffItem, setHandoffItem] = useState(null)
  const [handoffLoading, setHandoffLoading] = useState(false)
  const [handoffError, setHandoffError] = useState('')
  const [copied, setCopied] = useState(false)
  const [actionMessage, setActionMessage] = useState('')
  const pollRef = useRef(null)

  const loadOverview = useCallback(async () => {
    try {
      const data = await call('/overview', token)
      setOverviewData(data)
      setError('')
    } catch (e) {
      setError(e.message || '无法加载总览数据')
    }
  }, [token, call])

  useEffect(() => {
    setLoading(true)
    loadOverview().finally(() => setLoading(false))

    pollRef.current = setInterval(() => {
      loadOverview()
    }, 2500)

    return () => {
      if (pollRef.current) clearInterval(pollRef.current)
    }
  }, [loadOverview])

  async function handleConcurrencyChange(v) {
    try {
      const res = await call('/scheduler/config', token, {
        method: 'PUT',
        body: JSON.stringify({ max_concurrency: Number(v) })
      })
      await loadOverview()
      setActionMessage('并发上限已更新至 ' + (res?.max_concurrency ?? v))
      setTimeout(() => setActionMessage(''), 3000)
    } catch (e) {
      setError(e.message || '更新并发上限失败')
    }
  }

  async function handleCancelQueue(qId) {
    try {
      const res = await call('/queue/' + encodeURIComponent(qId) + '/cancel', token, {
        method: 'POST'
      })
      setActionMessage(res?.message || '已发送取消请求')
      await loadOverview()
      setTimeout(() => setActionMessage(''), 3000)
    } catch (e) {
      setError(e.message || '取消队列条目失败')
    }
  }

  async function handleResolveItem(kind, itemId, action) {
    try {
      const res = await call('/items/' + encodeURIComponent(kind) + '/' + encodeURIComponent(itemId) + '/resolve', token, {
        method: 'POST',
        body: JSON.stringify({ action })
      })
      if (res?.next_step) {
        setActionMessage('已处理: ' + res.next_step)
      } else {
        setActionMessage('处理成功')
      }
      await loadOverview()
      setTimeout(() => setActionMessage(''), 4000)
    } catch (e) {
      setError(e.message || '解析项失败')
    }
  }

  async function handleFetchHandoff(kind, itemId, title) {
    setHandoffLoading(true)
    setHandoffError('')
    setCopied(false)
    try {
      const res = await call('/items/' + encodeURIComponent(kind) + '/' + encodeURIComponent(itemId) + '/handoff', token)
      setHandoffItem({ id: itemId, kind, markdown: res.markdown || res.content || '', title: title || '交接摘要' })
    } catch (e) {
      setHandoffError(e.message || '无法获取交接摘要')
    } finally {
      setHandoffLoading(false)
    }
  }

  function copyHandoffText() {
    if (!handoffItem) return
    navigator.clipboard?.writeText(handoffItem.markdown).then(() => {
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    }).catch(() => {
      setHandoffError('复制失败，请手动选择复制')
    })
  }

  const schedulerData = overviewData?.scheduler || {}
  const runningCount = overviewData?.running_count ?? schedulerData.running_count ?? 0
  const queuedCount = overviewData?.queued_count ?? schedulerData.queued_count ?? 0
  const inbox = overviewData?.inbox || []
  const queue = overviewData?.queue || []
  const projects = overviewData?.projects || []
  const recentResults = overviewData?.recent_results || overviewData?.recent || []
  const maxConcurrency = String(
    overviewData?.max_concurrency ?? schedulerData.max_concurrency ?? 2
  )

  return (
    <div className="fp-ov-root" aria-label="任务总览视图">
      {actionMessage && <div className="fp-ov-toast" role="status">{actionMessage}</div>}
      {error && <div className="fp-ov-error" role="alert">{error}</div>}

      <section className="fp-ov-bar" aria-label="调度器状态栏">
        <div className="fp-ov-metrics">
          <span className="fp-metric-badge running">运行中: <strong>{runningCount}</strong></span>
          <span className="fp-metric-badge queued">排队中: <strong>{queuedCount}</strong></span>
          <span className="fp-metric-badge inbox">待处理收件箱: <strong>{inbox.length}</strong></span>
        </div>
        <div className="fp-ov-controls">
          <label className="fp-ov-choice-label">
            全局并发上限
            <Choice
              aria-label="全局并发上限"
              value={maxConcurrency}
              onValueChange={handleConcurrencyChange}
              items={[
                { value: '1', label: '并发 1' },
                { value: '2', label: '并发 2' },
                { value: '3', label: '并发 3' },
                { value: '4', label: '并发 4' }
              ]}
            />
          </label>
          <Button size="sm" onClick={loadOverview} disabled={loading}>
            {loading ? '刷新中…' : '刷新'}
          </Button>
        </div>
      </section>

      <section className="fp-ov-section" aria-label="待你处理收件箱">
        <h2>待你处理收件箱 (Inbox)</h2>
        {inbox.length === 0 ? (
          <p className="fp-ov-empty">当前没有需要您处理的待办事项。</p>
        ) : (
          <div className="fp-ov-list">
            {inbox.map((item, idx) => {
              const statusText = statusLabels[item.status] || item.status
              const kindText = kindLabels[item.kind] || item.kind
              const isProducedOrDraft = item.status === 'produced' || item.status === 'draft' || item.status === 'pending_confirm'
              const isInterruptedOrUncertain = ['interrupted', 'uncertain', 'cancel_uncertain'].includes(item.status)

              return (
                <div key={item.item_id || idx} className="fp-ov-card inbox-card">
                  <div className="fp-card-header">
                    <span className="fp-proj-name">{item.repository_name || item.repository_id}</span>
                    <span className={`fp-status-badge ${item.status}`}>{statusText}</span>
                    <span className="fp-kind-tag">{kindText}</span>
                  </div>
                  <div className="fp-card-body">
                    <p className="fp-task-goal"><strong>目标：</strong>{item.goal || item.title || '未命名任务'}</p>
                    {item.block_reason && <p className="fp-block-reason"><strong>阻塞/等待原因：</strong>{item.block_reason}</p>}
                  </div>
                  <div className="fp-card-actions">
                    {isProducedOrDraft && (
                      <Button size="sm" onClick={() => {
                        if (item.kind === 'change' || item.is_change) {
                          onOpenChange?.(item.repository_id, item.item_id)
                        } else {
                          onOpenTask?.(item.repository_id, item.item_id)
                        }
                      }}>
                        前往处理
                      </Button>
                    )}
                    {isInterruptedOrUncertain && (
                      <>
                        <Button size="sm" variant="secondary" onClick={() => handleResolveItem(item.kind, item.item_id, 'keep')}>
                          保留产物
                        </Button>
                        <Button size="sm" variant="secondary" onClick={() => handleResolveItem(item.kind, item.item_id, 'restart')}>
                          重新启动
                        </Button>
                        <Button size="sm" variant="danger" onClick={() => handleResolveItem(item.kind, item.item_id, 'discard')}>
                          放弃
                        </Button>
                      </>
                    )}
                    <Button size="sm" variant="outline" onClick={() => handleFetchHandoff(item.kind, item.item_id, item.goal)}>
                      交接摘要
                    </Button>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </section>

      <section className="fp-ov-section" aria-label="运行与排队队列">
        <h2>运行与排队队列 (Queue)</h2>
        {queue.length === 0 ? (
          <p className="fp-ov-empty">当前队列为空。</p>
        ) : (
          <div className="fp-ov-list">
            {queue.map((q, idx) => {
              const statusText = statusLabels[q.status] || q.status
              const kindText = kindLabels[q.kind] || q.kind
              const isCancelUncertain = q.status === 'cancel_uncertain'

              return (
                <div key={q.id || idx} className={`fp-ov-card queue-card ${q.status}`}>
                  <div className="fp-card-header">
                    <span className="fp-proj-name">{q.repository_name || q.repository_id}</span>
                    <span className={`fp-status-badge ${q.status}`}>{statusText}</span>
                    <span className="fp-kind-tag">{kindText}</span>
                    {q.pid && <span className="fp-pid">PID: {q.pid}</span>}
                  </div>
                  <div className="fp-card-body">
                    <p className="fp-task-goal"><strong>任务：</strong>{q.goal || q.title || q.id}</p>
                    {q.wait_reason && <p className="fp-wait-reason"><strong>排队原因：</strong>{q.wait_reason}</p>}
                    {isCancelUncertain && (
                      <div className="fp-risk-notice" role="alert">
                        ⚠️ 无法确认子进程已停止，暂不释放同仓库写锁或清理工作区。
                      </div>
                    )}
                  </div>
                  <div className="fp-card-actions">
                    {(q.status === 'queued' || q.status === 'running' || q.status === 'cancelling' || q.status === 'cancel_uncertain') && (
                      <Button size="sm" variant="danger" onClick={() => handleCancelQueue(q.id)}>
                        取消
                      </Button>
                    )}
                    <Button size="sm" variant="outline" onClick={() => handleFetchHandoff(q.kind || 'task', q.id, q.goal)}>
                      交接摘要
                    </Button>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </section>

      <div className="fp-ov-grid-two">
        <section className="fp-ov-section" aria-label="项目总览">
          <h2>项目总览</h2>
          {projects.length === 0 ? (
            <p className="fp-ov-empty">暂无绑定项目。</p>
          ) : (
            <div className="fp-ov-projects-grid">
              {projects.map((p, idx) => (
                <div key={p.id || idx} className="fp-project-card" onClick={() => onOpenProject?.(p.id)}>
                  <div className="fp-proj-title">{p.name || p.id}</div>
                  <div className="fp-proj-stats">
                    <span>运行: {p.running_count ?? p.running ?? 0}</span>
                    <span>排队: {p.queued_count ?? p.queued ?? 0}</span>
                    <span>待验收: {p.inbox_count ?? p.pending_review ?? 0}</span>
                  </div>
                  {(p.write_lock_blocked || p.write_blocked) && <div className="fp-lock-badge">写锁阻塞</div>}
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="fp-ov-section" aria-label="最近成果">
          <h2>最近成果</h2>
          {recentResults.length === 0 ? (
            <p className="fp-ov-empty">暂无最近成果。</p>
          ) : (
            <div className="fp-ov-list">
              {recentResults.map((r, idx) => (
                <div key={r.id || idx} className="fp-ov-card recent-card" onClick={() => {
                  if (r.kind === 'change' || r.is_change) {
                    onOpenChange?.(r.repository_id, r.id)
                  } else {
                    onOpenTask?.(r.repository_id, r.id)
                  }
                }}>
                  <div className="fp-card-header">
                    <span className="fp-proj-name">{r.repository_name || r.repository_id}</span>
                    <span className={`fp-status-badge ${r.status}`}>{statusLabels[r.status] || r.status}</span>
                  </div>
                  <p className="fp-task-goal">{r.goal || r.title}</p>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      {handoffItem && (
        <div className="fp-handoff-modal-backdrop" onClick={() => setHandoffItem(null)}>
          <div className="fp-handoff-modal" onClick={e => e.stopPropagation()} role="dialog" aria-label="交接摘要详情">
            <div className="fp-handoff-header">
              <h3>交接摘要：{handoffItem.title}</h3>
              <Button size="sm" variant="outline" onClick={() => setHandoffItem(null)}>关闭</Button>
            </div>
            {handoffLoading ? (
              <p>正在加载交接摘要…</p>
            ) : handoffError ? (
              <p className="fp-error" role="alert">{handoffError}</p>
            ) : (
              <>
                <pre className="fp-handoff-pre">{handoffItem.markdown}</pre>
                <div className="fp-handoff-footer">
                  <Button size="sm" onClick={copyHandoffText}>
                    {copied ? '已复制！' : '复制摘要'}
                  </Button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
