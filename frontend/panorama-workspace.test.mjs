import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import test from 'node:test'

import {iterationChanges,panoramaStarterPrompts} from './dist/panorama.js'

test('本轮变化区分新增、改前置、移除和纯讨论',()=>{
  const a={id:'a',title:'库存',dependsOn:[]},b={id:'b',title:'借书',dependsOn:['a']}
  const after={nodes:[{...b,dependsOn:[]},{...a,id:'c',title:'还书'}],changed:['a','b','c'],removed:['库存']}
  const changes=iterationChanges([a,b],after)
  assert.deepEqual(changes.map(c=>c.label),['修改','新增','移除'])
  assert.equal(changes[0].dependency,'前置从「库存」改为「无」')
  assert.deepEqual(iterationChanges(after.nodes,{...after,changed:[],removed:[]}),[])
})

const source = readFileSync(new URL('./dist/panorama.js', import.meta.url), 'utf8')
const css = readFileSync(new URL('./dist/panorama.css', import.meta.url), 'utf8')

test('需求分析初始工作区提供完整引导和可填入的示例', () => {
  assert.equal(panoramaStarterPrompts.length, 3)
  for (const prompt of panoramaStarterPrompts) {
    assert.ok(prompt.label && prompt.hint && prompt.text)
  }
  assert.match(source, /h\('strong',null,'描述需求'\)/)
  assert.match(source, /const startSteps=/)
  assert.match(source, /pna-start-hero/)
  assert.match(source, /pna-start-prompt-grid/)
  assert.match(source, /button\('手动创建目标'/)
})

test('需求分析支持归档并新开、从归档调出且保留当前分析', () => {
  assert.match(source, /act\('archive'\)/)
  assert.match(source, /act\('restore',\{archive_id:archiveId\}\)/)
  assert.match(source, /归档并新开/)
  assert.match(source, /已归档分析/)
  assert.match(source, /调出前会先归档当前分析/)
  assert.match(source, /setTab\('归档'\)/)
  assert.match(source, /result\.swapped/)
})

test('初始需求分析页使用宽幅引导布局而不是窄卡片', () => {
  assert.doesNotMatch(css, /\.pna-start fieldset\{width:min\(660px/)
  assert.match(css, /\.pna-start fieldset\{[\s\S]*width:min\(1080px,100%\)/)
  assert.match(css, /\.pna-start-hero\{[\s\S]*grid-template-columns/)
  assert.match(css, /\.pna-start-prompt-grid\{[\s\S]*repeat\(3/)
  assert.match(css, /\.pna-archive-list\{[\s\S]*auto-fit/)
})
