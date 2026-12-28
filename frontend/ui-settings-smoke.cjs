const { chromium } = require('playwright-core')
const { spawn, execFileSync } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')

function installedEdge() {
  if (process.platform !== 'win32') return ''
  const drive = path.parse(process.env.SystemRoot || process.env.WINDIR || 'C:\\Windows').root
  return [
    path.join(drive, 'Program Files (x86)', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    path.join(drive, 'Program Files', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
  ].find(candidate => candidate && fs.existsSync(candidate)) || ''
}

async function run() {
  const root = path.resolve(__dirname, '..')
  const temp = fs.mkdtempSync(path.join(root, '.tmp-settings-smoke-'))
  const bundled = path.join(root, 'runtime', 'python.exe')
  const venv = path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  let python = process.env.FLOWPILOT_PYTHON || [venv, bundled].find(candidate => fs.existsSync(candidate)) || 'python'
  const env = {
    ...process.env,
    FLOWPILOT_PREVIEW: '0',
    FLOWPILOT_DB: path.join(temp, 'test.db'),
    FLOWPILOT_GITHUB_AUTO_SYNC: '0',
    PYTHONDONTWRITEBYTECODE: '1',
  }
  if (process.platform === 'win32' && !process.env.FLOWPILOT_PYTHON && fs.existsSync(venv)) {
    const basePython = execFileSync(venv, ['-c', 'import sys; print(sys._base_executable)'], { encoding: 'utf8' }).trim()
    if (basePython && fs.existsSync(basePython)) {
      python = basePython
      env.PYTHONPATH = [path.join(root, '.venv', 'Lib', 'site-packages'), process.env.PYTHONPATH]
        .filter(Boolean)
        .join(path.delimiter)
    }
  }
  const host = spawn(python, ['desktop/host.py'], {
    cwd: root,
    env,
    stdio: ['pipe', 'pipe', 'pipe'],
  })
  const ended = once(host, 'exit')
  host.stderr.pipe(process.stderr)
  let browser
  try {
    const url = await new Promise((resolve, reject) => {
      let buffered = ''
      const onData = chunk => {
        buffered += chunk.toString()
        const line = buffered.split(/\r?\n/).find(text => /^https?:\/\//.test(text.trim()))
        if (line) {
          host.stdout.off('data', onData)
          resolve(line.trim())
        }
      }
      host.stdout.on('data', onData)
      ended.then(() => reject(Error('桌面宿主在启动前退出')))
    })
    const edgePath = installedEdge()
    browser = await chromium.launch(edgePath
      ? { executablePath: edgePath, headless: true }
      : { channel: 'msedge', headless: true })
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    page.on('console', message => { if (message.type() === 'error') errors.push(message.text()) })
    page.on('request', request => {
      if (/^https?:/.test(request.url()) && new URL(request.url()).origin !== new URL(url).origin) {
        errors.push('External request')
      }
    })
    page.setDefaultTimeout(8000)
    const shot = async name => {
      if (!process.env.FLOWPILOT_SHOTS) return
      await page.waitForTimeout(350)
      await page.screenshot({ path: path.join(process.env.FLOWPILOT_SHOTS, `${name}.png`) })
    }

    await page.goto(url)
    await page.getByRole('button', { name: '设置', exact: true }).click()
    const panel = page.locator('dialog.model-settings[open]')
    await panel.waitFor()
    await page.waitForTimeout(650)
    assert.match(await panel.locator('.lg-sheet-title').first().innerText(), /设置/)
    assert.equal(await panel.locator('.unified-settings-tabs').count(), 1)
    assert.ok(await panel.getByText('内置模型与密钥', { exact: true }).count() >= 1)
    assert.ok(await panel.getByText('高级设置', { exact: true }).count() >= 1)

    const summary = panel.locator('.model-multi-summary:visible').first()
    assert.match(await summary.innerText(), /deepseek-flash/)
    assert.equal(await panel.locator('.model-multi-list').count(), 0, '模型列表应默认收起')
    await panel.getByRole('button', { name: '管理模型', exact: true }).click()
    const modelRows = panel.locator('.model-multi-list label.model-option')
    await modelRows.first().waitFor()
    assert.ok(await modelRows.count() >= 2)
    await panel.getByRole('button', { name: '收起模型', exact: true }).click()
    assert.equal(await panel.locator('.model-multi-list').count(), 0)

    const syntheticModel = 'synthetic-gateway-model-with-a-very-long-name-for-settings-preview'
    await panel.getByLabel('手动添加模型 ID').fill(syntheticModel)
    await panel.getByRole('button', { name: '＋ 加入列表', exact: true }).click()
    assert.match(await summary.getAttribute('title'), new RegExp(syntheticModel))
    const summaryStyle = await summary.evaluate(element => ({
      textOverflow: getComputedStyle(element).textOverflow,
      whiteSpace: getComputedStyle(element).whiteSpace,
    }))
    assert.equal(summaryStyle.textOverflow, 'ellipsis')
    assert.equal(summaryStyle.whiteSpace, 'nowrap')
    await shot('settings-models')

    await panel.locator('.unified-settings-tabs').getByText('高级设置', { exact: true }).first().click()
    const concurrencyInput = panel.locator('#advanced-max-concurrency:visible').first()
    const subtasksInput = panel.locator('#advanced-max-subtasks:visible').first()
    const unfinishedInput = panel.locator('#advanced-max-unfinished:visible').first()
    await concurrencyInput.waitFor()
    assert.equal(await concurrencyInput.inputValue(), '5')
    assert.equal(await subtasksInput.inputValue(), '4')
    assert.equal(await unfinishedInput.inputValue(), '16')
    await concurrencyInput.fill('7')
    await subtasksInput.fill('6')
    await unfinishedInput.fill('20')
    const schedulerSaved = page.waitForResponse(response =>
      response.url().endsWith('/api/workbench/scheduler/config') && response.request().method() === 'PUT')
    const rulesSaved = page.waitForResponse(response =>
      response.url().endsWith('/api/workbench/main-agent-rules/settings') && response.request().method() === 'PUT')
    await panel.getByRole('button', { name: '保存设置', exact: true }).click()
    const [schedulerResponse, rulesResponse] = await Promise.all([schedulerSaved, rulesSaved])
    assert.equal(schedulerResponse.status(), 200)
    assert.equal(rulesResponse.status(), 200)
    assert.equal(schedulerResponse.request().postDataJSON().max_concurrency, 7)
    assert.equal(rulesResponse.request().postDataJSON().max_unfinished_tasks, 20)
    assert.equal(rulesResponse.request().postDataJSON().max_concurrent_subtasks, 6)
    await panel.locator('.advanced-settings-message:visible').filter({ hasText: '高级设置已保存' }).waitFor()
    await shot('settings-advanced')

    await panel.locator('.advanced-settings-footer:visible').getByRole('button', { name: '关闭', exact: true }).last().click()
    await panel.waitFor({ state: 'detached' })
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await panel.waitFor()
    await page.waitForTimeout(650)
    await panel.locator('.unified-settings-tabs').getByText('高级设置', { exact: true }).first().click()
    await concurrencyInput.waitFor()
    await page.waitForFunction(() => {
      const visible = selector => Array.from(document.querySelectorAll(selector))
        .find(element => element.offsetParent !== null)
      return visible('#advanced-max-concurrency')?.value === '7'
        && visible('#advanced-max-subtasks')?.value === '6'
        && visible('#advanced-max-unfinished')?.value === '20'
    })
    assert.equal(await concurrencyInput.inputValue(), '7')
    assert.equal(await subtasksInput.inputValue(), '6')
    assert.equal(await unfinishedInput.inputValue(), '20')
    await concurrencyInput.fill('5')
    await subtasksInput.fill('4')
    await unfinishedInput.fill('16')
    const restoreScheduler = page.waitForResponse(response =>
      response.url().endsWith('/api/workbench/scheduler/config') && response.request().method() === 'PUT')
    const restoreRules = page.waitForResponse(response =>
      response.url().endsWith('/api/workbench/main-agent-rules/settings') && response.request().method() === 'PUT')
    await panel.getByRole('button', { name: '保存设置', exact: true }).click()
    await Promise.all([restoreScheduler, restoreRules])
    await panel.locator('.advanced-settings-message:visible').filter({ hasText: '高级设置已保存' }).waitFor()
    await panel.getByRole('button', { name: '前往 Agent 规则', exact: true }).last().click()
    await panel.waitFor({ state: 'detached' })
    await page.waitForSelector('.mar-page')
    assert.equal(await page.locator('.fp-shell').getAttribute('data-page'), '7')

    await page.locator('.main-nav [data-lg-sidebar-row]').filter({ hasText: '主 Agent' }).click()
    await page.waitForSelector('.ma-page')
    assert.equal(await page.locator('.ma-concurrency-control').count(), 0, '主 Agent 左栏不应再显示调度并发数')
    assert.equal(await page.locator('.ma-roster').getByText(/调度并发上限|并行数/).count(), 0)
    assert.equal(await page.locator('.ma-roster-more').count(), 1)
    await shot('main-agent-sidebar')

    assert.deepEqual(errors, [])
    console.log('PASS: 设置双分类、模型摘要折叠、高级并发保存与主 Agent 左栏清理')
  } finally {
    await browser?.close()
    if (host.exitCode === null) {
      host.kill('SIGTERM')
      await Promise.race([ended, new Promise(resolve => setTimeout(resolve, 3000))])
    }
    fs.rmSync(temp, { recursive: true, force: true, maxRetries: 12, retryDelay: 200 })
  }
}

run().catch(error => {
  console.error(error)
  process.exitCode = 1
})
