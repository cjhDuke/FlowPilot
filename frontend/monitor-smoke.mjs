import {build} from 'esbuild'
import {chromium} from 'playwright-core'
import assert from 'node:assert/strict'

const bundle = await build({bundle:true,write:false,stdin:{resolveDir:process.cwd(),contents:`
  import React from 'react'
  import {createRoot} from 'react-dom/client'
  import {createCollaborationMap} from './frontend/dist/collaboration-map.js'
  const main = {id:'a',requirement_id:'req',requirement_title:'开发看板',branch:'feature',worktree_path:'D:/dev',
    status:'running',context_packet:{tasks:[{id:'t',title:'测试',instruction:'验证改动',started:1000,finished:4000,
      status:'done',metadata:{file_changes:['a.js']}}]}}
  const conflict = {id:'b',requirement_id:'req',pr_number:13,branch:'fix',base_branch:'main',
    worktree_path:'D:/fix',status:'awaiting_acceptance',events:[{created:2000,title:'开始执行冲突合并'},
      {created:2200,title:'已识别冲突文件',detail:'a.js'},{created:5000,title:'等待人工验收'}]}
  const overview = {projects:[{id:'p',name:'开发项目',root:'d:/DEV/'}],recent_results:[
    {repository_id:'p',item_id:'c',kind:'change',goal:'修复样式',status:'done',started:'2026-01-01T01:00:00Z',ended:'2026-01-01T01:01:00Z'}]}
  const read = async path=>window.empty?{}:path==='/overview'?overview:path.endsWith('/handoff')?{markdown:'变更已验证'}:
    window.onlyCode?{items:[],sessions:[]}:path.startsWith('/main-agents?')?{items:[main]}:
    path.includes('sessions?')?{sessions:[conflict]}:path.endsWith('/a')?main:path.endsWith('/b')?{session:conflict}:{}
  const Monitor = createCollaborationMap(React,{Button:'button'},read)
  createRoot(document.body).render(React.createElement(Monitor,{Choice:({items,onValueChange})=>React.createElement('button',{onClick:()=>onValueChange(items.at(-1).value)},'筛选'),onOpenConflictSession:id=>window.target=id}))
`}})
const browser = await chromium.launch({channel:'msedge',headless:true})
try {
  const page = await browser.newPage()
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.setDefaultTimeout(4000)
  await page.addStyleTag({path:'frontend/dist/collaboration.css'})
  await page.addScriptTag({content:bundle.outputFiles[0].text})
  await page.setViewportSize({width:1095,height:666})
  await page.addStyleTag({content:'body{background:#d5e5fc;--navy:#203351;font-family:Microsoft YaHei;margin:10px 24px 0 280px}'})
  await page.getByRole('button',{name:'放大'}).click()
  await page.getByText('110%').waitFor()
  await page.getByRole('button',{name:'重置画布'}).click()
  await page.getByRole('button',{name:'聚焦画布'}).click()
  await page.getByRole('button',{name:'退出聚焦'}).click()
  if (process.env.CM_PREVIEW) await page.screenshot({path:'data/monitor-live.png'})
  await page.locator('.cm-tree').filter({hasText:'开发看板'}).getByText('代码任务 · 修复样式').click()
  await page.getByText('变更已验证').waitFor()
  assert.equal(await page.locator('.cm-tree').count(),2)
  await page.locator('.cm-span').filter({hasText:'代码任务执行'}).click()
  assert.match(await page.locator('aside').textContent(),/修复样式/)
  await page.locator('.cm-span').filter({hasText:'子 Agent 执行'}).click()
  assert.match(await page.locator('aside').textContent(),/验证改动.*a.js/s)
  await page.locator('.cm-node').filter({hasText:'PR #13'}).click()
  await page.getByText('打开冲突会话').click()
  assert.equal(await page.evaluate(()=>window.target),'b')
  assert.match(await page.locator('aside').textContent(),/冲突文件 · 1/)
  await page.getByText('筛选').click()
  assert.equal(await page.locator('.cm-tree').count(),1)
  assert.match(await page.locator('aside').textContent(),/冲突合并 Agent/)
  await page.addStyleTag({content:'body{margin:8px}'})
  for (const width of [1280,390]) {
    await page.setViewportSize({width,height:800})
    assert.ok(await page.locator('.cm').evaluate(el=>el.scrollWidth<=el.clientWidth))
  }
  await page.evaluate(()=>{ window.onlyCode=true })
  await page.getByText('刷新').click()
  await page.getByText('0 个 Worktree',{exact:false}).waitFor()
  await page.getByText('代码任务 · 修复样式').click()
  await page.getByText('变更已验证').waitFor()
  await page.evaluate(()=>{window.empty=true})
  await page.getByText('刷新').click()
  await page.getByText('暂无协作记录').waitFor()
  assert.equal(await page.locator('.cm-guide button').count(),3)
  assert.equal(await page.locator('.cm-node').count(),0)
  await page.setViewportSize({width:1095,height:666})
  await page.addStyleTag({content:'body{margin:10px 24px 0 280px}'})
  if (process.env.CM_PREVIEW) await page.screenshot({path:'data/monitor-empty.png'})
  assert.deepEqual(errors,[])
  console.log('协作监控浏览器验证通过')
} finally {
  await browser.close()
}
