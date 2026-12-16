export const confirmsPlan = text => /^(?:请)?(?:继续(?:执行|运行|吧)?|确认并运行|确认执行)[。！!\s]*$/.test(text.trim())

// A continuation can restore a local plan across providers. Sending prior messages
// to another endpoint requires a separate, explicit choice.
export const continuing = text => confirmsPlan(text) || /^(?:请)?(?:继续(?:吧|执行|运行|生成|处理|上次的任务)?|接着做|接着说|重试|再试一次)[。！!，,\s]*$/.test(text.trim())

export function chatContext(turns, prompt, scope, asset, share=false) {
  const last = turns.at(-1)
  const sameFile = t => t?.asset_id ? t.asset_id === asset?.id : !t?.file || t.file === asset?.name
  const resume = continuing(prompt) && last && sameFile(last)
  const prior = resume && turns.slice(turns.findLastIndex(t=>!sameFile(t))+1).findLast(t => !continuing(t.prompt))
  const goal = prior && sameFile(prior) ? prior : null
  const workflow = resume && asset && last?.workflow
  if (workflow && workflow.nodes.some(n=>n.tool==='read') &&
      workflow.nodes.every(n=>n.tool!=='read'||n.params.file_id===asset.id)) return {workflow}

  const source = goal || last
  const cross = resume && source && source.scope !== scope
  if (cross && !share) return {task:source.prompt, history:[], localOnly:true}

  const contextScope = cross ? source.scope : scope
  const end = cross ? turns.lastIndexOf(source)+1 : turns.length
  const recent = turns.slice(0,end)
  const history = recent.slice(recent.findLastIndex(t=>t.scope!==contextScope || !sameFile(t))+1)
    .filter(t=>t.complete && t.answer || t.error && t.prompt)
    .slice(-6).flatMap(t=>[
      {role:'user',content:t.prompt},
      {role:'assistant',content:t.complete?t.answer.slice(0,6000):'上次请求中断，尚未完成。'}
    ])
  const retry = goal && (goal.error || last.error || asset && (cross || !goal.asset_id))
  return {task:retry ? goal.prompt : prompt, history}
}

// 用于上下文压缩：返回当前 scope/文件下可进入摘要的轮次（user/assistant 消息对）。
export function chatSummaryTurns(turns, scope, asset) {
  const sameFile = t => t?.asset_id ? t.asset_id === asset?.id : !t?.file || t.file === asset?.name
  return turns
    .filter(t => t.scope === scope && sameFile(t))
    .filter(t => (t.complete && t.answer) || (t.error && t.prompt))
    .flatMap(t => [
      {role:'user', content:t.prompt},
      {role:'assistant', content:t.complete ? t.answer.slice(0,6000) : '上次请求中断，尚未完成。'},
    ])
}
