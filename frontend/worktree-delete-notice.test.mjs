import test from 'node:test'
import assert from 'node:assert/strict'

import {
  pendingWorktreeDeleteNotices,
  readWorktreeDeleteNotices,
  rememberDeleteFeedback,
  rememberWorktreeDeleteNotice,
  resolveWorktreeDeleteNotices,
  subscribeWorktreeDeleteNotices,
  worktreeDeleteNoticeKey,
  worktreeDeleteNoticeSummary,
} from './dist/worktree-delete-notice.js'

function memoryStorage() {
  const values = new Map()
  return {
    getItem: key => values.has(key) ? values.get(key) : null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: key => values.delete(key),
    values,
  }
}

const repo = 'D:/Repo/Demo'
const job = {
  job_id: 'job-1',
  status: 'succeeded',
  path: 'D:/Repo/Demo-wt',
  branch: 'feat/keep-branch',
  finished_at: '2026-12-28T08:00:00+00:00',
}

test('delete feedback survives reload without hiding retries or pending successes', async () => {
  const storage = memoryStorage()
  rememberWorktreeDeleteNotice(repo, job, storage)
  const failed = {...job, job_id: 'attempt', status: 'failed', error: 'WinError 32'}
  assert.equal(rememberDeleteFeedback(repo, {...failed, status: 'running'}, storage), false)
  assert.equal(rememberDeleteFeedback(repo, failed, storage), true)
  const reloaded = await import('./dist/worktree-delete-notice.js?reload')
  assert.equal(reloaded.rememberDeleteFeedback('d:/repo/demo', failed, storage), false)
  assert.equal(reloaded.rememberDeleteFeedback(repo, {...failed, job_id: 'retry'}, storage), true)
  assert.equal(reloaded.rememberDeleteFeedback('D:/other', failed, storage), true)
  const cancelled = {...failed, job_id: 'cancel', status: 'cancelled'}
  assert.equal(rememberDeleteFeedback(repo, cancelled, storage), true)
  assert.equal(rememberDeleteFeedback(repo, cancelled, storage), false)
  assert.deepEqual(pendingWorktreeDeleteNotices(readWorktreeDeleteNotices(repo, storage))
    .map(item => item.job_id), [job.job_id])
  assert.doesNotMatch(storage.getItem(worktreeDeleteNoticeKey(repo)), /WinError/)
})

test('deleted worktree notice persists until explicitly resolved', () => {
  const storage = memoryStorage()
  const first = rememberWorktreeDeleteNotice(repo, job, storage)
  assert.equal(first.changed, true)
  assert.deepEqual(pendingWorktreeDeleteNotices(first.items).map(item => ({
    job_id: item.job_id,
    path: item.path,
    branch: item.branch,
  })), [{
    job_id: 'job-1',
    path: 'D:/Repo/Demo-wt',
    branch: 'feat/keep-branch',
  }])

  const repeated = rememberWorktreeDeleteNotice(repo, job, storage)
  assert.equal(repeated.changed, false)
  assert.equal(readWorktreeDeleteNotices(repo, storage).length, 1)

  const resolved = resolveWorktreeDeleteNotices(repo, ['job-1'], 'dismiss', storage)
  assert.equal(resolved.changed, true)
  assert.deepEqual(pendingWorktreeDeleteNotices(resolved.items), [])
  assert.equal(resolved.items[0].status, 'resolved')
  assert.equal(resolved.items[0].resolution, 'dismiss')
})

test('acknowledged history jobs stay dismissed after reload and polling', () => {
  const storage = memoryStorage()
  rememberWorktreeDeleteNotice(repo, job, storage)
  resolveWorktreeDeleteNotices(repo, ['job-1'], 'close', storage)

  const reloaded = readWorktreeDeleteNotices(repo, storage)
  assert.equal(pendingWorktreeDeleteNotices(reloaded).length, 0)
  const replayed = rememberWorktreeDeleteNotice(repo, job, storage)
  assert.equal(replayed.changed, false)
  assert.equal(pendingWorktreeDeleteNotices(replayed.items).length, 0)
})

test('storage events synchronize resolved notices across windows', () => {
  const storage = memoryStorage()
  rememberWorktreeDeleteNotice(repo, job, storage)
  const listeners = new Map()
  const browser = {
    addEventListener(type, listener) { listeners.set(type, listener) },
    removeEventListener(type) { listeners.delete(type) },
  }
  let current = readWorktreeDeleteNotices(repo, storage)
  const unsubscribe = subscribeWorktreeDeleteNotices(repo, items => { current = items }, browser)
  assert.equal(listeners.has('storage'), true)

  resolveWorktreeDeleteNotices(repo, ['job-1'], 'dismiss', storage)
  listeners.get('storage')({key: worktreeDeleteNoticeKey(repo)})
  assert.equal(pendingWorktreeDeleteNotices(current).length, 0)

  unsubscribe()
  assert.equal(listeners.has('storage'), false)
})

