import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {kanbanCacheKey} from './dist/kanban-model.js'
import {
  clearNewRequirementDraft, clearNewRequirementDraftIfMatching, hasNewRequirementDraft,
  newRequirementDraftKey, normalizeNewRequirementDraft, readNewRequirementDraft,
  writeNewRequirementDraft,
} from './dist/kanban-draft.js'

const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
const styles = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')

function memoryStorage(initial = {}) {
  const values = new Map(Object.entries(initial))
  return {
    getItem(key) {
      return values.has(key) ? values.get(key) : null
    },
    setItem(key, value) {
      values.set(key, String(value))
    },
    removeItem(key) {
      values.delete(key)
    },
  }
}

test('新建需求草稿按项目、来源和远端隔离，并仅保留可序列化字段', () => {
  const storage = memoryStorage()
  const localKey = kanbanCacheKey('D:/Projects/FlowPilot', 'local')
  const githubKey = kanbanCacheKey('D:/Projects/FlowPilot', 'github', 'origin')
  assert.notEqual(newRequirementDraftKey(localKey), newRequirementDraftKey(githubKey))

  const snapshot = writeNewRequirementDraft(localKey, {
    title: '  草稿标题  ',
    detail: '第一段\n第二段',
    status: 'doing',
    priority: 'high',
    assignee: 'Codex',
    tags: 'UI，评审',
    attachments: [{pending: true, filename: 'large.bin'}],
    ignored: 'not persisted',
  }, storage)
  assert.ok(snapshot)

  const restored = readNewRequirementDraft(localKey, storage)
  assert.deepEqual(restored.form, {
    title: '  草稿标题  ',
    detail: '第一段\n第二段',
    status: 'doing',
    priority: 'high',
    assignee: 'Codex',
    tags: 'UI，评审',
    attachments: [],
  })
  assert.ok(restored.savedAt > 0)
  assert.equal(readNewRequirementDraft(githubKey, storage), null)
  assert.equal(hasNewRequirementDraft({detail: '只有说明也算草稿'}), true)
  assert.equal(hasNewRequirementDraft({status: 'doing', priority: 'high'}), false)
})

test('损坏、旧版本和未知枚举的草稿会被安全拒绝或规整', () => {
  const scope = kanbanCacheKey('D:/Projects/FlowPilot', 'local')
  const key = newRequirementDraftKey(scope)
  const invalidJson = memoryStorage({[key]: '{broken'})
  assert.equal(readNewRequirementDraft(scope, invalidJson), null)

  const oldVersion = memoryStorage({
    [key]: JSON.stringify({version: 0, form: {title: '旧版'}}),
  })
  assert.equal(readNewRequirementDraft(scope, oldVersion), null)

  const normalized = normalizeNewRequirementDraft({
    title: 'x'.repeat(230),
    detail: 'y'.repeat(5100),
    status: 'unknown',
    priority: 'urgent',
    assignee: 'a'.repeat(90),
    tags: 'b'.repeat(320),
    attachments: [{id: 'should-not-survive'}],
  })
  assert.equal(normalized.title.length, 200)
  assert.equal(normalized.detail.length, 5000)
  assert.equal(normalized.status, 'backlog')
  assert.equal(normalized.priority, 'medium')
  assert.equal(normalized.assignee.length, 80)
  assert.equal(normalized.tags.length, 300)
  assert.deepEqual(normalized.attachments, [])
})

test('空白草稿会清理旧记录，存储异常不会中断新建流程', () => {
  const storage = memoryStorage()
  const scope = kanbanCacheKey('D:/Projects/FlowPilot', 'local')
  writeNewRequirementDraft(scope, {title: '待清除'}, storage)
  assert.equal(writeNewRequirementDraft(scope, {
    title: '   ', detail: '', assignee: '', tags: '', status: 'backlog', priority: 'medium',
  }, storage), '')
  assert.equal(readNewRequirementDraft(scope, storage), null)

  const broken = {
    getItem() { throw new Error('storage unavailable') },
    setItem() { throw new Error('quota exceeded') },
    removeItem() { throw new Error('storage unavailable') },
  }
  assert.equal(readNewRequirementDraft(scope, broken), null)
  assert.equal(writeNewRequirementDraft(scope, {title: '仍可继续编辑'}, broken), '')
  assert.equal(clearNewRequirementDraft(scope, broken), false)
  assert.equal(clearNewRequirementDraftIfMatching(scope, 'snapshot', broken), false)
})

