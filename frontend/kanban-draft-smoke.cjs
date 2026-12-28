const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const root = path.resolve(__dirname, '..')
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'flowpilot-kanban-draft-'))
  const database = path.join(temp, 'test.sqlite3')
  const bundled = path.join(root, 'runtime', 'python.exe')
  const venv = path.join(
    root,
    '.venv',
    process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
  )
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
    const saved = await fetch(origin + '/api/kanban/settings', {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        repo: root,
        source: 'local',
        github_remote: 'upstream',
        init_git: false,
      }),
    })
    assert.equal(saved.status, 200, await saved.text())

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

    async function openBoard() {
      await page.locator('.main-nav').getByText('需求看板', { exact: true }).click()
      await page.getByRole('heading', { name: '需求看板' }).waitFor()
    }

    async function openCreate() {
      await page.getByRole('button', { name: '新建需求', exact: true }).click()
      const dialog = page.locator('dialog[open]').filter({ hasText: '新建需求' }).first()
      await dialog.waitFor()
      const modal = dialog.locator('.lg-modal-card:not(.fp-reveal-copy)').first()
      await modal.waitFor()
      return modal
    }

    async function closeCreate(modal) {
      await modal.locator('.lg-sheet-close').click()
      await page.locator('dialog[open]').filter({ hasText: '新建需求' })
        .waitFor({ state: 'detached' })
    }

    await page.goto(url)
    await page.waitForSelector('.fp-shell')
    await openBoard()

    const title = '验收：需求草稿关闭后继续写'
    const detail = '第一段合成说明。\n补充验收边界和实现提示。'
    const assignee = 'Codex'
    const tags = 'UI，草稿'
    let modal = await openCreate()
    await modal.getByRole('textbox', { name: '需求标题' }).fill(title)
    await modal.getByRole('textbox', { name: '说明' }).fill(detail)
    await modal.getByRole('textbox', { name: '负责人' }).fill(assignee)
    await modal.getByRole('textbox', { name: '需求标签' }).fill(tags)
    assert.equal(await modal.getByText('文字字段会自动保存在当前浏览器').count(), 0)
    assert.equal(await modal.getByText('点击“保存”后立即转入后台').count(), 0)
    await closeCreate(modal)
    await page.waitForTimeout(80)
    assert.equal(await page.locator('.kanban-notice')
      .filter({ hasText: '新建需求草稿已保存在本机' }).count(), 0)

    modal = await openCreate()
    await modal.getByText('已恢复本地草稿', { exact: true }).waitFor()
    assert.equal(await modal.getByRole('textbox', { name: '需求标题' }).inputValue(), title)
    assert.equal(await modal.getByRole('textbox', { name: '说明' }).inputValue(), detail)
    assert.equal(await modal.getByRole('textbox', { name: '负责人' }).inputValue(), assignee)
    assert.equal(await modal.getByRole('textbox', { name: '需求标签' }).inputValue(), tags)
    await closeCreate(modal)

    await page.reload()
    await page.waitForSelector('.fp-shell')
    await openBoard()
    modal = await openCreate()
    await modal.getByText('已恢复本地草稿', { exact: true }).waitFor()
    assert.equal(await modal.getByRole('textbox', { name: '需求标题' }).inputValue(), title)
    await modal.getByRole('button', { name: '丢弃草稿', exact: true }).click()
    assert.equal(await modal.getByRole('textbox', { name: '需求标题' }).inputValue(), '')
    assert.equal(await modal.getByRole('textbox', { name: '说明' }).inputValue(), '')
    assert.equal(await modal.getByText('已恢复本地草稿', { exact: true }).count(), 0)
    await closeCreate(modal)
    modal = await openCreate()
    assert.equal(await modal.getByRole('textbox', { name: '需求标题' }).inputValue(), '')
    assert.equal(await modal.getByText('已恢复本地草稿', { exact: true }).count(), 0)

    const submittedTitle = '验收：草稿提交成功后清除'
    await modal.getByRole('textbox', { name: '需求标题' }).fill(submittedTitle)
    await modal.getByRole('textbox', { name: '说明' }).fill('提交前关闭一次，再从草稿继续。')
    await closeCreate(modal)
    modal = await openCreate()
    await modal.getByText('已恢复本地草稿', { exact: true }).waitFor()
    assert.equal(await modal.getByRole('textbox', { name: '需求标题' }).inputValue(), submittedTitle)
    await modal.getByRole('button', { name: '保存', exact: true }).first().click()
    await page.locator('dialog[open]').filter({ hasText: '新建需求' })
      .waitFor({ state: 'detached' })
    await page.locator('.fp-claim-notices .fp-agent-notice.success')
      .filter({ hasText: `已创建「${submittedTitle}」。` }).waitFor()
    await page.getByText(submittedTitle, { exact: true }).first().waitFor()

    modal = await openCreate()
    assert.equal(await modal.getByRole('textbox', { name: '需求标题' }).inputValue(), '')
    assert.equal(await modal.getByText('已恢复本地草稿', { exact: true }).count(), 0)
    await closeCreate(modal)

    const failedTitle = '验收：后台创建失败保留草稿'
    const failedDetail = '后台创建失败后，仍应从本机草稿恢复。'
    const failedAssignee = 'Codex'
    const failedTags = '草稿，失败恢复'
    let failNextCreate = true
    const createRoutePattern = /\/api\/(?:workbench\/)?kanban(?:\?|$)/
    const failCreateRoute = async route => {
      if (route.request().method() !== 'POST' || !failNextCreate) {
        await route.continue()
        return
      }
      failNextCreate = false
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: '合成后台创建失败' }),
      })
    }
    await page.route(createRoutePattern, failCreateRoute)

    modal = await openCreate()
    await modal.getByRole('textbox', { name: '需求标题' }).fill(failedTitle)
    await modal.getByRole('textbox', { name: '说明' }).fill(failedDetail)
    await modal.getByRole('textbox', { name: '负责人' }).fill(failedAssignee)
    await modal.getByRole('textbox', { name: '需求标签' }).fill(failedTags)
    await modal.getByRole('button', { name: '保存', exact: true }).first().click()
    await page.locator('dialog[open]').filter({ hasText: '新建需求' })
      .waitFor({ state: 'detached' })
    await page.locator('.fp-claim-notices .fp-agent-notice.error')
      .filter({ hasText: `创建「${failedTitle}」失败：合成后台创建失败` })
      .waitFor()
    assert.equal(failNextCreate, false)

    modal = await openCreate()
    await modal.getByText('已恢复本地草稿', { exact: true }).waitFor()
    assert.equal(await modal.getByRole('textbox', { name: '需求标题' }).inputValue(), failedTitle)
    assert.equal(await modal.getByRole('textbox', { name: '说明' }).inputValue(), failedDetail)
    assert.equal(await modal.getByRole('textbox', { name: '负责人' }).inputValue(), failedAssignee)
    assert.equal(await modal.getByRole('textbox', { name: '需求标签' }).inputValue(), failedTags)
    await modal.getByRole('button', { name: '丢弃草稿', exact: true }).click()
    assert.equal(await modal.getByRole('textbox', { name: '需求标题' }).inputValue(), '')
    assert.equal(await modal.getByRole('textbox', { name: '说明' }).inputValue(), '')
    assert.equal(await modal.getByText('已恢复本地草稿', { exact: true }).count(), 0)
    await closeCreate(modal)
    await page.unroute(createRoutePattern, failCreateRoute)

    const isolatedTitle = '验收：编辑已有需求不覆盖新草稿'
    const isolatedDetail = '打开已有需求取消编辑后，新建草稿应完整保留。'
    const isolatedAssignee = 'Codex'
    const isolatedTags = '隔离，草稿'
    modal = await openCreate()
    await modal.getByRole('textbox', { name: '需求标题' }).fill(isolatedTitle)
    await modal.getByRole('textbox', { name: '说明' }).fill(isolatedDetail)
    await modal.getByRole('textbox', { name: '负责人' }).fill(isolatedAssignee)
    await modal.getByRole('textbox', { name: '需求标签' }).fill(isolatedTags)
    await closeCreate(modal)
    await page.waitForTimeout(80)
    assert.equal(await page.locator('.kanban-notice')
      .filter({ hasText: '新建需求草稿已保存在本机' }).count(), 0)

    await page.getByRole('button', { name: `编辑需求 ${submittedTitle}`, exact: true }).click()
    const editDialog = page.locator('dialog[open]').filter({ hasText: '编辑需求' }).first()
    await editDialog.waitFor()
    const editModal = editDialog.locator('.lg-modal-card:not(.fp-reveal-copy)').first()
    await editModal.waitFor()
    assert.equal(await editModal.getByRole('textbox', { name: '需求标题' }).inputValue(), submittedTitle)
    await editModal.getByRole('textbox', { name: '需求标题' }).fill(submittedTitle + '（取消修改）')
    await editModal.getByRole('textbox', { name: '说明' }).fill('取消的已有需求修改，不应写入新建草稿。')
    await editModal.getByRole('button', { name: '取消', exact: true }).click()
    await editDialog.waitFor({ state: 'detached' })

    modal = await openCreate()
    await modal.getByText('已恢复本地草稿', { exact: true }).waitFor()
    assert.equal(await modal.getByRole('textbox', { name: '需求标题' }).inputValue(), isolatedTitle)
    assert.equal(await modal.getByRole('textbox', { name: '说明' }).inputValue(), isolatedDetail)
    assert.equal(await modal.getByRole('textbox', { name: '负责人' }).inputValue(), isolatedAssignee)
    assert.equal(await modal.getByRole('textbox', { name: '需求标签' }).inputValue(), isolatedTags)
    await modal.getByRole('button', { name: '丢弃草稿', exact: true }).click()
    assert.equal(await modal.getByRole('textbox', { name: '需求标题' }).inputValue(), '')
    assert.equal(await modal.getByRole('textbox', { name: '说明' }).inputValue(), '')
    assert.equal(await modal.getByText('已恢复本地草稿', { exact: true }).count(), 0)
    await closeCreate(modal)

    assert.deepEqual(errors, [])
    console.log('新建需求本地草稿验收通过')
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
