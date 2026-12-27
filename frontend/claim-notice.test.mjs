import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {
  CLAIM_NOTICE_EVENT,
  claimFailureMessage,
  claimProgressMessage,
  claimSuccessMessage,
  createClaimNotice,
  emitClaimNotice,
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
  } finally {
    target.removeEventListener(CLAIM_NOTICE_EVENT, listener)
    globalThis.window = previousWindow
  }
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
  assert.match(source, /clickable \? `\$\{notice\.message\}点击打开主 Agent。`/)
  assert.match(source, /openMainAgent\(notice\.agentId, notice\.configured !== false\)/)
  assert.match(source, /className: 'fp-agent-notice-close'/)
  assert.match(source, /'aria-label': '关闭提示'/)
  assert.match(source, /dismissClaimNotice\(notice\.itemId\)/)

  assert.match(css, /\.fp-claim-notices\s*\{[^}]*position: fixed/)
  assert.match(css, /\.fp-claim-notices\s*\{[^}]*right: 24px/)
  assert.match(css, /\.fp-claim-notices\s*\{[^}]*bottom: 72px/)
  assert.match(css, /\.fp-claim-notices \.fp-agent-notice\s*\{/)
  assert.match(css, /\.fp-agent-notice-main\.is-static\s*\{/)
})
