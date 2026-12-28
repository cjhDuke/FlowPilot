const {spawn}=require('node:child_process')
const {chromium}=require('playwright-core')
const path=require('node:path')
const fs=require('node:fs')
const dir=path.resolve('.pytest-tmp','review01',process.argv[2])
fs.mkdirSync(dir,{recursive:true})
const server=spawn('.venv/Scripts/python.exe',['desktop/host.py'],{env:{...process.env,PYTHONIOENCODING:'utf8',USERPROFILE:dir,HOME:dir,FLOWPILOT_DB:path.join(dir,'test.sqlite3'),FLOWPILOT_PREVIEW:'1',FLOWPILOT_GITHUB_AUTO_SYNC:'0'},stdio:['pipe','pipe','inherit']})
const timeout=setTimeout(()=>server.stdin.end(),480000)
server.on('exit',c=>{clearTimeout(timeout);console.log('server closed',c);if(c)process.exitCode=1})
server.stdout.on('data',async chunk=>{
 const url=chunk.toString().match(/http:\/\/127.0.0.1:\d+/)?.[0]
 if(!url)return
 let browser,page
 try{
  browser=await chromium.launch({channel:'msedge',headless:true})
  page=await browser.newPage()
  page.setDefaultTimeout(240000)
  page.on('pageerror',err=>console.log('UI error',err.message))
  page.on('response',r=>{if(r.url().includes('conflict-agents')&&(r.status()>=400 || r.url().endsWith('/accept'))) console.log('http',r.status(),r.url())})
  await page.route('**/*',route=>route.request().url().startsWith(url)?route.continue():route.abort())
  await page.goto(url)
  await page.getByText('冲突合并',{exact:true}).first().click()
  await page.getByRole('button',{name:/批次 · .*30[56]/}).first().click()
  await page.getByText(/已完成 2 个用例/).first().waitFor()
  await page.getByRole('button',{name:'整批验收通过并统一更新远端'}).click()
  await page.getByRole('button',{name:'验收并统一更新远端',exact:true}).click()
  await page.getByText(/单 Agent 冲突批次 · 已完成并统一发布/).waitFor()
  console.log('PASS batch 305 306 + local publish')
 }catch(e){
  console.log(e.message)
  if(page)console.log((await page.locator('body').innerText()).slice(-1400))
  process.exitCode=1
 }finally{if(browser) await browser.close();server.stdin.end()}
})
