import {conflictRunning as running, createConflictChat} from './conflict-chat.js'
import {createConflictTestTriage} from './conflict-test-triage.js'

export function conflictStatusLabel(status) {
  return {
    draft: '待执行',
    ready: '待执行',
    queued: '排队中',
    running: '执行中',
    awaiting_acceptance: '待人工验收',
    completed: '已处理',
    failed: '失败',
    cancelled: '已取消',
    merged_cleaned: '已合并清理',
  }[status] || status || '待执行'
}

export function prHeadLabel(pull) {
  const head = pull?.head || {}
  const base = pull?.base || {}
  const repo = head.repo ? `${head.repo}:` : ''
  return `${repo}${head.ref || '未知分支'} → ${base.ref || 'main'}`
}

export function createConflictAgent(React, glass, Choice, request) {
  const h = React.createElement
  const {useEffect, useRef, useState} = React
  const {Button} = glass
  const ConflictChat = createConflictChat(React, glass)
  const ConflictTestTriage = createConflictTestTriage(React, Button)
  const packSession = res => ({
    ...(res?.session || res || {}),
    triage: res?.triage ?? res?.session?.triage ?? null,
    messages: res?.messages || res?.session?.messages || [],
    events: res?.events || res?.session?.events || [],
  })
  return function ConflictAgent({
    initialRequirementId, onConsumedRequirement, initialSessionId, onConsumedSession,
    onOpenKanban, sessionIndex: {sessions, refresh, problem: listError},
  }) {
    const [panel, setPanel] = useState(null)
    const openPanel = panel ?? (sessions.length ? '' : 'pulls')
    const [config, setConfig] = useState({clis: [], providers: []})
    const [pulls, setPulls] = useState([])
    const [pullRepo, setPullRepo] = useState('')
    const [pullRepoLabel, setPullRepoLabel] = useState('')
    const [selectedPulls, setSelectedPulls] = useState([])
    const [pullError, setPullError] = useState('')
    const [pullBusy, setPullBusy] = useState(false)
    const [batchBusy, setBatchBusy] = useState(false)
    const [selectedId, setSelectedId] = useState('')
    const [showArchived, setShowArchived] = useState(false)
    const [detail, setDetail] = useState(null)
    const selection = useRef(0)
    const detailPane = useRef(null)
    const revealResult = useRef(false)
    const [error, setError] = useState('')
    const [notice, setNotice] = useState('')
    const [cli, setCli] = useState('')
    const [provider, setProvider] = useState('')
    const [model, setModel] = useState('')
    const [effort, setEffort] = useState('')
    const [manual, setManual] = useState(false)
    const [refreshing, setRefreshing] = useState(false)
    const [baseUrl, setBaseUrl] = useState('')
    const [apiKey, setApiKey] = useState('')
    const [clearKey, setClearKey] = useState(false)
    const [autoTest, setAutoTest] = useState(true)
    const [autoPush, setAutoPush] = useState(true)
    const [autoCleanup, setAutoCleanup] = useState(false)
    const [drafts, setDrafts] = useState({})
    const [batchInstruction, setBatchInstruction] = useState('')
    const [busy, setBusy] = useState(false)
    const [stopping, setStopping] = useState(false)
    const [merging, setMerging] = useState(false)
    const [lockBusy, setLockBusy] = useState(false)
    const [actor, setActor] = useState('')
    const [reason, setReason] = useState('')
    const [followupBusy, setFollowupBusy] = useState(false)
    const currentCli = config.clis?.find(item => item.id === cli) || config.clis?.[0]
    const currentProvider = config.providers?.find(item => item.id === provider) || config.providers?.[0]

    const load = async (id, reveal = false) => {
      const version = ++selection.current
      setError('')
      try {
        const value = packSession(await request(
          `/conflict-agents/sessions/${encodeURIComponent(id)}`
        ))
        if (version !== selection.current) return
        revealResult.current = reveal
        setDetail(value)
        setSelectedId(value.id)
        setPanel('')
        setActor('')
        setReason('')
      } catch (problem) {
        if (version === selection.current) setError(problem.message)
      }
    }
    const createFollowup = async fingerprint => {
      const id = detail.id
      setFollowupBusy(true)
      setError('')
      try {
        await request(`/conflict-agents/sessions/${encodeURIComponent(id)}/failures/${encodeURIComponent(fingerprint)}/followup`, {
          method: 'POST',
        })
        const fresh = packSession(await request(`/conflict-agents/sessions/${encodeURIComponent(id)}`))
        setDetail(current => current?.id === id ? fresh : current)
      } catch (err) {
        setError(err.message)
      } finally {
        setFollowupBusy(false)
      }
    }
    const refreshPulls = async () => {
      setPullBusy(true)
      setPullError('')
      try {
        const query = pullRepo.trim() ? `?repo=${encodeURIComponent(pullRepo.trim())}` : ''
        const data = await request(`/conflict-agents/pulls${query}`)
        setPulls(data.pulls || [])
        setPullRepoLabel(data.repository?.full_name || data.repo || '')
        setSelectedPulls(ids => ids.filter(id => (data.pulls || []).some(pull => pull.number === id)))
      } catch (problem) {
        setPullError(problem.message)
      } finally {
        setPullBusy(false)
      }
    }
    const reloadModels = async () => {
      setRefreshing(true)
      try {
        const next = await request('/conflict-agents/config')
        setConfig(prev => ({...prev, clis: next.clis}))
        setNotice('模型列表已刷新')
        setTimeout(() => setNotice(''), 2500)
        setError('')
      } catch (problem) {
        setError(problem.message)
      } finally {
        setRefreshing(false)
      }
    }

    useEffect(() => {
      request('/conflict-agents/config').then(c => {
        const cfg = c.config || {}
        setConfig(c)
        setCli(cfg.cli_id || c.clis?.[0]?.id || '')
        setProvider(cfg.provider_id || (cfg.provider_mode === 'official' ? 'official' : 'custom'))
        setModel(cfg.model || '')
        setEffort(cfg.reasoning_effort || '')
        setBaseUrl(cfg.api_base_url || '')
        setAutoTest(cfg.auto_test ?? true)
        setAutoPush(cfg.auto_commit_push ?? true)
        setAutoCleanup(cfg.auto_cleanup_worktree ?? false)
      }).catch(problem => setError(problem.message))
    }, [])

    useEffect(() => {
      if (!initialRequirementId) return
      let live = true
      const version = ++selection.current
      request(
        `/conflict-agents/from-requirement/${encodeURIComponent(initialRequirementId)}`,
        {method: 'POST', body: '{}'}
      ).then(async value => {
        if (!live || version !== selection.current) return
        const session = packSession(value)
        setSelectedId(session.id)
        setDetail(session)
        await refresh()
        onConsumedRequirement?.()
      }).catch(problem => live && setError(problem.message))
      return () => { live = false }
    }, [initialRequirementId])

    useEffect(() => {
      if (initialSessionId) load(initialSessionId, true).then(onConsumedSession)
    }, [initialSessionId])

    useEffect(() => {
      if (!revealResult.current) return
      revealResult.current = false
      detailPane.current?.focus({preventScroll: true})
      detailPane.current?.scrollIntoView({block: 'start'})
    }, [detail])

    const executing = running(detail?.status)
    const listedStatus = sessions.find(item => item.id === selectedId)?.status
    useEffect(() => {
      if (!selectedId || (!executing && !running(listedStatus))) return
      let live = true
      let timer
      const poll = async () => {
        const version = selection.current
        try {
          const value = packSession(await request(
            `/conflict-agents/sessions/${encodeURIComponent(selectedId)}`
          ))
          if (live && version === selection.current) {
            setDetail(prev => prev?.id === selectedId ? value : prev)
          }
          if (!running(value.status)) {
            if (executing) await refresh()
            return
          }
        } catch (problem) {
          if (live && version === selection.current) setError(problem.message)
        }
        if (live) timer = setTimeout(poll, 1500)
      }
      poll()
      return () => { live = false; clearTimeout(timer) }
    }, [selectedId, executing, running(listedStatus)])

    const save = async (showNotice = true) => {
      setError('')
      const body = {
        cli_id: cli,
        provider_mode: currentProvider?.mode || currentProvider?.provider_mode || 'official',
        provider_id: provider,
        model,
        reasoning_effort: effort,
        api_base_url: baseUrl,
        clear_api_key: clearKey,
        auto_test: autoTest,
        auto_commit_push: autoPush,
        auto_cleanup_worktree: autoCleanup,
        auto_merge_pr: false,
      }
      if (apiKey) body.api_key = apiKey
      const res = await request('/conflict-agents/config', {
        method: 'PUT',
        body: JSON.stringify(body),
      })
      setConfig(prev => ({...prev, ...res, config: res.config || prev.config}))
      setApiKey('')
      setClearKey(false)
      if (showNotice) {
        setNotice('配置已保存')
        setTimeout(() => setNotice(''), 2500)
      }
      return res
    }
    const saveClick = async () => {
      try {
        await save()
      } catch (problem) {
        setError(problem.message)
      }
    }
    const togglePull = (number, checked) => {
      setSelectedPulls(ids => checked
        ? [...new Set([...ids, number])]
        : ids.filter(id => id !== number))
    }
    const startBatch = async () => {
      if (!selectedPulls.length || batchBusy) return
      if (!autoTest || !autoPush) {
        setError('批量处理前请开启自动测试和“测试通过后 commit 并 push”。')
        return
      }
      setBatchBusy(true)
      setError('')
      try {
        await save(false)
        const ordered = selectedPulls.filter(
          number => pulls.some(pull => pull.number === number)
        )
        const result = await request('/conflict-agents/batches', {
          method: 'POST',
          body: JSON.stringify({
            repo: pullRepo.trim(),
            pr_numbers: ordered,
            instruction: batchInstruction.trim(),
            cli_id: cli,
            provider_mode: currentProvider?.mode || currentProvider?.provider_mode || 'official',
            provider_id: provider,
            model,
            reasoning_effort: effort,
          }),
        })
        setSelectedPulls([])
        setBatchInstruction('')
        setNotice(`已创建 ${result.sessions?.length || ordered.length} 条冲突处理会话；每条测试推送后都会停下来等待人工验收。`)
        setTimeout(() => setNotice(''), 5000)
        const first = result.sessions?.find(item => item.id === result.session_id) || result.sessions?.[0]
        if (first) await load(first.id)
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        setError(problem.message)
      } finally {
        setBatchBusy(false)
      }
    }
    const run = async () => {
      if (busy || merging || running(detail.status)) return
      const id = detail.id
      const version = selection.current
      setBusy(true)
      setError('')
      try {
        const result = await request(`/conflict-agents/sessions/${encodeURIComponent(id)}/run`, {
          method: 'POST',
          body: JSON.stringify({
            cli_id: cli,
            provider_mode: currentProvider?.mode || 'official',
            provider_id: provider,
            model,
            reasoning_effort: effort,
            instruction: (drafts[id] || '').trim(),
          }),
        })
        setDrafts(prev => ({...prev, [id]: ''}))
        if (version === selection.current) {
          setDetail(prev => ({...prev, status: result.status, events: result.events}))
        }
        await refresh()
      } catch (problem) {
        setError(problem.message)
      } finally {
        setBusy(false)
      }
    }
    const lock = detail?.lock
    const lockRequest = async action => {
      const id = detail.id
      const version = selection.current
      const url = `/conflict-agents/sessions/${encodeURIComponent(id)}/lock`
      const title = action === 'release' ? '手动释放' : '接管并重新处理'
      if (action && !window.confirm(
        `确认${title} PR #${lock.pr || '?'} 的仓库锁？旧执行将失效。\n操作者：${actor}\n原因：${reason}`
      )) return
      setLockBusy(true)
      setError('')
      try {
        if (action) {
          await request(`${url}/${action}`, {
            method: 'POST',
            body: JSON.stringify({oid: lock.oid, actor: actor.trim(), reason: reason.trim(), confirm: true}),
          })
          setReason('')
          if (version === selection.current) await load(id)
          await refresh()
        } else {
          const value = await request(url)
          setDetail(prev => prev?.id === id ? {...prev, lock: value.lock} : prev)
        }
      } catch (problem) {
        setError(problem.message)
      } finally {
        setLockBusy(false)
      }
    }
    const cancel = async () => {
      const version = selection.current
      setStopping(true)
      setError('')
      try {
        await request(`/conflict-agents/sessions/${encodeURIComponent(detail.id)}/cancel`, {
          method: 'POST', body: '{}',
        })
        if (version === selection.current) await load(detail.id)
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        setError(problem.message)
      } finally {
        setStopping(false)
      }
    }
    const complete = async force => {
      const version = selection.current
      try {
        const result = packSession(await request(
          `/conflict-agents/sessions/${encodeURIComponent(detail.id)}/complete`,
          {method: 'POST', body: JSON.stringify({force})}
        ))
        if (version === selection.current) setDetail(result)
        await refresh()
      } catch (problem) {
        setError(problem.message)
      }
    }
    const archive = async restore => {
      if (!detail || running(detail.status)) return
      try {
        const action = restore ? 'restore' : 'archive'
        const value = packSession(await request(
          `/conflict-agents/sessions/${encodeURIComponent(detail.id)}/${action}`,
          {method: 'POST', body: '{}'},
        ))
        setDetail(value)
        await refresh()
      } catch (problem) { setError(problem.message) }
    }
    const deleteConversation = async forceRelease => {
      if (!detail || running(detail.status)) return
      try {
        await request(`/conflict-agents/sessions/${encodeURIComponent(detail.id)}${forceRelease ? '?force_release_lock=true' : ''}`, {method: 'DELETE'})
        selection.current++
        setDetail(null)
        setSelectedId('')
        setError('')
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        if (!forceRelease && String(problem.message).includes('仓库锁')
          && window.confirm('此会话仍持有远端仓库锁。强制释放锁并删除对话？')) {
          await deleteConversation(true)
          return
        }
        setError(problem.message)
      }
    }
    const accept = async () => {
      if (!detail || merging || running(detail.status)) return
      const version = selection.current
      const delivery = detail.delivery_pr_number && detail.delivery_pr_number !== detail.pr_number
        ? `交付 PR #${detail.delivery_pr_number}` : `PR #${detail.pr_number || ''}`
      const message = `人工验收已通过吗？确认将${delivery} 合并到远端 ${detail.base_branch || 'main'}。`
      if (!window.confirm(message)) return
      setMerging(true)
      setError('')
      try {
        const value = await request(
          `/conflict-agents/sessions/${encodeURIComponent(detail.id)}/accept`,
          {method: 'POST', body: JSON.stringify({method: 'merge'})}
        )
        if (version === selection.current) setDetail(packSession(value))
        setNotice(
          `PR #${value.merge?.number || detail.pr_number || ''} 已合并到远端主分支`
          + (value.next_session ? '，下一条冲突处理已开始。'
            : value.next_error ? `；下一条未启动：${value.next_error}` : '')
        )
        setTimeout(() => setNotice(''), 5000)
        if (version === selection.current && value.next_session?.id) await load(value.next_session.id)
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        if (version === selection.current) await load(detail.id)
        setError(problem.message)
      } finally {
        setMerging(false)
      }
    }

    const options = rows => (rows || []).map(item => ({value: item.id, label: item.name}))
    const changeCli = value => {
      const next = config.clis.find(item => item.id === value)
      setCli(value)
      setManual(false)
      if (value === 'flowpilot-deepseek') {
        setProvider('official')
        setModel('deepseek-v4.1-flash')
      } else if (!next?.models?.includes(model)) setModel('')
      if (!next?.reasoning_efforts?.includes(effort)) setEffort('')
    }
    const models = [...new Set([...(currentCli?.models || []), model].filter(Boolean))]
    const field = (label, items, value, onValueChange) => h(
      'label', null, label,
      h(Choice, {items, value, onValueChange, 'aria-label': label})
    )
    const modelField = manual
      ? h('label', null, '模型', h('div', {className: 'ca-manual'},
          h('input', {
            autoFocus: true, 'aria-label': '模型名称', value: model,
            onChange: event => setModel(event.target.value),
            placeholder: '留空继承本机 CLI',
          }),
          h('button', {type: 'button', onClick: () => setManual(false)}, '返回列表')))
      : field('模型', [
          {value: '', label: '默认（继承本机 CLI）'},
          ...models.map(value => ({value, label: value})),
          {value: null, label: '手动输入模型名…'},
        ], model, value => value === null ? setManual(true) : setModel(value))
    const canAccept = detail && !running(detail.status)
      && detail.status === 'awaiting_acceptance'
      && detail.pr_state !== 'merged' && detail.status !== 'merged_cleaned'
    const canComplete = detail && !running(detail.status) && !detail.worktree_deleted
      && (detail.source_kind !== 'github_pr'
        || detail.pr_state === 'merged' || detail.status === 'merged_cleaned')
    const batchBlocked = detail?.batch
      && ['processing', 'waiting_acceptance'].includes(detail.batch.status)
      && detail.batch.current_session_id
      && detail.batch.current_session_id !== detail.id
    const activeBatch = sessions.find(item =>
      item.batch && ['processing', 'waiting_acceptance'].includes(item.batch.status)
    )

    return h('section', {className: 'ca-root'},
      h('header', {className: 'ca-heading'},
        h('h1', null, '冲突合并 Agent'),
        h('div', {className: 'ca-actions'},
          [['config', '执行器配置'], ['pulls', '远端 PR']].map(([id, label]) =>
            h(Button, {key: id, type: 'button', size: 'sm', 'aria-expanded': openPanel === id,
              onClick: () => setPanel(openPanel === id ? '' : id)},
            label, openPanel === id ? '  ▴' : '  ▾')))),
      notice && h('p', {className: 'ca-notice', role: 'status'}, notice),
      error && !detail && h('p', {className: 'ca-error', role: 'alert'}, error),
      listError && h('p', {className: 'ca-error', role: 'alert'}, listError,
        ' ', h(Button, {type: 'button', size: 'sm', onClick: refresh}, '重试刷新会话')),
      openPanel === 'config' && h('div', {className: 'ca-config'},
        h('div', {className: 'ca-config-grid'},
          field('本地 CLI', options(config.clis), cli, changeCli),
          field('供应商', options(config.providers.map(item => cli === 'flowpilot-deepseek' && item.id === 'official'
            ? {...item, name:'百炼 · 使用已绑定密钥'} : item)), provider, setProvider),
          modelField,
          field('思考强度', [
            {value: '', label: '默认'},
            ...(currentCli?.reasoning_efforts || []).map(value => ({value, label: value})),
          ], effort, setEffort)),
        (currentProvider?.mode === 'third_party' || currentProvider?.provider_mode === 'third_party')
          && h('div', {className: 'ca-credentials'},
            h('input', {
              placeholder: 'Base URL', value: baseUrl,
              onChange: event => setBaseUrl(event.target.value),
            }),
            h('input', {
              type: 'password', placeholder: config.config?.api_key_hint || '留空保持不变',
              value: apiKey, onChange: event => setApiKey(event.target.value),
            }),
            h('button', {type: 'button', onClick: () => setClearKey(true)}, '清空 API Key')),
        h('div', {className: 'ca-config-foot'},
          h('div', {className: 'ca-checks'}, [
            ['自动选测改动文件', autoTest, setAutoTest],
            ['测试通过后 commit 并 push 更新 PR', autoPush, setAutoPush],
            ['人工验收合并后自动清理冲突工作树', autoCleanup, setAutoCleanup],
          ].map(([label, value, set]) => h('label', {key: label},
            h('input', {
              type: 'checkbox', checked: value,
              onChange: event => set(event.target.checked),
            }), label))),
          h('div', {className: 'ca-save'},
            h(Button, {type: 'button', size: 'sm', onClick: saveClick}, '保存配置'),
            h(Button, {type: 'button', size: 'sm', onClick: reloadModels, disabled: refreshing || !cli},
              refreshing ? '正在读取…' : '刷新 CLI 模型')))),
      openPanel === 'pulls' && h('section', {className: 'ca-pulls'},
        h('div', {className: 'ca-pulls-head'},
          h('div', null,
            h('strong', null, '远端开放 PR'),
            h('p', null, pullRepoLabel
              ? `当前仓库：${pullRepoLabel}`
              : '填写本地仓库路径后同步 GitHub 上当前开放的 PR。')),
          h('div', {className: 'ca-pulls-tools'},
            h('input', {
              value: pullRepo, placeholder: '仓库路径（留空使用当前 FlowPilot 仓库）',
              'aria-label': '远端 PR 仓库路径',
              onChange: event => setPullRepo(event.target.value),
            }),
            h(Button, {
              type: 'button', size: 'sm', onClick: refreshPulls, disabled: pullBusy,
            }, pullBusy ? '同步中…' : '同步远端开放 PR'))),
        pullError && h('p', {className: 'ca-error', role: 'alert'}, pullError),
        pulls.length > 0
          ? h('div', {className: 'ca-pull-list'}, pulls.map(pull =>
              h('label', {
                key: pull.number,
                className: `ca-pull-row${selectedPulls.includes(pull.number) ? ' selected' : ''}`,
              },
              h('input', {
                type: 'checkbox',
                checked: selectedPulls.includes(pull.number),
                onChange: event => togglePull(pull.number, event.target.checked),
              }),
              h('span', {className: 'ca-pull-main'},
                h('strong', null, `PR #${pull.number} · ${pull.title || ''}`),
                h('small', null, prHeadLabel(pull))),
              h('span', {
                className: 'ca-pull-badge'
                  + (pull.mergeable_state === 'dirty' ? ' conflict' : ''),
              }, pull.conflict_session
                ? conflictStatusLabel(pull.conflict_session.status)
                : pull.mergeable_state === 'dirty' ? '有冲突' : '开放'))))
          : h('p', {className: 'ca-pull-empty'}, '点击“同步远端开放 PR”读取列表。'),
        h('div', {className: 'ca-batch-bar'},
          h('span', null,
            activeBatch
              ? `批次 ${activeBatch.batch_position}/${activeBatch.batch_total} · PR #${activeBatch.pr_number} · ${conflictStatusLabel(activeBatch.status)}`
              : `已按勾选顺序选择 ${selectedPulls.length} 条；每条都会先停在“待人工验收”。`),
          selectedPulls.length > 0 && h('input', {
            className: 'ca-batch-instruction', value: batchInstruction,
            'aria-label': '批次补充说明', placeholder: '批次补充说明（可选）',
            onChange: event => setBatchInstruction(event.target.value),
          }),
          h(Button, {
            type: 'button', variant: 'filled',
            disabled: !selectedPulls.length || batchBusy || !autoTest || !autoPush,
            onClick: startBatch,
          }, batchBusy ? '正在创建批次…' : '开始批量处理'))),
      h('div', {className: 'ca-workspace'},
        !!sessions.length && h('aside', {className: 'ca-sessions'},
          ...sessions.filter(session => !session.archived).map(session =>
          h('button', {
            type: 'button', key: session.id,
            className: session.id === selectedId ? 'active' : '',
            onClick: () => load(session.id),
          },
          h('strong', null,
            `${session.pr_number ? 'PR #' + session.pr_number + ' · ' : ''}`
            + `${session.pr_title || session.requirement_title || session.title || '未命名 PR'}`),
          h('small', {className: 'ca-state-' + session.status},
            conflictStatusLabel(session.status),
            session.batch_total > 1 && ` · 批次 ${session.batch_position}/${session.batch_total}`,
            session.worktree_deleted ? ' · 工作树已清理' : ''))),
          h('button', {type: 'button', className: 'ca-archive-toggle', 'aria-expanded': showArchived, onClick: () => setShowArchived(value => !value)}, `${showArchived ? '收起' : '展开'}已归档（${sessions.filter(session => session.archived).length}）`),
          showArchived && sessions.filter(session => session.archived).map(session => h('button', {
            type: 'button', key: session.id, className: session.id === selectedId ? 'active' : '', onClick: () => load(session.id),
          }, h('strong', null, `${session.pr_number ? 'PR #' + session.pr_number + ' · ' : ''}${session.pr_title || session.requirement_title || session.title || '未命名会话'}`),
          h('small', null, `${session.branch || ''} · ${conflictStatusLabel(session.status)} · 已归档`)))),
        !detail && cli && h('div', {
          className: 'ca-welcome', style: {gridColumn: sessions.length ? 'auto' : '1 / -1'},
        },
          h('div', null,
            h('strong', null, sessions.length ? '选择一个合并会话' : '暂无合并会话'),
            h('p', null, sessions.length
              ? '从列表打开会话，查看 PR 详情和执行记录。'
              : '打开「远端 PR」，同步后选择需要处理的 PR。')),
          onOpenKanban && h(Button, {
            type: 'button', size: 'sm', onClick: onOpenKanban,
          }, '打开需求看板')),
        detail && h('article', {className: 'ca-detail', ref: detailPane, tabIndex: -1},
          h('div', {className: 'ca-summary'},
            h('div', {className: 'ca-title'},
              h('strong', null, `PR #${detail.pr_number || '—'} · ${detail.pr_title || detail.requirement_title || ''}`),
              h('span', {className: 'ca-state-' + detail.status}, conflictStatusLabel(detail.status))),
            h('p', {className: 'ca-branch'}, `${detail.pr_head_ref || detail.branch || ''} → ${detail.base_branch || 'main'}`),
            detail.external_session_id && h('span', {className: 'ca-session-badge'}, '支持续聊'),
            detail.context_summary && h('details', {className: 'ca-memory'}, h('summary', null, '工作记忆摘要'), h('p', null, detail.context_summary)),
            canAccept && h('div', {className: 'ca-review'},
              h('strong', {role: 'status'}, detail.triage?.status === 'skipped' ? '无需解决冲突' : '冲突已处理'),
              (detail.delivery_pr_url || detail.pr_url) && h('a', {
                href: detail.delivery_pr_url || detail.pr_url, target: '_blank', rel: 'noreferrer',
              }, `查看 PR #${detail.delivery_pr_number || detail.pr_number}`),
              h(Button, {type: 'button', variant: 'filled', disabled: merging || busy, onClick: accept},
                merging ? '合并中…' : '验收通过并合并 PR'))),
          (detail.status === 'completed' || detail.status === 'merged_cleaned')
            && h('p', {className: 'ca-notice', role: 'status'},
              detail.pr_state === 'merged'
                ? `PR 已合并${detail.worktree_deleted ? '，工作树已清理' : ''}。`
                : '本地冲突处理已完成。请查看 Agent 回复和执行记录。'),
          detail.status === 'cancelled' && h('p', {className: 'ca-notice', role: 'status'}, '已停止冲突处理。'),
          detail.status === 'failed' && detail.last_error && h('div', {className: 'ca-error-card'},
            h('strong', null, '执行失败'),
            h('p', null, detail.last_error)),
          h('div', {className: 'ca-info', key: 'info-' + detail.id},
            h(ConflictTestTriage, {
              report: detail.triage, disabled: followupBusy || running(detail.status), onFollowup: createFollowup,
            }),
            h('details', {className: 'ca-fold'},
              h('summary', null, 'PR 详情与工作树'),
              h('div', {className: 'ca-pr-info'},
                detail.pr_url && h('a', {href: detail.pr_url, target: '_blank', rel: 'noreferrer'},
                  `${detail.pr_head_repo || ''} #${detail.pr_number}`),
                !!detail.delivery_pr_number && detail.delivery_pr_number !== detail.pr_number &&
                  h('p', null, '交付 PR ', detail.delivery_pr_url
                    ? h('a', {href: detail.delivery_pr_url, target: '_blank', rel: 'noreferrer'}, '#' + detail.delivery_pr_number)
                    : '#' + detail.delivery_pr_number),
                h('p', null, detail.pr_body || '（无 PR 描述）'),
                h('code', null, detail.worktree_path || '', detail.worktree_deleted ? ' · 工作树已清理' : !detail.worktree_path ? '工作树待按需创建' : detail.worktree_exists === false ? ' · 工作树缺失（执行时自动重建）' : ''))),
            h('details', {className: 'ca-fold' + (lock?.lost ? ' ca-warning' : ''), key: String(!!lock?.lost), open: !!lock?.lost},
              h('summary', null, '仓库锁', h('span', null, lock ? (lock.lost ? '已失联' : `使用中 · ${lock.phase}`) : '本会话未持锁')),
              h(Button, {type: 'button', size: 'sm', disabled: lockBusy, onClick: () => lockRequest()},
                lockBusy ? '查询中…' : '刷新远端锁'),
              lock && h('p', {role: 'status'},
                `PR #${lock.pr || '?'} · ${lock.phase} · 会话 ${lock.session_id} · v${lock.version || 0}`,
                h('br'), `获取：${lock.acquired ? new Date(lock.acquired).toLocaleString() : '未知'}`,
                ` · 最近续期：${lock.renewed ? new Date(lock.renewed).toLocaleString() : '未知'}`,
                lock.lost ? '。续期已中断，请核实后释放或接管。'
                  : lock.session_id !== detail.id && '。请等待该阶段结束后重试。'),
              lock && (lock.lost || (lock.local && lock.phase === '冲突处理')) && h('div', {className: 'ca-actions'},
                h('input', {'aria-label': '操作者', placeholder: '操作者', value: actor,
                  onChange: e => setActor(e.target.value)}),
                h('input', {'aria-label': '操作原因', placeholder: '操作原因', value: reason,
                  onChange: e => setReason(e.target.value)}),
                h(Button, {type: 'button', disabled: lockBusy || !actor.trim() || !reason.trim(),
                  onClick: () => lockRequest('release')}, '手动释放'),
                lock.lost && !executing && !batchBlocked && h(Button, {
                  type: 'button', disabled: lockBusy || !actor.trim() || !reason.trim(),
                  onClick: () => lockRequest('takeover'),
                }, '接管并重新处理')))),
          h(ConflictChat, {
            key: detail.id, session: detail, draft: drafts[detail.id] || '',
            onDraft: value => setDrafts(prev => ({...prev, [detail.id]: value})),
            onRun: run, onStop: cancel, busy: busy || merging, stopping,
            blocked: batchBlocked, error,
          }),
          h('div', {className: 'ca-actions'},
            h(Button, {type: 'button', disabled: running(detail.status), onClick: () => archive(Boolean(detail.archived))}, detail.archived ? '恢复对话' : '归档对话'),
            h(Button, {type: 'button', disabled: running(detail.status), onClick: () => window.confirm(
              `确定删除此对话？${detail.source_kind === 'github_pr' ? '远端 PR 会话会同步清理临时工作树与临时分支。' : '需求会话会保留需求工作树。'}`
            ) && deleteConversation(false)}, '删除对话'),
            canComplete && h(Button, {
              type: 'button',
              onClick: () => window.confirm(
                '核对远端合并状态并清理工作树 ' + detail.worktree_path
                + '？分支和提交将保留。'
              ) && complete(false),
            }, detail.source_kind === 'github_pr' ? '核对远端合并并清理工作树' : '核对已完成并清理工作树')))))
  }
}
