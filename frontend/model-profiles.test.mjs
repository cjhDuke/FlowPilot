import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {loadProfiles, saveProfiles, newProfile, editProfile, validateProfile, connectionFor} from './dist/model-profiles.js'

const KEY = 'flowpilot.modelProfiles'
const storage = () => {
  const data = new Map()
  return {data, getItem: k => data.get(k) ?? null, setItem: (k, v) => data.set(k, v)}
}

test('defaults are fixed presets and only DeepSeek starts with models', () => {
  const {profiles, activeId} = loadProfiles(storage())
  assert.equal(activeId, 'deepseek')
  assert.deepEqual(profiles.map(p => p.id), ['deepseek', 'openai', 'anthropic'])
  assert.equal(profiles[0].model, 'deepseek-flash')
  assert.equal(profiles[0].protocol, 'openai')
  assert.deepEqual(profiles[0].models, ['deepseek-flash', 'deepseek-v4-pro'])
  assert.deepEqual(profiles[0].availableModels, ['deepseek-flash', 'deepseek-v4-pro'])
  assert.deepEqual(profiles[1].models, [])
  assert.deepEqual(profiles[1].availableModels, [])
})

test('save/load persists only approved config, never keys or extension data', () => {
  const s = storage()
  const state = loadProfiles(s)
  const custom = {...newProfile(), id: 'custom-a', name: 'Local', base_url: 'https://example.com/v1', model: 'm', models: ['m'], key: 'secret', extra: 'private'}
  state.profiles.push(custom)
  state.activeId = custom.id
  saveProfiles(s, state)
  const encoded = s.data.get(KEY)
  assert.equal(encoded.includes('secret'), false)
  assert.equal(encoded.includes('private'), false)
  const restored = loadProfiles(s)
  assert.equal(restored.activeId, custom.id)
  assert.equal(restored.profiles.at(-1).key, '')
  assert.equal(restored.profiles.at(-1).extra, undefined)
})

test('preset details are immutable on restore and invalid addresses are not persisted', () => {
  const s = storage()
  s.setItem(KEY, JSON.stringify({activeId: 'deepseek', profiles: [
    {id: 'deepseek', name: 'tampered', protocol: 'other', base_url: 'https://evil.test', model: 'x', models: ['x']},
    {id: 'custom-b', custom: true, name: 'Bad', protocol: 'openai', base_url: 'https://u:p@evil.test/path?token=x', model: '', models: []},
  ]}))
  const result = loadProfiles(s)
  assert.equal(result.profiles[0].name, 'DeepSeek')
  assert.equal(result.profiles[0].base_url, 'https://api.deepseek.com')
  assert.equal(result.profiles.some(p => p.id === 'custom-b'), false)
})

test('corrupt or disabled storage falls back safely', () => {
  const bad = {getItem() { throw Error('disabled') }, setItem() { throw Error('disabled') }}
  assert.equal(loadProfiles(bad).profiles.length, 3)
  assert.equal(loadProfiles({getItem: () => '{'}).activeId, 'deepseek')
  assert.doesNotThrow(() => saveProfiles(bad, loadProfiles(null)))
})

test('connection edits invalidate credentials and model selection atomically', () => {
  const p = {...newProfile(), key: 'secret', model: 'm', models: ['m'], availableModels: ['m', 'n']}
  const changed = editProfile(p, {base_url: 'https://new.example/v1', key: 'reused', model: 'also-reused'})
  assert.equal(changed.key, '')
  assert.equal(changed.model, '')
  assert.deepEqual(changed.models, [])
  assert.deepEqual(changed.availableModels, [])
  const renamed = editProfile(p, {name: 'Other'})
  assert.equal(renamed.key, 'secret')
  assert.deepEqual(renamed.models, ['m'])
  assert.deepEqual(renamed.availableModels, ['m', 'n'])
})

test('available models persist separately from enabled models', () => {
  const s = storage()
  const state = loadProfiles(s)
  const custom = {...newProfile(), id: 'custom-pool', name: 'Pool',
    base_url: 'https://example.com/v1', model: '', models: [],
    availableModels: ['a', 'b', 'a']}
  state.profiles.push(custom)
  state.activeId = custom.id
  saveProfiles(s, state)
  const restored = loadProfiles(s).profiles.at(-1)
  assert.equal(restored.model, '')
  assert.deepEqual(restored.models, [])
  assert.deepEqual(restored.availableModels, ['a', 'b'])
})

test('validation enforces names, URL, key, and action requirements', () => {
  const p = {...newProfile(), name: 'Local', base_url: 'https://example.com/v1'}
  assert.equal(validateProfile(p, [p], 'save'), '')
  assert.match(validateProfile({...p, key: 'bad key'}, [p], 'save'), /密钥/)
  assert.match(validateProfile({...p, key: ''}, [p], 'models'), /密钥/)
  assert.match(validateProfile({...p, key: 'k'}, [p], 'test'), /模型/)
  assert.match(validateProfile({...p, base_url: 'https://x.test/?q=1'}, [p], 'save'), /HTTPS/)
  assert.match(validateProfile({...p, id: 'other'}, [p, {...p, id: 'third'}], 'save'), /唯一/)
  assert.match(validateProfile({...p, name: 'DeepSeek'}, [p], 'save'), /唯一/)
  assert.equal(validateProfile({...p, base_url: 'https://api.deepseek.com/'}, [p], 'save'), '')
  assert.equal(validateProfile({...p, base_url: 'https://api.deepseek.com'}, [p], 'save'), '')
  assert.match(validateProfile({...p, protocol: 'deepseek'}, [p], 'save'), /协议/)
})

test('connectionFor trims whitespace and trailing slashes', () => {
  assert.deepEqual(connectionFor({protocol: 'openai', base_url: ' https://api.deepseek.com/v1/// ', model: ' m '}),
    {protocol: 'openai', base_url: 'https://api.deepseek.com/v1', model: 'm'})
})

test('model settings drop Bailian quick start and support clear-all then manual checks', () => {
  const source = readFileSync(new URL('./dist/model-settings.js', import.meta.url), 'utf8')
  assert.doesNotMatch(source, /百炼 DeepSeek 快速接入/)
  assert.doesNotMatch(source, /quickStart/)
  assert.match(source, /availableModels/)
  assert.match(source, /全部取消/)
  assert.match(source, /已启用 /)
  assert.match(source, /modelListOpen && h\('div',\{className:'model-multi-body'/)
})
