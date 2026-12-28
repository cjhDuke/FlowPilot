const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const root = path.resolve(__dirname, '..')
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'flowpilot-kanban-edit-'))
  const database = path.join(temp, 'test.sqlite3')
  const venv = path.join(
    root,
    '.venv',
    process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
  )
  const bundled = path.join(root, 'runtime', 'python.exe')
  const python = process.env.FLOWPILOT_PYTHON
    || [venv, bundled].find(candidate => fs.existsSync(candidate))
    || 'python'
  const server = spawn(python, [path.join(root, 'desktop', 'host.py')], {
    cwd: root,
    env: {
      ...process.env,
      FLOWPILOT_DB: database,
      FLOWPILOT_PREVIEW: '0',
      FLOWPILOT_GITHUB_AUTO_SYNC: '0',
      PYTHONDONTWRITEBYTECODE: '1',
    },
    stdio: ['pipe', 'pipe', 'pipe'],
  })
  server.stderr.pipe(process.stderr)
  const exited = once(server, 'close')
  let browser
  try {
    const url = await Promise.race([
      once(server.stdout, 'data').then(([buffer]) => buffer.toString().trim()),
      exited.then(() => { throw new Error('FlowPilot host exited before startup') }),
    ])
    const origin = new URL(url).origin
    const settings = await fetch(origin + '/api/kanban/settings', {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ repo: root, source: 'local', init_git: false }),
    })
    if (settings.status !== 200) {
      throw new Error('Could not bind the isolated board repo: ' + await settings.text())
    }

    async function createCard(title) {
      const response = await fetch(origin + '/api/kanban', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          title,
          detail: '合成验收需求：只用于验证编辑保存后台链路。',
          status: 'backlog',
          priority: 'medium',
          project_repo: root,
        }),
      })
      if (response.status !== 201) {
        throw new Error('Could not create the isolated card: ' + await response.text())
      }
      return response.json()
    }

    const successTitle = '验收：编辑后后台保存'
    const successCard = await createCard(successTitle)
    const failureTitle = '验收：保存失败保留原值'
    const failureCard = await createCard(failureTitle)
    const updatedTitle = '验收：已保存到看板'
    const failedEditTitle = '验收：失败后不应更新'

    browser = await chromium.launch({ channel: 'msedge', headless: true })
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
    page.setDefaultTimeout(12000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    page.on('request', request => {
      if (/^https?:/.test(request.url()) && new URL(request.url()).origin !== origin) {
        errors.push('Unexpected external request: ' + request.url())
      }
    })
    await page.route('**/api/kanban/*', async route => {
      const request = route.request()
      const pathname = new URL(request.url()).pathname
      if (request.method() === 'PATCH' && pathname === `/api/kanban/${successCard.id}`) {
        const response = await route.fetch()
        await new Promise(resolve => setTimeout(resolve, 2500))
        await route.fulfill({ response })
        return
      }
      if (request.method() === 'PATCH' && pathname === `/api/kanban/${failureCard.id}`) {
        await new Promise(resolve => setTimeout(resolve, 700))
        await route.fulfill({
          status: 422,
          contentType: 'application/json',
          body: JSON.stringify({ detail: '模拟保存失败：远端不可用' }),
        })
        return
      }
      await route.continue()
    })

    await page.goto(url)
    await page.waitForSelector('.fp-shell')
    await page.locator('.main-nav').getByText('需求看板', { exact: true }).click()
    await page.getByRole('heading', { name: '需求看板' }).waitFor()
    await page.getByText(successTitle, { exact: true }).first().waitFor()

    await page.getByRole('button', { name: `编辑需求 ${successTitle}` }).first().click()
    const editor = page.locator('dialog[open]').filter({ hasText: '编辑需求' })
    await editor.waitFor()
    await editor.getByRole('textbox', { name: '需求标题' }).fill(updatedTitle)
    await editor.getByRole('button', { name: '保存', exact: true }).last().click()
    await page.locator('dialog[open]').waitFor({ state: 'detached' })

    const busy = page.locator('.fp-claim-notices .fp-agent-notice.busy')
      .filter({ hasText: `正在保存「${updatedTitle}」` })
    await busy.waitFor()
    const box = await busy.boundingBox()
    assert.ok(box && box.x > 900 && box.y > 650,
      `保存提示未固定在右下角：${JSON.stringify(box)}`)
    assert.match(await busy.innerText(), /已用时 \d+ 秒/)
    assert.match(await busy.innerText(), /正在准备保存需求|正在同步 GitHub Issue|正在保存到本地看板/)

    await busy.locator('.fp-agent-notice-main').click()
    const progressDialog = page.locator('dialog[open]').filter({ hasText: '正在保存需求' })
    await progressDialog.waitFor()
    assert.match(await progressDialog.innerText(), /正在保存「/)
    assert.match(await progressDialog.innerText(), /关闭不会中止任务/)
    await progressDialog.getByRole('button', { name: '关闭', exact: true }).last().click()
    await progressDialog.waitFor({ state: 'detached' })

    await page.locator('.main-nav').getByText('Git 树', { exact: true }).click()
    await busy.waitFor()
    await page.locator('.fp-claim-notices .fp-agent-notice.success')
      .filter({ hasText: `已保存「${updatedTitle}」。` }).waitFor({ timeout: 12000 })

    await page.locator('.main-nav').getByText('需求看板', { exact: true }).click()
    await page.getByRole('heading', { name: '需求看板' }).waitFor()
    await page.getByText(updatedTitle, { exact: true }).first().waitFor()
    assert.equal(await page.getByText(successTitle, { exact: true }).count(), 0)

    await page.getByRole('button', { name: `编辑需求 ${failureTitle}` }).first().click()
    const failureEditor = page.locator('dialog[open]').filter({ hasText: '编辑需求' })
    await failureEditor.waitFor()
    await failureEditor.getByRole('textbox', { name: '需求标题' }).fill(failedEditTitle)
    await failureEditor.getByRole('button', { name: '保存', exact: true }).last().click()
    await page.locator('dialog[open]').waitFor({ state: 'detached' })
    await page.locator('.fp-claim-notices .fp-agent-notice.error')
      .filter({ hasText: `保存「${failedEditTitle}」失败：模拟保存失败：远端不可用` })
      .waitFor({ timeout: 10000 })
    await page.getByText(failureTitle, { exact: true }).first().waitFor()
    assert.equal(await page.getByText(failedEditTitle, { exact: true }).count(), 0)

    assert.deepEqual(errors, [])
    console.log('需求编辑保存后台链路验收通过')
  } finally {
    if (browser) await browser.close().catch(() => {})
    server.stdin.end()
    if (server.exitCode === null) server.kill()
    await Promise.race([
      exited,
      new Promise(resolve => setTimeout(resolve, 3000)),
    ])
  }
}

main().catch(error => {
  console.error(error)
  process.exitCode = 1
})
