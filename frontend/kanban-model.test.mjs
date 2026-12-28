import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {
  COLUMNS, PENDING_REVIEW_STATUS, agentConnection, boardCards, claimBranchName,
  decompositionAgentOptions, decompositionPayload, githubAutoSyncWarning, kanbanCacheKey,
  kanbanPrDetails, moveCard, nextPosition, parseTags, pendingReviewCards, sortCards,
  suggestedWorktreePath, visibleCards,
} from './dist/kanban-model.js'
import {
  nextCreateOperationId,
  readKanbanCache,
  readKanbanWriteVersion,
  rememberKanbanCards,
  runBackgroundCreateTask,
  runBackgroundSaveTask,
  startClaimProgressPolling,
  startEditProgressPolling,
  subscribeKanbanBoard,
  upsertKanbanCachedCard,
} from './dist/kanban.js'

const cards = [
  {id: 'b', title: '接口联调', detail: '', assignee: 'Claude Code', tags: ['API'],
    status: 'doing', position: 2000, created: '2026-01-02'},
  {id: 'a', title: 'Git 拓扑', detail: '上游状态', assignee: 'Codex', tags: ['Git', 'UI'],
    status: 'doing', position: 1000, created: '2026-01-01'},
  {id: 'c', title: '验收', detail: '', assignee: '', tags: [], status: 'done',
    position: 1000, created: '2026-01-03'},
]

test('sortCards orders by board status then position', () => {
  const sorted = sortCards(cards)
  assert.deepEqual(sorted.map(card => card.id), ['a', 'b', 'c'])
  assert.deepEqual(COLUMNS.map(column => column.id), ['backlog', 'doing', 'ready', 'done'])
  assert.deepEqual(sorted.map(card => card.id), [...cards].sort((left, right) =>
    COLUMNS.findIndex(column => column.id === left.status)
    - COLUMNS.findIndex(column => column.id === right.status)
    || left.position - right.position).map(card => card.id))
})

test('待审核需求独立于四列看板，并按列表位置稳定排序', () => {
  const reviewCards = [
    {id: 'r2', status: PENDING_REVIEW_STATUS, position: 2000, updated: '2026-01-02'},
    {id: 'r1', status: PENDING_REVIEW_STATUS, position: 1000, updated: '2026-01-01'},
    ...cards,
  ]
  assert.deepEqual(pendingReviewCards(reviewCards).map(card => card.id), ['r1', 'r2'])
  assert.deepEqual(boardCards(reviewCards).map(card => card.id).sort(), ['a', 'b', 'c'])
  assert.deepEqual(COLUMNS.map(column => column.id), ['backlog', 'doing', 'ready', 'done'])
})

