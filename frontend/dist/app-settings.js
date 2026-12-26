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

export function createUnifiedSettings(React, glass, ModelSettingsComponent) {
  const {createElement: h, useEffect, useRef} = React
  const {Modal} = glass

  return function UnifiedSettings({open, onClose, models, onModelSave}) {
    const hasOpenedRef = useRef(Boolean(open))
    if (open) hasOpenedRef.current = true

    useEffect(() => {
      if (open && models && !models.draft && models.active) {
        models.edit(models.active)
      }
    }, [open, models?.draft, models?.active])

    return h(Modal, {
      className: 'fp-dialog model-settings unified-settings-dialog',
      size: 'lg',
      open: Boolean(open),
      title: '模型与密钥',
      dismissible: true,
      closeButton: true,
      onOpenChange: (v) => { if (!v) onClose && onClose() },
      footer: null
    },
      hasOpenedRef.current && h('div', {className: 'unified-settings-content'},
        h('p', {className: 'unified-settings-subtitle'}, '配置模型供应商、接口密钥与启用模型。'),
        ModelSettingsComponent
          ? h(ModelSettingsComponent, {models, onSave: onModelSave, close: onClose})
          : h('p', {className: 'unified-settings-subtitle'}, '正在加载模型配置组件…')
      )
    )
  }
}
