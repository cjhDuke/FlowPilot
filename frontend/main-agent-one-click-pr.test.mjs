import test from 'node:test'
import assert from 'node:assert/strict'

import {
  beginPreview,
  clearPreview,
  getPreview,
  subscribePreviewEvents,
} from './dist/main-agent-previews.js'
import {
  createOneClickPrStore,
  getOneClickPrRevision,
  getOneClickPrState,
  isMainWorktreeTarget,
  isOneClickPrRunning,
  oneClickPrCompletedLabel,
  oneClickPrProgressLabel,
  oneClickPrRetryLabel,
  oneClickPrStepLabel,
  oneClickPrStepNumber,
  sameWorkspacePath,
  startOneClickPr,
} from './dist/main-agent-one-click-pr.js'

function createRequest(
  agentId,
  {failAt = '', gatePath = '', gatePromise = null, mainWorktree = false} = {},
) {
  const calls = []
  const request = async (path, options = {}) => {
    const body = options.body ? JSON.parse(String(options.body)) : null
    calls.push({path, method: options.method || 'GET', body})
    if (gatePath && gatePath === path && gatePromise) await gatePromise
    if (failAt && failAt === path) throw new Error('模拟接口失败')
    if (path === `/main-agents/${agentId}/commit-preview`) {
      return {
        title: '实现一键 PR',
        body: '补充完整流程与测试',
        generated_by: '主 Agent',
        main_worktree: Boolean(mainWorktree),
      }
    }
    if (path === `/main-agents/${agentId}/commit`) {
      return {
        committed: true,
        commit: {short: 'abc1234', subject: '实现一键 PR'},
      }
    }
    if (path === `/main-agents/${agentId}/acceptance-preview`) {
      return {
        matched: false,
        generated_by: '主 Agent',
        pr_title: '实现主 Agent 一键 PR',
        pr_body: '完成四步编排并补充测试',
        pr_head: 'feat/one-click-pr',
        pr_base: 'main',
      }
    }
    if (path === `/main-agents/${agentId}/accept`) return {ok: true}
    throw new Error(`unexpected request: ${path}`)
  }
  return {request, calls}
}

function createMemoryStorage() {
  const values = new Map()
  return {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: key => values.delete(key),
  }
}

test('普通 Worktree 单击一键 PR 按四步顺序执行并发送完成通知', async () => {
  const agentId = 'agent-one-click-normal'
  const store = createOneClickPrStore(null, 'test-normal')
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  const {request, calls} = createRequest(agentId)
  const events = []
  const unsubscribe = subscribePreviewEvents(event => {
    if (event.agentId === agentId) events.push(event)
  })
  let refreshCount = 0

  const result = await startOneClickPr({
    agentId,
    request,
    branch: 'feat/one-click-pr',
    mainWorktree: false,
    confirmMainWorktree: false,
    refresh: async () => { refreshCount += 1 },
    store,
  })
  unsubscribe()

  assert.equal(result.ok, true)
  assert.deepEqual(
    calls.map(call => `${call.method} ${call.path}`),
    [
      `GET /main-agents/${agentId}/commit-preview`,
      `POST /main-agents/${agentId}/commit`,
      `GET /main-agents/${agentId}/acceptance-preview`,
      `POST /main-agents/${agentId}/accept`,
    ],
  )
  assert.deepEqual(calls[1].body, {
    title: '实现一键 PR',
    body: '补充完整流程与测试',
    confirm_main_worktree: false,
  })
  assert.deepEqual(calls[3].body, {
    pr_title: '实现主 Agent 一键 PR',
    pr_body: '完成四步编排并补充测试',
    pr_head: 'feat/one-click-pr',
    pr_base: 'main',
    create_pr: true,
  })
  assert.equal(result.state.status, 'done')
  assert.equal(result.state.step, 'pr-submit')
  assert.equal(result.state.commitSubmitted, true)
  assert.equal(result.state.completedThrough, 'pr')
  assert.equal(result.state.commit?.short, 'abc1234')
  assert.equal(events.length, 1)
  assert.equal(events[0].kind, 'accept')
  assert.equal(events[0].tone, 'success')
  assert.match(events[0].message, /一键 PR 已完成/)
  assert.equal(getPreview('commit', agentId).completed, true)
  assert.equal(getPreview('accept', agentId).completed, true)
  assert.equal(getPreview('accept', agentId).attention, true)
  assert.equal(refreshCount, 1)
  assert.equal(isOneClickPrRunning(agentId), false)
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
})

