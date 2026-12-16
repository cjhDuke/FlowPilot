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

export function createUnifiedSettings(React, glass, Choice, ModelSettingsComponent) {
  const {createElement: h, useState, useEffect, useCallback} = React
  const {Button, Modal, SegmentedControl, Glass} = glass

  return function UnifiedSettings({
    open,
    onClose,
    initialTab = 'general',
    settings,
    updateSettings,
    models,
    onModelSave
  }) {
    const [tab, setTab] = useState(initialTab)
    const [localSettings, setLocalSettings] = useState(() => settings || loadUiSettings())

    useEffect(() => {
      if (settings) setLocalSettings(settings)
    }, [settings])

    useEffect(() => {
      if (open && initialTab) {
        setTab(initialTab)
      }
    }, [open, initialTab])

    useEffect(() => {
      if (open && tab === 'models' && models && !models.draft && models.active) {
        models.edit(models.active)
      }
    }, [open, tab, models?.draft, models?.active])

    if (!open) return null

    function handleGeneralChange(patch) {
      const next = {...localSettings, ...patch}
      setLocalSettings(next)
      if (updateSettings) updateSettings(patch)
      else saveUiSettings(next)
    }

    const homeModeItems = [
      {value: 'online', label: 'AI 智能对话 (online)'},
      {value: 'review', label: '本地需求评审 (review)'},
      {value: 'report', label: '原文整理 Markdown (report)'}
    ]

    const codeToolItems = [
      {value: 'codex', label: '本机 Codex'},
      {value: 'aliyun', label: '在线 API'},
      {value: 'hybrid', label: 'Hybrid (Codex + 阿里云)'}
    ]

    const isModelsTab = tab === 'models'

    return h(Modal, {
      className: 'fp-dialog unified-settings-dialog',
      size: 'lg',
      open: true,
      title: '统一设置',
      dismissible: true,
      closeButton: true,
      onOpenChange: (v) => { if (!v) onClose && onClose() },
      footer: isModelsTab ? null : h(Button, {type: 'button', size: 'md', variant: 'filled', onClick: onClose}, '完成')
    },
      h('div', {className: 'unified-settings-content'},
        h(SegmentedControl, {
          value: tab,
          onValueChange: (t) => {
            setTab(t)
            if (t === 'models' && models && !models.draft && models.active) {
              models.edit(models.active)
            }
          },
          items: [
            {value: 'general', label: '通用与专业模式'},
            {value: 'models', label: '模型与密钥'}
          ]
        }),
        h('div', {className: 'unified-settings-body', style: {marginTop: '16px'}},
          tab === 'general' ? h('div', {className: 'settings-tab-general'},
            h('div', {className: 'setting-card pro-mode-card', style: {marginBottom: '20px', padding: '16px', borderRadius: '12px', border: '1px solid var(--border-color, #e5e7eb)'}},
              h('div', {style: {display: 'flex', justifyContent: 'space-between', alignItems: 'center'}},
                h('div', null,
                  h('div', {style: {fontWeight: '600', fontSize: '15px'}}, '专业模式 (Pro Mode)'),
                  h('div', {style: {fontSize: '13px', color: 'var(--text-muted, #6b7280)', marginTop: '4px'}},
                    localSettings.proMode
                      ? '已解锁完整代码工作台（任务总览、独立审查、并行开发、模板、维护诊断）、需求看板与对话历史导航。'
                      : '关闭时隐藏复杂编排与高级入口，保持极简智能对话体验。'
                  )
                ),
                h(Button, {
                  size: 'sm',
                  variant: localSettings.proMode ? 'filled' : 'outline',
                  onClick: () => handleGeneralChange({proMode: !localSettings.proMode})
                }, localSettings.proMode ? '已开启 Pro' : '开启专业模式')
              )
            ),
            h('div', {className: 'setting-group', style: {marginBottom: '16px'}},
              h('label', {style: {display: 'block', fontWeight: '500', marginBottom: '6px', fontSize: '14px'}}, '首页文档处理模式'),
              h(Choice, {
                'aria-label': '首页文档处理模式',
                value: localSettings.homeMode,
                items: homeModeItems,
                onValueChange: (homeMode) => handleGeneralChange({homeMode})
              }),
              h('div', {style: {fontSize: '12px', color: 'var(--text-muted, #6b7280)', marginTop: '4px'}},
                'online: 智能联网对话；review: 本地需求评审无需密钥；report: 原文整理为 Markdown。'
              )
            ),
            h('div', {className: 'setting-group', style: {marginBottom: '16px'}},
              h('label', {style: {display: 'block', fontWeight: '500', marginBottom: '6px', fontSize: '14px'}}, '代码任务默认执行引擎'),
              h(Choice, {
                'aria-label': '代码任务默认执行引擎',
                value: localSettings.codeTool,
                items: codeToolItems,
                onValueChange: (codeTool) => handleGeneralChange({codeTool})
              }),
              h('div', {style: {fontSize: '12px', color: 'var(--text-muted, #6b7280)', marginTop: '4px'}},
                'codex: 使用本机 ChatGPT 订阅；aliyun: 使用云端大模型 API；hybrid: 组合双引擎。'
              )
            ),
            h('div', {className: 'setting-card auto-rework-card', style: {marginTop: '20px', padding: '16px', borderRadius: '12px', border: '1px solid var(--border-color, #e5e7eb)'}},
              h('div', {style: {display: 'flex', justifyContent: 'space-between', alignItems: 'center'}},
                h('div', null,
                  h('div', {style: {fontWeight: '600', fontSize: '15px'}}, '协作工作台验收不通过时自动返工'),
                  h('div', {style: {fontSize: '13px', color: 'var(--text-muted, #6b7280)', marginTop: '4px'}},
                    localSettings.autoRework
                      ? '已开启自动返工：验收不通过时将自动携带反馈打回子 Agent 重跑。'
                      : '默认关闭：验收不通过时停在画布等待用户点击一键返工。'
                  )
                ),
                h(Button, {
                  size: 'sm',
                  variant: localSettings.autoRework ? 'filled' : 'outline',
                  onClick: () => handleGeneralChange({autoRework: !localSettings.autoRework})
                }, localSettings.autoRework ? '已开启自动返工' : '开启自动返工')
              )
            )
          ) : h('div', {className: 'settings-tab-models'},
            ModelSettingsComponent
              ? h(ModelSettingsComponent, {models, onSave: onModelSave, close: onClose})
              : h('div', {style: {padding: '24px', textAlign: 'center', color: 'var(--text-muted, #6b7280)'}},
                '正在加载模型配置组件…'
              )
          )
        )
      )
    )
  }
}
