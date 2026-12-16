import test from 'node:test'
import assert from 'node:assert/strict'
import {chatContext,confirmsPlan,chatSummaryTurns} from './dist/chat-context.js'

const asset = {id:'doc', name:'优化建议.md'}
const goal = {prompt:'整理这份文档告诉我这份文档讲了什么', file:asset.name, scope:'A',
  answer:'计划按章整理。', complete:true}
const failed = {...goal, scope:'B', complete:null, error:'计划未通过校验'}
const plan = {nodes:[{tool:'read',params:{file_id:asset.id}}],edges:[]}

test('旧版失败轮和重复的继续保留原任务，不转交其他供应商的回答',()=>{
  const turns = [goal,{...failed,prompt:'继续',complete:true,answer:'请说明要求'},failed]
  const context = chatContext(turns,'继续','B',asset)
  assert.equal(context.task,goal.prompt)
  assert.equal(context.history.at(-2).content,goal.prompt)
  assert.equal(context.history.some(m=>m.content===goal.answer),false)
  assert.equal(chatContext([...turns,{...failed,prompt:'继续'}],'继续','B',asset).task,goal.prompt)
})

test('切换供应商只允许本地恢复，用户同意后才能分享上文',()=>{
  const context = chatContext([goal],'继续','B',asset)
  assert.equal(context.localOnly,true)
  assert.deepEqual(context.history,[])
  const shared = chatContext([goal,{prompt:'继续',file:asset.name,scope:'B'}],'继续','B',asset,true)
  assert.equal(shared.history.at(-1).content,goal.answer)
  assert.deepEqual(chatContext([goal],'新任务','B',asset).history,[])
})

test('恢复草稿限定文件 ID，换同名文件不复用',()=>{
  const turns = [{...goal,asset_id:asset.id,workflow:plan}]
  assert.equal(chatContext(turns,'继续','B',asset).workflow,plan)
  assert.deepEqual(chatContext(turns,'继续','A',{...asset,id:'other'}),{task:'继续',history:[]})
  assert.ok(confirmsPlan('继续！'))
  assert.ok(!confirmsPlan('继续解释，先不要执行'))
  assert.ok(!confirmsPlan('接着说'))
})

test('同供应商切换模型保留近六轮普通追问',()=>{
  const turns=Array.from({length:8},(_,i)=>({...goal,model:'m'+i,prompt:'任务'+i}))
  const context=chatContext(turns,'换个角度分析','A',asset)
  assert.equal(context.history.length,12)
  assert.equal(context.history[0].content,'任务2')
})

test('先说目标再补附件时可以直接继续',()=>{
  const turn={prompt:'按章节总结这份文档',scope:'A',answer:'请添加文档',complete:true}
  assert.equal(chatContext([turn],'继续','A',asset).task,turn.prompt)
})

test('chatSummaryTurns 只返回同 scope/文件的已完成轮次',()=>{
  const t=i=>({...goal,prompt:'任务'+i,scope:'A',complete:true,answer:'答案'+i})
  const turns=[t(1),t(2),t(3),t(4),t(5),t(6),t(7),{...goal,scope:'B',prompt:'别的',answer:'B答案',complete:true}]
  const msgs=chatSummaryTurns(turns,'A',asset)
  assert.equal(msgs.length,14)
  assert.deepEqual(msgs[0],{role:'user',content:'任务1'})
  assert.deepEqual(msgs[1],{role:'assistant',content:'答案1'})
})
