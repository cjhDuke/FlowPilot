// Live local routes, isolated database, no Codex generation or user database.
const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')

async function check() {
  const root = path.resolve(__dirname, '..')
  const temp = fs.mkdtempSync(path.join(root, '.preview-test-'))
  const python = process.env.FLOWPILOT_PYTHON || path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  const host = spawn(python, ['desktop/host.py'], {cwd:root, env:{
    ...process.env, FLOWPILOT_DB:path.join(temp,'test.sqlite3'), FLOWPILOT_PREVIEW:'1'
  }})
  host.stderr.pipe(process.stderr)
  const ended = once(host, 'close')
  let browser
  try {
    const url = await Promise.race([once(host.stdout, 'data').then(([buf]) => buf.toString().trim()),
      ended.then(() => { throw Error('预览启动失败') })])
    browser = await chromium.launch({channel:'msedge'})
    const page = await browser.newPage({viewport:{width:1280,height:850}})
    page.setDefaultTimeout(12000)
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    page.on('response', async r => {
      if (r.status() >= 400) console.error(r.status(), new URL(r.url()).pathname, (await r.text()).slice(0,150))
    })
    await page.route('**/*', route => {
      const dest = new URL(route.request().url())
      if (dest.origin !== new URL(url).origin || dest.pathname.endsWith('/attempts')) {
        errors.push(dest.pathname)
        return route.abort()
      }
      return route.continue()
    })
    const button = name => page.getByRole('button', {name})
    await page.goto(url)
    await button('本地仓库').click()
    if (process.argv.includes('--rpc')) {
      await page.getByText('Codex App Server 接入检测').click()
      await button('检测接入').click()
      await page.getByText(/模拟报告校验通过/).waitFor({timeout:30000})
      await page.getByText(/工具数为 0/).waitFor()
      const raw = page.getByText(/查看过滤前的请求/)
      await raw.click()
      assert.equal(await raw.evaluate(el=>el.parentElement.open), true)
      await raw.click()
      console.log('PASS: Codex App Server local handshake and synthetic report')
    }
    if (process.argv.includes('--wsl')) {
      await page.getByText('离线隔离自检').click()
      await button('运行隔离自检').click()
      await page.getByText(/合成样本通过/).waitFor({timeout:85000})
      console.log('PASS: offline WSL isolation check')
    }
    const tool = page.getByRole('combobox', {name:'执行工具'})
    await tool.scrollIntoViewIfNeeded()
    await tool.press('End')
    const menu = page.getByRole('listbox', {name:'执行工具'})
    await menu.waitFor()
    assert.equal(await menu.evaluate(el=>getComputedStyle(el).position),'fixed')
    assert.equal(await menu.locator('[aria-selected=true]').textContent(),'本机 Codex（仅预览）')
    assert.equal(await menu.locator('[data-highlight=true]').textContent(),'阿里云模型')
    if (process.argv.includes('--evidence')) {
      await menu.evaluate(el=>Promise.all(el.getAnimations().map(a=>a.finished)))
      const box = await tool.boundingBox(), panel = await menu.boundingBox()
      const y = Math.min(box.y,panel.y)
      await page.screenshot({path:path.join(root,'docs/preview/s1/tool-choice.png'),
        clip:{x:box.x-12,y:y-32,width:box.width+24,height:Math.max(box.y+box.height,panel.y+panel.height)-y+48}})
    }
    await tool.press('Escape')
    assert.equal(await tool.getAttribute('aria-expanded'),'false')
    assert.equal(await tool.getAttribute('title'),'本机 Codex（仅预览）')
    await page.getByLabel('仓库路径').fill(root)
    await button('绑定仓库').click()
    const repo = page.getByRole('combobox', {name:'当前仓库'})
    await repo.click()
    await page.getByRole('listbox', {name:'当前仓库'}).waitFor()
    await repo.press('Escape')
    await page.getByText('选择分析文件').click()
    await page.getByLabel('backend/main.py', {exact:true}).check()
    await page.getByLabel('任务目标').fill('分析运行历史筛选')
    await page.getByLabel('验收要求').fill('核对查询和状态字段')
    await button('预览任务与外发内容').click()
    await page.locator('pre.prompt-raw').waitFor()
    const prompt = await page.locator('pre.prompt-raw').textContent()
    assert.ok(prompt.includes('def history(') && !prompt.includes(root))
    assert.ok(await button('确认并启动').isDisabled())
    await page.reload()
    await page.getByRole('heading', {name:'分析运行历史筛选'}).waitFor()
    assert.equal(await page.locator('pre.prompt-raw').count(), 0)
    await page.setViewportSize({width:390,height:844})
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    assert.deepEqual(errors, [])
    console.log('PASS: local HEAD, preview, isolation gate, draft recovery, phone layout')
  } finally {
    await browser?.close()
    host.stdin.end()
    await ended
    fs.rmSync(temp,{recursive:true,force:true})
  }
}
check().catch(error => { console.error(error); process.exitCode = 1 })
