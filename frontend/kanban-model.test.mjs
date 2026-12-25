import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {
  COLUMNS, PENDING_REVIEW_STATUS, agentConnection, boardCards, claimBranchName,
  decompositionAgentOptions, decompositionPayload, githubAutoSyncWarning, kanbanCacheKey,
  kanbanPrDetails, moveCard, nextPosition, parseTags, pendingReviewCards, sortCards,
  suggestedWorktreePath, visibleCards,
} from './dist/kanban-model.js'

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
