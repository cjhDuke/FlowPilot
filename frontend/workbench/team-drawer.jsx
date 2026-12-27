import React, { useState } from 'react'
import { useAnimatedPresence } from '/sheet-motion.js'

export function TeamDrawer({ open, onClose, cliAgents = [], token, call, Choice, glass, onRefresh, onToast }) {
  const [addingCustom, setAddingCustom] = useState(false)
  const [customName, setCustomName] = useState('')
  const [customCommand, setCustomCommand] = useState('')
  const [customArgs, setCustomArgs] = useState('')
  const [customInputType, setCustomInputType] = useState('stdin')
  const [testingId, setTestingId] = useState('')
  const { present, exiting, ref: drawerRef, backdropRef } = useAnimatedPresence(React, open, { mode: 'drawer-right' })

  if (!present) return null

  const GlassComponent = (({ className, children, onClick }) => (
    <div className={`fp-drawer team-drawer ${className || ''}`} onClick={onClick}>
      {children}
    </div>
  ))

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

  const mainThreeIds = ['codex', 'claude', 'agy']
  const mainAgents = mainThreeIds
    .map(id => cliAgents.find(a => a.id === id))
    .filter(Boolean)

  const otherAgents = cliAgents.filter(a => !mainThreeIds.includes(a.id))

  async function handleTest(id) {
    setTestingId(id)
    try {
      await call('/cli-agents/' + id + '/test', token, { method: 'POST' })
      if (onRefresh) onRefresh(false)
      if (onToast) onToast(`Agent ${id} 连通性测试成功`)
    } catch (err) {
      if (onToast) onToast(`测试失败: ${err.message}`, 'error')
    } finally {
      setTestingId('')
    }
  }

  async function handleToggle(agent) {
    const nextEnabled = agent.enabled === false ? true : false
    try {
      await call('/cli-agents/' + agent.id + '/profile', token, {
        method: 'PUT',
        body: JSON.stringify({ enabled: nextEnabled })
      })
      if (onRefresh) onRefresh(false)
      if (onToast) onToast(`Agent ${agent.id} 已${nextEnabled ? '启用' : '禁用'}`)
    } catch (err) {
      if (onToast) onToast(`更新失败: ${err.message}`, 'error')
    }
  }

  async function handleStrengthChange(id, dim, score, currentStrengths = {}) {
    const newStrengths = { ...currentStrengths, [dim]: score }
    try {
      await call('/cli-agents/' + id + '/profile', token, {
        method: 'PUT',
        body: JSON.stringify({ strengths: newStrengths })
      })
      if (onRefresh) onRefresh(false)
    } catch (err) {
      if (onToast) onToast(`更新打分失败: ${err.message}`, 'error')
    }
  }

  async function handleDeleteCustom(id) {
    if (!window.confirm(`确定删除自定义 CLI "${id}" 吗？`)) return
    try {
      await call('/cli-agents/custom/' + id, token, { method: 'DELETE' })
      if (onRefresh) onRefresh(false)
      if (onToast) onToast(`已删除自定义 CLI ${id}`)
    } catch (err) {
      if (onToast) onToast(`删除失败: ${err.message}`, 'error')
    }
  }

  async function handleAddCustom(e) {
    e.preventDefault()
    if (!customName.trim() || !customCommand.trim()) {
      if (onToast) onToast('请填写名称和命令名', 'error')
      return
    }
    let parsedArgs = customArgs
    if (customArgs.trim().startsWith('[')) {
      try {
        parsedArgs = JSON.parse(customArgs)
      } catch {}
    }
    try {
      await call('/cli-agents/custom', token, {
        method: 'POST',
        body: JSON.stringify({
          name: customName.trim(),
          command: customCommand.trim(),
          args: parsedArgs,
          input_type: customInputType
        })
      })
      setCustomName('')
      setCustomCommand('')
      setCustomArgs('')
      setCustomInputType('stdin')
      setAddingCustom(false)
      if (onRefresh) onRefresh(false)
      if (onToast) onToast('添加自定义 CLI 成功')
    } catch (err) {
      if (onToast) onToast(`添加失败: ${err.message}`, 'error')
    }
  }

  const dims = [
    { key: 'planning', label: '规划' },
    { key: 'research', label: '调研' },
    { key: 'backend', label: '后端' },
    { key: 'frontend', label: '前端' },
    { key: 'testing', label: '测试' },
    { key: 'review', label: '审查' },
  ]

  return (
    <div
      ref={backdropRef}
      className="fp-drawer-backdrop"
      style={exiting ? { pointerEvents: 'none' } : undefined}
      onClick={onClose}
    >
      <div ref={drawerRef} className="fp-drawer team-drawer" onClick={e => e.stopPropagation()}>
        <div className="drawer-header">
          <div className="drawer-title-wrap">
            <h2>Agent 团队配置</h2>
            <p>扫描本机 CLI、试跑连通性并配置能力评分</p>
          </div>
          <div className="drawer-actions">
            <ButtonComponent size="sm" onClick={() => onRefresh && onRefresh(true)} title="重新扫描">
              重新扫描
            </ButtonComponent>
            <button className="drawer-close" onClick={onClose} title="关闭">✕</button>
          </div>
        </div>

        <div className="drawer-body">
          <section className="agent-section">
            <h3>主力三剑客</h3>
            <div className="agent-grid">
              {mainAgents.map(a => {
                const isReady = a.installed
                const testOk = a.last_test_ok
                const strengths = a.profile?.strengths || {}
                const isEnabled = a.enabled !== false

                return (
                  <div key={a.id} className={`agent-card ${!isEnabled ? 'disabled' : ''}`}>
                    <div className="card-top">
                      <div className="agent-identity">
                        <span className={`status-dot ${isReady ? 'ready' : 'missing'}`} title={isReady ? '已就绪' : '未安装'} />
                        <strong>{a.name || a.id}</strong>
                        {a.version && <span className="version">v{a.version}</span>}
                      </div>
                      <div className="card-controls">
                        <ButtonComponent
                          size="sm"
                          variant={isEnabled ? 'filled' : ''}
                          onClick={() => handleToggle(a)}
                        >
                          {isEnabled ? '已启用' : '已禁用'}
                        </ButtonComponent>
                      </div>
                    </div>

                    <div className="test-bar">
                      <div className="test-status-text">
                        {testOk === 1 ? (
                          <span className="success">连通 ({a.last_test_ms ?? 0}ms)</span>
                        ) : testOk === 0 ? (
                          <span className="error" title={a.last_test_error}>失败: {a.last_test_error || '未知错误'}</span>
                        ) : (
                          <span className="muted">未试跑</span>
                        )}
                      </div>
                      <ButtonComponent
                        size="sm"
                        disabled={testingId === a.id}
                        onClick={() => handleTest(a.id)}
                      >
                        {testingId === a.id ? '测试中...' : '一键试跑'}
                      </ButtonComponent>
                    </div>

                    <div className="strengths-matrix">
                      {dims.map(d => {
                        const curScore = strengths[d.key] ?? 3
                        return (
                          <div key={d.key} className="strength-dim">
                            <span className="dim-label">{d.label}</span>
                            <div className="score-btns">
                              {[1, 2, 3, 4, 5].map(score => (
                                <button
                                  key={score}
                                  type="button"
                                  className={`score-btn ${curScore === score ? 'selected' : ''}`}
                                  onClick={() => handleStrengthChange(a.id, d.key, score, strengths)}
                                >
                                  {score}
                                </button>
                              ))}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </div>
                )
              })}
            </div>
          </section>

          <section className="agent-section">
            <div className="section-header-row">
              <h3>更多 / 自定义 CLI</h3>
              <ButtonComponent size="sm" variant="filled" onClick={() => setAddingCustom(!addingCustom)}>
                {addingCustom ? '取消添加' : '添加自定义 CLI'}
              </ButtonComponent>
            </div>

            {addingCustom && (
              <form className="custom-cli-form glass-card" onSubmit={handleAddCustom}>
                <h4>添加自定义 CLI Agent</h4>
                <div className="form-row">
                  <label>显示名称</label>
                  <InputComponent
                    value={customName}
                    onChange={e => setCustomName(e.target.value)}
                    placeholder="例如：My Agent"
                  />
                </div>
                <div className="form-row">
                  <label>命令名 (ID)</label>
                  <InputComponent
                    value={customCommand}
                    onChange={e => setCustomCommand(e.target.value)}
                    placeholder="例如：my-cli"
                  />
                </div>
                <div className="form-row">
                  <label>参数模板 (空格或 JSON 数组)</label>
                  <InputComponent
                    value={customArgs}
                    onChange={e => setCustomArgs(e.target.value)}
                    placeholder="--prompt 或 [&quot;run&quot;, &quot;--prompt&quot;]"
                  />
                </div>
                <div className="form-row">
                  <label>输入方式</label>
                  {Choice ? (
                    <Choice
                      value={customInputType}
                      onValueChange={setCustomInputType}
                      items={[
                        { value: 'stdin', label: '标准输入 (stdin)' },
                        { value: 'arg', label: '命令行参数 (arg)' }
                      ]}
                    />
                  ) : (
                    <InputComponent
                      value={customInputType}
                      onChange={e => setCustomInputType(e.target.value)}
                      placeholder="stdin 或 arg"
                    />
                  )}
                </div>
                <div className="form-actions">
                  <ButtonComponent size="sm" variant="filled">保存自定义 CLI</ButtonComponent>
                  <ButtonComponent size="sm" onClick={() => setAddingCustom(false)}>取消</ButtonComponent>
                </div>
              </form>
            )}

            <div className="agent-grid">
              {otherAgents.map(a => {
                const isReady = a.installed
                const testOk = a.last_test_ok
                const strengths = a.profile?.strengths || {}
                const isEnabled = a.enabled !== false
                const isCustom = a.custom === true || a.id.startsWith('custom-')

                return (
                  <div key={a.id} className={`agent-card ${!isEnabled ? 'disabled' : ''}`}>
                    <div className="card-top">
                      <div className="agent-identity">
                        <span className={`status-dot ${isReady ? 'ready' : 'missing'}`} title={isReady ? '已就绪' : '未安装'} />
                        <strong>{a.name || a.id}</strong>
                        {isCustom && <span className="badge custom">自定义</span>}
                      </div>
                      <div className="card-controls">
                        <ButtonComponent
                          size="sm"
                          variant={isEnabled ? 'filled' : ''}
                          onClick={() => handleToggle(a)}
                        >
                          {isEnabled ? '已启用' : '已禁用'}
                        </ButtonComponent>
                        {isCustom && (
                          <ButtonComponent
                            size="sm"
                            className="danger"
                            onClick={() => handleDeleteCustom(a.id)}
                            title="删除自定义 CLI"
                          >
                            删除
                          </ButtonComponent>
                        )}
                      </div>
                    </div>

                    <div className="test-bar">
                      <div className="test-status-text">
                        {testOk === 1 ? (
                          <span className="success">连通 ({a.last_test_ms ?? 0}ms)</span>
                        ) : testOk === 0 ? (
                          <span className="error" title={a.last_test_error}>失败: {a.last_test_error || '未知错误'}</span>
                        ) : (
                          <span className="muted">未试跑</span>
                        )}
                      </div>
                      <ButtonComponent
                        size="sm"
                        disabled={testingId === a.id}
                        onClick={() => handleTest(a.id)}
                      >
                        {testingId === a.id ? '测试中...' : '一键试跑'}
                      </ButtonComponent>
                    </div>

                    <div className="strengths-matrix">
                      {dims.map(d => {
                        const curScore = strengths[d.key] ?? 3
                        return (
                          <div key={d.key} className="strength-dim">
                            <span className="dim-label">{d.label}</span>
                            <div className="score-btns">
                              {[1, 2, 3, 4, 5].map(score => (
                                <button
                                  key={score}
                                  type="button"
                                  className={`score-btn ${curScore === score ? 'selected' : ''}`}
                                  onClick={() => handleStrengthChange(a.id, d.key, score, strengths)}
                                >
                                  {score}
                                </button>
                              ))}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </div>
                )
              })}
            </div>
          </section>
        </div>
      </div>
    </div>
  )
}
