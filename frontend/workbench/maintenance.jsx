import React, { useCallback, useEffect, useState } from 'react'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import { createGlisse } from '/vendor/glisse.js'
import { createJellyCollapse } from '/sheet-motion.js'

const glass = createGlisse(React, runtime, dom)
const { Button } = glass
const JellyCollapse = createJellyCollapse(React)

function formatBytes(bytes) {
  const n = Number(bytes || 0)
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`
  return `${(n / (1024 * 1024)).toFixed(2)} MiB`
}

export function Maintenance({ token, call, onBack }) {
  const [health, setHealth] = useState(null)
  const [backupsData, setBackupsData] = useState(null)
  const [workspacesData, setWorkspacesData] = useState(null)
  const [dataFlow, setDataFlow] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [backupLoading, setBackupLoading] = useState(false)
  const [backupResult, setBackupResult] = useState(null)
  const [showBackupsList, setShowBackupsList] = useState(false)

  const [selectedWorkspaces, setSelectedWorkspaces] = useState({})
  const [confirmCleanup, setConfirmCleanup] = useState(false)
  const [cleanupLoading, setCleanupLoading] = useState(false)
  const [cleanupResult, setCleanupResult] = useState(null)

  const [diagOptions, setDiagOptions] = useState({
    include_env: true,
    include_tools: true,
    include_db_stats: true,
    include_recent_events: true,
    include_workspaces: true,
    include_templates: true,
  })
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewData, setPreviewData] = useState(null)
  const [exporting, setExporting] = useState(false)

  const loadAll = useCallback(async () => {
    if (!token) return
    setLoading(true)
    setError('')
    try {
      const results = await Promise.allSettled([
        call('/maintenance/health', token),
        call('/maintenance/backups', token),
        call('/maintenance/workspaces', token),
        call('/maintenance/data-flow', token),
      ])
      if (results[0].status === 'fulfilled') setHealth(results[0].value)
      if (results[1].status === 'fulfilled') setBackupsData(results[1].value)
      if (results[2].status === 'fulfilled') setWorkspacesData(results[2].value)
      if (results[3].status === 'fulfilled') setDataFlow(results[3].value)
      const failed = results.find((r) => r.status === 'rejected')
      if (failed) setError(failed.reason?.message || '部分维护数据加载失败')
    } catch (err) {
      setError(err.message || '加载维护数据失败')
    } finally {
      setLoading(false)
    }
  }, [call, token])

  useEffect(() => {
    loadAll()
  }, [loadAll])

  const handleCreateBackup = async () => {
    setBackupLoading(true)
    setError('')
    setNotice('')
    try {
      const res = await call('/maintenance/backup', token, { method: 'POST' })
      setBackupResult(res)
      const bData = await call('/maintenance/backups', token)
      setBackupsData(bData)
      setNotice(`已创建校验备份：${res.name}`)
    } catch (err) {
      setError(err.message || '创建备份失败')
    } finally {
      setBackupLoading(false)
    }
  }

  const handleWorkspaceToggle = (id) => {
    setSelectedWorkspaces((prev) => ({ ...prev, [id]: !prev[id] }))
  }

  const handleCleanupWorkspaces = async () => {
    const ids = Object.keys(selectedWorkspaces).filter((id) => selectedWorkspaces[id])
    if (!ids.length) return
    setCleanupLoading(true)
    setError('')
    setNotice('')
    try {
      const res = await call('/maintenance/workspaces/cleanup', token, {
        method: 'POST',
        body: JSON.stringify({ workspace_ids: ids, confirmed: true }),
      })
      setCleanupResult(res)
      setSelectedWorkspaces({})
      setConfirmCleanup(false)
      const wData = await call('/maintenance/workspaces', token)
      setWorkspacesData(wData)
      setNotice(`已完成清理：成功 ${res.cleaned?.length || 0} 项`)
    } catch (err) {
      setError(err.message || '清理工作区失败')
    } finally {
      setCleanupLoading(false)
    }
  }

  const handleGeneratePreview = async () => {
    setPreviewLoading(true)
    setError('')
    try {
      const res = await call('/maintenance/diagnostics/preview', token, {
        method: 'POST',
        body: JSON.stringify(diagOptions),
      })
      setPreviewData(res)
    } catch (err) {
      setError(err.message || '生成脱敏预览失败')
    } finally {
      setPreviewLoading(false)
    }
  }

  const handleExportDiagnostics = async () => {
    setExporting(true)
    setError('')
    try {
      const res = await fetch('/api/workbench/maintenance/diagnostics/export', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Workbench-Token': token,
        },
        body: JSON.stringify(diagOptions),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || `导出失败（${res.status}）`)
      }
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `flowpilot-diagnostics-${Date.now()}.json`
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } catch (err) {
      setError(err.message || '导出诊断包失败')
    } finally {
      setExporting(false)
    }
  }

  const backupsList = backupsData?.items || []
  const workspaceItems = workspacesData?.items || []
  const workspaceSummary = workspacesData?.summary || { total: 0, cleanable: 0, protected_or_active: 0, missing: 0 }
  const dataFlowItems = dataFlow?.items || []
  const selectedIds = Object.keys(selectedWorkspaces).filter((id) => selectedWorkspaces[id])

  return (
    <div className="fp-maint">
      <div className="fp-maint-head">
        <div className="fp-maint-title-group">
          <h2>系统维护、数据流与诊断</h2>
          <p>环境体检、数据库安全备份、归档工作区清理与脱敏诊断包导出</p>
        </div>
        <div className="fp-maint-actions">
          <Button size="md" onClick={loadAll} disabled={loading}>重新检测</Button>
          <Button variant="filled" size="md" onClick={onBack}>返回工作台</Button>
        </div>
      </div>

      {loading && <div className="fp-maint-card fp-maint-muted">正在加载系统体检与维护状态...</div>}
      {error && <div role="alert" className="fp-maint-card fp-maint-warn">操作提示：{error}</div>}
      {notice && <div className="fp-maint-success-box">{notice}</div>}

      {!loading && health && (
        <section className="fp-maint-section">
          <h3>1. 版本与环境体检</h3>
          <div className="fp-maint-grid">
            <div className="fp-maint-card">
              <h4>核心版本</h4>
              <div className="fp-maint-row"><span>产品版本 (VERSION)</span><strong>{health.product_version}</strong></div>
              <div className="fp-maint-row"><span>FastAPI 接口版本</span><strong>{health.api_version}</strong></div>
              <div className="fp-maint-row"><span>Python / Git / Node</span><strong>{health.python_version || '未知'} / {health.git_version || '未知'} / {health.node_version || '未知'}</strong></div>
              {health.version_note && <p className="fp-maint-desc">{health.version_note}</p>}
            </div>

            <div className="fp-maint-card">
              <h4>数据库与磁盘空间</h4>
              <div className="fp-maint-row"><span>数据库体积</span><strong>{formatBytes(health.database?.size_bytes)}</strong></div>
              <div className="fp-maint-row">
                <span>完整性校验 (quick_check)</span>
                <span className={`fp-maint-badge ${health.database?.quick_check === 'ok' ? 'ok' : 'warn'}`}>
                  {health.database?.quick_check || '未知'}
                </span>
              </div>
              <div className="fp-maint-row">
                <span>数据盘剩余空间</span>
                <strong>{health.disk?.free_mb ?? '未知'} MiB（告警阈值 {health.disk?.warn_threshold_mb ?? 512} MiB）</strong>
              </div>
            </div>
          </div>

          {health.disk?.low_space && (
            <div role="alert" className="fp-maint-warn-banner">
              <strong>低磁盘空间告警</strong>：数据盘剩余空间低于安全阈值，已阻止新建备份；请先释放空间或清理已归档工作区。
            </div>
          )}

          <div className="fp-maint-card fp-maint-tools-card">
            <h4>外部工具路径与状态</h4>
            <div className="fp-maint-tools-grid">
              {health.tools && Object.entries(health.tools).map(([name, tInfo]) => {
                const ok = Boolean(tInfo?.available || tInfo?.ready)
                return (
                  <div key={name} className="fp-maint-tool-item">
                    <div className="fp-maint-tool-header">
                      <strong>{name.toUpperCase()}</strong>
                      <span className={`fp-maint-badge ${ok ? 'ok' : 'warn'}`}>
                        {ok ? '可用' : '不可用 / 未配置'}
                      </span>
                    </div>
                    {tInfo?.path && <div className="fp-maint-tool-path">路径：{tInfo.path}</div>}
                    {(tInfo?.hint || tInfo?.reason) && <div className="fp-maint-tool-hint">{tInfo.hint || tInfo.reason}</div>}
                  </div>
                )
              })}
            </div>
          </div>
        </section>
      )}

      {!loading && backupsData && (
        <section className="fp-maint-section">
          <h3>2. 数据库备份与工作区安全清理</h3>
          <div className="fp-maint-grid">
            <div className="fp-maint-card">
              <h4>在线安全备份与回退</h4>
              <p className="fp-maint-desc">使用 SQLite 在线备份 API 生成带 SHA-256 与完整性校验的快照，绝不覆盖现有备份。</p>
              <div className="fp-maint-btn-row">
                <Button variant="filled" size="md" onClick={handleCreateBackup} disabled={backupLoading || !health?.write_enabled}>
                  {backupLoading ? '正在备份...' : '创建安全备份'}
                </Button>
                <Button size="md" onClick={() => setShowBackupsList(!showBackupsList)}>
                  {showBackupsList ? '收起备份列表' : `查看已有备份 (${backupsList.length})`}
                </Button>
              </div>

              {backupResult && (
                <div className="fp-maint-success-box">
                  <div><strong>备份已生成：</strong><code>{backupResult.name}</code></div>
                  <div>SHA-256（前 16 位）：<code>{(backupResult.sha256 || '').slice(0, 16)}</code> · 校验：{backupResult.quick_check}</div>
                </div>
              )}

              <JellyCollapse open={showBackupsList}>
                <div className="fp-maint-sublist">
                  <h5>历史与升级前备份</h5>
                  {backupsList.length > 0 ? backupsList.map((b) => (
                    <div key={b.path} className="fp-maint-subitem">
                      <div><strong>{b.name}</strong>（{formatBytes(b.size_bytes)} · {b.quick_check}）</div>
                      <div className="fp-maint-meta">类型：{b.kind === 'pre-upgrade' ? '升级前自动备份' : '手动备份'} · 时间：{b.modified}</div>
                      {b.restore_command && <div className="fp-maint-cmd">回退命令：<code>{b.restore_command}</code></div>}
                    </div>
                  )) : (
                    <div className="fp-maint-muted">暂无历史备份记录</div>
                  )}
                </div>
              </JellyCollapse>
            </div>

            <div className="fp-maint-card">
              <h4>工作区归属盘点与安全清理</h4>
              <div className="fp-maint-summary-tags">
                <span className="fp-maint-badge info">总计：{workspaceSummary.total}</span>
                <span className="fp-maint-badge ok">可清理：{workspaceSummary.cleanable}</span>
                <span className="fp-maint-badge warn">受保护/运行中：{workspaceSummary.protected_or_active}</span>
              </div>

              <div className="fp-maint-ws-list">
                {workspaceItems.length > 0 ? workspaceItems.map((w) => (
                  <div key={w.id} className={`fp-maint-ws-item ${w.cleanable ? 'cleanable' : 'protected'}`}>
                    <label className="fp-maint-checkbox-label">
                      <input
                        type="checkbox"
                        disabled={!w.cleanable}
                        checked={!!selectedWorkspaces[w.id]}
                        onChange={() => handleWorkspaceToggle(w.id)}
                      />
                      <span className="fp-maint-ws-name">{w.id} · {w.workspace}</span>
                    </label>
                    <div className="fp-maint-ws-info">
                      <span className={`fp-maint-badge ${w.cleanable ? 'ok' : 'muted'}`}>
                        {w.reason}
                      </span>
                    </div>
                  </div>
                )) : (
                  <div className="fp-maint-muted">当前没有登记的临时工作区记录。</div>
                )}
              </div>

              {selectedIds.length > 0 && (
                <div className="fp-maint-cleanup-box">
                  <label className="fp-maint-checkbox-label warning">
                    <input
                      type="checkbox"
                      checked={confirmCleanup}
                      onChange={(e) => setConfirmCleanup(e.target.checked)}
                    />
                    <span>我已确认仅清理所选 {selectedIds.length} 个已归档 FlowPilot 工作区（不会影响原代码仓库）</span>
                  </label>
                  <div className="fp-maint-btn-row">
                    <Button
                      variant="filled"
                      size="md"
                      disabled={!confirmCleanup || cleanupLoading || !health?.write_enabled}
                      onClick={handleCleanupWorkspaces}
                    >
                      {cleanupLoading ? '清理中...' : '清理所选归档工作区'}
                    </Button>
                  </div>
                </div>
              )}

              {cleanupResult && (
                <div className="fp-maint-success-box">
                  已清理 {cleanupResult.cleaned?.length || 0} 项{cleanupResult.failed?.length ? `，失败 ${cleanupResult.failed.length} 项` : ''}。
                </div>
              )}
            </div>
          </div>
        </section>
      )}

      {!loading && dataFlow && (
        <section className="fp-maint-section">
          <h3>3. 权限与数据流透明说明</h3>
          <p className="fp-maint-desc">清晰展示各类数据存放在哪里、是否会离开本机电脑以及触发外发的条件。</p>
          <div className="fp-maint-grid-3">
            {dataFlowItems.map((cat) => (
              <div key={cat.key || cat.title} className="fp-maint-card">
                <div className="fp-maint-cat-head">
                  <h4>{cat.title}</h4>
                  <span className={`fp-maint-badge ${cat.leaves_machine ? 'warn' : 'ok'}`}>
                    {cat.leaves_machine ? '仅确认后外发' : '仅本机'}
                  </span>
                </div>
                <div className="fp-maint-row"><span>存放位置</span><code>{cat.location}</code></div>
                <div className="fp-maint-row"><span>外发时机</span><span>{cat.when_sent}</span></div>
                <div className="fp-maint-row"><span>保护机制</span><strong>{cat.protection}</strong></div>
              </div>
            ))}
          </div>
        </section>
      )}

      {!loading && (
        <section className="fp-maint-section">
          <h3>4. 可预览脱敏诊断包导出</h3>
          <p className="fp-maint-desc">勾选需要包含的诊断范围。导出前会先预览完整内容，并自动脱敏密钥、Token、私钥与本机用户名路径。</p>

          <div className="fp-maint-card">
            <h4>选择诊断包范围</h4>
            <div className="fp-maint-checkbox-grid">
              {[
                { key: 'include_env', label: '环境与版本信息' },
                { key: 'include_tools', label: '外部工具探测状态' },
                { key: 'include_db_stats', label: '数据库统计信息' },
                { key: 'include_recent_events', label: '近期任务摘要' },
                { key: 'include_workspaces', label: '工作区盘点状态' },
                { key: 'include_templates', label: '模板目录概要' },
              ].map((item) => (
                <label key={item.key} className="fp-maint-checkbox-label">
                  <input
                    type="checkbox"
                    checked={!!diagOptions[item.key]}
                    onChange={(e) => setDiagOptions((prev) => ({ ...prev, [item.key]: e.target.checked }))}
                  />
                  <span>{item.label}</span>
                </label>
              ))}
            </div>

            <div className="fp-maint-btn-row">
              <Button size="md" onClick={handleGeneratePreview} disabled={previewLoading}>
                {previewLoading ? '生成中...' : '生成脱敏预览'}
              </Button>
              <Button variant="filled" size="md" onClick={handleExportDiagnostics} disabled={exporting || !previewData}>
                {exporting ? '导出中...' : '导出脱敏诊断包 (.json)'}
              </Button>
            </div>

            {previewData && (
              <div className="fp-maint-preview-box">
                <div className="fp-maint-preview-meta">
                  <span>大小：<strong>{previewData.size_bytes} 字节</strong></span>
                  <span>自动脱敏敏感项：<strong className="fp-maint-badge ok">{previewData.redacted_count || 0} 次</strong></span>
                </div>
                <pre className="fp-maint-pre">{previewData.json_text}</pre>
              </div>
            )}
          </div>
        </section>
      )}
    </div>
  )
}
