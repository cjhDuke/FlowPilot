import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {
  CLAIM_NOTICE_EVENT,
  claimFailureMessage,
  claimProgressMessage,
  claimSuccessMessage,
  createClaimNotice,
  createFailureMessage,
  createProgressMessage,
  createSuccessMessage,
  emitClaimNotice,
  saveFailureMessage,
  saveProgressMessage,
  saveSuccessMessage,
  startCreateNoticeProgress,
  startNoticeProgress,
  startSaveNoticeProgress,
} from './dist/claim-notice.js'

test('领取提示模型归一化阶段、文案和主 Agent 信息', () => {
  assert.deepEqual(createClaimNotice({
    itemId: ' item-1 ',
    phase: 'success',
    title: ' 非阻塞领取 ',
    message: ' 已领取 ',
    elapsed: -3,
    agentId: ' agent-9 ',
    configured: false,
  }), {
    kind: 'claim',
    itemId: 'item-1',
    phase: 'success',
    tone: 'success',
    title: '非阻塞领取',
    message: '已领取',
    elapsed: 0,
    agentId: 'agent-9',
    configured: false,
  })
  assert.equal(createClaimNotice({phase: 'progress'}).tone, 'busy')
  assert.equal(createClaimNotice({phase: 'error'}).tone, 'error')

  assert.equal(
    claimProgressMessage('非阻塞领取', '正在同步远端 main…'),
    '正在领取「非阻塞领取」 · 正在同步远端 main…',
  )
  assert.equal(
    claimSuccessMessage({
      title: '非阻塞领取',
      branch: 'feat/nonblocking-claim-flow',
      main_agent_id: 'agent-1',
    }),
    '已领取「非阻塞领取」，分支 feat/nonblocking-claim-flow 已创建，主 Agent 会话已创建。',
  )
  assert.equal(
    claimSuccessMessage({title: '非阻塞领取'}),
    '已领取「非阻塞领取」。',
  )
  assert.equal(
    claimFailureMessage('非阻塞领取', '远端同步失败'),
    '领取「非阻塞领取」失败：远端同步失败',
  )
})

test('创建提示沿用统一通知模型并生成进度、成功与失败文案', () => {
  const notice = createClaimNotice({
    kind: 'create',
    itemId: ' create-1 ',
    phase: 'progress',
    title: ' 异步创建 ',
    message: ' 正在创建 ',
    elapsed: 2,
  })
  assert.equal(notice.kind, 'create')
  assert.equal(notice.itemId, 'create-1')
  assert.equal(notice.tone, 'busy')
  assert.equal(notice.elapsed, 2)

  assert.equal(createProgressMessage('异步创建'), '正在创建「异步创建」')
  assert.equal(createProgressMessage('', '正在上传附件…'), '正在创建需求 · 正在上传附件…')
  assert.equal(
    createSuccessMessage({title: '异步创建', attachments: [{}, {}]}),
    '已创建「异步创建」，已上传 2 个附件。',
  )
  assert.equal(
    createSuccessMessage({title: '异步创建', status: 'backlog'}, {note: '已自动批准并加入待办'}),
    '已创建「异步创建」，已自动批准并加入待办。',
  )
  assert.equal(
    createSuccessMessage(
      {title: '异步创建', status: 'pending_review'},
      {note: '需求已提交待审核，但自动批准失败：权限不足。'},
    ),
    '已创建「异步创建」，需求已提交待审核，但自动批准失败：权限不足。',
  )
  assert.equal(
    createSuccessMessage({attachments: [{}]}),
    '需求已创建，已上传 1 个附件。',
  )
  assert.equal(createFailureMessage('异步创建', '网络断开'), '创建「异步创建」失败：网络断开')
  assert.equal(createFailureMessage('', ''), '创建需求失败')
})