test('主工作树未确认时停止，确认后才提交全部未提交改动', async () => {
  const agentId = 'agent-one-click-main'
  const store = createOneClickPrStore(null, 'test-main')
  assert.equal(
    isMainWorktreeTarget({repo_root: 'C:\\Repo\\FlowPilot\\', worktree_path: 'c:/repo/flowpilot'}),
    true,
  )
  assert.equal(
    isMainWorktreeTarget({repo_root: 'C:/repo', worktree_path: 'C:/repo-worktrees/feature'}),
    false,
  )
  assert.equal(sameWorkspacePath('C:\\Repo\\', 'C:/repo'), true)

  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  const blocked = createRequest(agentId, {mainWorktree: true})
  const first = await startOneClickPr({
    agentId,
    request: blocked.request,
    mainWorktree: true,
    confirmMainWorktree: false,
    store,
  })

  assert.equal(first.ok, false)
  assert.equal(first.step, 'commit-draft')
  assert.match(first.error, /主工作树/)
  assert.match(first.error, /全部未提交改动/)
  assert.deepEqual(blocked.calls.map(call => call.path), [
    `/main-agents/${agentId}/commit-preview`,
  ])
  assert.equal(first.state.status, 'error')
  assert.equal(first.state.commitSubmitted, false)
  assert.equal(getPreview('commit', agentId).mainWorktree, true)

  const confirmed = createRequest(agentId, {mainWorktree: true})
  const retried = await startOneClickPr({
    agentId,
    request: confirmed.request,
    mainWorktree: true,
    confirmMainWorktree: true,
    store,
  })

  assert.equal(retried.ok, true)
  assert.equal(confirmed.calls.length, 4)
  assert.equal(confirmed.calls[1].body.confirm_main_worktree, true)
  assert.equal(retried.state.status, 'done')
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
})

test('失败后保留已完成进度，重试时跳过已完成 Commit', async () => {
  const agentId = 'agent-one-click-resume'
  const store = createOneClickPrStore(null, 'test-resume')
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  const failed = createRequest(agentId, {
    failAt: `/main-agents/${agentId}/acceptance-preview`,
  })

  const first = await startOneClickPr({
    agentId,
    request: failed.request,
    branch: 'feat/one-click-pr',
    store,
  })

  assert.equal(first.ok, false)
  assert.equal(first.step, 'pr-draft')
  assert.equal(first.state.status, 'error')
  assert.equal(first.state.commitSubmitted, true)
  assert.equal(first.state.completedThrough, 'commit')
  assert.match(first.error, /模拟接口失败/)
  assert.equal(oneClickPrCompletedLabel(first.state), 'Commit')
  assert.match(oneClickPrProgressLabel(first.state), /已完成到：Commit/)
  assert.match(oneClickPrProgressLabel(first.state), /失败原因：模拟接口失败/)
  assert.match(oneClickPrRetryLabel(first.state), /重试.*跳过 Commit/)
  assert.equal(failed.calls.length, 3)

  const resumed = createRequest(agentId)
  const second = await startOneClickPr({
    agentId,
    request: resumed.request,
    branch: 'feat/one-click-pr',
    store,
  })

  assert.equal(second.ok, true)
  assert.deepEqual(resumed.calls.map(call => `${call.method} ${call.path}`), [
    `GET /main-agents/${agentId}/acceptance-preview`,
    `POST /main-agents/${agentId}/accept`,
  ])
  assert.equal(second.state.status, 'done')
  assert.equal(second.state.commitSubmitted, true)
  assert.equal(second.state.completedThrough, 'pr')

  const commitFailedAgent = 'agent-one-click-commit-failed'
  clearPreview('commit', commitFailedAgent)
  clearPreview('accept', commitFailedAgent)
  const commitStore = createOneClickPrStore(null, 'test-commit-failed')
  const commitFailed = createRequest(commitFailedAgent, {
    failAt: `/main-agents/${commitFailedAgent}/commit`,
  })
  const commitError = await startOneClickPr({
    agentId: commitFailedAgent,
    request: commitFailed.request,
    store: commitStore,
  })
  assert.equal(commitError.ok, false)
  assert.equal(commitError.step, 'commit')
  assert.equal(commitError.state.commitSubmitted, false)
  assert.match(oneClickPrProgressLabel(commitError.state), /已完成到：Commit 之前/)
  assert.match(oneClickPrRetryLabel(commitError.state), /重试.*从 Commit 开始/)

  const commitRetry = createRequest(commitFailedAgent)
  const commitRetried = await startOneClickPr({
    agentId: commitFailedAgent,
    request: commitRetry.request,
    store: commitStore,
  })
  assert.equal(commitRetried.ok, true)
  assert.equal(commitRetry.calls.length, 4)
  assert.equal(commitRetry.calls[0].path, `/main-agents/${commitFailedAgent}/commit-preview`)
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  clearPreview('commit', commitFailedAgent)
  clearPreview('accept', commitFailedAgent)
})

