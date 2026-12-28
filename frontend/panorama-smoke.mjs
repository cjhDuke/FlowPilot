import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {build} from 'esbuild'
import {chromium} from 'playwright-core'

// 在内存中加载真实组件和 Glisse，隔离模型调用和看板写入。
const bundle = await build({
  stdin: {resolveDir: import.meta.dirname, contents: `
    import React from 'react'
    import * as runtime from 'react/jsx-runtime'
    import * as dom from 'react-dom'
    import {createRoot} from 'react-dom/client'
    import {createGlisse} from './dist/vendor/glisse.js'
    import {createControls} from './dist/controls.js'
    import {createPanorama} from './dist/panorama.js'
    const glass = createGlisse(React, runtime, dom)
    const plan = {repo:'测试项目', source:'local', revision:0, undo:null, history:[],
      nodes:[], messages:[], impacted:[], changed:[], removed:[], cards:{}, links:{},
      agreement:{standards:'',interfaces:[]}, planning:{}}
    const versions = new Map([[0, structuredClone(plan)]])
    const requests = []
    let failAgreementOnce = false
    let saveDelay = 0
    let historyDelays = {}
    window.confirmed = []
    window.agreementPosts = 0
    window.agreementOptions = options => {
      failAgreementOnce = !!options.failOnce
      saveDelay = options.saveDelay || 0
    }
    window.historyOptions = options => { historyDelays = options || {} }
    window.testState = () => ({
      revision:plan.revision,
      agreementPosts:window.agreementPosts,
      chatPosts:requests.filter(item=>item.action==='chat').length,
    })
    const request = async (url, method, body) => {
      if (url.includes('?')) {
        const revision = Number(new URL(url,'https://flowpilot.test').searchParams.get('revision'))
        const delay = historyDelays[revision] || 0
        if (delay) await new Promise(resolve=>setTimeout(resolve,delay))
        return structuredClone(versions.get(revision) || plan)
      }
      if (!body) return structuredClone(plan)
      requests.push(structuredClone(body))
      if (body.action === 'agreement') {
        window.agreementPosts++
        if (saveDelay) await new Promise(resolve=>setTimeout(resolve,saveDelay))
        if (failAgreementOnce) {
          failAgreementOnce = false
          throw Error('看板项目或版本已变化，请刷新后重试')
        }
      }
      const previous = plan.revision
      if (body.action === 'edit') {
        plan.nodes = body.nodes
        plan.changed = []
      }
      if (body.action === 'chat') {
        window.chatFocus = body.focus
        plan.messages = [...plan.messages,{role:'user',content:body.text}]
        plan.nodes.push({id:'reserve',kind:'requirement',parentId:plan.nodes[0].id,title:'预约借书',dependsOn:[body.focus],status:'pending',priority:'medium'})
        plan.changed = ['reserve']
      }
      const req = plan.nodes.find(n=>n.kind==='requirement')
      if (req) {
        req.technical = {foundation:true,baseline:'abcdef123456',files:['stock.py'],risks:[],
          shared:['Stock.count'],interfaces:[{name:'stock',mode:'扩展',source:'stock.py',contract:'返回库存数量'}]}
        plan.planning = {[req.id]:{wave:1,parallel:[],conflicts:{}}}
      }
      if (body.action === 'confirm') {
        window.confirmed = body.ids
        plan.nodes = plan.nodes.map(n=>body.ids.includes(n.id)?{...n,status:'confirmed'}:n)
        plan.changed = body.ids
      }
      if (body.action === 'sync') {
        const confirmedIds = plan.nodes.filter(n=>n.kind==='requirement'&&n.status==='confirmed').map(n=>n.id)
        plan.links = Object.fromEntries(confirmedIds.map(id=>[id,'card-'+id]))
        plan.changed = confirmedIds
      }
      if (body.action === 'agreement') {
        plan.agreement = structuredClone(body.agreement)
        const changed = []
        const impacted = new Set(plan.impacted)
        plan.nodes = plan.nodes.map(n=>{
          if (n.kind !== 'requirement') return n
          if (n.status === 'confirmed') {
            changed.push(n.id)
            impacted.add(n.id)
            return {...n,status:'pending'}
          }
          if (plan.links[n.id]) impacted.add(n.id)
          return n
        })
        plan.changed = changed
        plan.impacted = [...impacted]
      }
      plan.undo = previous
      plan.revision++
      plan.history = [{revision:plan.revision,action:body.action,created:'今天'},...plan.history]
      versions.set(plan.revision,structuredClone(plan))
      return structuredClone(plan)
    }
    const {Choice} = createControls(React,glass,dom.createPortal)
    const Page = createPanorama(React, request, Choice, glass)
    createRoot(document.querySelector('main')).render(React.createElement(Page,{
      profile:{key:'mock',model:'mock-model'},
      settings(){},
    }))
  `},
  bundle:true, write:false,
})
const browser = await chromium.launch({channel:'msedge',headless:true})
try {
  for (const width of [1200, 360]) {
    const page = await browser.newPage({viewport:{width,height:780}})
    page.setDefaultTimeout(4000)
    const errors = []
    page.on('pageerror', e=>errors.push(e.message))
    await page.route('**/*', async route=>{
      const name = new URL(route.request().url()).pathname
      if (/^\/assets\/[\w-]+\.css$/.test(name)) {
        return route.fulfill({contentType:'text/css',body:await readFile(new URL('./dist'+name,import.meta.url))})
      }
      if (name!=='/') return route.abort()
      return route.fulfill({
        contentType:'text/html', body:'<!doctype html><body style="margin:0"><main class="fp-shell"></main></body>',
      })
    })
    await page.goto('https://flowpilot.test/')
    for (const name of ['shell','panorama','panorama-canvas','controls']) {
      await page.addStyleTag({content:await readFile(new URL('./dist/'+name+'.css',import.meta.url),'utf8')})
    }
    await page.addScriptTag({content:bundle.outputFiles[0].text})
    const click = text=>page.getByText(text,{exact:true}).first().click()
    const save = async title=>{
      await page.locator('.pna-form input').first().fill(title)
      await click('保存')
      await page.locator('.pna-detail').waitFor()
    }
    await page.locator('.pna-agreement-callout.pna-agreement-leading').waitFor()
    assert.match(await page.locator('.pna-agreement-callout.pna-agreement-leading').innerText(),/尚未设置/)
    await page.getByRole('button',{name:'设置项目约定'}).waitFor()
    await click('新增一个功能')
    await click('不经过 AI，手动创建项目目标')
    await click('取消')
    assert.match(await page.getByLabel('需求描述').inputValue(),/新增一个功能/)
    await click('不经过 AI，手动创建项目目标')
    await save('借书系统')
    await click('＋ 需求')
    await save('查询库存')
    await page.locator('.pna-contract').getByText('返回库存数量').waitFor()
    assert.match(await page.locator('.pnc-node').last().innerText(),/公共前置/)
    assert.match(await page.locator('.pnc-node').last().innerText(),/第1批/)
    await click('待澄清 1')
    await click('全选待澄清')
    await click('取消全选')
    assert.equal(await page.locator('.pna-check input').isChecked(),false)
    await click('全选待澄清')
    await click('确认所选 (1)')
    await page.getByText('同步至看板').waitFor()
    assert.deepEqual(await page.evaluate(()=>window.confirmed),[await page.locator('.pnc-node').last().getAttribute('data-node-id')])
    await click('同步至看板')
    await page.getByText(/看板已同步，更新 1 项卡片/).waitFor()

    await click('约定')
    await click('填写约定')
    const standards = '日期统一使用 UTC；接口失败保留业务错误码；跨模块调用必须经过已有服务层。'
    await page.getByLabel('项目规范（可选）').fill(standards)
    await click('＋ 添加通用接口')
    await page.getByLabel('接口 1 名称').fill('GET /stock')
    await page.getByLabel('接口 1 输入').fill('bookId（字符串，必填）')
    await page.getByLabel('接口 1 输出').fill('{available: number, reserved: boolean}')
    await page.getByLabel('接口 1 错误与兼容').fill('404 库存不存在；409 已借出；保留旧字段 reserved')
    await click('＋ 添加通用接口')
    await page.getByLabel('接口 2 名称').fill('GET /stock')
    await click('复核约定')
    assert.match(await page.locator('.pna-form-errors').innerText(),/接口名称“GET \/stock”重复/)
    assert.equal(await page.evaluate(()=>window.testState().agreementPosts),0)
    await page.getByLabel('移除接口 2').click()
    await click('复核约定')
    await page.locator('.pna-agreement-review-card').waitFor()
    const impactText = await page.locator('.pna-agreement-impact').innerText()
    assert.match(impactText,/1 项已确认需求会退回待澄清/)
    assert.match(impactText,/1 项已同步卡片保持旧版/)

    await click('对话')
    await page.locator('.pna-agreement-callout.is-dirty').waitFor()
    assert.match(await page.locator('.pna-agreement-callout.is-dirty').innerText(),/继续复核/)
    await page.getByLabel('需求描述').press('Control+Enter')
    await page.getByText('项目约定有未保存草稿，请先复核保存或放弃草稿。',{exact:true}).waitFor()
    await page.locator('.pna-agreement-review-card').waitFor()
    assert.equal(await page.evaluate(()=>window.testState().chatPosts),0)
    assert.match(await page.locator('.pna-agreement-review-card').innerText(),/日期统一使用 UTC/)

    await page.evaluate(()=>window.agreementOptions({failOnce:true}))
    await click('确认保存')
    await page.getByText('看板项目或版本已变化，请刷新后重试',{exact:true}).waitFor()
    await page.locator('.pna-agreement-review-card').waitFor()
    const afterConflict = await page.locator('.pna-agreement-review-card').innerText()
    assert.match(afterConflict,/日期统一使用 UTC/)
    assert.match(afterConflict,/GET \/stock/)
    const beforeSave = await page.evaluate(()=>window.testState())
    assert.equal(beforeSave.revision,4)
    await page.evaluate(()=>window.agreementOptions({failOnce:false,saveDelay:160}))
    await page.evaluate(()=>{
      const button = [...document.querySelectorAll('button')].find(node=>node.textContent.trim()==='确认保存')
      button.click()
      button.click()
    })
    await page.waitForFunction(expected=>window.testState().agreementPosts===expected,beforeSave.agreementPosts+1)
    await page.locator('.pna-agreement-view').waitFor()
    await page.waitForTimeout(220)
    assert.equal(await page.evaluate(()=>window.testState().agreementPosts),beforeSave.agreementPosts+1)
    assert.equal(await page.evaluate(()=>window.testState().revision),beforeSave.revision+1)
    assert.match(await page.locator('.pna-note').innerText(),/项目约定已保存；1 项已确认需求已退回待复核；1 项已同步卡片保持旧版/)
    const savedAgreement = await page.locator('.pna-agreement-saved').innerText()
    assert.match(savedAgreement,/日期统一使用 UTC/)
    assert.match(savedAgreement,/GET \/stock/)
    await page.evaluate(()=>window.agreementOptions({failOnce:false,saveDelay:0}))

    await click('详情')
    assert.match(await page.locator('.pna-agreement-ref').innerText(),/项目规范 38 字/)
    await click('确认')
    await page.locator('.pna-agreement-callout').waitFor()
    await click('全选待澄清')
    await click('确认所选 (1)')
    await click('同步至看板')
    await page.getByText(/看板已同步，更新 1 项卡片/).waitFor()

    await click('历史')
    await page.evaluate(()=>window.historyOptions({1:200,7:0}))
    await click('v1 · 编辑')
    await click('v7 · 同步看板')
    await page.waitForFunction(()=>document.querySelector('.pna-head-copy small')?.textContent.includes('v7'))
    await page.waitForTimeout(260)
    assert.match(await page.locator('.pna-head-copy small').innerText(),/v7$/)
    const historyAgreement = await page.locator('.pna-agreement-history').innerText()
    assert.match(historyAgreement,/只读/)
    assert.match(historyAgreement,/日期统一使用 UTC/)
    assert.equal(await page.getByText('编辑约定',{exact:true}).count(),0)
    await page.getByText('退出预览').waitFor()
    assert.equal(await page.getByText('同步至看板').count(),0)
    await click('退出预览')
    await click('适应视图')
    if (width===1200) assert.ok(parseInt(await page.locator('.pnc-zoom-value').textContent())>=100)
    assert.ok(await page.evaluate(()=>{
      const box = s=>document.querySelector(s).getBoundingClientRect()
      return box('.pnc-viewport').bottom <= box('.pnc-controls').top &&
        box('.pnc-controls').right <= box('.pna-map').right &&
        document.documentElement.scrollWidth <= innerWidth
    }))
    await click('返回对话')
    await page.getByLabel('需求描述').fill('新增预约借书，依赖查询库存')
    await click('发送并更新图')
    await click('新增 · 预约借书')
    assert.equal(await page.evaluate(()=>window.chatFocus),await page.locator('.pnc-node').nth(1).getAttribute('data-node-id'))
    assert.match(await page.locator('.pna-origin').innerText(),/前置提供 · 查询库存/)
    await page.locator('.pna-relations button').filter({hasText:'查询库存'}).click()
    assert.match(await page.locator('.pna-relations').innerText(),/依赖本项 · 1/)
    assert.deepEqual(errors,[])
    await page.close()
    console.log(width+'px 需求分析通过')
  }
} finally {
  await browser.close()
}
