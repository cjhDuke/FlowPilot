// Offline by design. The fixture host has no credentials and intercepts HTTP calls.
const { chromium } = require('playwright-core')
const { spawn, execFileSync } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const goal = '如何让运行历史按状态筛选，重启后记住每个项目的选择且不改写旧记录？'
const acceptance = '说明现有接口、界面状态、数据边界，区分示例与真实记录，给出修改方案和跨项目回归测试。不推测未提供的实现。'
const files = ['backend/main.py', 'frontend/workbench/app.jsx']
const ranges = ['40,509-513','142-150']
const python = process.env.FLOWPILOT_PYTHON || path.join(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python')
const git = (...args) => execFileSync('git',args,{cwd:root,encoding:'utf8'})
const head = git('rev-parse','HEAD').trim()
const source = files.map(f => git('show',head+':'+f).split(/\r?\n/))
const expected = files.map((f,i) => f+'\n'+(i?[142,143,144,145,146,147,148,149,150]:[40,509,510,511,512,513])
  .map(n => n+': '+source[i][n-1]).join('\n')).join('\n\n')

async function check() {
  const bridge = process.argv.includes('--bridge')
  const temp = fs.mkdtempSync(path.join(root, '.preview-test-'))
  const db = path.join(temp, 'workbench.sqlite3')
  let browser, host, ended
  async function start(script) {
    host = spawn(python, [script], {cwd:root, env:{...process.env,FLOWPILOT_DB:db,FLOWPILOT_PREVIEW:'1'}})
    host.stderr.pipe(process.stderr)
    ended = once(host,'close')
    return Promise.race([once(host.stdout,'data').then(([buf])=>buf.toString().trim()),
      ended.then(()=>{throw Error('Host failed')})])
  }
  try {
    let url = await start('frontend/aliyun-test-host.py')
    browser = await chromium.launch({channel:'msedge'})
    const errors = []
    const previewRequests = []
    let submissions = 0
    const context = await browser.newContext({viewport:{width:1280,height:850}})
    context.setDefaultTimeout(15000)
    context.on('page',p=>p.on('pageerror',e=>errors.push(e.message)))
    await context.route('**/*', route=>{
      const dest = new URL(route.request().url())
      if (dest.origin !== new URL(url).origin || (dest.pathname.endsWith('/attempts') && ++submissions>1)) {
        errors.push(dest.pathname)
        return route.abort()
      }
      if(dest.pathname.endsWith('/tasks/preview')) previewRequests.push(JSON.parse(route.request().postData()))
      return route.continue()
    })
    let page = await context.newPage()
    const button = name => page.getByRole('button',{name})
    async function capture(name) {
      if (!process.argv.includes('--evidence')) return
      const article = page.locator('article')
      const privatePath = article.locator(':scope > p').filter({hasText:root})
      assert.equal(await privatePath.count(),1)
      await article.screenshot({path:path.join(root,'docs/preview/s1',name+'.png'),
        mask:[privatePath],maskColor:'#d8e1ef',animations:'disabled'})
    }
    await page.goto(url)
    await button('本地仓库').click()
    await page.getByLabel('仓库路径').fill(root)
    await button('绑定仓库').click()
    await page.getByText('选择分析文件').waitFor()
    const picker = page.getByRole('combobox', {name:'执行工具'})
    if (bridge) {
      assert.equal(await picker.getAttribute('title'),'本机 Codex + 阿里云')
    } else {
      await picker.click()
      await page.getByRole('option', {name:'阿里云模型',exact:true}).click()
    }
    await page.getByText('选择分析文件').click()
    for (const [i,f] of files.entries()) {
      await page.getByLabel(f,{exact:true}).check()
      await page.getByLabel('行号 '+f,{exact:true}).fill(ranges[i])
    }
    await page.getByLabel('任务目标').fill(goal)
    await page.getByLabel('验收要求').fill(acceptance)
    const preview = page.waitForResponse(r=>r.url().endsWith('/tasks/preview'))
    await button('预览任务与外发内容').click()
    const draft = await (await preview).json()
    assert.equal(draft.ready,true,draft.detail||draft.reason)
    assert.equal(draft.head,head)
    const raw = await page.locator('pre.prompt-raw').innerText()
    assert.equal(raw,draft.prompt)
    const body = JSON.parse(raw)
    assert.equal(body.model,'fixture-model')
    assert.equal(body.messages.length,2)
    assert.equal(body.messages[1].content,goal+'\n'+acceptance+'\n\n'+expected)
    assert.equal(body.max_tokens,1600)
    assert.ok(!raw.includes(root) && !body.tools)
    assert.equal(submissions,0)
    assert.ok(await button('确认并启动').isDisabled())
    await capture('offline-preview')
    await page.getByLabel('我已核对完整原文，并允许外发').check()
    const done = page.waitForResponse(async r=>{
      if(!r.url().endsWith('/tasks/'+draft.id)) return false
      const t = await r.json()
      return ['completed','failed','interrupted'].includes(t.status)
    },{timeout:110000})
    assert.ok(await button('确认并启动').isEnabled())
    await button('确认并启动').click().catch(e=>{done.catch(()=>{});throw e})
    const task = await (await done).json()
    const a = task.attempts[0]
    assert.equal(task.status,'completed',a?.error)
    assert.equal(a.tool,bridge?'codex_aliyun':'aliyun')
    assert.equal(task.attempts.length,1)
    assert.equal(submissions,1)
    await page.getByText(a.report.summary,{exact:true}).waitFor()
    await page.reload()
    await page.getByText(a.report.summary,{exact:true}).waitFor()
    await page.close()
    host.stdin.end()
    await ended
    url = await start('desktop/host.py')
    page = await context.newPage()
    await page.goto(url)
    await button('本地仓库').click()
    await page.getByRole('heading',{name:'历史任务'}).waitFor()
    await page.getByRole('button').filter({hasText:goal}).click()
    await page.getByText(a.report.summary,{exact:true}).waitFor()
    assert.equal(new URL(page.url()).hash,'#wt:'+draft.id)
    assert.equal(await page.locator('pre.prompt-raw').count(),0)
    assert.ok(await page.getByText(/合计 120 tokens/).isVisible())
    await capture('offline-report')
    await page.setViewportSize({width:390,height:844})
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
    await button('重新预览 / 重试').click()
    assert.equal(await page.getByRole('combobox', {name:'执行工具'}).getAttribute('title'),bridge?'本机 Codex + 阿里云':'阿里云模型')
    await page.getByText('选择分析文件').click()
    for (const [i,f] of files.entries())
      assert.equal(await page.getByLabel('行号 '+f,{exact:true}).inputValue(),ranges[i])
    await button('预览任务与外发内容').click()
    await page.locator('pre.prompt-raw').waitFor()
    assert.equal(previewRequests.at(-1).task_id,draft.id,'原范围重试应复用原任务 ID')
    assert.ok(await button('确认并启动').isDisabled())
    assert.equal(submissions,1)
    await page.goBack()
    await button('预览任务与外发内容').waitFor()
    await page.goForward()
    await button('重新预览 / 重试').click()
    await page.getByText('选择分析文件').click()
    await page.getByLabel('行号 '+files[0],{exact:true}).fill('41,510-513')
    await button('预览任务与外发内容').click()
    await page.locator('pre.prompt-raw').waitFor()
    assert.equal('task_id' in previewRequests.at(-1),false,'修改范围后不应提交旧任务 ID')
    const revisedId = new URL(page.url()).hash.slice(4)
    assert.ok(revisedId && revisedId!==draft.id,'修改范围应创建新任务')
    await page.getByLabel('我已核对完整原文，并允许外发').check()
    await page.goBack()
    await button('预览任务与外发内容').waitFor()
    await page.goForward()
    await button('重新预览 / 重试').waitFor()
    assert.equal(await page.locator('pre.prompt-raw').count(),0,'导航后不应保留旧预览确认')
    assert.deepEqual(errors,[])
    console.log(JSON.stringify({model:a.model,usage:a.usage,report:a.report,started:a.started,ended:a.ended}))
    console.log('PASS: preview, one submission, refresh, restart server and reopen via history, mobile')
  } finally {
    await browser?.close()
    if(host){host.stdin.end(); await ended}
    fs.rmSync(temp,{recursive:true,force:true})
  }
}
check().catch(error=>{console.error(error);process.exitCode=1})