test('流程状态按 agentId 持久化，刷新遗留的 running 转为可重试错误', () => {
  const storage = createMemoryStorage()
  const key = 'flowpilot:test-one-click'
  const first = createOneClickPrStore(storage, key)
  const revisionBefore = first.getRevision()
  first.update('agent-persisted', {
    status: 'running',
    step: 'commit',
    commitSubmitted: true,
    completedThrough: 'commit',
    commit: {short: 'abc1234', subject: '实现一键 PR'},
    updatedAt: 100,
  })
  assert.ok(first.getRevision() > revisionBefore)
  assert.equal(first.get('agent-persisted').status, 'running')

  const reloaded = createOneClickPrStore(storage, key)
  const interrupted = reloaded.get('agent-persisted')
  assert.equal(interrupted.status, 'error')
  assert.equal(interrupted.step, 'commit')
  assert.equal(interrupted.commitSubmitted, true)
  assert.equal(interrupted.completedThrough, 'commit')
  assert.match(interrupted.error, /页面刷新导致一键 PR 流程中断/)
  assert.equal(interrupted.commit?.short, 'abc1234')

  reloaded.update('agent-persisted', {
    status: 'done',
    step: 'pr-submit',
    commitSubmitted: true,
    completedThrough: 'pr',
    error: '',
    updatedAt: 200,
  })
  const doneReloaded = createOneClickPrStore(storage, key)
  assert.equal(doneReloaded.get('agent-persisted').status, 'done')
  assert.equal(doneReloaded.get('agent-persisted').completedThrough, 'pr')

  assert.equal(oneClickPrStepNumber('commit-draft'), 1)
  assert.equal(oneClickPrStepNumber('pr-submit'), 4)
  assert.equal(oneClickPrStepLabel('pr-draft'), '生成 PR 文案')
  assert.match(
    oneClickPrProgressLabel({status: 'running', step: 'commit', commitSubmitted: false}),
    /一键 PR 2\/4 · 提交 Commit/,
  )
  assert.equal(getOneClickPrState('agent-without-state').status, 'idle')
  assert.equal(getOneClickPrRevision() >= 0, true)
})

test('卸载监听或切换页面不会取消后台流程，重复点击复用同一任务', async () => {
  const agentId = 'agent-one-click-switch'
  const store = createOneClickPrStore(null, 'test-switch')
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  let resolveGate
  const gatePromise = new Promise(resolve => { resolveGate = resolve })
  const {request, calls} = createRequest(agentId, {
    gatePath: `/main-agents/${agentId}/commit-preview`,
    gatePromise,
  })
  let refreshCount = 0

  const run = startOneClickPr({
    agentId,
    request,
    refresh: async () => { refreshCount += 1 },
    store,
  })
  assert.equal(isOneClickPrRunning(agentId), true)
  const duplicate = startOneClickPr({agentId, request, store})
  assert.equal(duplicate, run)

  const unsubscribe = store.subscribe(() => {})
  unsubscribe()
  resolveGate()
  const result = await run

  assert.equal(result.ok, true)
  assert.equal(calls.length, 4)
  assert.equal(refreshCount, 1)
  assert.equal(isOneClickPrRunning(agentId), false)
  assert.equal(store.get(agentId).status, 'done')
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
})