test('保存提示沿用统一通知模型并生成进度、成功与失败文案', () => {
  const notice = createClaimNotice({
    kind: 'save',
    itemId: ' save-1 ',
    phase: 'progress',
    title: ' 后台保存 ',
    message: ' 正在保存 ',
    elapsed: 3,
  })
  assert.equal(notice.kind, 'save')
  assert.equal(notice.itemId, 'save-1')
  assert.equal(notice.tone, 'busy')
  assert.equal(notice.elapsed, 3)

  assert.equal(
    saveProgressMessage('后台保存', '正在同步 GitHub Issue…'),
    '正在保存「后台保存」 · 正在同步 GitHub Issue…',
  )
  assert.equal(saveProgressMessage('', '正在准备保存需求…'), '正在保存需求 · 正在准备保存需求…')
  assert.equal(saveSuccessMessage({title: '后台保存'}), '已保存「后台保存」。')
  assert.equal(saveSuccessMessage({}), '需求已保存。')
  assert.equal(saveFailureMessage('后台保存', '网络断开'), '保存「后台保存」失败：网络断开')
  assert.equal(saveFailureMessage('', ''), '保存需求失败')
})

test('领取提示事件可被全局监听，空提示不会派发', () => {
  const previousWindow = globalThis.window
  const target = new EventTarget()
  globalThis.window = target
  const events = []
  const listener = event => events.push(event.detail)
  target.addEventListener(CLAIM_NOTICE_EVENT, listener)
  try {
    assert.equal(emitClaimNotice({itemId: '', message: '无效'}), null)
    const emitted = emitClaimNotice({
      itemId: 'item-2',
      phase: 'progress',
      message: '正在准备领取…',
      elapsed: 4,
    })
    assert.equal(emitted.tone, 'busy')
    assert.equal(events.length, 1)
    assert.equal(events[0].itemId, 'item-2')
    assert.equal(events[0].elapsed, 4)

    const created = emitClaimNotice({
      kind: 'create',
      itemId: 'create-2',
      phase: 'error',
      title: '异步创建',
      message: '创建「异步创建」失败：网络断开',
    })
    assert.equal(created.kind, 'create')
    assert.equal(created.tone, 'error')
    assert.equal(events.length, 2)
    assert.equal(events[1].kind, 'create')
  } finally {
    target.removeEventListener(CLAIM_NOTICE_EVENT, listener)
    globalThis.window = previousWindow
  }
})

test('创建进度按秒更新已用时，停止后清理计时器且不再派发', async () => {
  const notices = []
  let nowValue = 1000
  const progress = startCreateNoticeProgress(
    {itemId: 'create-timer', title: '后台创建'},
    {
      emit: notice => notices.push(notice),
      intervalMs: 5,
      now: () => nowValue,
    },
  )
  assert.equal(notices.length, 1)
  assert.equal(notices[0].kind, 'create')
  assert.equal(notices[0].itemId, 'create-timer')
  assert.equal(notices[0].phase, 'progress')
  assert.equal(notices[0].tone, 'busy')
  assert.equal(notices[0].message, '正在创建「后台创建」')
  assert.equal(notices[0].elapsed, 0)

  const staged = []
  const stagedProgress = startCreateNoticeProgress(
    {itemId: 'create-staged', title: '带附件创建', progress: '正在上传附件并保存…'},
    {emit: notice => staged.push(notice), now: () => 1000},
  )
  assert.equal(
    staged[0].message,
    '正在创建「带附件创建」 · 正在上传附件并保存…',
  )
  stagedProgress.stop()

  nowValue = 2500
  await new Promise(resolve => setTimeout(resolve, 25))
  assert.deepEqual(notices.map(notice => notice.elapsed), [0, 1])

  progress.stop()
  const countAfterStop = notices.length
  nowValue = 6000
  await new Promise(resolve => setTimeout(resolve, 25))
  assert.equal(notices.length, countAfterStop)
  assert.equal(progress.elapsed, 5)
})

