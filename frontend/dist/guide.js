import {createGuidedTask} from './guided-task.js'
import {connectionFor} from './model-profiles.js'
import {streamChat} from './chat-stream.js'
import {useNotice} from './notice.js'

export const modes=[
  {value:'online',label:'对话'},
  {value:'review',label:'需求评审'},
  {value:'report',label:'原文转报告'}
]

export function createGuide(React,{Button},request,upload) {
  const {createElement:h,useState,useRef,useEffect}=React
  function useGuide({file,mode,task,setTask,profile,refresh,openProject}) {
    const session=useRef(null), lock=useRef(false)
    const controller=useRef(null)
    const [turns,setTurns]=useState([])
    const conversation=useRef(null)
    const [saveError,setSaveError]=useState('')
    const writes=useRef(Promise.resolve())
    function persist(items,projectId){
      const id=conversation.current??=crypto.randomUUID()
      writes.current=writes.current.then(()=>request('/conversations/'+id,'PUT',{
        turns:items,project_id:projectId||null
      })).then(()=>setSaveError(''),()=>setSaveError('对话保存失败，请检查本机服务。'))
    }
    function restore(record){
      reset()
      conversation.current=record.id
      setTurns(record.turns)
      setStep('reply')
    }
    const updateLast=patch=>setTurns(all=>[...all.slice(0,-1),{...all.at(-1),...patch}])
    const [step,setStep]=useState('')
    const [plan,setPlan]=useState(null)
    const [notice,message]=useNotice(React)
    const [tracking,track]=useState('')
    const [progress,progressTo]=useState(null)
    const selected=useRef(null)
    useEffect(()=>{session.current=null},[file])
    useEffect(()=>{
      if(!tracking)return
      let stale=false, timer
      async function poll(){
        try{
          const result=await request('/runs/'+tracking+'/progress')
          if(stale)return
          if(result)progressTo(result)
          if(result&&result.status!=='RUNNING')return
        }catch{if(!stale)message('进度暂时无法更新，仍在等待运行结果。')}
        if(!stale)timer=setTimeout(poll,750)
      }
      timer=setTimeout(poll,300)
      return ()=>{stale=true;clearTimeout(timer)}
    },[tracking])
    async function prepare(chosen=profile) {
      if(lock.current)return
      lock.current=true
      const online=mode==='online'
      const prompt=online?task.trim():modes.find(item=>item.value===mode).label
      const scope=online?JSON.stringify([chosen.id,chosen.protocol,chosen.base_url]):null
      const abort=new AbortController()
      controller.current=abort
      const turn={prompt,scope,model:online?chosen.model:null,file:file?.name,answer:''}
      setTurns([...turns,{...turn}])
      let projectId=file?.projectId
      if(online)persist([...turns,{...turn,error:'生成中断。'}],projectId)
      setTask('')
      message('');setPlan(null);setStep('preparing')
      selected.current=online?chosen:null
      try{
        session.current??=createGuidedTask(request,upload,file)
        const connection=connectionFor(chosen)
        // Never forward a previous provider's conversation to a different endpoint.
        const history=turns.slice(turns.findLastIndex(t=>t.scope!==scope)+1)
          .filter(t=>t.complete&&t.answer).slice(-6).flatMap(t=>[
            {role:'user',content:t.prompt},{role:'assistant',content:t.answer.slice(0,6000)}])
        const chat=id=>{
          projectId=id
          return streamChat({task:prompt,connection,key:chosen.key,projectId,history,
            signal:abort.signal,onDelta:text=>{turn.answer+=text;updateLast({answer:turn.answer})}})
        }
        const next=await session.current.prepare({mode,task,connection,key:chosen.key,chat:online?chat:null,signal:abort.signal})
        abort.signal.throwIfAborted()
        updateLast({complete:true})
        if(online)persist([...turns,{...turn,complete:true}],projectId)
        if(next.status==='draft'){
          setPlan(next)
          setStep('confirm')
        }else{
          selected.current=null
          setStep('reply')
        }
      }catch(error){
        const reason=abort.signal.aborted?'已停止生成。':error.message
        updateLast({error:reason})
        message(reason)
        if(online)persist([...turns,{...turn,error:reason}],projectId)
        selected.current=null
        setStep('feedback')
      }finally{lock.current=false;controller.current=null}
    }
    async function run(){
      if(lock.current)return
      lock.current=true
      message('');progressTo(null);setStep('running')
      const chosen=selected.current
      try{
        const result=await session.current.run(plan,{onStart:track,
          connection:chosen&&connectionFor(chosen),key:chosen?.key})
        if(result.status==='FAILED'||result.status==='INTERRUPTED'){
          const failure=result.steps.find(s=>s.status==='FAILED'||s.status==='INTERRUPTED')
          message(failure?.error?.replace(/^\w+Error:\s*/,'') || '任务未完成，可在运行记录中查看已完成的步骤。')
          setStep('failed')
          return
        }
        if(result.status==='RUNNING'){
          message('任务仍在执行，请稍后查询本次结果。')
          setStep('retry')
          return
        }
        await enter(true)
      }catch(error){message(error.message);setStep('retry')}
      finally{lock.current=false;track('')}
    }
    async function enter(results){
      try{
        await refresh()
        openProject(plan.id,results,plan.resumed&&!results?{status:'draft',workflow:plan.workflow}:null)
        reset()
      }catch{
        message('暂时无法打开项目，已保存的任务可在“我的项目”中查看。')
        setStep('feedback')
      }
    }
    function reset(){
      conversation.current=null
      session.current=null
      setTurns([])
      setPlan(null)
      selected.current=null
      setStep('')
      message('')
    }
    function close(){
      if(lock.current)return
      setTask(mode==='online'?turns.at(-1)?.prompt||'':'')
      if(mode==='online'){
        selected.current=null
        setPlan(null)
        message('')
        setStep('reply')
      }else{setTurns([]);setStep('');setPlan(null);message('')}
      refresh().catch(()=>{})
    }
    return {step,turns,plan,notice,progress,prepare,run,enter,close,reset,restore,saveError,flush:()=>writes.current,profile:selected.current,
      busy:step==='preparing'||step==='running',stop:()=>controller.current?.abort()}
  }

  function Guide({guide:g,tools,mode,logo,newChat}){
    const {step,turns,plan,profile,notice,progress}=g
    const log=useRef(null),follow=useRef(true)
    const last=turns.at(-1)
    const button=(name,onClick,primary=false)=>h(Button,{type:'button',size:'md',onClick,variant:primary?'filled':undefined},name)
    const labels=plan?.workflow.nodes.map(n=>tools[n.tool].label)
    const running=progress?.steps.filter(s=>s.status==='RUNNING').map(s=>plan.workflow.nodes.find(n=>n.id===s.node))
    const finished=progress?.steps.filter(s=>s.status==='SUCCESS').length
    React.useLayoutEffect(()=>{
      const el=log.current
      if(step==='preparing'&&!last.answer)follow.current=true
      if(follow.current)el.scrollTop=el.scrollHeight
    },[turns,step,progress,notice])
    const planCard=step==='confirm'&&h('section',{className:'trial-plan chat-plan','aria-label':'任务计划'},
      h('strong',null,'确认任务计划'),
      h('p',null,labels.includes('生成报告')?'完成后可预览并下载 Markdown 报告。':'完成后可在结果页查看各步骤的输出。'),
      h('ol',null,labels.map((label,i)=>h('li',{key:i},label))),
      h('p',{className:'trial-note'},plan.external?
        '确认后将向 '+profile.name+'（'+profile.base_url+'）发送所需正文或原文摘录，使用 '+profile.model+'，可能产生费用。':
        '接下来的步骤仅在本机运行，不会发送文件正文。'))
    const status=step==='running'?
      progress?'已完成 '+finished+' / '+labels.length+' 步 '+running.filter(Boolean).map(n=>tools[n.tool].label).join('、'):'已提交，正在等待结果…':
      step==='preparing'&&!last.answer?(mode==='online'?'正在思考':'正在检查文件和任务步骤'):''
    const actions=step==='confirm'||step==='failed'||step==='retry'||step==='feedback'
    return h(React.Fragment,null,
      h('header',{className:'chat-header'},h('strong',null,mode==='online'?'对话':last.prompt),
        !g.busy&&mode==='online'&&button('新对话',newChat)),
      h('div',{className:'chat-log',role:'log','aria-label':'对话记录',ref:log,
        onScroll:e=>{const el=e.currentTarget;follow.current=el.scrollHeight-el.clientHeight-el.scrollTop<64}},
        ...turns.map((turn,i)=>h('article',{className:'chat-turn',key:i},
          h('div',{className:'chat-user'},turn.file&&h('small',null,turn.file),turn.prompt),
          h('div',{className:'chat-assistant'},
            h('div',{className:'chat-author'},logo,h('strong',null,'FlowPilot'),turn.model&&h('small',null,turn.model)),
            turn.answer&&h('div',{className:'chat-text'+(turn===last&&step==='preparing'?' streaming':'')},turn.answer),
            turn.error&&(turn!==last||!notice)&&h('details',{className:'chat-error'},
              h('summary',null,'查看中断原因'),h('p',null,turn.error)),
            turn===last&&h(React.Fragment,null,
              status&&h('div',{role:'status',className:'chat-wait'},status),
              planCard,
              notice&&h('p',{role:'status'},notice),
              actions&&h('div',{className:'chat-actions'},
                button(step==='confirm'?'返回修改':mode==='online'?'重新编辑':'返回首页',g.close),
                step==='confirm'&&button('编辑工作流',()=>g.enter(false)),
                step==='confirm'&&button('确认并运行',g.run,true),
                step==='failed'&&button('查看运行详情',()=>g.enter(true),true),
                step==='retry'&&button('查询并继续',g.run,true))))))))
  }
  return {useGuide,Guide}
}
