const API = '/api/workbench'

async function call(path, token, options = {}) {
  const res = await fetch(API + path, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { 'X-Workbench-Token': token } : {}),
      ...(options.headers || {}),
    },
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.detail || `请求失败（${res.status}）`)
  return data
}

export function createHomeCode(React, glass, Choice) {
  const { createElement: h, useState, useEffect, useCallback, useRef } = React
  const { Button, Modal, Input, Glass } = glass

  function useHomeCode({ codeTool, openSettings }) {
    const [token, setToken] = useState('')
    const [repos, setRepos] = useState([])
    const [selectedRepoId, setSelectedRepoId] = useState('')
    const [codeAction, setCodeAction] = useState('ask') // 'ask' | 'edit'
    const [loadingRepos, setLoadingRepos] = useState(false)
    const [activeRun, setActiveRun] = useState(null) // { type, taskId/changeId, status, preview, report, diff, error, notice }
    const [showBindModal, setShowBindModal] = useState(false)
    const [bindPathInput, setBindPathInput] = useState('')
    const [notice, setNotice] = useState('')
    const [error, setError] = useState('')

    // Initialize workbench token & repos
    useEffect(() => {
      let active = true
      ;(async () => {
        try {
          const s = await call('/session')
          if (!active) return
          setToken(s.token)
          setLoadingRepos(true)
          const r = await call('/repositories', s.token)
          if (!active) return
          setRepos(r || [])
          // 首页默认保持通用对话模式，不要自动设置 selectedRepoId = r[0].id，保持 selectedRepoId = ''
          setSelectedRepoId('')
        } catch (e) {
          if (active) setError(e.message)
        } finally {
          if (active) setLoadingRepos(false)
        }
      })()
      return () => { active = false }
    }, [])

    const pickAndBindRepo = useCallback(async () => {
      if (!token) return
      try {
        const res = await call('/repositories/pick', token, { method: 'POST' })
        if (res && res.path) {
          await bindRepoPath(res.path)
        }
      } catch (e) {
        setError('目录选择失败: ' + e.message)
      }
    }, [token])

    const bindRepoPath = useCallback(async (repoPath) => {
      if (!token || !repoPath.trim()) return
      try {
        const added = await call('/repositories', token, {
          method: 'POST',
          body: JSON.stringify({ path: repoPath.trim() })
        })
        const r = await call('/repositories', token)
        setRepos(r || [])
        setSelectedRepoId(added.id || r[r.length - 1]?.id || '')
        setShowBindModal(false)
        setBindPathInput('')
        setNotice('成功绑定代码项目: ' + repoPath.trim())
      } catch (e) {
        setError('绑定失败: ' + e.message)
      }
    }, [token])

    const submitCodePrompt = useCallback(async (text, acceptance = '') => {
      if (!token) {
        setError('工作台 Token 尚未就绪')
        return
      }
      if (!selectedRepoId) {
        setError('请先在上方下拉选择一个本地代码项目')
        setShowBindModal(true)
        return
      }
      setError('')
      setNotice('')
      setActiveRun({ type: codeAction, status: 'previewing', goal: text, acceptance })
      try {
        if (codeAction === 'ask') {
          // S1 ask preview: POST /tasks/preview
          const previewRes = await call('/tasks/preview', token, {
            method: 'POST',
            body: JSON.stringify({
              repository_id: selectedRepoId,
              goal: text,
              files: [],
              acceptance: acceptance || '',
              tool: codeTool || 'codex',
              ranges: {}
            })
          })
          setActiveRun({
            type: 'ask',
            status: 'preview',
            preview: previewRes,
            goal: text,
            acceptance
          })
        } else {
          // S2 edit preview: POST /changes/preview
          const previewRes = await call('/changes/preview', token, {
            method: 'POST',
            body: JSON.stringify({
              repository_id: selectedRepoId,
              goal: text,
              acceptance: acceptance || '',
              target: '',
              executor: codeTool === 'aliyun' ? 'aliyun' : 'codex'
            })
          })
          setActiveRun({
            type: 'edit',
            status: 'preview',
            preview: previewRes,
            goal: text,
            acceptance
          })
        }
      } catch (e) {
        setActiveRun(null)
        setError(e.message)
      }
    }, [token, selectedRepoId, codeAction, codeTool])

    const confirmRun = useCallback(async () => {
      if (!activeRun || !activeRun.preview || !token) return
      const { type, preview, goal, acceptance } = activeRun
      const requestId = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : 'req-' + Math.random().toString(36).slice(2)
      
      setActiveRun(curr => ({ ...curr, status: 'running' }))
      try {
        if (type === 'ask') {
          // S1 confirm: POST /tasks/preview -> then POST /tasks/{id}/attempts
          // Actually user spec says:
          // Preview: POST /tasks/preview
          // Confirm execute: POST /tasks/${encodeURIComponent(p.id)}/attempts
          // body: { request_id, confirmation: p.confirmation, confirmed: true, allow_external: true }
          const p = preview
          const taskId = p.id || p.taskId
          if (!taskId) {
            // If preview doesn't return id directly, create task directly
            const task = await call('/tasks', token, {
              method: 'POST',
              body: JSON.stringify({
                repository_id: selectedRepoId,
                goal,
                files: p.files || [],
                acceptance: acceptance || '',
                tool: codeTool || 'codex',
                ranges: {}
              })
            })
            pollTask(task.id)
            return
          }

          await call(`/tasks/${encodeURIComponent(taskId)}/attempts`, token, {
            method: 'POST',
            body: JSON.stringify({
              request_id: requestId,
              confirmation: p.confirmation || {},
              confirmed: true,
              allow_external: true
            })
          })
          pollTask(taskId)
        } else {
          // S2 confirm: POST /changes/preview -> POST /changes/${task.id}/run
          // body: { digest: task.digest, request_id, confirmed: true, allow_external: true }
          const t = preview
          const changeId = t.id || t.changeId
          if (!changeId) {
            const ch = await call('/changes', token, {
              method: 'POST',
              body: JSON.stringify({
                repository_id: selectedRepoId,
                goal,
                acceptance: acceptance || '',
                files: t.files || [],
                tool: codeTool === 'aliyun' ? 'aliyun' : 'codex'
              })
            })
            pollChange(ch.id)
            return
          }

          await call(`/changes/${encodeURIComponent(changeId)}/run`, token, {
            method: 'POST',
            body: JSON.stringify({
              digest: t.digest || '',
              request_id: requestId,
              confirmed: true,
              allow_external: true
            })
          })
          pollChange(changeId)
        }
      } catch (e) {
        setActiveRun(curr => ({ ...curr, status: 'error', error: e.message }))
      }
    }, [activeRun, token, selectedRepoId, codeTool])

    const pollTask = useCallback((taskId) => {
      let timer = setInterval(async () => {
        try {
          const tData = await call(`/tasks/${encodeURIComponent(taskId)}`, token)
          // 轮询 GET /tasks/{id}（每 1200ms），直到最新 attempt 状态不是 running / queued / pending
          const attempts = tData.attempts || []
          const latest = attempts[attempts.length - 1] || tData
          const status = latest.status || tData.status
          if (!['running', 'queued', 'pending'].includes(status)) {
            clearInterval(timer)
            setActiveRun({
              type: 'ask',
              status: 'done',
              taskId,
              report: latest.report || tData.report || latest,
              error: latest.error || tData.error
            })
          }
        } catch (e) {
          clearInterval(timer)
          setActiveRun(curr => ({ ...curr, status: 'error', error: e.message }))
        }
      }, 1200)
    }, [token])

    const pollChange = useCallback((changeId) => {
      let timer = setInterval(async () => {
        try {
          const cData = await call(`/changes/${encodeURIComponent(changeId)}`, token)
          const status = cData.status
          // 直到 status 不在 ['running', 'cancelling', 'delivering', 'discarding'] 中
          if (!['running', 'cancelling', 'delivering', 'discarding'].includes(status)) {
            clearInterval(timer)
            let diffFiles = []
            if (status === 'produced') {
              try {
                const diffData = await call(`/changes/${encodeURIComponent(changeId)}/diff`, token)
                diffFiles = diffData.files || diffData || []
              } catch {}
            }
            setActiveRun({
              type: 'edit',
              status: status === 'produced' ? 'produced' : 'done',
              changeId,
              changeData: cData,
              diffFiles
            })
          }
        } catch (e) {
          clearInterval(timer)
          setActiveRun(curr => ({ ...curr, status: 'error', error: e.message }))
        }
      }, 1200)
    }, [token])

    const cancelRun = useCallback(() => {
      setActiveRun(null)
    }, [])

    const switchToEditWithPlan = useCallback((planText) => {
      setCodeAction('edit')
      if (planText) {
        submitCodePrompt(`请根据以下分析方案进行代码修改：\n\n${planText}`)
      }
    }, [codeAction, submitCodePrompt])

    const acceptChange = useCallback(async (changeId) => {
      if (!token) return
      const cid = changeId || activeRun?.changeId
      if (!cid) return
      const requestId = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : 'req-' + Math.random().toString(36).slice(2)
      try {
        await call(`/changes/${encodeURIComponent(cid)}/accept`, token, {
          method: 'POST',
          body: JSON.stringify({
            digest: activeRun?.changeData?.digest || '',
            request_id: requestId,
            confirmed: true,
            allow_external: true
          })
        })
        setNotice('修改已成功应用到本地项目！')
        setActiveRun(curr => ({ ...curr, status: 'accepted' }))
      } catch (e) {
        setError('应用修改失败: ' + e.message)
      }
    }, [token, activeRun])

    const discardChange = useCallback(async (changeId) => {
      if (!token) return
      const cid = changeId || activeRun?.changeId
      if (!cid) {
        setActiveRun(null)
        return
      }
      const requestId = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : 'req-' + Math.random().toString(36).slice(2)
      try {
        await call(`/changes/${encodeURIComponent(cid)}/discard`, token, {
          method: 'POST',
          body: JSON.stringify({
            digest: activeRun?.changeData?.digest || '',
            request_id: requestId,
            confirmed: true,
            allow_external: true
          })
        })
        setNotice('已放弃本次修改')
        setActiveRun(null)
      } catch (e) {
        setActiveRun(null)
      }
    }, [token, activeRun])

    return {
      repos,
      selectedRepoId,
      setSelectedRepoId,
      codeAction,
      setCodeAction,
      loadingRepos,
      activeRun,
      pickAndBindRepo,
      bindRepoPath,
      submitCodePrompt,
      confirmRun,
      cancelRun,
      switchToEditWithPlan,
      acceptChange,
      discardChange,
      showBindModal,
      setShowBindModal,
      bindPathInput,
      setBindPathInput,
      error,
      setError,
      notice,
      setNotice
    }
  }

  function BindRepoModal({open, onClose, onBind, onPick, pathInput, setPathInput}) {
    if (!open) return null
    return h(Modal, {
      className: 'fp-dialog bind-repo-modal',
      size: 'md',
      open: true,
      title: '绑定本地代码项目',
      dismissible: true,
      closeButton: true,
      onOpenChange: (v) => { if (!v) onClose() },
      footer: h(React.Fragment, null,
        h(Button, {size: 'md', onClick: onClose}, '取消'),
        h(Button, {size: 'md', variant: 'filled', onClick: () => onBind(pathInput)}, '确认绑定')
      )
    },
      h('div', {style: {padding: '8px 0'}},
        h('div', {style: {display: 'flex', gap: '8px', marginBottom: '12px'}},
          h(Button, {size: 'sm', variant: 'outline', onClick: onPick}, '📁 选择项目文件夹…')
        ),
        h('label', {style: {display: 'block', marginBottom: '6px', fontWeight: '500'}}, '或直接输入本地代码仓库绝对路径'),
        h(Input, {
          placeholder: '例如：C:\\Users\\Username\\Projects\\MyProject',
          value: pathInput,
          onValueChange: setPathInput
        }),
        h('div', {style: {fontSize: '12px', color: 'var(--text-muted, #6b7280)', marginTop: '8px'}},
          '请选择或填写该仓库在本地电脑磁盘上的完整文件夹路径。系统将以只读沙盒模式安全分析。'
        )
      )
    )
  }

  function HomeCodeThread({
    activeRun,
    onConfirm,
    onCancel,
    onSwitchToEdit,
    onAcceptChange,
    onDiscardChange
  }) {
    if (!activeRun) return null

    return h('div', {className: 'home-code-thread-card', style: {marginTop: '12px', padding: '14px 16px', borderRadius: '12px', background: 'var(--card-bg, #f9fafb)', border: '1px solid var(--border-color, #e5e7eb)'}},
      activeRun.status === 'previewing' && h('div', {style: {display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--text-muted, #6b7280)'}},
        h('span', null, '正在生成安全执行预览…')
      ),
      activeRun.status === 'preview' && h('div', null,
        h('div', {style: {fontWeight: '600', marginBottom: '6px', display: 'flex', justifyContent: 'space-between'}},
          h('span', null, activeRun.type === 'ask' ? '🔍 问代码任务预览 (S1)' : '⚡ 改代码变更预览 (S2)'),
          h('span', {style: {fontSize: '12px', color: 'var(--text-muted, #6b7280)'}}, `候选文件数: ${activeRun.preview?.files?.length || 0}`)
        ),
        h('div', {style: {fontSize: '13px', color: 'var(--text-main, #374151)', marginBottom: '10px', background: '#fff', padding: '8px', borderRadius: '6px'}},
          h('strong', null, '目标: '), activeRun.goal
        ),
        h('div', {style: {display: 'flex', gap: '8px', justifyContent: 'flex-end'}},
          h(Button, {size: 'sm', onClick: onCancel}, '取消'),
          h(Button, {size: 'sm', variant: 'filled', onClick: onConfirm}, '确认开始')
        )
      ),
      activeRun.status === 'running' && h('div', {style: {display: 'flex', alignItems: 'center', gap: '10px'}},
        h('div', {className: 'spinner'}, '⏳'),
        h('div', null,
          h('div', {style: {fontWeight: '600'}}, activeRun.type === 'ask' ? 'AI 正在深入分析代码仓库…' : 'AI 正在编写并验证代码修改…'),
          h('div', {style: {fontSize: '12px', color: 'var(--text-muted, #6b7280)'}}, '请稍候，这通常需要几十秒钟。')
        )
      ),
      activeRun.status === 'done' && activeRun.type === 'ask' && h('div', null,
        h('div', {style: {fontWeight: '600', color: 'var(--success, #059669)', marginBottom: '6px'}}, '✅ 问代码分析报告已就绪'),
        h('div', {style: {fontSize: '13px', background: '#fff', padding: '10px', borderRadius: '6px', marginBottom: '10px', maxHeight: '200px', overflowY: 'auto', whiteSpace: 'pre-wrap'}},
          typeof activeRun.report === 'string' ? activeRun.report : JSON.stringify(activeRun.report, null, 2)
        ),
        h('div', {style: {display: 'flex', gap: '8px', justifyContent: 'flex-end'}},
          h(Button, {size: 'sm', variant: 'filled', onClick: () => onSwitchToEdit(typeof activeRun.report === 'string' ? activeRun.report : JSON.stringify(activeRun.report))}, '✨ 按此方案改代码')
        )
      ),
      activeRun.status === 'produced' && h('div', null,
        h('div', {style: {fontWeight: '600', color: 'var(--primary, #2563eb)', marginBottom: '6px'}}, '📦 代码修改已生成 (Diff 预览)'),
        activeRun.diffFiles && activeRun.diffFiles.length > 0 && h('div', {style: {fontSize: '12px', background: '#1e293b', color: '#f8fafc', padding: '10px', borderRadius: '6px', marginBottom: '10px', maxHeight: '180px', overflowY: 'auto', fontFamily: 'monospace'}},
          activeRun.diffFiles.map((f, idx) => h('div', {key: idx, style: {marginBottom: '4px'}}, `${f.path || f.file}: ${f.status || 'modified'}`))
        ),
        h('div', {style: {display: 'flex', gap: '8px', justifyContent: 'flex-end'}},
          h(Button, {size: 'sm', onClick: () => onDiscardChange(activeRun.changeId)}, '放弃修改'),
          h(Button, {size: 'sm', variant: 'filled', onClick: () => onAcceptChange(activeRun.changeId)}, '应用到项目')
        )
      ),
      activeRun.status === 'accepted' && h('div', {style: {color: 'var(--success, #059669)', fontWeight: '600'}},
        '🎉 已成功应用到本地项目！'
      ),
      activeRun.status === 'error' && h('div', {style: {color: 'var(--error, #dc2626)'}},
        h('div', {style: {fontWeight: '600'}}, '❌ 执行出错'),
        h('div', {style: {fontSize: '13px', marginTop: '4px'}}, activeRun.error)
      )
    )
  }

  return { useHomeCode, BindRepoModal, HomeCodeThread }
}
