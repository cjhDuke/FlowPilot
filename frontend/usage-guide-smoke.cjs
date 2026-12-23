const { chromium } = require('playwright-core')
const { spawn, execFileSync } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')

async function run() {
  const root = path.resolve(__dirname, '..')
  const temp = fs.mkdtempSync(path.join(root, '.tmp-guide-smoke-'))
  const bundled = path.join(root, 'runtime', 'python.exe')
  const venv = path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  let python = process.env.FLOWPILOT_PYTHON || [venv, bundled].find(candidate => fs.existsSync(candidate)) || 'python'
  const env = {
    ...process.env,
    FLOWPILOT_PREVIEW: '0',
    FLOWPILOT_DB: path.join(temp, 'test.db'),
    PYTHONDONTWRITEBYTECODE: '1'
  }
  if (process.platform === 'win32' && !process.env.FLOWPILOT_PYTHON && fs.existsSync(venv)) {
    const basePython = execFileSync(venv, ['-c', 'import sys; print(sys._base_executable)'], { encoding: 'utf8' }).trim()
    if (basePython && fs.existsSync(basePython)) {
      python = basePython
      env.PYTHONPATH = [path.join(root, '.venv', 'Lib', 'site-packages'), process.env.PYTHONPATH]
        .filter(Boolean).join(path.delimiter)
    }
  }
  const host = spawn(python, ['desktop/host.py'], {
    cwd: root,
    env,
    stdio: ['pipe', 'pipe', 'pipe']
  })
  const ended = once(host, 'exit')
  host.stderr.pipe(process.stderr)
  let browser
  try {
    const url = await Promise.race([
      once(host.stdout, 'data').then(([buffer]) => buffer.toString().trim()),
      ended.then(() => { throw Error('桌面宿主在启动前退出') })
    ])
    browser = await chromium.launch({ channel: 'msedge', headless: true })
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    page.on('console', message => { if (message.type() === 'error') errors.push(message.text()) })
    await page.goto(url)
    await page.waitForSelector('.main-nav [data-lg-sidebar-row]')

    const guideName = '使用指南'
    const labels = await page.locator('.main-nav [data-lg-sidebar-row]').allInnerTexts()
    assert.ok(labels.some(text => text.trim() === guideName), '主导航应包含使用指南')
    assert.equal(labels.findIndex(text => text.trim() === guideName), labels.length - 1, '使用指南应位于主导航最下方')
    const footerLabels = await page.locator('.main-nav .fp-key').allInnerTexts()
    assert.ok(!footerLabels.some(text => text.trim() === guideName), '旧的侧栏底部使用指南入口应移除')

    await page.locator('.main-nav').getByText(guideName, { exact: true }).click()
    await page.waitForSelector('.fp-guide-page')
    assert.equal(await page.locator('.fp-shell').getAttribute('data-page'), '10')
    assert.equal(await page.locator('.fp-guide-section').count(), 5)
    assert.equal(await page.locator('.fp-guide-shortcuts button').count(), 7)
    assert.equal(await page.locator('.fp-guide-faq-list details').count(), 5)
    assert.match(await page.locator('#usage-guide-title').innerText(), /需求|交付|一条|稳妥/)
    assert.equal(await page.locator('#usage-guide-title').evaluate(element => getComputedStyle(element).whiteSpace), 'normal')
    const heroOverflow = await page.locator('.fp-guide-hero').evaluate(element => {
      const bounds = element.getBoundingClientRect()
      return [...element.children].map(child => {
        const box = child.getBoundingClientRect()
        return { left: bounds.left - box.left, right: box.right - bounds.right }
      })
    })
    assert.ok(heroOverflow.every(box => box.left <= 1 && box.right <= 1),
      '指南首屏内容不应超出容器: ' + JSON.stringify(heroOverflow))
    if (process.env.FLOWPILOT_GUIDE_SHOTS) {
      fs.mkdirSync(process.env.FLOWPILOT_GUIDE_SHOTS, { recursive: true })
      await page.waitForTimeout(250)
      await page.screenshot({ path: path.join(process.env.FLOWPILOT_GUIDE_SHOTS, 'usage-guide-desktop.png') })
    }

    const before = await page.locator('.fp-guide-page').evaluate(element => element.scrollTop)
    await page.locator('.fp-guide-toc').getByRole('button', { name: /04/ }).click()
    await page.waitForTimeout(450)
    assert.ok(await page.locator('.fp-guide-page').evaluate(element => element.scrollTop) > before)

    await page.locator('.fp-guide-shortcuts-end').getByRole('button', { name: /Git/ }).click()
    await page.waitForSelector('.collab-page')
    assert.equal(await page.locator('.fp-shell').getAttribute('data-page'), '8')
    await page.locator('.main-nav').getByText(guideName, { exact: true }).click()
    await page.locator('.fp-guide-hero-actions').getByRole('button', { name: '打开 Git 树' }).click()
    await page.waitForSelector('.collab-page')
    assert.equal(await page.locator('.fp-shell').getAttribute('data-page'), '8')

    await page.locator('.main-nav').getByText(guideName, { exact: true }).click()
    await page.setViewportSize({ width: 390, height: 844 })
    await page.waitForTimeout(250)
    await page.locator('.mobile-pages').getByRole('tab', { name: guideName, exact: true }).click()
    await page.waitForSelector('.fp-guide-page')
    const overflow = await page.locator('.fp-guide-page').evaluate(element => ({
      scrollWidth: element.scrollWidth,
      clientWidth: element.clientWidth
    }))
    assert.ok(overflow.scrollWidth <= overflow.clientWidth + 1, '移动端指南页不应横向溢出: ' + JSON.stringify(overflow))
    if (process.env.FLOWPILOT_GUIDE_SHOTS) {
      await page.waitForTimeout(250)
      await page.screenshot({ path: path.join(process.env.FLOWPILOT_GUIDE_SHOTS, 'usage-guide-mobile.png') })
    }
    assert.deepEqual(errors, [])
    console.log('PASS: 使用指南独立页面、导航入口、快捷跳转与移动端布局')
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
