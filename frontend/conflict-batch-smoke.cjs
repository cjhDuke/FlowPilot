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
    assert.deepEqual(errors, [])
    console.log('批次追加与对话时间线验收通过')
  } finally {
    host.stdin.end()
    await browser?.close()
    if (host.exitCode === null && !host.signalCode) await once(host, 'exit')
  }
}
run().catch(error => { console.error(error); process.exitCode = 1 })
