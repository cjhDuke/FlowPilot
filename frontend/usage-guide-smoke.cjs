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
    await page.goto(url)
    await page.waitForSelector('.main-nav [data-lg-sidebar-row]')

    const guideName = '使用指南'
    const navLabels = (await page.locator('.main-nav [data-lg-sidebar-row]').allInnerTexts()).map(text => text.trim())
    assert.deepEqual(navLabels, ['Git 树', '需求看板', 'Agent 规则', '主 Agent', '冲突合并', '需求分析'], '桌面主导航应包含冲突合并入口')
    assert.ok(!navLabels.includes(guideName), '使用指南不应再作为主导航项')
    const guideKey = page.locator('.main-nav .fp-guide-key')
    assert.equal(await guideKey.count(), 1, '桌面侧栏底部应有使用指南按钮')
    assert.equal((await guideKey.innerText()).trim(), guideName)
    assert.ok(await guideKey.evaluate(element => element.classList.contains('fp-key')), '使用指南应复用侧栏底部 .fp-key 样式')
    const footerLabels = (await page.locator('.main-nav .fp-key').allInnerTexts()).map(text => text.trim())
    assert.ok(footerLabels.includes(guideName), '使用指南应位于侧栏底部 .fp-key 入口')

    await guideKey.click()
    await page.waitForSelector('.fp-guide-page')
    assert.equal(await page.locator('.fp-shell').getAttribute('data-page'), '10')
    assert.equal(await page.locator('.fp-guide-section').count(), 5)
    assert.equal(await page.locator('.fp-guide-shortcuts button').count(), 9)
    assert.equal(await page.locator('.fp-guide-faq-list details').count(), 5)
    assert.match(await page.locator('#usage-guide-title').innerText(), /需求|交付|一条|稳妥/)
    assert.equal(await page.locator('#usage-guide-title').evaluate(element => getComputedStyle(element).whiteSpace), 'normal')
    assert.equal(await page.locator('.fp-guide-back-top').count(), 0, '不应保留已失效的回到顶部按钮')
    const heroOverflow = await page.locator('.fp-guide-hero').evaluate(element => {
      const bounds = element.getBoundingClientRect()
      return [...element.children].map(child => {
        const box = child.getBoundingClientRect()
        return { left: bounds.left - box.left, right: box.right - bounds.right }
      })
    })
    assert.ok(heroOverflow.every(box => box.left <= 1 && box.right <= 1),
      '指南首屏内容不应超出容器: ' + JSON.stringify(heroOverflow))

    async function assertTocLayout(label) {
      const toc = await page.locator('.fp-guide-toc').evaluate(element => {
        const rect = element.getBoundingClientRect()
        const host = element.closest('.fp-guide-page').getBoundingClientRect()
        return {
          left: rect.left,
          right: rect.right,
          hostLeft: host.left,
          hostRight: host.right,
          viewport: window.innerWidth,
          overflowX: getComputedStyle(element).overflowX
        }
      })
      assert.ok(toc.left >= toc.hostLeft - 1 && toc.right <= toc.hostRight + 1 && toc.right <= toc.viewport + 1,
        `${label}目录不应横向溢出: ` + JSON.stringify(toc))
      assert.ok(['auto', 'scroll'].includes(toc.overflowX), `${label}目录应支持内部横向滚动: ` + toc.overflowX)
      return toc
    }

    await assertTocLayout('桌面')
    if (process.env.FLOWPILOT_GUIDE_SHOTS) {
      fs.mkdirSync(process.env.FLOWPILOT_GUIDE_SHOTS, { recursive: true })
      await page.waitForTimeout(250)
      await page.screenshot({ path: path.join(process.env.FLOWPILOT_GUIDE_SHOTS, 'usage-guide-desktop.png') })
    }

    const before = await page.locator('.fp-guide-page').evaluate(element => element.scrollTop)
    await page.evaluate(() => { delete window.__guideScrollStable })
    await page.locator('.fp-guide-toc').getByRole('button', { name: /验证交付/ }).click()
    await page.waitForFunction(() => {
      const root = document.querySelector('.fp-guide-page')
      if (!root || root.scrollTop <= 0) return false
      const current = root.scrollTop
      const stable = window.__guideScrollStable === current
      window.__guideScrollStable = current
      return stable
    }, null, { timeout: 4000 })
    assert.ok(await page.locator('.fp-guide-page').evaluate(element => element.scrollTop) > before)
    const jumpLayout = await page.evaluate(() => {
      const root = document.querySelector('.fp-guide-page')
      const target = document.querySelector('#usage-deliver')
      const toc = document.querySelector('.fp-guide-toc')
      return {
        targetTop: target.getBoundingClientRect().top,
        tocBottom: toc.getBoundingClientRect().bottom,
        rootTop: root.getBoundingClientRect().top
      }
    })
    assert.ok(jumpLayout.targetTop >= jumpLayout.tocBottom - 1,
      '目录跳转后章节标题不应被吸顶目录遮挡: ' + JSON.stringify(jumpLayout))

    await page.locator('.fp-guide-shortcuts-end').getByRole('button', { name: /Git/ }).click()
    await page.waitForSelector('.collab-page')
    assert.equal(await page.locator('.fp-shell').getAttribute('data-page'), '8')
    await page.locator('.main-nav .fp-guide-key').click()
    await page.waitForSelector('.fp-guide-page')
    await page.locator('.fp-guide-hero-actions').getByRole('button', { name: '打开 Git 树' }).click()
    await page.waitForSelector('.collab-page')
    assert.equal(await page.locator('.fp-shell').getAttribute('data-page'), '8')

    await page.locator('.main-nav .fp-guide-key').click()
    await page.waitForSelector('.fp-guide-page')
    await page.setViewportSize({ width: 390, height: 844 })
    await page.waitForSelector('.mobile-pages [role=tab]')
    await page.waitForTimeout(250)
    const mobileTabs = (await page.locator('.mobile-pages [role=tab]').allInnerTexts()).map(text => text.trim())
    assert.deepEqual(mobileTabs, ['Git 树', '需求看板', 'Agent 规则', '主 Agent', '冲突合并', '需求分析', guideName], '移动端主导航应包含冲突合并并以使用指南结尾')
    assert.equal(mobileTabs.at(-1), guideName, '移动端 TabBar 最后一项应为使用指南')
    assert.equal(mobileTabs.filter(text => text === guideName).length, 1, '移动端 TabBar 只应有一个使用指南标签')

    await page.locator('.mobile-pages [role=tab]').first().click()
    await page.waitForSelector('.collab-page')
    assert.equal(await page.locator('.fp-shell').getAttribute('data-page'), '8')
    await page.locator('.mobile-pages [role=tab]').last().click()
    await page.waitForSelector('.fp-guide-page')
    assert.equal(await page.locator('.fp-shell').getAttribute('data-page'), '10')

    async function assertMobileLayout(width) {
      const overflow = await page.locator('.fp-guide-page').evaluate(element => ({
        scrollWidth: element.scrollWidth,
        clientWidth: element.clientWidth
      }))
      assert.ok(overflow.scrollWidth <= overflow.clientWidth + 1,
        `${width}px 移动端指南页不应横向溢出: ` + JSON.stringify(overflow))
      await assertTocLayout(`${width}px 移动端`)
    }

    await assertMobileLayout(390)
    if (process.env.FLOWPILOT_GUIDE_SHOTS) {
      await page.waitForTimeout(250)
      await page.screenshot({ path: path.join(process.env.FLOWPILOT_GUIDE_SHOTS, 'usage-guide-mobile.png') })
    }
    await page.setViewportSize({ width: 360, height: 800 })
    await page.waitForTimeout(250)
    await assertMobileLayout(360)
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
