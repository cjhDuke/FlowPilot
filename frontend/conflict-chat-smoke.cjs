const assert = require('node:assert/strict')
const {stat} = require('node:fs/promises')
const path = require('node:path')
const {chromium} = require('playwright-core')

async function check() {
  const browser = await chromium.launch({channel: 'msedge', headless: true})
  try {
    const page = await browser.newPage({viewport: {width: 1280, height: 900}})
    page.setDefaultTimeout(7000)
    const errors = []
    page.on('pageerror', error => {
      errors.push(error.message)
      console.error(error.message)
    })
    page.on('console', message => {
      if (message.type() === 'error') console.error(message.text())
    })
    const origin = 'https://flowpilot.test'
    const dist = path.join(__dirname, 'dist')
    const endpoint = '/api/workbench/conflict-agents'
    const session = {
      id: 'conflict-57', pr_number: 57, pr_title: '冲突回归', pr_state: 'open',
      pr_url: origin + '/pull/57', branch: 'feat/demo', status: 'ready', cli_id: 'codex',
    }
    const messages = []
    const events = []
    const tools = Object.fromEntries(
      'read section join report extract prioritize aggregate summarize identify risk acceptance review'
        .split(' ').map(key => [key, {label: key, params: [], inputs: [0, 1], output: 'text'}]),
    )
    let submissions = 0
    let accepts = 0
    const routes = {
      '/api/tools': () => tools,
      '/api/workbench/session': () => ({token: 'test'}),
      [endpoint + '/config']: () => ({
        config: {cli_id: 'codex'},
        clis: [{id: 'codex', name: 'Codex'}],
        providers: [{id: 'official', name: '官方', mode: 'official'}],
      }),
      [endpoint + '/sessions']: () => ({sessions: [session]}),
      [endpoint + '/pulls']: () => ({pulls: []}),
      [endpoint + '/sessions/conflict-57']: () => ({session, messages, events}),
      [endpoint + '/sessions/conflict-57/run']: request => {
        assert.equal(request.postDataJSON().instruction, '先跑冲突回归')
        submissions++
        session.status = 'running'
        messages.push({id: 'message-1', role: 'user', content: '先跑冲突回归'})
        events.push({id: 'event-1', kind: 'command', title: '正在运行回归', detail: 'pytest -q'})
        return {status: 'queued', events}
      },
      [endpoint + '/sessions/conflict-57/accept']: () => {
        accepts++
        session.status = 'completed'
        session.pr_state = 'merged'
        return {session, messages, events, merge: {number: 57}}
      },
    }
    const types = {
      '.html': 'text/html; charset=utf-8',
      '.js': 'text/javascript; charset=utf-8',
      '.css': 'text/css; charset=utf-8',
    }
    await page.route('**/*', async route => {
      const url = new URL(route.request().url())
      if (url.origin !== origin) return route.abort()
      const handler = routes[url.pathname]
      if (handler) return route.fulfill({json: handler(route.request())})
      if (url.pathname.startsWith('/api/')) return route.fulfill({json: []})
      const file = path.join(dist, url.pathname === '/' ? 'index.html' : url.pathname.slice(1))
      if (!(await stat(file).catch(() => null))?.isFile()) return route.fulfill({status: 404})
      return route.fulfill({path: file, contentType: types[path.extname(file)]})
    })

    await page.goto(origin)
    try {
      await page.getByText('冲突合并 Agent', {exact: true}).first().click()
    } catch (error) {
      console.error('页面内容', await page.locator('body').innerText())
      throw error
    }
    await page.getByRole('button', {name: /PR #57 · 冲突回归/}).click()
    const composer = page.getByRole('textbox', {name: '给冲突合并 Agent 补充说明'})
    await composer.fill('先跑冲突回归')
    await composer.press('Control+Enter')
    await page.getByText('先跑冲突回归', {exact: true}).waitFor()
    await page.getByText(/Codex.*正在运行回归/i).waitFor()
    await page.getByText('执行过程 · 1 条记录', {exact: true}).click()
    await page.getByText(/正在运行回归$/).filter({hasText: '命令'}).click()
    await page.getByText('pytest -q', {exact: true}).waitFor()
    assert.equal(submissions, 1)

    await page.getByText('首页', {exact: true}).first().click()
    await page.getByRole('heading', {name: '冲突合并 Agent'}).waitFor({state: 'detached'})
    session.status = 'awaiting_acceptance'
    messages.push({id: 'message-2', role: 'assistant', content: '已解决冲突，回归通过'})
    assert.equal(accepts, 0)
    const notice = page.getByRole('button', {name: 'PR #57 待验收 · 查看结果'})
    await notice.click()
    await page.getByText('已解决冲突，回归通过', {exact: true}).waitFor()
    assert.equal(await page.getByRole('link', {name: '查看 PR #57'}).getAttribute('href'), session.pr_url)
    page.once('dialog', dialog => dialog.accept())
    await page.getByRole('button', {name: '验收通过并合并 PR'}).click()
    await notice.waitFor({state: 'detached'})
    await page.getByText('PR 已合并。', {exact: true}).waitFor()
    assert.equal(accepts, 1)
    assert.deepEqual(errors, [])
    console.log('冲突处理对话、后台提醒和人工验收通过')
  } finally {
    await browser.close()
  }
}

check().catch(error => { console.error(error); process.exitCode = 1 })
