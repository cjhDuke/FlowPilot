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
      nodes:[], messages:[], impacted:[], changed:[], removed:[], cards:{}, links:{}}
    const request = async (url, method, body) => {
      if (url.includes('?')) return {...plan, revision:1}
      if (!body) return plan
      if (body.action === 'edit') plan.nodes = body.nodes
      const req = plan.nodes.find(n=>n.kind==='requirement')
      if (req) {
        req.technical = {foundation:true,baseline:'abcdef123456',files:['stock.py'],risks:[],
          shared:['Stock.count'],interfaces:[{name:'stock',mode:'扩展',source:'stock.py',contract:'返回库存数量'}]}
        plan.planning = {[req.id]:{wave:1,parallel:[],conflicts:{}}}
      }
      if (body.action === 'confirm') {
        window.confirmed = body.ids
        plan.nodes = plan.nodes.map(n=>body.ids.includes(n.id)?{...n,status:'confirmed'}:n)
      }
      plan.history = [{revision:1,action:'edit',created:'今天'}]
      return {...plan,revision:++plan.revision}
    }
    const {Choice} = createControls(React,glass,dom.createPortal)
    const Page = createPanorama(React, request, Choice, glass)
    createRoot(document.querySelector('main')).render(React.createElement(Page))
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
    await click('填入示例')
    await click('手动创建项目目标')
    await click('取消')
    assert.match(await page.getByLabel('需求描述').inputValue(),/图书馆/)
    await click('手动创建项目目标')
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
    await click('历史')
    await click('v1 · 编辑')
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
    assert.deepEqual(errors,[])
    await page.close()
    console.log(width+'px 需求分析通过')
  }
} finally {
  await browser.close()
}
