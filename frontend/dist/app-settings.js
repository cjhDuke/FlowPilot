const SETTINGS_KEY = 'flowpilot.uiSettings'
const DEFAULT_SETTINGS = {
  proMode: false,
  homeMode: 'online',
  codeTool: 'codex',
  autoRework: false
}

function storage() {
  try { return window.localStorage } catch { return null }
}

export function loadUiSettings() {
  const s = storage()
  if (!s) return {...DEFAULT_SETTINGS}
  try {
    const raw = s.getItem(SETTINGS_KEY)
    if (!raw) return {...DEFAULT_SETTINGS}
    const parsed = JSON.parse(raw)
    return {
      proMode: !!parsed.proMode,
      homeMode: ['online', 'review', 'report'].includes(parsed.homeMode) ? parsed.homeMode : 'online',
      codeTool: ['codex', 'aliyun', 'hybrid'].includes(parsed.codeTool) ? parsed.codeTool : 'codex',
      autoRework: !!parsed.autoRework
    }
  } catch {
    return {...DEFAULT_SETTINGS}
  }
}

export function saveUiSettings(next) {
  const settings = {
    proMode: !!next.proMode,
    homeMode: ['online', 'review', 'report'].includes(next.homeMode) ? next.homeMode : 'online',
    codeTool: ['codex', 'aliyun', 'hybrid'].includes(next.codeTool) ? next.codeTool : 'codex',
    autoRework: !!next.autoRework
  }
  const s = storage()
  if (s) {
    try { s.setItem(SETTINGS_KEY, JSON.stringify(settings)) } catch {}
  }
  try {
    const payload = { type: 'fp-ui-settings', settings }
    window.postMessage(payload, '*')
    const iframes = document.querySelectorAll('iframe')
    for (const f of iframes) {
      try { f.contentWindow?.postMessage(payload, '*') } catch {}
    }
  } catch {}
  return settings
}

export function useUiSettings(React) {
  const [settings, setSettings] = React.useState(() => loadUiSettings())
  
  React.useEffect(() => {
    function handleMessage(e) {
      if (e.data && e.data.type === 'fp-ui-settings' && e.data.settings) {
        setSettings({...e.data.settings})
      }
    }
    function handleStorage(e) {
      if (e.key === SETTINGS_KEY) {
        setSettings(loadUiSettings())
      }
    }
    window.addEventListener('message', handleMessage)
    window.addEventListener('storage', handleStorage)
    return () => {
      window.removeEventListener('message', handleMessage)
      window.removeEventListener('storage', handleStorage)
    }
  }, [])

  const updateSettings = React.useCallback((patch) => {
    setSettings((current) => {
      const next = {...current, ...patch}
      return saveUiSettings(next)
    })
  }, [])

  return { settings, updateSettings }
}

function boundedInteger(value, minimum, maximum, fallback) {
  const parsed = Number(value)
  return Number.isInteger(parsed) && parsed >= minimum && parsed <= maximum ? parsed : fallback
}

