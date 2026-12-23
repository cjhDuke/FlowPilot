const STORAGE_KEY = 'flowpilot.modelProfiles'
const PRESETS = [
  {id: 'deepseek', name: 'DeepSeek', protocol: 'openai', base_url: 'https://api.deepseek.com', model: 'deepseek-flash', models: ['deepseek-flash', 'deepseek-v4-pro'], availableModels: ['deepseek-flash', 'deepseek-v4-pro'], custom: false},
  {id: 'openai', name: 'OpenAI', protocol: 'openai', base_url: 'https://api.openai.com/v1', model: '', models: [], availableModels: [], custom: false},
  {id: 'anthropic', name: 'Anthropic', protocol: 'anthropic', base_url: 'https://api.anthropic.com/v1', model: '', models: [], availableModels: [], custom: false},
]
const copy = p => ({...p, models: [...p.models], availableModels: [...(p.availableModels || [])], key: ''})

function cleanModelList(list) {
  if (!Array.isArray(list)) return []
  return [...new Set(list.filter(m => typeof m === 'string' && m.trim()).map(m => m.trim()))]
}

function safeBaseUrl(value) {
  if (typeof value !== 'string' || !value.trim()) return false
  try {
    const u = new URL(value.trim())
    return u.protocol === 'https:' && !u.username && !u.password && !u.search && !u.hash && !/[\s\\]/.test(value)
  } catch { return false }
}

function validStoredProfile(p) {
  return p && typeof p === 'object' && typeof p.id === 'string' && p.id &&
    typeof p.name === 'string' && ['openai', 'anthropic'].includes(p.protocol) &&
    safeBaseUrl(p.base_url) && typeof p.model === 'string' && Array.isArray(p.models) &&
    p.models.every(m => typeof m === 'string') &&
    (p.availableModels === undefined ||
      (Array.isArray(p.availableModels) && p.availableModels.every(m => typeof m === 'string')))
}

export function loadProfiles(storage) {
  const profiles = PRESETS.map(copy)
  let activeId = 'deepseek'
  try {
    const raw = storage?.getItem(STORAGE_KEY)
    if (!raw) return {profiles, activeId}
    const saved = JSON.parse(raw)
    if (!saved || !Array.isArray(saved.profiles)) return {profiles, activeId}
    for (const item of saved.profiles) {
      if (!validStoredProfile(item)) continue
      const presetIndex = PRESETS.findIndex(p => p.id === item.id)
      if (presetIndex >= 0) {
        // Preset identity and connection details always come from code.
        const base = profiles[presetIndex]
        base.model = item.model
        base.models = [...new Set(item.models)]
        base.availableModels = cleanModelList([...item.models, ...(item.availableModels || [])])
      } else if (item.custom === true && !profiles.some(p => p.id === item.id || p.name.trim().toLocaleLowerCase() === item.name.trim().toLocaleLowerCase())) {
        profiles.push({id: item.id, name: item.name, protocol: item.protocol, base_url: item.base_url,
          model: item.model, models: [...new Set(item.models)],
          availableModels: cleanModelList([...item.models, ...(item.availableModels || [])]),
          key: '', custom: true})
      }
    }
    if (typeof saved.activeId === 'string' && profiles.some(p => p.id === saved.activeId)) activeId = saved.activeId
  } catch { /* Disabled storage, malformed JSON, and storage errors use defaults. */ }
  return {profiles, activeId}
}

export function saveProfiles(storage, state) {
  try {
    if (!storage?.setItem || !state || !Array.isArray(state.profiles)) return
    const seen = new Set()
    const profiles = state.profiles.filter(p => {
      if (!validStoredProfile(p) || seen.has(p.id)) return false
      seen.add(p.id)
      const preset = PRESETS.find(x => x.id === p.id)
      return preset ? p.protocol === preset.protocol && p.base_url === preset.base_url && p.name === preset.name
        : p.custom === true && !PRESETS.some(x => x.name.trim().toLocaleLowerCase() === p.name.trim().toLocaleLowerCase())
    }).map(p => ({id: p.id, name: p.name, protocol: p.protocol, base_url: p.base_url,
      model: p.model, models: [...new Set(p.models)],
      availableModels: cleanModelList([...(p.availableModels || []), ...p.models]),
      custom: PRESETS.some(x => x.id === p.id) ? false : true}))
    const activeId = profiles.some(p => p.id === state.activeId) ? state.activeId : 'deepseek'
    storage.setItem(STORAGE_KEY, JSON.stringify({profiles, activeId}))
  } catch { /* Storage may be disabled or full. */ }
}

export function newProfile() {
  return {id: `custom-${globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`}`,
    name: '', protocol: 'openai', base_url: '', model: '', models: [], availableModels: [], key: '', custom: true}
}

export function editProfile(profile, patch) {
  const changedConnection = (Object.hasOwn(patch, 'base_url') && patch.base_url !== profile.base_url) ||
    (Object.hasOwn(patch, 'protocol') && patch.protocol !== profile.protocol)
  return changedConnection
    ? {...profile, ...patch, key: '', model: '', models: [], availableModels: []}
    : {...profile, ...patch, models: patch.models ? [...patch.models] : [...profile.models],
      availableModels: patch.availableModels ? [...patch.availableModels] : [...(profile.availableModels || [])]}
}

export function validateProfile(profile, profiles, action) {
  if (!profile || !['save', 'models', 'test'].includes(action)) return '配置无效。'
  if (profile.custom && (!profile.name?.trim() || PRESETS.some(p => p.name.toLocaleLowerCase() === profile.name.trim().toLocaleLowerCase()) || profiles.some(p => p.id !== profile.id && p.custom && p.name?.trim().toLocaleLowerCase() === profile.name.trim().toLocaleLowerCase()))) return '自定义供应商名称不能为空且必须唯一。'
  if (!['openai', 'anthropic'].includes(profile.protocol)) return '供应商协议无效。'
  if (!safeBaseUrl(profile.base_url)) return '请输入有效的 HTTPS 地址，且不可包含凭据、参数或片段。'
  if (typeof profile.key !== 'string' || /[^\x21-\x7E]|\s/.test(profile.key)) return '密钥不可包含空格或非 ASCII 字符。'
  if (action !== 'save' && !profile.key) return '请输入 API 密钥。'
  if (action === 'test' && !profile.model?.trim()) return '请输入模型名称。'
  return ''
}

export function connectionFor(profile) {
  return {protocol: profile.protocol, base_url: String(profile.base_url ?? '').trim().replace(/\/+$/, ''),
    model: String(profile.model ?? '').trim()}
}
