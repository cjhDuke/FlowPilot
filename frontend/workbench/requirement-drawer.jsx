import React, { useState, useEffect } from 'react'

export function RequirementDrawer({ open, onClose, repoRoot, glass, Choice, onLoadRequirement, onCountChange, onToast }) {
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(false)
  const [statusFilter, setStatusFilter] = useState('all')
  const [onlyCurrentRepo, setOnlyCurrentRepo] = useState(false)
  
  // Create / Decompose form state
  const [showCreate, setShowCreate] = useState(false)
  const [title, setTitle] = useState('')
  const [detail, setDetail] = useState('')
  const [priority, setPriority] = useState('medium')
  const [decomposing, setDecomposing] = useState(false)

  // Claim branch inline state per item id
  const [claimOpenId, setClaimOpenId] = useState(null)
  const [claimBranch, setClaimBranch] = useState('')
  const [suggestingId, setSuggestingId] = useState(null)

  const ButtonComponent = glass?.Button || (({ className, children, onClick, disabled, size, variant, title }) => (
    <button
      className={`fp-btn ${size ? `sm-${size}` : ''} ${variant === 'filled' ? 'filled' : ''} ${className || ''}`}
      onClick={onClick}
      disabled={disabled}
      title={title}
    >
      {children}
    </button>
  ))

  const InputComponent = glass?.Input || (({ className, value, onChange, placeholder, type }) => (
    <input
      type={type || 'text'}
      className={`fw-input ${className || ''}`}
      value={value}
      onChange={onChange}
      placeholder={placeholder}
    />
  ))

  async function kanbanCall(path, options = {}) {
    const res = await fetch('/api/kanban' + path, {
      headers: {
        'Content-Type': 'application/json',
        ...(options.headers || {})
      },
      ...options
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      throw new Error(data.detail || `请求失败 (${res.status})`)
    }
    return data
  }

  async function fetchRequirements() {
    setLoading(true)
    try {
      const data = await kanbanCall('')
      const list = Array.isArray(data) ? data : (data.items || [])
      setItems(list)

      if (onCountChange) {
        const uncompleted = list.filter(i => i.status === 'backlog' || i.status === 'doing').length
        onCountChange(uncompleted)
      }
    } catch (err) {
      if (onToast) onToast(`加载需求池失败: ${err.message}`, 'error')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (open) {
      fetchRequirements()
    }
  }, [open, repoRoot])

  async function handleCreate(e) {
    e.preventDefault()
    if (!title.trim()) {
      if (onToast) onToast('请输入需求标题', 'error')
      return
    }
    try {
      await kanbanCall('', {
        method: 'POST',
        body: JSON.stringify({
          title: title.trim(),
          detail: detail.trim(),
          priority,
          status: 'backlog',
          project_repo: repoRoot || ''
        })
      })
      setTitle('')
      setDetail('')
      setPriority('medium')
      setShowCreate(false)
      if (onToast) onToast('成功加入需求池')
      fetchRequirements()
    } catch (err) {
      if (onToast) onToast(`加入需求池失败: ${err.message}`, 'error')
    }
  }

  async function handleDecompose() {
    if (!title.trim()) {
      if (onToast) onToast('请输入需求标题进行 AI 拆解', 'error')
      return
    }
    setDecomposing(true)
    try {
      await kanbanCall('/decompose', {
        method: 'POST',
        body: JSON.stringify({
          title: title.trim(),
          detail: detail.trim(),
          priority,
          project_repo: repoRoot || ''
        })
      })
      setTitle('')
      setDetail('')
      setPriority('medium')
      setShowCreate(false)
      if (onToast) onToast('AI 拆解入池成功')
      fetchRequirements()
    } catch (err) {
      if (onToast) onToast(`AI 拆解失败: ${err.message}`, 'error')
    } finally {
      setDecomposing(false)
    }
  }

  async function handleDelete(id) {
    if (!window.confirm('确定删除该需求吗？')) return
    try {
      await kanbanCall(`/${id}`, { method: 'DELETE' })
      if (onToast) onToast('需求已删除')
      fetchRequirements()
    } catch (err) {
      if (onToast) onToast(`删除失败: ${err.message}`, 'error')
    }
  }

  async function handleSuggestBranch(item) {
    setSuggestingId(item.id)
    try {
      const res = await kanbanCall(`/${item.id}/suggest-names`, { method: 'POST' })
      const branchName = res.branch || res.name || `feat/${item.id}`
      setClaimBranch(branchName)
      if (onToast) onToast('已生成建议分支名称')
    } catch (err) {
      if (onToast) onToast(`建议分支失败: ${err.message}`, 'error')
      setClaimBranch(`feat/req-${item.id}`)
    } finally {
      setSuggestingId(null)
    }
  }

  async function handleClaimBranch(item) {
    if (!claimBranch.trim()) {
      if (onToast) onToast('请输入或生成分支名', 'error')
      return
    }
    try {
      await kanbanCall(`/${item.id}/claim`, {
        method: 'POST',
        body: JSON.stringify({
          branch: claimBranch.trim(),
          path: repoRoot || ''
        })
      })
      if (onToast) onToast(`成功领取分支: ${claimBranch.trim()}`)
      setClaimOpenId(null)
      setClaimBranch('')
      fetchRequirements()
    } catch (err) {
      if (onToast) onToast(`领取分支失败: ${err.message}`, 'error')
    }
  }

  if (!open) return null

  const filteredItems = items.filter(item => {
    if (statusFilter !== 'all' && item.status !== statusFilter) return false
    if (onlyCurrentRepo && repoRoot && item.project_repo && item.project_repo !== repoRoot) return false
    return true
  })

  return (
    <div className="fp-drawer-backdrop" onClick={onClose}>
      <div className="fp-drawer req-drawer" onClick={e => e.stopPropagation()}>
        <div className="drawer-header">
          <div className="drawer-title-wrap">
            <h2>需求池</h2>
            <p>管理原子需求、AI 拆解或领取分支，一键载入协作工作台</p>
          </div>
          <div className="drawer-actions">
            <ButtonComponent size="sm" variant="filled" onClick={() => setShowCreate(!showCreate)}>
              {showCreate ? '收起表单' : '+ 新建需求'}
            </ButtonComponent>
            <ButtonComponent size="sm" onClick={fetchRequirements} title="刷新">
              刷新
            </ButtonComponent>
            <button className="drawer-close" onClick={onClose} title="关闭">✕</button>
          </div>
        </div>

        <div className="drawer-toolbar">
          {Choice ? (
            <Choice
              value={statusFilter}
              onValueChange={setStatusFilter}
              items={[
                { value: 'all', label: '全部' },
                { value: 'backlog', label: '待办' },
                { value: 'doing', label: '进行中' },
                { value: 'review', label: '待确认' },
                { value: 'done', label: '已完成' }
              ]}
              aria-label="状态筛选"
            />
          ) : (
            <div className="segmented-control">
              {[
                { value: 'all', label: '全部' },
                { value: 'backlog', label: '待办' },
                { value: 'doing', label: '进行中' },
                { value: 'review', label: '待确认' },
                { value: 'done', label: '已完成' }
              ].map(s => (
                <button
                  key={s.value}
                  className={`seg-btn ${statusFilter === s.value ? 'active' : ''}`}
                  onClick={() => setStatusFilter(s.value)}
                >
                  {s.label}
                </button>
              ))}
            </div>
          )}

          {repoRoot && (
            <label className="repo-filter-toggle">
              <input
                type="checkbox"
                checked={onlyCurrentRepo}
                onChange={e => setOnlyCurrentRepo(e.target.checked)}
              />
              <span>仅看当前项目</span>
            </label>
          )}
        </div>

        <div className="drawer-body">
          {showCreate && (
            <form className="req-create-form glass-card" onSubmit={handleCreate}>
              <h4>新建需求或 AI 拆解</h4>
              <div className="form-row">
                <label>标题</label>
                <InputComponent
                  value={title}
                  onChange={e => setTitle(e.target.value)}
                  placeholder="例如：支持浅色液态玻璃工作台面板"
                />
              </div>
              <div className="form-row">
                <label>详细说明 / 验收标准</label>
                <textarea
                  className="fw-textarea"
                  rows={3}
                  value={detail}
                  onChange={e => setDetail(e.target.value)}
                  placeholder="描述具体的任务目标、边界条件与验收标准..."
                />
              </div>
              <div className="form-row inline">
                <div className="field-group">
                  <label>优先级</label>
                  {Choice ? (
                    <Choice
                      value={priority}
                      onValueChange={setPriority}
                      items={[
                        { value: 'high', label: '高' },
                        { value: 'medium', label: '中' },
                        { value: 'low', label: '低' }
                      ]}
                      aria-label="优先级"
                    />
                  ) : (
                    <div className="segmented-control">
                      {[
                        { value: 'high', label: '高' },
                        { value: 'medium', label: '中' },
                        { value: 'low', label: '低' }
                      ].map(p => (
                        <button
                          key={p.value}
                          type="button"
                          className={`seg-btn ${priority === p.value ? 'active' : ''}`}
                          onClick={() => setPriority(p.value)}
                        >
                          {p.label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
              <div className="form-actions">
                <ButtonComponent size="sm" variant="filled">加入需求池</ButtonComponent>
                <ButtonComponent
                  size="sm"
                  variant="filled"
                  disabled={decomposing}
                  onClick={handleDecompose}
                  type="button"
                >
                  {decomposing ? 'AI 拆解中...' : 'AI 拆解入池'}
                </ButtonComponent>
                <ButtonComponent size="sm" onClick={() => setShowCreate(false)} type="button">取消</ButtonComponent>
              </div>
            </form>
          )}

          {loading ? (
            <div className="loading-state">加载中...</div>
          ) : filteredItems.length === 0 ? (
            <div className="empty-state">暂无符合条件的需求</div>
          ) : (
            <div className="req-card-list">
              {filteredItems.map(item => {
                const isBacklog = item.status === 'backlog'
                const isClaiming = claimOpenId === item.id

                return (
                  <div key={item.id} className="req-card">
                    <div className="req-card-top">
                      <div className="req-badges">
                        <span className={`req-badge status-${item.status}`}>
                          {item.status === 'backlog' ? '待办' : item.status === 'doing' ? '进行中' : item.status === 'review' ? '待确认' : '已完成'}
                        </span>
                        <span className={`req-badge priority-${item.priority || 'medium'}`}>
                          {item.priority === 'high' ? '高' : item.priority === 'low' ? '低' : '中'}
                        </span>
                      </div>
                      <h4 className="req-title">{item.title}</h4>
                    </div>

                    {item.detail && (
                      <p className="req-detail-snippet">{item.detail}</p>
                    )}

                    {item.branch && (
                      <div className="req-branch-tag">分支: {item.branch}</div>
                    )}

                    {isClaiming && (
                      <div className="req-claim-inline">
                        <InputComponent
                          value={claimBranch}
                          onChange={e => setClaimBranch(e.target.value)}
                          placeholder="输入分支名，如 feat/my-feature"
                        />
                        <div className="inline-actions">
                          <ButtonComponent
                            size="sm"
                            disabled={suggestingId === item.id}
                            onClick={() => handleSuggestBranch(item)}
                          >
                            {suggestingId === item.id ? '思考中...' : 'AI 推荐'}
                          </ButtonComponent>
                          <ButtonComponent size="sm" variant="filled" onClick={() => handleClaimBranch(item)}>
                            确认领取
                          </ButtonComponent>
                          <ButtonComponent size="sm" onClick={() => setClaimOpenId(null)}>
                            取消
                          </ButtonComponent>
                        </div>
                      </div>
                    )}

                    <div className="req-card-actions">
                      <ButtonComponent
                        size="sm"
                        variant="filled"
                        onClick={() => {
                          if (onLoadRequirement) onLoadRequirement(item)
                        }}
                      >
                        载入工作台
                      </ButtonComponent>

                      {isBacklog && !isClaiming && (
                        <ButtonComponent
                          size="sm"
                          onClick={() => {
                            setClaimOpenId(item.id)
                            setClaimBranch(item.branch || `feat/req-${item.id}`)
                          }}
                        >
                          领取分支
                        </ButtonComponent>
                      )}

                      <ButtonComponent
                        size="sm"
                        className="danger"
                        onClick={() => handleDelete(item.id)}
                      >
                        删除
                      </ButtonComponent>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