test('same-window notice changes are announced to subscribers', () => {
  const storage = memoryStorage()
  const listeners = new Map()
  const browser = {
    CustomEvent: class {
      constructor(type, init) {
        this.type = type
        this.detail = init?.detail
      }
    },
    addEventListener(type, listener) { listeners.set(type, listener) },
    removeEventListener(type) { listeners.delete(type) },
    dispatchEvent(event) { listeners.get(event.type)?.(event) },
  }
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'window')
  const previousStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'window', {
    value: browser,
    configurable: true,
  })
  Object.defineProperty(globalThis, 'localStorage', {
    value: storage,
    configurable: true,
  })
  try {
    let current = []
    const unsubscribe = subscribeWorktreeDeleteNotices(
      repo, items => { current = items }, browser,
    )
    rememberWorktreeDeleteNotice(repo, job, storage)
    assert.deepEqual(pendingWorktreeDeleteNotices(current).map(item => item.job_id), ['job-1'])
    resolveWorktreeDeleteNotices(repo, ['job-1'], 'dismiss', storage)
    assert.deepEqual(pendingWorktreeDeleteNotices(current), [])
    unsubscribe()
  } finally {
    if (previous) Object.defineProperty(globalThis, 'window', previous)
    else delete globalThis.window
    if (previousStorage) Object.defineProperty(globalThis, 'localStorage', previousStorage)
    else delete globalThis.localStorage
  }
})

test('non-successful and malformed jobs never create a deletion notice', () => {
  const storage = memoryStorage()
  assert.equal(rememberWorktreeDeleteNotice(repo, {
    job_id: 'running-1', status: 'running', path: 'D:/tmp/wt',
  }, storage).changed, false)
  assert.equal(rememberWorktreeDeleteNotice(repo, {
    job_id: '', status: 'succeeded', path: 'D:/tmp/wt',
  }, storage).changed, false)
  assert.deepEqual(readWorktreeDeleteNotices(repo, storage), [])
})

test('the browser localStorage is used when no storage override is passed', () => {
  const storage = memoryStorage()
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', {
    value: storage,
    configurable: true,
  })
  try {
    rememberWorktreeDeleteNotice(repo, {
      ...job,
      job_id: 'job-default-storage',
    })
    assert.match(
      storage.getItem(worktreeDeleteNoticeKey(repo)) || '',
      /job-default-storage/,
    )
    assert.equal(readWorktreeDeleteNotices(repo)[0].job_id, 'job-default-storage')
  } finally {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous)
    else delete globalThis.localStorage
  }
})

test('a failed first write still keeps a dismissible in-memory notice', () => {
  const storage = {
    getItem: () => null,
    setItem: () => { throw new Error('quota exceeded') },
  }
  const remembered = rememberWorktreeDeleteNotice(repo, job, storage)
  assert.equal(remembered.changed, true)
  assert.equal(pendingWorktreeDeleteNotices(
    readWorktreeDeleteNotices(repo, storage),
  ).length, 1)

  const resolved = resolveWorktreeDeleteNotices(repo, ['job-1'], 'dismiss', storage)
  assert.equal(resolved.changed, true)
  assert.equal(pendingWorktreeDeleteNotices(resolved.items).length, 0)
  assert.equal(pendingWorktreeDeleteNotices(
    readWorktreeDeleteNotices(repo, storage),
  ).length, 0)
})

test('a failed acknowledgement write does not revive the stored pending notice', () => {
  let writable = true
  const values = new Map()
  const storage = {
    getItem: key => values.has(key) ? values.get(key) : null,
    setItem: (key, value) => {
      if (!writable) throw new Error('quota exceeded')
      values.set(key, String(value))
    },
  }
  rememberWorktreeDeleteNotice(repo, job, storage)
  writable = false

  const resolved = resolveWorktreeDeleteNotices(repo, ['job-1'], 'close', storage)
  assert.equal(resolved.changed, true)
  assert.equal(pendingWorktreeDeleteNotices(resolved.items).length, 0)
  assert.equal(pendingWorktreeDeleteNotices(
    readWorktreeDeleteNotices(repo, storage),
  ).length, 0)
})

test('only the selected notice is acknowledged in a multi-notice batch', () => {
  const storage = memoryStorage()
  rememberWorktreeDeleteNotice(repo, job, storage)
  rememberWorktreeDeleteNotice(repo, {...job, job_id: 'job-2', branch: 'feat/other'}, storage)

  const resolved = resolveWorktreeDeleteNotices(repo, ['job-2'], 'view-branch', storage)
  assert.deepEqual(
    pendingWorktreeDeleteNotices(resolved.items).map(item => item.job_id),
    ['job-1'],
  )
  assert.equal(resolved.items.find(item => item.job_id === 'job-2').resolution, 'view-branch')
})

test('deleted worktree toast copy summarizes one or many successful jobs', () => {
  assert.equal(worktreeDeleteNoticeSummary([]), '')
  assert.equal(
    worktreeDeleteNoticeSummary([{...job, status: 'pending'}]),
    '工作树已清除：D:/Repo/Demo-wt；分支 feat/keep-branch 和提交仍保留。',
  )
  assert.equal(
    worktreeDeleteNoticeSummary([
      {...job, status: 'pending', job_id: 'job-1'},
      {...job, status: 'pending', job_id: 'job-2'},
    ]),
    '已清除 2 个工作树；分支、提交和会话记录仍保留。',
  )
})
