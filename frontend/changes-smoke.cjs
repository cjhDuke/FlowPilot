// Offline Edge exercise with a throwaway Git repository and SQLite database.
const {chromium} = require('playwright-core')
const {spawn, execFileSync} = require('node:child_process')
const {once} = require('node:events')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const root = path.resolve(__dirname, '..')
const python = process.env.FLOWPILOT_PYTHON || path.join(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python')

async function check() {
  const agent = process.argv.includes('--agent')
  const tmp = fs.mkdtempSync(path.join(root,'.preview-test-'))
  const repo = path.join(tmp,'sample')
  fs.mkdirSync(repo)
  const git = (...args) => execFileSync('git',['-c','core.hooksPath='+path.join(tmp,'empty'),...args],
    {cwd:repo,encoding:'utf8',env:{...process.env,GIT_CONFIG_NOSYSTEM:'1',GIT_CONFIG_GLOBAL:path.join(tmp,'empty')}})
  let browser, host, ended
  try {
    git('init','-q','-b','main')
    const source = path.join(repo,'history.js')
    fs.writeFileSync(source,'export const visible = rows => rows\n')
    git('add','history.js')
    git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','initial')
    fs.writeFileSync(source,'local edit')
    host = spawn(python,[agent?'frontend/aliyun-test-host.py':'desktop/host.py'],{cwd:root,env:{...process.env,FLOWPILOT_DB:path.join(tmp,'test.sqlite'),
      FLOWPILOT_PREVIEW:'1',FLOWPILOT_CHANGES:'1'}})
    ended = once(host,'close')
    host.stderr.pipe(process.stderr)
    const url = await Promise.race([once(host.stdout,'data').then(([buf])=>buf.toString().trim()),
      ended.then(()=>{throw Error('Host failed')})])
    browser = await chromium.launch({channel:'msedge'})
    const page = await browser.newPage({viewport:{width:1280,height:900}})
    const errors = []
    page.on('pageerror', e=>errors.push(e.message))
    await page.route('**/*', route=>{
      const dst = new URL(route.request().url())
      if(dst.origin!==new URL(url).origin || /\/tasks\/.*\/attempts$/.test(dst.pathname)){
        errors.push(dst.pathname)
        return route.abort()
      }
      return route.continue()
    })
    await page.goto(url)
    await page.getByRole('button',{name:'本地仓库'}).click()
    await page.getByLabel('仓库路径').fill(repo)
    await page.getByRole('button',{name:'绑定仓库'}).click()
    const panel = page.locator('.fp-changes')
    const click = name=>panel.getByRole('button',{name}).click()
    await click(/修改任务/)
    const goal = '按状态筛选运行历史'
    const content = 'export const visible = (rows, status) =>\n  rows.filter(row => !status || row.status === status)\n'
    if(agent){
      await panel.getByRole('combobox',{name:'执行者'}).click()
      await page.getByRole('option',{name:'阿里云代码修改 Agent'}).click()
    }
    const fields = agent ? [['相对路径','history.js'],['起始行号','1'],['结束行号','1']]
      : [['路径','history.js'],['完整新文本',content]]
    for(const [name,value] of [['任务目标',goal],['验收要求','不传状态时显示全部记录'],['目标本地分支','codex/demo'],
      ...fields]) await panel.getByLabel(name,{exact:true}).fill(value)
    await click('预览任务')
    if(agent){
      const launch=panel.getByRole('button',{name:'启动阿里云 Agent'})
      await launch.waitFor()
      assert.ok(await launch.isDisabled())
      assert.match(await panel.locator('.fp-agent-draft').innerText(),/history.js\s+1: export const visible/)
      await panel.getByRole('checkbox').check()
      await launch.click()
    }else await click('启动离线样本')
    const review = panel.locator('.fp-change-task')
    await review.locator('.fp-patch').first().waitFor({timeout:45000})
    assert.match(await review.locator('.fp-patch').first().textContent(),/\+  rows\.filter/)
    if(!agent && process.argv.includes('--evidence')){
      const dir = path.join(root,'docs/preview/s2')
      fs.mkdirSync(dir,{recursive:true})
      await review.screenshot({path:path.join(dir,'review.png'),mask:[review.locator('.fp-location')],maskColor:'#dfe8f6'})
    }
    await page.setViewportSize({width:390,height:844})
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'narrow screen overflow')
    await click('接受成果')
    assert.equal(git('branch','--list','codex/demo'),'')
    await click(/再次确认.*接受/)
    await review.locator('.status').filter({hasText:'已接受'}).waitFor()
    assert.equal(git('show','codex/demo:history.js'),content)
    assert.equal(fs.readFileSync(source,'utf8'),'local edit')
    assert.equal(git('worktree','list','--porcelain').match(/^worktree /gm).length,1)
    await click(/稍后处理/)
    await click(new RegExp(goal))
    await review.locator('.fp-patch').first().waitFor()
    assert.deepEqual(errors,[])
    console.log('PASS: preview, review, phone layout, two-step local delivery, dirty tree, history')
  } finally {
    await browser?.close()
    if(host){ host.stdin.end(); await ended }
    if(git('worktree','list','--porcelain').match(/^worktree /gm)?.length===1)
      fs.rmSync(tmp,{recursive:true,force:true})
    else console.error('Retained test fixture with pending worktree:',tmp)
  }
}
check().catch(e=>{console.error(e);process.exitCode=1})
