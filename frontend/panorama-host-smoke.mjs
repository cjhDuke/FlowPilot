import assert from 'node:assert/strict'
import {spawn} from 'node:child_process'
import {randomUUID} from 'node:crypto'
import {once} from 'node:events'
import {resolve} from 'node:path'
import {createInterface} from 'node:readline'
import {chromium} from 'playwright-core'

const host=spawn(resolve('.venv/Scripts/python.exe'),['desktop/host.py'],{
  windowsHide:true,stdio:['pipe','pipe','inherit'],
  env:{...process.env,FLOWPILOT_DB:resolve('data/worktrees',randomUUID()+'.sqlite3'),
    FLOWPILOT_GITHUB_AUTO_SYNC:'0',FLOWPILOT_PREVIEW:'0'}
})
const finished=once(host,'exit')
let browser
try {
  const lines=createInterface({input:host.stdout})
  const [url]=await Promise.race([once(lines,'line'),finished.then(()=>{throw Error('服务启动失败')})])
  assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\//)
  browser=await chromium.launch({channel:'msedge',headless:true})
  const page=await browser.newPage({viewport:{width:1440,height:940}})
  page.setDefaultTimeout(10000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',route=>new URL(route.request().url()).origin===new URL(url).origin?route.continue():route.abort())
  await page.goto(url)
  const click=name=>page.getByText(name,{exact:true}).first().click()
  await click('需求分析')
  await click('加载图书馆示例（离线）')
  await page.locator('.pna-detail').waitFor()
  assert.equal(await page.locator('.pnc-node').count(),6)
  assert.match(await page.locator('.pna-relations').innerText(),/依赖本项 · 2/)
  await click('约定')
  assert.match(await page.locator('.pna-api-usage').innerText(),/查询库存/)
  await page.locator('.pna-api-usage button').filter({hasText:'预约借书'}).click()
  assert.match(await page.locator('.pna-origin').innerText(),/GET \/stock/)
  await click('讨论此项')
  assert.match(await page.locator('.pna-focus').innerText(),/预约借书/)
  await click('详情')
  await click('编辑')
  await page.locator('.pna-form input[type=checkbox]:checked').uncheck()
  await click('保存')
  await page.locator('.pna-relations').getByText('需先完成 · 0').waitFor()
  assert.equal(await page.locator('.pna-origin').count(),0)
  await click('撤销')
  await page.locator('.pna-origin').waitFor()
  assert.deepEqual(errors,[])
  console.log('图书馆示例、依赖跳转、聚焦讨论、修改与撤销通过')
} finally {
  host.stdin.end()
  await browser?.close()
  await finished
}