test('待审核需求使用独立入口，新建与评审都按 GitHub 权限展示结果', () => {
  const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  assert.match(source, /待审核需求/)
  assert.match(source, /\/kanban\/review-permission\?repo=/)
  assert.match(source, /提交后会自动批准并直接进入待办/)
  assert.match(source, /提交后进入待审核，通过评审后才会加入待办/)
  assert.match(source, /新建并加入待办/)
  assert.match(source, /提交待审核/)
  assert.match(source, /\/kanban\/' \+ card\.id \+ '\/approve'/)
  assert.match(source, /disabled: !reviewAllowed \|\| !!reviewBusy/)
  assert.match(source, /仅仓库 owner 或具备写入权限的 collaborator 可通过评审/)
})

test('需求看板提供可点击的流程帮助并说明新建、批准和交付规则', () => {
  const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  assert.match(source, /KANBAN_HELP_SECTIONS/)
  assert.match(source, /btn\('流程帮助'/)
  assert.match(source, /title: '需求看板工作流程'/)
  assert.match(source, /owner 或具备 write、maintain、admin 权限/)
  assert.match(source, /其他用户提交的 GitHub 需求进入“待审核”/)
  assert.match(source, /历史已完成的 Issue 和已经分配负责人并处于开发中的 Issue 保持原状态/)
})

test('需求看板移除工作台入口并提供可恢复、可清空的回收站', () => {
  const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  assert.doesNotMatch(source, /载入工作台/)
  assert.match(source, /需求回收站/)
  assert.match(source, /\/kanban\/' \+ item\.id \+ '\/restore'/)
  assert.match(source, /移入回收站/)
  assert.match(source, /清空回收站/)
  assert.match(source, /确认清空当前看板的回收站/)
  assert.match(source, /\/kanban\/trash\?repo=.*'DELETE'/)
  assert.match(source, /后续同步时重新出现在看板中/)
})

test('GitHub Issue 已删除的卡片使用独立徽标并只执行本地操作', () => {
  const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')
  assert.match(source, /github_issue_deleted: Boolean\(card\.github_issue_deleted\)/)
  assert.match(source, /const githubDeleted = Boolean\(card\.github_issue_deleted\)/)
  assert.match(source, /githubDeleted[\s\S]{0,180}GitHub Issue 已删除/)
  assert.match(source, /已解除关联并按本地需求保留/)
  assert.match(source, /移入回收站、恢复、编辑和本地附件操作只在本机处理/)
  assert.match(source, /关联的 GitHub Issue 已删除，已解除关联并转入待办，按本地需求处理/)
  assert.match(source, /GitHub Issue 已删除（本地需求）/)
  assert.match(css, /\.kanban-card\.github-issue-deleted\{[^}]*#fff9f0f2/)
  assert.match(css, /\.kanban-github-deleted\{[^}]*#fff4e4/)
})

test('待合并详情使用关联 PR 的编号、标题和原始多行说明，缺失时不混用 Issue 内容', () => {
  const issue = {github_number: 90, title: '需求标题', detail: '需求说明'}
  const body = '  第一行\n\n- 第二行 <示例>'
  assert.deepEqual(kanbanPrDetails({...issue, pr_number: 123, pr_title: '修复看板', pr_body: body}),
    {heading: 'PR #123', title: '修复看板', body})
  assert.deepEqual(kanbanPrDetails({...issue, pr_url: 'https://example.test/org/repo/pull/124', pr_body: '  '}),
    {heading: 'PR #124', title: '暂无 PR 标题', body: '暂无 PR 说明'})
  assert.equal(kanbanPrDetails(issue).heading, 'PR 详情（暂无编号）')
})

test('GitHub 自动同步失败时持续生成可见提醒', () => {
  assert.equal(githubAutoSyncWarning({last_error: '', interval_seconds: 30}), '')
  const warning = githubAutoSyncWarning({
    last_error: 'GitHub 暂时不可用',
    interval_seconds: 30,
  })
  assert.match(warning, /每 30 秒自动同步未成功/)
  assert.match(warning, /GitHub 暂时不可用/)
  assert.match(warning, /当前看板可能不是最新数据/)
  assert.match(warning, /恢复后会自动重试/)
})

test('需求看板会持续刷新 GitHub 自动同步失败状态', () => {
  const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  assert.match(source, /AUTO_SYNC_STATUS_REFRESH_MS = 5000/)
  assert.match(source, /setInterval\(loadAutoSync, AUTO_SYNC_STATUS_REFRESH_MS\)/)
  assert.match(source, /githubSyncWarning && h\('div', \{className: 'kanban-sync-warning', role: 'alert'\}/)
})

test('visibleCards searches title, detail, assignee and tags', () => {
  assert.equal(visibleCards(cards, '').length, 3)
  assert.deepEqual(visibleCards(cards, 'codex').map(card => card.id), ['a'])
  assert.deepEqual(visibleCards(cards, 'api').map(card => card.id), ['b'])
  assert.deepEqual(visibleCards(cards, '上游').map(card => card.id), ['a'])
  assert.deepEqual(visibleCards(cards, '不存在'), [])
})

test('kanbanCacheKey separates sources and GitHub remotes', () => {
  const repo = 'D:/Projects/FlowPilot'
  assert.equal(kanbanCacheKey(''), '')
  assert.notEqual(kanbanCacheKey(repo, 'local'), kanbanCacheKey(repo, 'github', 'origin'))
  assert.notEqual(
    kanbanCacheKey(repo, 'github', 'origin'),
    kanbanCacheKey(repo, 'github', 'upstream'),
  )
  assert.equal(
    kanbanCacheKey(repo, 'github', 'origin'),
    kanbanCacheKey(repo, 'github', 'origin'),
  )
})

test('nextPosition appends, prepends and inserts between cards', () => {
  assert.equal(nextPosition(cards, 'doing', null), 3000)
  assert.equal(nextPosition(cards, 'doing', 'a'), 0)
  assert.equal(nextPosition(cards, 'doing', 'b'), 1500)
  assert.equal(nextPosition([], 'backlog'), 1000)
})

test('moveCard changes column without mutating the input', () => {
  const before = structuredClone(cards)
  const result = moveCard(cards, 'a', 'done', 'c')
  assert.deepEqual(cards, before)
  const moved = result.cards.find(card => card.id === 'a')
  assert.equal(moved.status, 'done')
  assert.equal(moved.position, 0)
  assert.deepEqual(result.patch, {status: 'done', position: 0})
})

test('moveCard ignores unknown cards', () => {
  const result = moveCard(cards, 'missing', 'done')
  assert.equal(result.patch, null)
  assert.equal(result.cards, cards)
})

test('decompositionAgentOptions lists only configured chat agents', () => {
  const options = decompositionAgentOptions([
    {id: 'ready', name: 'DeepSeek', model: ' deepseek-chat ', key: 'fpkey_saved'},
    {id: 'missing-key', name: 'OpenAI', model: 'gpt-5', key: ''},
    {id: 'missing-model', name: 'Anthropic', model: ' ', key: 'fpkey_other'},
  ])
  assert.deepEqual(options, [{value: 'ready', label: 'DeepSeek · deepseek-chat'}])
  assert.deepEqual(decompositionAgentOptions(null), [])
})

test('decompositionPayload sends selected model connection and normalized card fields', () => {
  const payload = decompositionPayload({
    title: ' 看板拆解 ', detail: ' 说明 ', priority: 'high', assignee: ' Codex ',
    tags: 'UI，Git, UI, ,',
  }, {
    protocol: 'openai', base_url: 'https://gateway.example.com/v1/', model: ' split-model ',
  })
  assert.deepEqual(payload, {
    title: '看板拆解',
    detail: '说明',
    priority: 'high',
    assignee: 'Codex',
    tags: ['UI', 'Git'],
    connection: {
      protocol: 'openai',
      base_url: 'https://gateway.example.com/v1',
      model: 'split-model',
    },
  })
  assert.deepEqual(parseTags('一，二, 三'), ['一', '二', '三'])
})

test('claimBranchName derives a stable local branch from the requirement id', () => {
  assert.equal(claimBranchName('a1b2c3d4e5f6'), 'requirement/a1b2c3d4')
  assert.equal(claimBranchName(''), 'requirement/…')
})

test('agent naming helpers normalize the connection and place worktree beside the repo', () => {
  assert.deepEqual(agentConnection({
    protocol: 'anthropic', base_url: ' https://gateway.example.com/v1/ ', model: ' model-x ',
  }), {
    protocol: 'anthropic',
    base_url: 'https://gateway.example.com/v1',
    model: 'model-x',
  })
  assert.equal(suggestedWorktreePath('D:\\GithubProjects\\FlowPilot', 'agent-names'),
    'D:\\GithubProjects\\agent-names')
  assert.equal(suggestedWorktreePath('/home/user/flowpilot', 'agent-names'),
    '/home/user/agent-names')
  assert.equal(suggestedWorktreePath('', 'agent-names'), 'agent-names')
})

test('领取进度轮询更新阶段文案、静默忽略失败并在结束后清理计时器', async () => {
  const calls = []
  let fail = true
  let tick = 0
  const messages = []
  const elapsed = []
  const request = async (path, method = 'GET') => {
    calls.push({path, method})
    if (fail) {
      fail = false
      throw new Error('临时网络失败')
    }
    tick += 1
    return {
      active: true,
      message: tick % 2 ? '正在同步远端 main…' : '正在创建或恢复分支与 Worktree…',
    }
  }
  let nowValue = 1000
  const stop = startClaimProgressPolling('item-1', request, message => messages.push(message), {
    pollMs: 5,
    elapsedMs: 5,
    now: () => nowValue,
    onElapsed: seconds => elapsed.push(seconds),
  })
  await new Promise(resolve => setTimeout(resolve, 25))
  nowValue = 2500
  await new Promise(resolve => setTimeout(resolve, 25))
  stop()
  const countAfterStop = calls.length
  await new Promise(resolve => setTimeout(resolve, 25))

  assert.equal(calls.length, countAfterStop)
  assert.equal(calls[0].path, '/kanban/item-1/claim-progress')
  assert.ok(calls.every(call => call.method === 'GET'))
  assert.deepEqual(messages.slice(0, 2), [
    '正在同步远端 main…',
    '正在创建或恢复分支与 Worktree…',
  ])
  assert.ok(elapsed.includes(1))
})

test('编辑保存进度轮询读取 edit-progress 并在停止后清理计时器', async () => {
  const calls = []
  const messages = []
  const request = async path => {
    calls.push(path)
    return {
      active: true,
      message: calls.length % 2 ? '正在同步 GitHub Issue…' : '正在保存到本地看板…',
    }
  }
  const stop = startEditProgressPolling(
    'save-item',
    request,
    message => messages.push(message),
    {pollMs: 5, elapsedMs: 5},
  )
  await new Promise(resolve => setTimeout(resolve, 20))
  stop()
  const countAfterStop = calls.length
  await new Promise(resolve => setTimeout(resolve, 20))

  assert.equal(calls.length, countAfterStop)
  assert.equal(calls[0], '/kanban/save-item/edit-progress')
  assert.deepEqual(messages.slice(0, 2), [
    '正在同步 GitHub Issue…',
    '正在保存到本地看板…',
  ])
})

test('领取确认后立即关闭弹窗并在后台执行，进度与结果转为全局提示', () => {
  const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  assert.match(source, /CLAIM_PROGRESS_POLL_MS = 650/)
  assert.match(source, /正在加载，请稍候…/)
  assert.match(source, /\/kanban\/' \+ encodeURIComponent\(itemId\) \+ '\/claim-progress'/)
  assert.match(source, /ACTIVE_CLAIMS\.get\(targetId\)/)
  assert.doesNotMatch(source, /ACTIVE_CLAIMS\.add\(/)
  assert.match(source, /const target = claiming[\s\S]{0,80}const targetId = target\.id/)
  assert.match(source, /setClaiming\(null\)[\s\S]{0,2500}request\('\/kanban\/' \+ targetId \+ '\/claim', 'POST'/)
  assert.doesNotMatch(source, /await request\('\/kanban\/' \+ targetId \+ '\/claim'/)
  assert.match(source, /startClaimProgressPolling\(/)
  assert.match(source, /emitClaimNotice\(/)
  assert.match(source, /report\('success', claimSuccessMessage\(saved\)/)
  assert.match(source, /report\('error', claimFailureMessage\(/)
  assert.match(source, /replaceKanbanCachedCard\(saved\)/)
  assert.match(source, /\.finally\(\(\) => \{[\s\S]{0,100}ACTIVE_CLAIMS\.delete\(targetId\)/)
  assert.doesNotMatch(source, /onOpenMainAgent\(saved\.main_agent_id/)
  assert.match(source, /className: 'kanban-claim-summary'/)
  assert.match(source, /className: 'kanban-claim-requirement-label'\}, '需求标题'/)
  assert.match(source, /className: 'kanban-claim-title'\}, claiming\?\.title/)
  assert.match(
    source,
    /className: 'kanban-claim-copy'\},\s*'确认后立即转入后台，可继续操作其他页面；完成后会在右下角提示。'/,
  )
  assert.match(source, /dismissible: !nameBusy/)
  assert.match(source, /maxLength: 200,/)
  assert.match(source, /maxLength: 4096,/)
  assert.doesNotMatch(source, /claimBusy/)
  assert.doesNotMatch(source, /claimProgressStop/)
  assert.match(source, /const activeClaim = ACTIVE_CLAIMS\.get\(card\.id\)/)
  assert.match(source, /setClaimProgressView\(activeClaim\)/)
  assert.match(source, /title: `正在\$\{progressVerb\}需求`/)
  assert.match(source, /关闭不会中止任务/)
  assert.match(source, /再次点击“\$\{progressVerb\}中”可查看最新进度/)
  assert.match(source, /claiming \? '领取中' : '领取'/)
  assert.match(source, /if \(claiming\) \{[\s\S]{0,40}onClaim\(card\)[\s\S]{0,30}return/)
  assert.match(source, /window\.addEventListener\(CLAIM_NOTICE_EVENT, onClaimNotice\)/)
})

test('领取进度提示复用右下角玻璃样式并支持减少动效', () => {
  const css = readFileSync(new URL('./dist/main-agents.css', import.meta.url), 'utf8')
  const kanbanCss = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')
  assert.match(css, /\.fp-agent-notice\.busy\s*\{/)
  assert.match(css, /\.fp-claim-notices\s*\{/)
  assert.match(css, /\.fp-agent-notice-spinner\s*\{[^}]*animation: fp-agent-notice-spin/)
  assert.match(css, /@keyframes fp-agent-notice-spin/)
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)[\s\S]*?\.fp-agent-notice-spinner\s*\{[\s\S]*?animation: none/)
  assert.match(kanbanCss, /\.kanban-claim-progress\{[^}]*var\(--ui-glass-border/)
  assert.match(kanbanCss, /\.kanban-claim-spinner\{[^}]*animation:kanban-claim-spin/)
  assert.match(kanbanCss, /@keyframes kanban-claim-spin/)
  assert.match(kanbanCss, /\.kanban-claim-title\{[^}]*font-size:16px[^}]*font-weight:650/)
  assert.match(kanbanCss, /\.kanban-claim-summary \.kanban-claim-copy\{[^}]*font-size:12\.5px/)
})

test('新建需求后台任务使用唯一 operation id，并发计时互不覆盖并在成功后清理', async () => {
  const events = []
  let nowValue = 0
  let resolveFirst
  let resolveSecond
  const first = new Promise(resolve => { resolveFirst = resolve })
  const second = new Promise(resolve => { resolveSecond = resolve })
  const firstRun = runBackgroundCreateTask({
    operationId: 'create-first',
    title: '第一条需求',
    send: () => first,
    emit: notice => events.push(notice),
    successNote: () => '已自动批准并加入待办',
    onSuccess: saved => assert.equal(saved.id, 'req-1'),
    intervalMs: 5,
    now: () => nowValue,
  })
  const secondRun = runBackgroundCreateTask({
    operationId: 'create-second',
    title: '第二条需求',
    send: () => second,
    emit: notice => events.push(notice),
    intervalMs: 5,
    now: () => nowValue,
  })

  assert.equal(events.length, 2)
  assert.deepEqual(events.map(notice => notice.itemId), ['create-first', 'create-second'])
  assert.ok(events.every(notice =>
    notice.kind === 'create' && notice.phase === 'progress' && notice.tone === 'busy'))
  assert.equal(events[0].message, '正在创建「第一条需求」')
  assert.equal(events[0].elapsed, 0)

  nowValue = 2000
  await new Promise(resolve => setTimeout(resolve, 25))
  assert.ok(events.some(notice =>
    notice.itemId === 'create-first' && notice.phase === 'progress' && notice.elapsed === 2))
  assert.ok(events.some(notice =>
    notice.itemId === 'create-second' && notice.phase === 'progress' && notice.elapsed === 2))

  resolveFirst({id: 'req-1', title: '第一条需求', status: 'backlog'})
  await firstRun
  const firstSuccess = events.find(notice =>
    notice.itemId === 'create-first' && notice.phase === 'success')
  assert.equal(firstSuccess.tone, 'success')
  assert.equal(firstSuccess.message, '已创建「第一条需求」，已自动批准并加入待办。')

  const firstProgressCount = events.filter(notice =>
    notice.itemId === 'create-first' && notice.phase === 'progress').length
  nowValue = 4000
  await new Promise(resolve => setTimeout(resolve, 25))
  assert.equal(
    events.filter(notice => notice.itemId === 'create-first' && notice.phase === 'progress').length,
    firstProgressCount,
  )
  assert.ok(events.some(notice =>
    notice.itemId === 'create-second' && notice.phase === 'progress' && notice.elapsed === 4))

  resolveSecond({id: 'req-2', title: '第二条需求', attachments: [{}, {}]})
  await secondRun
  const secondSuccess = events.find(notice =>
    notice.itemId === 'create-second' && notice.phase === 'success')
  assert.equal(secondSuccess.message, '已创建「第二条需求」，已上传 2 个附件。')
  const countAfterBoth = events.length
  nowValue = 9000
  await new Promise(resolve => setTimeout(resolve, 25))
  assert.equal(events.length, countAfterBoth)
})

test('新建需求后台失败给出清晰提示且不会自动重试', async () => {
  const events = []
  let attempts = 0
  let nowValue = 0
  const failure = runBackgroundCreateTask({
    operationId: 'create-failure',
    title: '失败需求',
    send: () => {
      attempts += 1
      return Promise.reject(new Error('服务端拒绝'))
    },
    emit: notice => events.push(notice),
    intervalMs: 5,
    now: () => nowValue,
  })
  assert.equal(attempts, 1)
  assert.equal(await failure, null)
  assert.equal(attempts, 1)
  const errorNotice = events.find(notice => notice.phase === 'error')
  assert.equal(errorNotice.kind, 'create')
  assert.equal(errorNotice.tone, 'error')
  assert.equal(errorNotice.message, '创建「失败需求」失败：服务端拒绝')
  const countAfterFailure = events.length
  nowValue = 3000
  await new Promise(resolve => setTimeout(resolve, 25))
  assert.equal(events.length, countAfterFailure)
  assert.equal(attempts, 1)
})

test('编辑保存后台任务立即返回、轮询阶段、累加用时并更新离屏看板缓存', async () => {
  const events = []
  const polls = []
  const updates = []
  let nowValue = 0
  let resolveSave
  const boardKey = 'save-board-runtime'
  rememberKanbanCards(boardKey, [{
    id: 'save-item',
    title: '保存前',
    status: 'backlog',
    position: 1000,
    attachments: [{id: 'attachment-1'}],
  }])
  const stop = subscribeKanbanBoard(boardKey, saved => updates.push(saved))
  const pendingSave = new Promise(resolve => { resolveSave = resolve })
  const run = runBackgroundSaveTask({
    itemId: 'save-item',
    title: '保存前',
    boardCacheKey: boardKey,
    existingAttachments: [{id: 'attachment-1'}],
    progress: '正在准备保存需求…',
    send: () => pendingSave,
    request: async path => {
      polls.push(path)
      return {
        active: true,
        message: polls.length % 2
          ? '正在同步 GitHub Issue…'
          : '正在保存到本地看板…',
      }
    },
    emit: notice => events.push(notice),
    intervalMs: 5,
    pollMs: 5,
    now: () => nowValue,
  })

  assert.equal(events.length, 1)
  assert.equal(events[0].kind, 'save')
  assert.equal(events[0].phase, 'progress')
  assert.equal(events[0].message, '正在保存「保存前」 · 正在准备保存需求…')
  await new Promise(resolve => setTimeout(resolve, 20))
  assert.equal(polls[0], '/kanban/save-item/edit-progress')
  assert.ok(events.some(notice =>
    notice.kind === 'save' && notice.message.includes('正在同步 GitHub Issue…')))

  nowValue = 2000
  await new Promise(resolve => setTimeout(resolve, 20))
  assert.ok(events.some(notice => notice.phase === 'progress' && notice.elapsed === 2))

  resolveSave({id: 'save-item', title: '保存完成', status: 'ready', priority: 'high'})
  const saved = await run
  stop()
  assert.equal(saved.title, '保存完成')
  assert.deepEqual(saved.attachments, [{id: 'attachment-1'}])
  assert.equal(readKanbanCache(boardKey).cards[0].title, '保存完成')
  assert.equal(readKanbanCache(boardKey).cards[0].status, 'ready')
  assert.deepEqual(updates, [saved])
  const success = events.find(notice => notice.phase === 'success')
  assert.equal(success.kind, 'save')
  assert.equal(success.message, '已保存「保存完成」。')

  const countAfterSuccess = events.length
  nowValue = 6000
  await new Promise(resolve => setTimeout(resolve, 20))
  assert.equal(events.length, countAfterSuccess)
})

test('编辑保存后台失败给出全局错误且不会自动重试', async () => {
  const events = []
  let attempts = 0
  const failure = runBackgroundSaveTask({
    itemId: 'save-failure',
    title: '失败保存',
    send: () => {
      attempts += 1
      return Promise.reject(new Error('服务端拒绝'))
    },
    emit: notice => events.push(notice),
    intervalMs: 5,
    now: () => 0,
  })
  assert.equal(attempts, 1)
  assert.equal(await failure, null)
  const errorNotice = events.find(notice => notice.phase === 'error')
  assert.equal(errorNotice.kind, 'save')
  assert.equal(errorNotice.tone, 'error')
  assert.equal(errorNotice.message, '保存「失败保存」失败：服务端拒绝')
  const countAfterFailure = events.length
  await new Promise(resolve => setTimeout(resolve, 20))
  assert.equal(events.length, countAfterFailure)
  assert.equal(attempts, 1)
})

test('新建需求 operation id 在连续任务间保持唯一', () => {
  const ids = new Set(Array.from({length: 20}, () => nextCreateOperationId()))
  assert.equal(ids.size, 20)
  for (const id of ids) assert.match(id, /^create-/)
})

test('创建完成只更新目标看板的缓存与订阅，不写入其他看板', () => {
  const updatesA = []
  const updatesB = []
  rememberKanbanCards('board-a', [{id: 'existing', title: '已有需求', status: 'backlog', position: 2000}])
  rememberKanbanCards('board-b', [{id: 'other', title: '其他看板', status: 'backlog', position: 1000}])
  const stopA = subscribeKanbanBoard('board-a', saved => updatesA.push(saved))
  const stopB = subscribeKanbanBoard('board-b', saved => updatesB.push(saved))
  try {
    const saved = {id: 'created-1', title: '后台创建', status: 'backlog', position: 1000}
    const beforeVersion = readKanbanWriteVersion('board-a')
    upsertKanbanCachedCard('board-a', saved)
    assert.ok(readKanbanWriteVersion('board-a') > beforeVersion)
    assert.equal(readKanbanWriteVersion('board-b'), 0)
    assert.deepEqual(updatesA, [saved])
    assert.deepEqual(updatesB, [])
    assert.deepEqual(readKanbanCache('board-a').cards.map(card => card.id), ['created-1', 'existing'])
    assert.deepEqual(readKanbanCache('board-b').cards.map(card => card.id), ['other'])
  } finally {
    stopA()
    stopB()
  }
  upsertKanbanCachedCard('board-a', {id: 'created-2', title: '已卸载', status: 'backlog', position: 2000})
  assert.equal(updatesA.length, 1)
})

test('新建与编辑保存均立即关闭弹窗并在后台执行，拆解保持原有同步行为', () => {
  const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  const submitStart = source.indexOf('function submitNewRequirement()')
  const saveStart = source.indexOf('function save(event)')
  const decomposeStart = source.indexOf('async function decompose()', saveStart)
  assert.ok(submitStart > 0 && saveStart > submitStart)
  assert.ok(decomposeStart > saveStart)
  const submit = source.slice(submitStart, saveStart)
  const save = source.slice(saveStart, decomposeStart)

  assert.match(source, /if \(!targetId\) \{\s*submitNewRequirement\(\)\s*return\s*\}/)
  assert.doesNotMatch(source, /await runBackgroundCreateTask\(/)
  assert.doesNotMatch(source, /await runBackgroundSaveTask\(/)
  assert.doesNotMatch(source, /await fetch\('\/api\/kanban\/create-with-attachments'/)
  assert.match(source, /const operationId = nextCreateOperationId\(\)/)
  assert.match(source, /const body = payload\(\)/)
  assert.match(source, /const send = buildCreateSender\(body, pending\)/)
  assert.match(source, /if \(submittedDraftRef\.current === editing\) return/)
  assert.match(source, /submittedDraftRef\.current = editing/)
  assert.match(source, /clearPendingAttachments\(\)\s*setEditing\(null\)/)
  assert.match(source, /runBackgroundCreateTask\(\{/)
  assert.match(source, /upsertKanbanCachedCard\(boardKey, saved\)/)
  assert.match(source, /export function subscribeKanbanBoard\(boardCacheKey, update\)/)
  assert.match(source, /for \(const update of BOARD_UPDATERS\.get\(boardCacheKey\) \|\| \[\]\) update\(saved\)/)
  assert.match(source, /useEffect\(\(\) => subscribeKanbanBoard\(boardCacheKey, saved => \{/)
  assert.match(source, /saved\?\.approval_warning \|\| \(saved\?\.status === 'backlog'/)
  assert.match(source, /已自动批准并加入待办/)
  assert.match(source, /已提交，等待评审后加入待办/)
  assert.match(source, /if \(!notice\?\.itemId \|\| notice\.kind === 'create'\) return/)
  assert.match(source, /点击“保存”后立即转入后台，可继续操作其他页面；完成后会在右下角提示。/)
  assert.match(source, /const writeVersion = readKanbanWriteVersion\(boardCacheKey\)/)
  assert.match(source, /if \(background && writeVersion !== readKanbanWriteVersion\(boardCacheKey\)\) return/)

  const bodyIndex = submit.indexOf('const body = payload()')
  const sendIndex = submit.indexOf('const send = buildCreateSender(body, pending)')
  const closeIndex = submit.indexOf('setEditing(null)')
  const runIndex = submit.indexOf('runBackgroundCreateTask({')
  assert.ok(bodyIndex >= 0)
  assert.ok(sendIndex > bodyIndex)
  assert.ok(closeIndex > sendIndex)
  assert.ok(runIndex > closeIndex)
  assert.doesNotMatch(submit, /onOpenMainAgent|go\(/)

  assert.match(save, /function save\(event\)/)
  assert.match(save, /const body = payload\(\)/)
  assert.match(save, /send: \(\) => request\('\/kanban\/' \+ targetId, 'PATCH', body\)/)
  assert.match(save, /runBackgroundSaveTask\(\{/)
  assert.doesNotMatch(save, /await request\('\/kanban\/' \+ targetId, 'PATCH'/)
  assert.doesNotMatch(save, /setBusy\(true\)/)
  const saveBodyIndex = save.indexOf('const body = payload()')
  const saveCloseIndex = save.indexOf('setEditing(null)')
  const saveRunIndex = save.indexOf('runBackgroundSaveTask({')
  assert.ok(saveBodyIndex >= 0)
  assert.ok(saveCloseIndex > saveBodyIndex)
  assert.ok(saveRunIndex > saveCloseIndex)
  assert.match(save, /setActiveSaveIds\(new Set\(ACTIVE_SAVES\.keys\(\)\)\)/)
})

test('看板保留模块级保存状态并提供可点击的保存中与通用进度弹窗', () => {
  const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  assert.match(source, /const ACTIVE_SAVES = new Map\(\)/)
  assert.match(source, /const \[activeSaveIds, setActiveSaveIds\] = useState\(\(\) => new Set\(ACTIVE_SAVES\.keys\(\)\)\)/)
  assert.match(source, /const kind = notice\.kind === 'save' \? 'save' : 'claim'/)
  assert.match(source, /saving: activeSaveIds\.has\(card\.id\)/)
  assert.match(source, /if \(ACTIVE_SAVES\.has\(targetId\) \|\| ACTIVE_CLAIMS\.has\(targetId\)\) return/)
  assert.match(source, /if \(ACTIVE_SAVES\.has\(targetId\)\)[\s\S]{0,180}setClaimProgressView\(activeSave\)/)
  assert.match(source, /if \(saving\) \{\s*onClaim\(card\)[\s\S]{0,30}return/)
  assert.match(source, /saving && h\('button'[\s\S]{0,240}'保存中'\)/)
  assert.match(source, /draggable: !saving/)
  assert.match(source, /if \(ACTIVE_SAVES\.has\(card\.id\)\) return/)
  assert.match(source, /disabled: saving \|\| \(!claiming && blockedBy\.length > 0\)/)
  assert.match(source, /title: saving\s*\?\s*'保存中，暂不可领取'/)
  assert.match(source, /claimProgressView\?\.kind === 'save' \? 'save' : 'claim'/)
  assert.match(source, /title: `正在\$\{progressVerb\}需求`/)
  assert.match(source, /后台正在处理\$\{progressVerb\}，可以关闭此窗口；关闭不会中止任务。/)
  assert.match(source, /再次点击“\$\{progressVerb\}中”可查看最新进度/)
})
