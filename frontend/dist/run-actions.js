export function createRunActions(React,{Button,Modal}){
  const h=React.createElement
  return function RunActions({run,tools,external,providerName,connection,busy,retry}){
    const [confirm,setConfirm]=React.useState(null)
    if(run.status==='RUNNING'){
      return h('div',{className:'run-banner',role:'status'},'正在后台运行，可以切换页面。请保持本机服务开启。')
    }
    if(!['FAILED','INTERRUPTED'].includes(run.status))return null
    const failed=run.steps.find(step=>['FAILED','INTERRUPTED'].includes(step.status))
    const node=run.snapshot.nodes.find(n=>n.id===failed?.node)
    const reason=failed?.error?.replace(/^\w+Error:\s*/,'')
    const title=run.status==='INTERRUPTED'?'运行中断':'运行失败'
    const button=(label,onClick,primary)=>h(Button,{size:'md',onClick,disabled:busy,variant:primary?'filled':undefined},label)
    return h('div',{className:'run-banner failed'},
      h('div',{role:'status'},h('strong',null,title,node?' · '+tools[node.tool].label:''),
        reason&&h('p',null,reason)),
      button('重新执行',()=>setConfirm(run.id),true),
      h(Modal,{className:'fp-dialog',open:confirm===run.id,title:'重新执行原流程？',
        onOpenChange:open=>{if(!open)setConfirm(null)},closeButton:false,
        footer:h(React.Fragment,null,button('取消',()=>setConfirm(null)),
          button('确认重新执行',()=>{setConfirm(null);retry()},true))},
        h('p',null,'按这次运行的流程从头执行全部步骤。保留原记录，不会覆盖当前画布。'),
        external&&h('p',null,'将向 '+providerName+'（'+connection.base_url+'）发送所需正文或摘录，使用 '+connection.model+'，可能产生费用。')))
  }
}