test('预览正在生成或提交时拒绝启动一键 PR，避免并行冲突', async () => {
  const agentId = 'agent-one-click-conflict'
  const store = createOneClickPrStore(null, 'test-conflict')
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  beginPreview('commit', agentId)
  const {request, calls} = createRequest(agentId)

  const result = await startOneClickPr({agentId, request, store})

  assert.equal(result.ok, false)
  assert.match(result.error, /已有 Commit 或 PR 操作正在执行/)
  assert.equal(calls.length, 0)
  assert.equal(isOneClickPrRunning(agentId), false)
  assert.equal(store.get(agentId).status, 'idle')
  clearPreview('commit', agentId)
})

test('一键 PR 的四步请求都携带启动时锁定的 Worktree 与分支', async () => {
  const agentId = 'agent-one-click-bound-workspace'
  const store = createOneClickPrStore(null, 'test-bound-workspace')
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  const worktreePath = 'C:/Repo/Worktree'
  const branch = 'feat/one-click-pr'
  const calls = []
  const request = async (path, options = {}) => {
    calls.push({
      path,
      worktree: options.headers?.['X-FlowPilot-Expected-Worktree'],
      branch: options.headers?.['X-FlowPilot-Expected-Branch'],
    })
    if (path.endsWith('/commit-preview')) {
      return {
        title: '实现一键 PR',
        body: '补充完整流程与测试',
        generated_by: '主 Agent',
        main_worktree: false,
      }
    }
    if (path.endsWith('/commit')) {
      return {
        committed: true,
        commit: {short: 'abc1234', subject: '实现一键 PR'},
      }
    }
    if (path.endsWith('/acceptance-preview')) {
      return {
        matched: false,
        generated_by: '主 Agent',
        pr_title: '实现主 Agent 一键 PR',
        pr_body: '完成四步编排并补充测试',
        pr_head: branch,
        pr_base: 'main',
      }
    }
    if (path.endsWith('/accept')) return {ok: true}
    throw new Error(`unexpected request: ${path}`)
  }

  const result = await startOneClickPr({
    agentId,
    request,
    worktreePath,
    branch,
    store,
  })

  assert.equal(result.ok, true)
  assert.equal(calls.length, 4)
  assert.ok(calls.every(call => call.worktree === encodeURIComponent(worktreePath)))
  assert.ok(calls.every(call => call.branch === encodeURIComponent(branch)))
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
})

test('失败后换绑 Worktree 或分支时拒绝跳过 Commit 的续跑', async () => {
  const agentId = 'agent-one-click-rebind-resume'
  const worktreePath = 'C:/Repo/Worktree'
  const branch = 'feat/one-click-pr'
  const store = createOneClickPrStore(null, 'test-rebind-resume')
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
  const failed = createRequest(agentId, {
    failAt: `/main-agents/${agentId}/acceptance-preview`,
  })

  const first = await startOneClickPr({
    agentId,
    request: failed.request,
    worktreePath,
    branch,
    store,
  })

  assert.equal(first.ok, false)
  assert.equal(first.state.commitSubmitted, true)
  assert.equal(first.state.worktreePath, worktreePath)
  assert.equal(first.state.branch, branch)

  const reboundWorktree = createRequest(agentId)
  const blockedWorktree = await startOneClickPr({
    agentId,
    request: reboundWorktree.request,
    worktreePath: 'C:/Repo/OtherWorktree',
    branch,
    store,
  })
  assert.equal(blockedWorktree.ok, false)
  assert.match(blockedWorktree.error, /绑定已变化/)
  assert.equal(reboundWorktree.calls.length, 0)
  assert.equal(blockedWorktree.state.commitSubmitted, true)
  assert.equal(blockedWorktree.state.worktreePath, worktreePath)
  assert.equal(blockedWorktree.state.branch, branch)

  const reboundBranch = createRequest(agentId)
  const blockedBranch = await startOneClickPr({
    agentId,
    request: reboundBranch.request,
    worktreePath,
    branch: 'feat/another-pr',
    store,
  })
  assert.equal(blockedBranch.ok, false)
  assert.match(blockedBranch.error, /绑定已变化/)
  assert.equal(reboundBranch.calls.length, 0)
  assert.equal(blockedBranch.state.commitSubmitted, true)
  clearPreview('commit', agentId)
  clearPreview('accept', agentId)
})
