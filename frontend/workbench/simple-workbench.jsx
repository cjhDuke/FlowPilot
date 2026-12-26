import React, { useEffect, useRef, useState } from 'react'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createGlisse } from '/vendor/glisse.js'
import { createControls } from '/controls.js'
import { createJellyCollapse } from '/sheet-motion.js'
import { Checklist } from './checklist.jsx'
import { Overview } from './overview.jsx'
import { Parallel } from './parallel.jsx'
import { Templates } from './templates.jsx'
import { Maintenance } from './maintenance.jsx'
import { Changes } from './changes.jsx'

const glass = createGlisse(React, runtime, dom)
const { Button, SegmentedControl } = glass
const { Choice } = createControls(React, glass, dom.createPortal, () => null)
const JellyCollapse = createJellyCollapse(React)

export function SimpleWorkbench({ token, repos, repoId, setRepoId, selected, tasks, changeItems, call, load, codeTool, onOpenSettings, proMode }) {
  const [bindPath, setBindPath] = useState('')
  const [bindLoading, setBindLoading] = useState(false)
  const [bindError, setBindError] = useState('')

  const [composerMode, setComposerMode] = useState('ask') // 'ask' or 'edit'
  const [goal, setGoal] = useState('')
  const [selectedFiles, setSelectedFiles] = useState([])
  const [filePickerOpen, setFilePickerOpen] = useState(false)
  const [fileSearch, setFileSearch] = useState('')

  // Subview for ProMode: null, 'overview', 'parallel', 'templates', 'maintenance'
  const [activeSubview, setActiveSubview] = useState(null)

  // Inline confirmation state
  const [previewData, setPreviewData] = useState(null)
  const [previewType, setPreviewType] = useState(null) // 'ask' or 'edit'
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewError, setPreviewError] = useState('')
  const [showFullPrompt, setShowFullPrompt] = useState(false)

  // Active running or active item details
  const [activeTaskId, setActiveTaskId] = useState('')
  const [activeTaskData, setActiveTaskData] = useState(null)
  const [activeChangeId, setActiveChangeId] = useState('')
  const [activeChangeData, setActiveChangeData] = useState(null)
  const [activeDiff, setActiveDiff] = useState(null)
  const [actionBusy, setActionBusy] = useState(false)
  const [actionMsg, setActionMsg] = useState('')

  const [settingsOpen, setSettingsOpen] = useState(false)
  const timelineRef = useRef(null)

  // Repo choices
  const repoChoices = [
    ...(repos || []).map((r) => ({
      value: r.id,
      label: r.name || r.root?.split(/[\\/]/).pop() || r.id,
    })),
    { value: '__add__', label: '＋ 添加本地项目' },
  ]

  const currentRepoChoice = repoId && repoChoices.some(c => c.value === repoId) ? repoId : (repos?.[0]?.id || '__add__')

  async function handlePickFolder() {
    try {
      const res = await call('/repositories/pick', token, { method: 'POST' })
      if (res?.path) {
        setBindPath(res.path)
      }
    } catch (e) {
      setBindError(e.message || '选择文件夹失败')
    }
  }

  async function handleBindRepo(e) {
    e?.preventDefault()
    if (!bindPath.trim()) {
      setBindError('请输入或选择仓库路径')
      return
    }
    setBindLoading(true)
    setBindError('')
    try {
      const res = await call('/repositories', token, {
        method: 'POST',
        body: JSON.stringify({ root: bindPath.trim() }),
      })
      if (res?.repository?.id) {
        setRepoId(res.repository.id)
        setBindPath('')
        await load()
      } else if (res?.id) {
        setRepoId(res.id)
        setBindPath('')
        await load()
      }
    } catch (err) {
      setBindError(err.message || '绑定仓库失败')
    } finally {
      setBindLoading(false)
    }
  }

  async function handleUnbind() {
    if (!repoId) return
    if (!confirm('确定解除绑定该仓库吗？')) return
    try {
      await call('/repositories/' + encodeURIComponent(repoId), token, { method: 'DELETE' })
      setRepoId('')
      await load()
    } catch (e) {
      setBindError(e.message || '解除绑定失败')
    }
  }

  // Poll active task or change
  useEffect(() => {
    let timer = null
    if (activeTaskId) {
      timer = setInterval(async () => {
        try {
          const data = await call('/tasks/' + encodeURIComponent(activeTaskId), token)
          setActiveTaskData(data)
          if (data.status === 'completed' || data.status === 'failed' || data.status === 'interrupted') {
            clearInterval(timer)
            await load()
          }
        } catch {}
      }, 1500)
    }
    return () => timer && clearInterval(timer)
  }, [activeTaskId, token, call, load])

  useEffect(() => {
    let timer = null
    if (activeChangeId) {
      timer = setInterval(async () => {
        try {
          const data = await call('/changes/' + encodeURIComponent(activeChangeId), token)
          setActiveChangeData(data)
          if (data.status === 'produced' || data.status === 'accepted' || data.status === 'discarded' || data.status === 'failed') {
            clearInterval(timer)
            if (data.status === 'produced' || data.status === 'accepted') {
              try {
                const diffData = await call('/changes/' + encodeURIComponent(activeChangeId) + '/diff', token)
                setActiveDiff(diffData)
              } catch {}
            }
            await load()
          }
        } catch {}
      }, 1500)
    }
    return () => timer && clearInterval(timer)
  }, [activeChangeId, token, call, load])

  async function handlePreviewOrSubmit(e) {
    e?.preventDefault()
    if (!goal.trim() || !repoId) return
    setPreviewLoading(true)
    setPreviewError('')
    try {
      if (composerMode === 'ask') {
        const payload = {
          repository_id: repoId,
          goal: goal.trim(),
          files: selectedFiles,
          acceptance: '',
          tool: codeTool || 'codex',
          ranges: {},
        }
        const res = await call('/tasks/preview', token, {
          method: 'POST',
          body: JSON.stringify(payload),
        })
        setPreviewData({ ...res, payload })
        setPreviewType('ask')
      } else {
        const payload = {
          repository_id: repoId,
          goal: goal.trim(),
          acceptance: selectedFiles.length ? ('针对文件: ' + selectedFiles.join(', ')) : '',
          target: selectedFiles[0] || '',
          executor: codeTool === 'aliyun' ? 'aliyun' : 'codex',
        }
        const res = await call('/changes/preview', token, {
          method: 'POST',
          body: JSON.stringify(payload),
        })
        setPreviewData({ ...res, payload })
        setPreviewType('edit')
      }
    } catch (err) {
      setPreviewError(err.message || '预览生成失败')
    } finally {
      setPreviewLoading(false)
    }
  }

  async function handleConfirmStart() {
    if (!previewData) return
    setPreviewLoading(true)
    try {
      const requestId = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : ('sw-' + Math.random().toString(36).slice(2, 10))
      if (previewType === 'ask') {
        const tid = previewData.id
        if (tid) {
          await call('/tasks/' + encodeURIComponent(tid) + '/attempts', token, {
            method: 'POST',
            body: JSON.stringify({
              request_id: requestId,
              confirmation: previewData.confirmation,
              confirmed: true,
              allow_external: true,
            }),
          })
          const t = await call('/tasks/' + encodeURIComponent(tid), token)
          setActiveTaskId(tid)
          setActiveTaskData(t)
          setPreviewData(null)
          setGoal('')
          await load(token)
        }
      } else {
        const cid = previewData.id
        if (cid) {
          const started = await call('/changes/' + encodeURIComponent(cid) + '/run', token, {
            method: 'POST',
            body: JSON.stringify({
              request_id: requestId,
              digest: previewData.digest,
              confirmed: true,
              allow_external: true,
            }),
          })
          setActiveChangeId(cid)
          setActiveChangeData(started)
          setPreviewData(null)
          setGoal('')
          await load(token)
        }
      }
    } catch (err) {
      setPreviewError(err.message || '启动失败')
    } finally {
      setPreviewLoading(false)
    }
  }

  async function handleAcceptChange(cid) {
    setActionBusy(true)
    try {
      const requestId = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : ('sw-acc-' + Math.random().toString(36).slice(2, 10))
      const current = activeChangeData && String(activeChangeData.id) === String(cid)
        ? activeChangeData
        : await call('/changes/' + encodeURIComponent(cid), token)
      await call('/changes/' + encodeURIComponent(cid) + '/accept', token, {
        method: 'POST',
        body: JSON.stringify({ digest: current.digest, request_id: requestId, confirmed: true, allow_external: true }),
      })
      setActionMsg('已成功应用修改到项目')
      const updated = await call('/changes/' + encodeURIComponent(cid), token)
      setActiveChangeData(updated)
      await load(token)
      setTimeout(() => setActionMsg(''), 4000)
    } catch (e) {
      setPreviewError(e.message || '应用修改失败')
    } finally {
      setActionBusy(false)
    }
  }

  async function handleDiscardChange(cid) {
    if (!confirm('确定放弃此修改吗？')) return
    setActionBusy(true)
    try {
      const requestId = 'sw-disc-' + Math.random().toString(36).slice(2, 10)
      await call('/changes/' + encodeURIComponent(cid) + '/discard', token, {
        method: 'POST',
        body: JSON.stringify({ request_id: requestId, confirmed: true }),
      })
      setActionMsg('已放弃此修改')
      const updated = await call('/changes/' + encodeURIComponent(cid), token)
      setActiveChangeData(updated)
      await load()
      setTimeout(() => setActionMsg(''), 4000)
    } catch (e) {
      setPreviewError(e.message || '放弃修改失败')
    } finally {
      setActionBusy(false)
    }
  }

  // Combine tasks and changeItems
  const allTimelineItems = [
    ...(tasks || []).map(t => ({ ...t, _kind: 'task', _time: t.created_at || t.id })),
    ...(changeItems || []).map(c => ({ ...c, _kind: 'change', _time: c.created_at || c.id })),
  ].sort((a, b) => String(b._time).localeCompare(String(a._time))).slice(0, 10)

  const availableFiles = selected?.files || []
  const filteredFiles = availableFiles.filter(f => f.toLowerCase().includes(fileSearch.toLowerCase()))

  const proChoices = [
    { value: 'overview', label: '任务记录与队列' },
    { value: 'parallel', label: '多任务并行开发' },
    { value: 'templates', label: '流程模板' },
    { value: 'maintenance', label: '环境诊断与备份' },
  ]

  const subviewTitles = {
    overview: '任务记录与队列',
    parallel: '多任务并行开发',
    templates: '流程模板',
    maintenance: '环境诊断与备份',
  }

  return (
    <div className="sw-shell">
      {/* Top Simple Header */}
      <header className="sw-header">
        <div className="sw-header-left">
          <span className="sw-brand">FlowPilot</span>
          <Choice
            aria-label="选择项目"
            value={currentRepoChoice}
            items={repoChoices}
            onValueChange={(v) => {
              if (v === '__add__') {
                setRepoId('')
                setActiveSubview(null)
              } else {
                setRepoId(v)
              }
            }}
          />
        </div>
        <div className="sw-header-right">
          <Button variant="ghost" onClick={() => setSettingsOpen(!settingsOpen)}>
            项目设置
          </Button>
          {proMode && (
            <Choice
              aria-label="高级工具"
              placeholder="高级工具 ▾"
              value={activeSubview || ''}
              items={proChoices}
              onValueChange={(v) => setActiveSubview(v || null)}
            />
          )}
        </div>
      </header>

      {/* Subview Bar when activeSubview is set */}
      {activeSubview && (
        <div className="sw-subview-bar">
          <Button variant="ghost" onClick={() => setActiveSubview(null)}>
            ‹ 返回代码对话
          </Button>
          <span className="sw-subview-title">{subviewTitles[activeSubview]}</span>
        </div>
      )}

      {/* Settings Panel Accordion */}
      {settingsOpen && selected && (
        <div className="sw-settings-panel">
          <div className="sw-settings-row">
            <strong>仓库路径：</strong> <code>{selected.root}</code>
          </div>
          <div className="sw-settings-row">
            <strong>当前分支：</strong> <span>{selected.branch || 'main'}</span>
          </div>
          <div className="sw-settings-row">
            <strong>执行引擎：</strong> <span>{codeTool === 'aliyun' ? '在线 API (阿里云)' : '本机 Codex'}</span>
          </div>
          <div className="sw-settings-checklist">
            <h4>项目检查单</h4>
            <Checklist token={token} repoId={repoId} call={call} />
          </div>
          <div className="sw-settings-actions">
            <Button variant="danger" onClick={handleUnbind}>解除绑定</Button>
            <Button variant="ghost" onClick={() => setSettingsOpen(false)}>收起设置</Button>
          </div>
        </div>
      )}

      {/* Main Content Area */}
      {activeSubview === 'overview' ? (
        <div className="sw-subview-content">
          <Overview token={token} call={call} onOpenProject={(rid) => { setRepoId(rid); setActiveSubview(null) }} />
        </div>
      ) : activeSubview === 'parallel' ? (
        <div className="sw-subview-content">
          <Parallel token={token} call={call} />
        </div>
      ) : activeSubview === 'templates' ? (
        <div className="sw-subview-content">
          <Templates token={token} call={call} />
        </div>
      ) : activeSubview === 'maintenance' ? (
        <div className="sw-subview-content">
          <Maintenance token={token} call={call} />
        </div>
      ) : !repoId || currentRepoChoice === '__add__' || !selected ? (
        <div className="sw-bind-container">
          <div className="sw-bind-card">
            <h2>绑定本地 Git 项目</h2>
            <p>选择一个本地代码仓库文件夹，开启极简单页流式AI工作台。</p>
            {bindError && <p className="sw-error">{bindError}</p>}
            <form onSubmit={handleBindRepo} className="sw-bind-form">
              <div className="sw-bind-row">
                <Button type="button" onClick={handlePickFolder} disabled={bindLoading}>
                  选择项目文件夹
                </Button>
              </div>
              <div className="sw-bind-row">
                <input
                  type="text"
                  aria-label="仓库路径"
                  placeholder="例如 C:\Projects\MyRepo 或 /home/user/repo"
                  value={bindPath}
                  onChange={(e) => setBindPath(e.target.value)}
                  disabled={bindLoading}
                />
              </div>
              <div className="sw-bind-actions">
                <Button type="submit" variant="primary" disabled={bindLoading || !bindPath.trim()}>
                  {bindLoading ? '绑定中...' : '立即绑定'}
                </Button>
              </div>
            </form>
          </div>
        </div>
      ) : (
        <div className="sw-timeline" ref={timelineRef}>
          {allTimelineItems.length === 0 && !activeTaskId && !activeChangeId && !previewData && (
            <div className="sw-empty-hint">
              <p>直接输入你想了解的问题，或想修改的功能</p>
            </div>
          )}

          {/* Active / Recent Timeline items */}
          {allTimelineItems.map((item) => {
            const isChange = item._kind === 'change'
            const isActiveRunning = (isChange && activeChangeId === item.id) || (!isChange && activeTaskId === item.id)
            const currentItemData = isActiveRunning
              ? (isChange ? (activeChangeData || item) : (activeTaskData || item))
              : item

            return (
              <div key={item._kind + '-' + item.id} className="sw-card">
                <div className="sw-card-header">
                  <span className={`sw-tag ${isChange ? 'tag-edit' : 'tag-ask'}`}>
                    {isChange ? '改代码' : '问代码'}
                  </span>
                  <span className="sw-card-title">{currentItemData.goal}</span>
                  <span className={`sw-status status-${currentItemData.status}`}>
                    {currentItemData.status}
                  </span>
                </div>

                {/* Task Report or Summary */}
                {!isChange && currentItemData.report && (
                  <div className="sw-report-box">
                    <h4>AI 分析结论摘要</h4>
                    <p>{currentItemData.report.summary || JSON.stringify(currentItemData.report).slice(0, 200)}</p>
                    <div className="sw-report-actions">
                      <Button
                        variant="primary"
                        onClick={() => {
                          setComposerMode('edit')
                          setGoal('请根据上一步分析方案修复问题：' + (currentItemData.report.summary || currentItemData.goal))
                        }}
                      >
                        按此方案直接改代码
                      </Button>
                    </div>
                  </div>
                )}

                {/* Change Diff and Actions */}
                {isChange && (
                  <div className="sw-change-box">
                    <div className="sw-change-meta">
                      <span>目标文件: {currentItemData.target || '自动识别'}</span>
                      <span>状态: {currentItemData.status}</span>
                    </div>
                    {activeDiff && activeChangeId === item.id && (
                      <div className="sw-diff-preview">
                        <pre><code>{JSON.stringify(activeDiff, null, 2)}</code></pre>
                      </div>
                    )}
                    {currentItemData.status === 'produced' && (
                      <div className="sw-change-actions">
                        <Button
                          variant="primary"
                          disabled={actionBusy}
                          onClick={() => handleAcceptChange(item.id)}
                        >
                          应用到项目
                        </Button>
                        <Button
                          variant="ghost"
                          disabled={actionBusy}
                          onClick={() => handleDiscardChange(item.id)}
                        >
                          放弃
                        </Button>
                      </div>
                    )}
                    {currentItemData.status === 'accepted' && (
                      <div className="sw-success-badge">✅ 已成功应用到项目</div>
                    )}
                  </div>
                )}
              </div>
            )
          })}

          {/* Inline Confirmation Card */}
          {previewData && (
            <div className="sw-confirm-bar">
              <h3>确认发送请求</h3>
              <p><strong>目标：</strong> {previewData.payload.goal}</p>
              <p><strong>预计发送字节数：</strong> {previewData.estimated_bytes || JSON.stringify(previewData).length} 字节</p>
              <div className="sw-confirm-details">
                <Button variant="ghost" onClick={() => setShowFullPrompt(!showFullPrompt)}>
                  {showFullPrompt ? '收起完整 Prompt 预览' : '查看完整 Prompt 预览'}
                </Button>
                <JellyCollapse open={showFullPrompt}>
                  <pre className="sw-prompt-pre"><code>{JSON.stringify(previewData, null, 2)}</code></pre>
                </JellyCollapse>
              </div>
              <label className="sw-check-label">
                <input type="checkbox" defaultChecked /> 核对无误，开始执行
              </label>
              {previewError && <p className="sw-error">{previewError}</p>}
              <div className="sw-confirm-buttons">
                <Button variant="primary" disabled={previewLoading} onClick={handleConfirmStart}>
                  {previewLoading ? '启动中...' : '立即开始'}
                </Button>
                <Button variant="ghost" disabled={previewLoading} onClick={() => setPreviewData(null)}>
                  取消
                </Button>
              </div>
            </div>
          )}

          {/* Professional Check & Independent Review (S3/S5) Zero-Interference Fold */}
          <details className="sw-pro-fold">
            <summary>检查清单与独立审查（可选）</summary>
            <div className="sw-pro-fold-body">
              <Checklist token={token} repoId={repoId} call={call} />
            </div>
          </details>
        </div>
      )}

      {/* Bottom Fixed Composer Bar */}
      {repoId && currentRepoChoice !== '__add__' && selected && !activeSubview && (
        <footer className="sw-composer">
          <JellyCollapse open={filePickerOpen}>
            <div className="sw-file-picker">
              <div className="sw-file-picker-header">
                <span>聚焦文件 ({selectedFiles.length} 已选)</span>
                <input
                  type="text"
                  placeholder="搜索文件..."
                  value={fileSearch}
                  onChange={(e) => setFileSearch(e.target.value)}
                />
                <Button variant="ghost" onClick={() => setFilePickerOpen(false)}>关闭</Button>
              </div>
              <div className="sw-file-list">
                {filteredFiles.slice(0, 30).map(file => {
                  const checked = selectedFiles.includes(file)
                  return (
                    <label key={file} className="sw-file-item">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => {
                          if (checked) {
                            setSelectedFiles(selectedFiles.filter(f => f !== file))
                          } else {
                            setSelectedFiles([...selectedFiles, file])
                          }
                        }}
                      />
                      <span>{file}</span>
                    </label>
                  )
                })}
              </div>
            </div>
          </JellyCollapse>

          <form onSubmit={handlePreviewOrSubmit} className="sw-composer-form">
            <textarea
              aria-label="输入任务目标"
              rows={2}
              placeholder={composerMode === 'ask' ? '直接输入你想了解的问题...' : '描述你想修改的功能或Bug...'}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  handlePreviewOrSubmit()
                }
              }}
            />
            <div className="sw-composer-toolbar">
              <div className="sw-composer-tools-left">
                <SegmentedControl
                  aria-label="工作模式"
                  value={composerMode}
                  items={[
                    { value: 'ask', label: '问代码' },
                    { value: 'edit', label: '改代码' },
                  ]}
                  onValueChange={setComposerMode}
                />
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => setFilePickerOpen(!filePickerOpen)}
                >
                  聚焦文件 {selectedFiles.length > 0 ? `(${selectedFiles.length})` : ''}
                </Button>
              </div>
              <div className="sw-composer-tools-right">
                {actionMsg && <span className="sw-action-msg">{actionMsg}</span>}
                <Button type="submit" variant="filled" disabled={previewLoading || !goal.trim()}>
                  {previewLoading ? '生成中...' : '发送 ↑'}
                </Button>
              </div>
            </div>
          </form>
        </footer>
      )}
    </div>
  )
}
