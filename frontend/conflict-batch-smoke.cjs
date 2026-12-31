// Run the real desktop host with a fresh database. All browser API calls stay in memory.
const assert = require('node:assert/strict')
const {spawn} = require('node:child_process')
const {randomUUID} = require('node:crypto')
const path = require('node:path')
const {once} = require('node:events')
const {createInterface} = require('node:readline')
const {chromium} = require('playwright-core')

const interactive = process.argv.includes('--interactive')
const root = path.join(__dirname, '..')
const repo = 'D:/example/sky'
const api = '/api/workbench/conflict-agents'
const batch = {id: 'sample', status: 'processing', current_session_id: 'pr57', merge_mode: 'manual'}
const sessions = []
const localTrees = [
  {branch: 'main', path: '', target_only: true, head: '1'.repeat(40)},
  {branch: 'feat/search', path: repo + '-search', head: '2'.repeat(40)},
  {branch: 'fix/layout', path: repo + '-layout', head: '3'.repeat(40), reason: '有 1 项未提交改动'},
  {branch: 'test/dispatch-three-subagents-readonly', path: repo + '-worktrees/test-dispatch-three-subagents-readonly', head: 'a'.repeat(40)},
  {branch: 'feature/keyboard-navigation', path: repo + '-worktrees/keyboard-navigation', head: 'b'.repeat(40)},
]
const candidate = '4'.repeat(40)
function add(number, title) {
  sessions.push({
    id: 'pr' + number, repo_root: repo, batch, pr_number: number, pr_title: title,
    source_kind: 'github_pr', pr_state: 'open', status: number === 57 ? 'running' : 'ready',
    cli_id: 'codex', base_branch: 'main', batch_position: sessions.length + 1,
  })
}
const pulls = [57, 61, 59].map((number, i) => ({
  number, title: ['修复搜索冲突', '补充空状态', '恢复键盘导航'][i],
  base: {ref: 'main'}, head: {sha: 'head-' + number, ref: 'fix-' + number},
}))
add(57, pulls[0].title)
const time = n => new Date(Date.UTC(2026, 1, 1, 9, 0, n)).toISOString()
const messages = [{id: 'u', role: 'user', content: '请检查搜索逻辑', created: time(0)}]
const events = [
  {id: 'a', kind: 'text', title: 'Agent 输出', detail: '我先检查搜索模块。', created: time(1)},
  {id: 'b', kind: 'command', title: '运行搜索测试', detail: 'pytest -q tests/test_search.py', created: time(2)},
  {id: 'c', kind: 'text', title: 'Agent 输出', detail: '搜索测试通过，正在检查键盘导航。', created: time(3)},
]
const tools = Object.fromEntries('read section join report extract prioritize aggregate summarize identify risk acceptance review'
  .split(' ').map(key => [key, {label: key, params: [], inputs: [0, 1], output: 'text'}]))