test('通用进度计时器支持保存任务更新阶段并持续累计用时', async () => {
  const notices = []
  let nowValue = 1000
  const progress = startNoticeProgress(
    {
      kind: 'save',
      itemId: 'save-timer',
      title: '后台保存',
      progress: '正在准备保存需求…',
    },
    {
      emit: notice => notices.push(notice),
      intervalMs: 5,
      now: () => nowValue,
    },
  )
  assert.equal(notices.length, 1)
  assert.equal(notices[0].kind, 'save')
  assert.equal(notices[0].message, '正在保存「后台保存」 · 正在准备保存需求…')
  assert.equal(notices[0].elapsed, 0)

  progress.updateStage('正在同步 GitHub Issue…')
  assert.equal(notices.length, 2)
  assert.equal(notices[1].message, '正在保存「后台保存」 · 正在同步 GitHub Issue…')
  assert.equal(notices[1].elapsed, 0)
  assert.equal(progress.updateStage('正在同步 GitHub Issue…'), null)

  nowValue = 2500
  await new Promise(resolve => setTimeout(resolve, 25))
  assert.ok(notices.some(notice => notice.elapsed === 1))

  progress.update({stage: '正在保存到本地看板…'})
  assert.equal(notices.at(-1).message, '正在保存「后台保存」 · 正在保存到本地看板…')
  assert.equal(notices.at(-1).elapsed, 1)

  const wrapped = []
  const saveProgress = startSaveNoticeProgress(
    {itemId: 'save-wrapper', title: '保存包装器'},
    {emit: notice => wrapped.push(notice), now: () => 1000},
  )
  assert.equal(wrapped[0].kind, 'save')
  assert.equal(wrapped[0].message, '正在保存「保存包装器」')
  saveProgress.stop()

  progress.stop()
  const countAfterStop = notices.length
  nowValue = 8000
  await new Promise(resolve => setTimeout(resolve, 25))
  assert.equal(notices.length, countAfterStop)
  assert.equal(progress.elapsed, 7)
})

test('Shell 在任意页面展示可关闭的领取进度与成功提示，成功后点击可打开主 Agent', () => {
  const source = readFileSync(new URL('./dist/shell.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/main-agents.css', import.meta.url), 'utf8')

  assert.match(source, /import \{CLAIM_NOTICE_EVENT\} from '\.\/claim-notice\.js'/)
  assert.match(source, /window\.addEventListener\(CLAIM_NOTICE_EVENT, onClaimNotice\)/)
  assert.match(source, /notice\.phase === 'progress' && dismissedClaims\.current\.has\(notice\.itemId\)/)
  assert.match(source, /notice\.phase !== 'progress'[\s\S]*?dismissedClaims\.current\.delete\(notice\.itemId\)/)
  assert.match(source, /className: 'fp-claim-notices'/)
  assert.match(source, /className: 'fp-agent-notice ' \+ \(notice\.tone \|\| 'success'\)/)
  assert.match(source, /className: 'fp-agent-notice-spinner'/)
  assert.match(source, /notice\.phase === 'progress'[\s\S]*?已用时 \$\{notice\.elapsed \|\| 0\} 秒/)
  assert.match(source, /agentClickable \? `\$\{notice\.message\}点击打开主 Agent。`/)
  assert.match(source, /openMainAgent\(notice\.agentId, notice\.configured !== false\)/)
  assert.match(source, /className: 'fp-agent-notice-close'/)
  assert.match(source, /'aria-label': '关闭提示'/)
  assert.match(source, /dismissClaimNotice\(notice\.itemId\)/)
  assert.match(source, /setShellProgress\(current => current\?\.itemId === itemId \? null : current\)/)
  assert.match(source, /const progress = notice\.phase === 'progress'/)
  assert.match(source, /const agentClickable = notice\.phase === 'success' && Boolean\(notice\.agentId\)/)
  assert.match(source, /const clickable = progress \|\| agentClickable/)
  assert.match(source, /if \(progress\) \{\s*setShellProgress\(\{\.\.\.notice\}\)/)
  assert.match(source, /title: progress \? '查看处理进度'/)
  assert.match(source, /className: 'fp-dialog kanban-dialog kanban-claim-progress-dialog'/)
  assert.match(source, /title: `正在\$\{shellProgressVerb\}需求`/)
  assert.match(source, /shellProgress\.message \|\| `正在\$\{shellProgressVerb\}需求…`/)
  assert.match(source, /已用时 \$\{shellProgress\.elapsed \|\| 0\} 秒/)
  assert.match(source, /关闭不会中止任务/)
  assert.doesNotMatch(source, /AbortController|\.abort\(/)

  assert.match(css, /\.fp-claim-notices\s*\{[^}]*position: fixed/)
  assert.match(css, /\.fp-claim-notices\s*\{[^}]*right: 24px/)
  assert.match(css, /\.fp-claim-notices\s*\{[^}]*bottom: 72px/)
  assert.match(css, /\.fp-claim-notices \.fp-agent-notice\s*\{/)
  assert.match(css, /\.fp-agent-notice-main\.is-static\s*\{/)
})