test('提交成功仅清理本次草稿快照，提交期间的新输入会被保留', () => {
  const storage = memoryStorage()
  const scope = kanbanCacheKey('D:/Projects/FlowPilot', 'local')
  const submitted = writeNewRequirementDraft(scope, {title: '后台创建中'}, storage)
  const newer = writeNewRequirementDraft(scope, {title: '后台创建期间新写的内容'}, storage)

  assert.equal(clearNewRequirementDraftIfMatching(scope, submitted, storage), false)
  assert.equal(readNewRequirementDraft(scope, storage).form.title, '后台创建期间新写的内容')
  assert.equal(clearNewRequirementDraftIfMatching(scope, newer, storage), true)
  assert.equal(readNewRequirementDraft(scope, storage), null)

  writeNewRequirementDraft(scope, {title: '手动清除'}, storage)
  assert.equal(clearNewRequirementDraft(scope, storage), true)
  assert.equal(readNewRequirementDraft(scope, storage), null)
})

test('未显式传入存储时使用浏览器的 localStorage', () => {
  const storage = memoryStorage()
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', {
    value: storage,
    configurable: true,
  })
  try {
    const scope = kanbanCacheKey('D:/Projects/FlowPilot', 'local')
    writeNewRequirementDraft(scope, {title: '默认本地存储'})
    assert.equal(readNewRequirementDraft(scope).form.title, '默认本地存储')
  } finally {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous)
    else delete globalThis.localStorage
  }
})

test('新建需求交互接入恢复提示、自动保存、成功清理与编辑隔离', () => {
  assert.match(source, /from '\.\/kanban-draft\.js'/)
  assert.match(source, /const saved = readNewRequirementDraft\(boardCacheKey\)/)
  assert.match(source, /setEditing\(saved\?\.form \|\| emptyForm\(status\)\)/)
  assert.match(source, /if \(!editing \|\| editing\.id \|\| !boardCacheKey\) return\s+writeNewRequirementDraft\(boardCacheKey, editing\)/)
  assert.match(source, /if \(editing && !editing\.id\) writeNewRequirementDraft\(boardCacheKey, editing\)/)
  assert.doesNotMatch(source, /新建需求草稿已保存在本机/)
  assert.doesNotMatch(source, /文字字段会自动保存在当前浏览器/)
  assert.doesNotMatch(source, /点击“保存”后立即转入后台/)
  assert.match(source, /function discardNewRequirementDraft\(\)[\s\S]*?clearNewRequirementDraft\(boardCacheKey\)/)
  assert.match(source, /const draftSnapshot = writeNewRequirementDraft\(boardKey, editing\)/)
  assert.match(source, /onSuccess: saved => \{[\s\S]*?clearNewRequirementDraftIfMatching\(boardKey, draftSnapshot\)/)
  assert.match(source, /clearNewRequirementDraftIfMatching\(boardKey, draftSnapshot\)\s+setEditing\(null\)/)
  assert.match(source, /function openEdit\(card\)[\s\S]*?setDraftRestored\(false\)[\s\S]*?setEditing\(fromCard\(card\)\)/)
  assert.match(source, /已恢复本地草稿/)
  assert.match(source, /未上传的附件不会保留/)
  assert.match(source, /btn\('丢弃草稿', discardNewRequirementDraft/)
})

test('本地草稿提示沿用天空玻璃面板并适配窄屏', () => {
  assert.match(styles, /\.kanban-draft-banner\{[^}]*background:linear-gradient\(135deg,#f6fbff,#edf5ff\)/)
  assert.match(styles, /\.kanban-draft-copy\{/)
  assert.match(styles, /@media\(max-width:520px\)\{[\s\S]*?\.kanban-draft-banner\{align-items:flex-start;flex-direction:column\}/)
})