export function createUnifiedSettings(React, glass, ModelSettingsComponent, request) {
  const {createElement: h, useEffect, useRef, useState} = React
  const {Button, Input, Modal, SegmentedControl} = glass

  function AdvancedSettings({open, onClose, onOpenAgentRules}) {
    const [loading, setLoading] = useState(false)
    const [saving, setSaving] = useState(false)
    const [original, setOriginal] = useState({concurrency: 5, unfinished: 16, subtasks: 4})
    const [concurrency, setConcurrency] = useState('5')
    const [unfinished, setUnfinished] = useState('16')
    const [subtasks, setSubtasks] = useState('4')
    const [error, setError] = useState('')
    const [notice, setNotice] = useState('')

    useEffect(() => {
      if (!open) {
        setLoading(false)
        return undefined
      }
      if (typeof request !== 'function') {
        setError('当前页面无法连接本地设置服务。')
        return undefined
      }
      let active = true
      setLoading(true)
      setError('')
      setNotice('')
      Promise.all([
        request('/scheduler/config'),
        request('/main-agent-rules'),
      ]).then(([scheduler, rules]) => {
        if (!active) return
        const nextConcurrency = boundedInteger(scheduler?.max_concurrency, 1, 15, 5)
        const nextUnfinished = boundedInteger(rules?.settings?.max_unfinished_tasks, 1, 64, 16)
        const nextSubtasks = boundedInteger(rules?.settings?.max_concurrent_subtasks, 1, 15, 4)
        setOriginal({concurrency: nextConcurrency, unfinished: nextUnfinished, subtasks: nextSubtasks})
        setConcurrency(String(nextConcurrency))
        setUnfinished(String(nextUnfinished))
        setSubtasks(String(nextSubtasks))
      }).catch(problem => {
        if (active) setError(problem?.message || '读取高级设置失败，请稍后重试。')
      }).finally(() => {
        if (active) setLoading(false)
      })
      return () => { active = false }
    }, [open])

    const concurrencyValue = Number(concurrency)
    const unfinishedValue = Number(unfinished)
    const subtasksValue = Number(subtasks)
    const concurrencyValid = Number.isInteger(concurrencyValue) && concurrencyValue >= 1 && concurrencyValue <= 15
    const unfinishedValid = Number.isInteger(unfinishedValue) && unfinishedValue >= 1 && unfinishedValue <= 64
    const subtasksValid = Number.isInteger(subtasksValue) && subtasksValue >= 1 && subtasksValue <= 15
    const changed = concurrencyValue !== original.concurrency
      || unfinishedValue !== original.unfinished
      || subtasksValue !== original.subtasks
    const dirty = concurrencyValid && unfinishedValid && subtasksValid && changed

    async function save(event) {
      event?.preventDefault?.()
      if (loading || saving) return
      setError('')
      setNotice('')
      if (!concurrencyValid) {
        setError('全局调度并发上限需为 1–15 的整数。')
        return
      }
      if (!subtasksValid) {
        setError('子任务执行并发需为 1–15 的整数。')
        return
      }
      if (!unfinishedValid) {
        setError('单会话未完成子任务上限需为 1–64 的整数。')
        return
      }
      if (typeof request !== 'function') {
        setError('当前页面无法连接本地设置服务。')
        return
      }
      if (!dirty) {
        setNotice('当前设置已经保存。')
        return
      }
      setSaving(true)
      let savedConcurrency = original.concurrency
      let savedUnfinished = original.unfinished
      let savedSubtasks = original.subtasks
      let schedulerSaved = false
      const completed = []
      try {
        if (concurrencyValue !== original.concurrency) {
          const data = await request('/scheduler/config', {
            method: 'PUT',
            body: JSON.stringify({max_concurrency: concurrencyValue}),
          })
          savedConcurrency = boundedInteger(data?.max_concurrency, 1, 15, concurrencyValue)
          schedulerSaved = true
          completed.push(`全局调度并发已更新为 ${savedConcurrency}`)
        }
        const rulesPatch = {}
        if (unfinishedValue !== original.unfinished) rulesPatch.max_unfinished_tasks = unfinishedValue
        if (subtasksValue !== original.subtasks) rulesPatch.max_concurrent_subtasks = subtasksValue
        if (Object.keys(rulesPatch).length) {
          const data = await request('/main-agent-rules/settings', {
            method: 'PUT',
            body: JSON.stringify(rulesPatch),
          })
          savedUnfinished = boundedInteger(data?.max_unfinished_tasks, 1, 64, unfinishedValue)
          savedSubtasks = boundedInteger(data?.max_concurrent_subtasks, 1, 15, subtasksValue)
          if (unfinishedValue !== original.unfinished) completed.push('未完成子任务上限已更新')
          if (subtasksValue !== original.subtasks) completed.push(`子任务执行并发已更新为 ${savedSubtasks}`)
        }
        setOriginal({concurrency: savedConcurrency, unfinished: savedUnfinished, subtasks: savedSubtasks})
        setConcurrency(String(savedConcurrency))
        setUnfinished(String(savedUnfinished))
        setSubtasks(String(savedSubtasks))
        setNotice('高级设置已保存，后续任务按新上限调度。')
      } catch (problem) {
        setOriginal({concurrency: savedConcurrency, unfinished: savedUnfinished, subtasks: savedSubtasks})
        if (!schedulerSaved && concurrencyValue !== original.concurrency) {
          setConcurrency(String(savedConcurrency))
        }
        const reason = problem?.message || '保存高级设置失败，请稍后重试。'
        setError(completed.length
          ? `${completed.join('；')}，但剩余设置保存失败：${reason}`
          : reason)
      } finally {
        setSaving(false)
      }
    }

    return h('form', {
      className: 'advanced-settings-form',
      id: 'advanced-settings-form',
      onSubmit: save,
    },
      h('p', {className: 'unified-settings-subtitle'},
        '集中管理并发与运行约束；修改保存后对后续任务生效。'),
      h('section', {className: 'advanced-settings-section'},
        h('div', {className: 'advanced-settings-section-head'},
          h('h3', null, '并发调度'),
          h('p', null, '分别控制调度队列、子任务同时执行数与单会话容量。')),
        h('div', {className: 'advanced-setting-row'},
          h('div', {className: 'advanced-setting-copy'},
            h('label', {htmlFor: 'advanced-max-concurrency'}, '全局调度并发上限'),
            h('small', null, '主 Agent 轮次与后台任务进入调度队列的并发上限，范围 1–15。')),
          h('div', {className: 'advanced-setting-control'},
            h(Input, {
              id: 'advanced-max-concurrency',
              type: 'number',
              min: 1,
              max: 15,
              step: 1,
              inputMode: 'numeric',
              value: concurrency,
              disabled: loading || saving,
              'aria-label': '全局调度并发上限',
              onValueChange: value => {
                setNotice('')
                setError('')
                setConcurrency(value)
              },
            }),
            h('span', {className: 'advanced-setting-unit'}, '路'))),
        h('div', {className: 'advanced-setting-row'},
          h('div', {className: 'advanced-setting-copy'},
            h('label', {htmlFor: 'advanced-max-subtasks'}, '子任务执行并发'),
            h('small', null, '同时执行的子任务数量；调低可减少本机资源占用，范围 1–15。')),
          h('div', {className: 'advanced-setting-control'},
            h(Input, {
              id: 'advanced-max-subtasks',
              type: 'number',
              min: 1,
              max: 15,
              step: 1,
              inputMode: 'numeric',
              value: subtasks,
              disabled: loading || saving,
              'aria-label': '子任务执行并发',
              onValueChange: value => {
                setNotice('')
                setError('')
                setSubtasks(value)
              },
            }),
            h('span', {className: 'advanced-setting-unit'}, '个'))),
        h('div', {className: 'advanced-setting-row'},
          h('div', {className: 'advanced-setting-copy'},
            h('label', {htmlFor: 'advanced-max-unfinished'}, '单会话未完成子任务上限'),
            h('small', null, '每个主 Agent 会话执行中与排队中的子任务合计，范围 1–64。')),
          h('div', {className: 'advanced-setting-control'},
            h(Input, {
              id: 'advanced-max-unfinished',
              type: 'number',
              min: 1,
              max: 64,
              step: 1,
              inputMode: 'numeric',
              value: unfinished,
              disabled: loading || saving,
              'aria-label': '单会话未完成子任务上限',
              onValueChange: value => {
                setNotice('')
                setError('')
                setUnfinished(value)
              },
            }),
            h('span', {className: 'advanced-setting-unit'}, '个'))),
      ),
      h('section', {className: 'advanced-settings-section advanced-settings-more'},
        h('div', {className: 'advanced-settings-section-head'},
          h('h3', null, '其他设置'),
          h('p', null, '执行器、任务路由、全局硬约束与审美门槛在 Agent 规则中管理。')),
        onOpenAgentRules && h(Button, {
          type: 'button',
          size: 'md',
          onClick: onOpenAgentRules,
        }, '前往 Agent 规则')),
      (error || notice) && h('div', {
        className: 'advanced-settings-message' + (error ? ' is-error' : ''),
        role: error ? 'alert' : 'status',
      }, error || notice),
      h('div', {className: 'model-settings-footer-actions advanced-settings-footer'},
        h('small', {className: 'advanced-settings-footnote'},
          loading ? '正在读取高级设置…' : '只影响后续调度'),
        h('div', {className: 'model-settings-footer-primary'},
          h(Button, {type: 'button', size: 'md', onClick: onClose}, '关闭'),
          h(Button, {
            type: 'submit',
            size: 'md',
            variant: 'filled',
            disabled: loading || saving || !changed,
          }, saving ? '保存中…' : '保存设置')))
    )
  }

  return function UnifiedSettings({open, onClose, models, onModelSave, onOpenAgentRules}) {
    const [tab, setTab] = useState('models')
    const hasOpenedRef = useRef(Boolean(open))
    if (open) hasOpenedRef.current = true

    useEffect(() => {
      if (open) setTab('models')
    }, [open])

    useEffect(() => {
      if (open && models && !models.draft && models.active) {
        models.edit(models.active)
      }
    }, [open, models?.draft, models?.active])

    const tabs = [
      {value: 'models', label: '内置模型与密钥'},
      {value: 'advanced', label: '高级设置'},
    ]

    return h(Modal, {
      className: 'fp-dialog model-settings unified-settings-dialog',
      size: 'lg',
      open: Boolean(open),
      title: '设置',
      dismissible: true,
      closeButton: true,
      onOpenChange: (v) => { if (!v) onClose && onClose() },
      footer: null
    },
      hasOpenedRef.current && h('div', {className: 'unified-settings-content'},
        SegmentedControl
          ? h(SegmentedControl, {
              className: 'unified-settings-tabs',
              size: 'md',
              'aria-label': '设置分类',
              value: tab,
              onValueChange: setTab,
              items: tabs,
            })
          : h('div', {
              className: 'unified-settings-tablist',
              role: 'tablist',
              'aria-label': '设置分类',
            }, ...tabs.map(item => h('button', {
              key: item.value,
              type: 'button',
              role: 'tab',
              className: tab === item.value ? 'active' : '',
              'aria-selected': tab === item.value,
              onClick: () => setTab(item.value),
            }, item.label))),
        tab === 'models'
          ? h(React.Fragment, null,
              h('p', {className: 'unified-settings-subtitle'},
                '内置模型供需求分析与需求拆解使用；主 Agent 执行器请在 Agent 规则中选择。'),
              ModelSettingsComponent
                ? h(ModelSettingsComponent, {models, onSave: onModelSave, close: onClose})
                : h('p', {className: 'unified-settings-subtitle'}, '正在加载模型配置组件…'))
          : h(AdvancedSettings, {open, onClose, onOpenAgentRules})
      )
    )
  }
}