async function run() {
  const host = spawn(path.join(root, '.venv/Scripts/python.exe'), ['desktop/host.py'], {
    cwd: root, windowsHide: true, stdio: ['pipe', 'pipe', 'inherit'],
    env: {...process.env, FLOWPILOT_PREVIEW: '0', FLOWPILOT_GITHUB_SYNC_INTERVAL: '0',
      FLOWPILOT_DB: path.join(root, 'data/worktrees', randomUUID(), 'conflict-test.sqlite3')},
  })
  let browser
  try {
    const lines = createInterface({input: host.stdout})
    const {value} = await lines[Symbol.asyncIterator]().next()
    const origin = new URL(value).origin
    assert.match(origin || '', /^http:\/\/127\.0\.0\.1:\d+$/)
    browser = await chromium.launch({channel: 'msedge', headless: !interactive})
    const page = await browser.newPage({viewport: {width: 1280, height: 900}})
    page.setDefaultTimeout(9000)
    const errors = []
    page.on('pageerror', err => errors.push(err.message))
    await page.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin !== origin) return route.abort()
      const key = url.pathname
      if (!key.startsWith('/api/')) return route.continue()
      const respond = json => route.fulfill({json})
      if (key === '/api/git/topology') return route.fulfill({status: 404, json: {detail: '合成仓库'}})
      if (key === '/api/tools') return respond(tools)
      if (key === '/api/kanban/settings') return respond({repo})
      if (key === '/api/workbench/session') return respond({token: 'test'})
      if (key === api + '/config') return respond({config: {cli_id: 'codex'}, clis: [{id: 'codex'}]})
      if (key === api + '/sessions') return respond({sessions})
      if (key === api + '/pulls') return respond({pulls})
      if (key === api + '/local/worktrees') return respond({repo, worktrees: localTrees})
      if (key === api + '/local') {
        assert.deepEqual(route.request().postDataJSON(), {
          repo, source: 'feat/search', target: 'main', source_sha: localTrees[1].head, confirm: true,
        })
        sessions.push({
          id: 'local1', repo_root: repo, source_kind: 'local_worktree', status: 'awaiting_acceptance',
          local_source: 'feat/search', local_source_path: localTrees[1].path, local_head: localTrees[1].head,
          local_target_path: repo, local_base: localTrees[0].head, local_candidate: candidate,
          worktree_path: repo + '-candidate', worktree_exists: true, base_branch: 'main',
          requirement_title: 'feat/search → main', turn_claimed: 1,
        })
        return respond({session_id: 'local1'})
      }
      if (key === api + '/sessions/local1/accept') {
        assert.equal(route.request().postDataJSON().expected_candidate, candidate)
        const local = sessions.find(item => item.id === 'local1')
        Object.assign(local, {status: 'completed', pr_state: 'merged', turn_claimed: 0})
        return respond({session: local, merge: {merged: true, commit: candidate}})
      }
      if (key === api + '/batches/sample/pulls') {
        const {pr_numbers, expected_heads} = route.request().postDataJSON()
        for (const number of pr_numbers) {
          assert.equal(expected_heads[number], 'head-' + number)
          add(number, pulls.find(p => p.number === number).title)
        }
        return respond({batch, added: pr_numbers, session_id: 'pr57'})
      }
      const session = sessions.find(item => key === api + '/sessions/' + item.id)
      if (session) return respond({session: {...session, batch_total: sessions.length},
        messages: session.id === 'pr57' ? messages : [], events: session.id === 'pr57' ? events : [],
        batch_summary: sessions})
      return respond([])
    })
    await page.goto(origin)
    await page.getByText('冲突合并', {exact: true}).first().click()
    const sidebar = page.locator('.ca-sidebar')
    const thread = page.locator('.ca-thread')
    await sidebar.getByText('当前批次 · 处理中').waitFor()
    assert.equal(await page.getByText('远端开放 PR', {exact: true}).count(), 0)
    assert.equal(await page.getByText('开始批量处理', {exact: true}).count(), 0)
    assert.equal(await page.locator('.ca-pull-row.selected').count(), 0)
    await sidebar.getByText('打开当前批次 · PR #57', {exact: true}).click()
    await thread.locator('.ma-message-assistant').getByText('我先检查搜索模块。', {exact: true}).waitFor()
    await thread.getByText(/执行过程 · 1 条记录/).click()
    await thread.getByText('运行搜索测试', {exact: false}).first().waitFor()
    assert.match(await thread.innerText(), /请检查搜索逻辑.*我先检查搜索模块.*运行搜索测试.*搜索测试通过/s)
    await sidebar.getByText('添加 PR', {exact: true}).click()
    await sidebar.getByText('已在批次').waitFor()
    await sidebar.getByText('勾选开放 PR 后按编号升序追加到队尾', {exact: false}).waitFor()
    if (interactive) {
      console.log('合成试用已打开，关闭浏览器退出。')
      await page.waitForEvent('close', {timeout: 0})
      return
    }
    await sidebar.getByText(/#61 · 补充空状态/).click()
    await sidebar.getByText(/#59 · 恢复键盘导航/).click()
    await sidebar.getByText('追加顺序 · #59 → #61').waitFor()
    await sidebar.getByText('加入当前批次（2）').click()
    await page.getByText(/已将 2 条 PR 加入当前批次/).waitFor()
    await sidebar.getByText('后续排队（2） · PR #59 → PR #61', {exact: true}).waitFor()
    assert.deepEqual(sessions.map(s => s.pr_number), [57, 59, 61])
    await page.setViewportSize({width: 390, height: 844})
    await page.waitForTimeout(250)
    assert.ok(await page.locator('.ca-page').evaluate(el => el.scrollWidth <= el.clientWidth + 1))
    await page.getByText('本机 Worktree 合并', {exact: true}).first().click()
    const panel = page.locator('.ca-local')
    await panel.getByText('有 1 项未提交改动').waitFor()
    const heading = page.locator('.ca-heading')
    assert.equal(await heading.getByText('选择工作树', {exact: true}).count(), 0)
    assert.equal(await heading.getByText('新建合并', {exact: true}).count(), 0)
    assert.ok(await panel.getByLabel('选择工作树 fix/layout').isDisabled())
    assert.equal(await sidebar.getByText('添加 PR').count(), 0)
    const modeBar = page.locator('.ca-mode-bar')
    for (const width of [1440, 360, 390]) {
      await page.setViewportSize({width, height: 900})
      await page.waitForTimeout(300)
      if (process.env.CONFLICT_SCREENSHOTS) {
        await page.screenshot({path: path.join(process.env.CONFLICT_SCREENSHOTS, `local-${width}.png`)})
      }
      const fits = await modeBar.evaluate(bar => {
        const tabs = [...bar.querySelectorAll('.lg-tab')]
        return tabs.length === 2 && tabs.every(tab => tab.scrollWidth <= tab.clientWidth + 1)
      })
      assert.ok(fits, `合并模式文字溢出 · ${width}`)
      assert.ok(await panel.locator('.ca-local-target label').evaluate(label => {
        const range = document.createRange()
        range.selectNodeContents(label.firstChild)
        const bounds = range.getBoundingClientRect()
        return range.getClientRects().length === 1 && bounds.right <= label.querySelector('.fp-choice').getBoundingClientRect().left
      }), `合入目标错位 · ${width}`)
      assert.ok(await panel.locator('.ca-local-list').evaluate(list => list.scrollWidth <= list.clientWidth + 1))
      assert.ok(await page.locator('.ca-root').evaluate(root => root.scrollWidth <= root.clientWidth + 1))
    }
    await panel.getByText(/feat\/search/).first().click()
    await panel.getByText('第 1 个合并').waitFor()
    assert.ok(await page.locator('.ca-root').evaluate(el => el.scrollWidth <= el.clientWidth + 1))
    await panel.getByText('开始试合并').click()
    await page.locator('.fp-confirm-actions').getByText('开始试合并').first().click()
    await page.getByText('验收并合入本机 main').click()
    await page.locator('.fp-confirm-actions').getByText('确认合并').first().click()
    await page.locator('.ca-detail').getByText('已合入本机 main，未推送。').waitFor()
    assert.equal(await page.locator('.ca-detail').getByText(/PR #/).count(), 0)
    await heading.getByText('新建合并', {exact: true}).click()
    await panel.waitFor({state: 'visible'})
    await page.getByText('远端 PR 合并', {exact: true}).first().click()
    await sidebar.getByText('当前批次 · 处理中').waitFor()
    assert.equal(await heading.getByText('新建合并', {exact: true}).count(), 0)
    await page.getByText('本机 Worktree 合并', {exact: true}).first().click()
    await heading.getByText('新建合并', {exact: true}).waitFor()
    await panel.waitFor({state: 'hidden'})

    const creationErrors = []
    const setupCreation = async () => {
      const batches = []
      const target = await browser.newPage({viewport: {width: 1280, height: 900}})
      target.setDefaultTimeout(9000)
      target.on('pageerror', err => creationErrors.push(err.message))
      await target.route('**/*', route => {
        const url = new URL(route.request().url())
        if (url.origin !== origin) return route.abort()
        const key = url.pathname
        if (!key.startsWith('/api/')) return route.continue()
        const respond = json => route.fulfill({json})
        if (key === '/api/git/topology') return route.fulfill({status: 404, json: {detail: '合成仓库'}})
        if (key === '/api/tools') return respond(tools)
        if (key === '/api/kanban/settings') return respond({repo})
        if (key === '/api/workbench/session') return respond({token: 'test'})
        if (key === api + '/config') return respond({config: {cli_id: 'codex'}, clis: [{id: 'codex'}]})
        if (key === api + '/sessions') return respond({sessions: []})
        if (key === api + '/pulls') return respond({pulls: [{
          number: 71, title: '合成发布选项 PR', base: {ref: 'main'},
          head: {sha: '7'.repeat(40), ref: 'fix-71'},
        }]})
        if (key === api + '/batches' && route.request().method() === 'POST') {
          batches.push(route.request().postDataJSON())
          return respond({
            batch: {id: 'new-batch', status: 'processing', merge_mode: 'manual', agent_session_id: 'agent-new'},
            agent_session_id: 'agent-new', sessions: [],
          })
        }
        if (key === api + '/batches/new-batch') return respond({
          batch: {id: 'new-batch', status: 'processing', merge_mode: 'manual', agent_session_id: 'agent-new'},
          sessions: [], verification: {has_data: false}, integration: {}, publish: {},
        })
        if (key === api + '/sessions/agent-new') return respond({
          session: {
            id: 'agent-new', repo_root: repo, status: 'awaiting_acceptance', cli_id: 'codex',
            batch: {id: 'new-batch', status: 'processing', merge_mode: 'manual', agent_session_id: 'agent-new'},
          },
          messages: [], events: [], batch_summary: [],
        })
        return respond([])
      })
      await target.goto(origin)
      await target.getByText('冲突合并', {exact: true}).first().click()
      await target.getByText('同步远端开放 PR', {exact: true}).click()
      await target.locator('.ca-pull-row').getByText('#71').waitFor()
      return {target, batches}
    }

    const autoPublish = await setupCreation()
    await autoPublish.target.locator('.ca-pull-select input').first().check()
    await autoPublish.target.locator('label.ca-batch-option', {hasText: '合并后直接发布'})
      .locator('input').check()
    await autoPublish.target.getByText('开始批量处理', {exact: true}).click()
    await autoPublish.target.getByText(/已创建一个批次/).waitFor()
    assert.equal(autoPublish.batches.length, 1)
    assert.equal(autoPublish.batches[0].auto_publish, true)
    assert.equal(autoPublish.batches[0].skip_verification, false)
    assert.equal(autoPublish.batches[0].confirm_skip_verification, false)
    await autoPublish.target.close()

    const skip = await setupCreation()
    await skip.target.locator('.ca-pull-select input').first().check()
    await skip.target.locator('label.ca-batch-option', {hasText: '跳过验证'})
      .locator('input').check()
    assert.equal(await skip.target.locator('label.ca-batch-option', {hasText: '合并后直接发布'})
      .locator('input').isDisabled(), true)
    await skip.target.getByText('开始批量处理', {exact: true}).click()
    const confirm = skip.target.locator('.fp-confirm-dialog')
    await confirm.getByText(/未验证.*不会自动发布/s).waitFor()
    await confirm.getByText('跳过验证并继续', {exact: true}).click()
    await skip.target.getByText(/已创建一个批次/).waitFor()
    assert.equal(skip.batches.length, 1)
    assert.equal(skip.batches[0].auto_publish, false)
    assert.equal(skip.batches[0].skip_verification, true)
    assert.equal(skip.batches[0].confirm_skip_verification, true)
    await skip.target.close()

    assert.deepEqual(creationErrors, [])
    assert.deepEqual(errors, [])
    console.log('远端批次追加、对话时间线与本机试合并验收通过')
  } finally {
    host.stdin.end()
    await browser?.close()
    if (host.exitCode === null && !host.signalCode) await once(host, 'exit')
  }
}
run().catch(error => { console.error(error); process.exitCode = 1 })
