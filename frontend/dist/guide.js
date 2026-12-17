import {chatContext,confirmsPlan,chatSummaryTurns} from './chat-context.js'
import {createGuidedTask} from './guided-task.js'
import {connectionFor} from './model-profiles.js'
import {streamChat,summarizeHistory} from './chat-stream.js'
import {useNotice} from './notice.js'
import {conflictingIds} from './memory-conflicts.js'

export const modes=[
  {value:'online',label:'对话'},
  {value:'review',label:'需求评审'},
  {value:'report',label:'原文转报告'}
]

const MEMORY_CATEGORIES=[
  ['preference','用户偏好','例如：报告用 Markdown'],
  ['convention','项目约定','例如：需求用 R1/R2 编号'],
  ['decision','已做决定','例如：评审只做风险不做验收'],
  ['todo','待办约束','例如：周五前补测试报告'],
  ['fact','事实背景','例如：项目是校园器材系统'],
]

export function createGuide(React,{Button},request,upload) {
  const {createElement:h,useState,useRef,useEffect}=React
  function useGuide({file,mode,task,setTask,profile,refresh,openProject,isHome}) {
    const session=useRef(null), lock=useRef(false)
    const controller=useRef(null)
    const [turns,setTurns]=useState([])
    const conversation=useRef(null)
    const [saveError,setSaveError]=useState('')
    const writes=useRef(Promise.resolve())
    const summaryRef=useRef('')
    const summaryCountRef=useRef(0)
    const [summaryView,setSummaryView]=useState('')
    const [summaryCountView,setSummaryCountView]=useState(0)
    function commitSummary(text,count){
      summaryRef.current=text
      summaryCountRef.current=count
      setSummaryView(text)
      setSummaryCountView(count)
    }
    function persist(items,projectId){
      const id=conversation.current??=crypto.randomUUID()
      writes.current=writes.current.then(()=>request('/conversations/'+id,'PUT',{
        turns:items,project_id:projectId||null,summary:summaryRef.current,summary_count:summaryCountRef.current
      })).then(()=>setSaveError(''),()=>setSaveError('对话保存失败，请检查本机服务。'))
    }
    function restore(record){
      reset()
      conversation.current=record.id
      setTurns(record.turns)
      commitSummary(record.summary||'', record.summary_count||0)
      setStep('reply')
    }
    const updateLast=patch=>setTurns(all=>[...all.slice(0,-1),{...all.at(-1),...patch}])
    const [step,setStep]=useState('')
    const [plan,setPlan]=useState(null)
    const [notice,message]=useNotice(React)
    const [outcome,setOutcome]=useState('')
    const [progress,progressTo]=useState(null)
    const selected=useRef(null)
    useEffect(()=>{session.current=null},[file])
    async function prepare(chosen=profile,share=false) {
      if(lock.current)return
      lock.current=true
      const online=mode==='online'
      const prompt=share?'继续':online?task.trim():modes.find(item=>item.value===mode).label
      if(online && step==='confirm' && confirmsPlan(prompt) && !share &&
          ['id','protocol','base_url','model','key'].every(k=>chosen[k]===selected.current?.[k])){
        lock.current=false
        setTask('')
        return run()
      }
      const scope=online?JSON.stringify([chosen.id,chosen.protocol,chosen.base_url]):null
      const abort=new AbortController()
      controller.current=abort
      const turn={prompt,scope,model:online?chosen.model:null,file:file?.name,answer:''}
      setTurns([...turns,{...turn}])
      let projectId=file?.projectId
      if(online)persist([...turns,{...turn,error:'生成中断。'}],projectId)
      setTask('')
      setOutcome('');message('');setPlan(null);setStep('preparing')
      selected.current=online?chosen:null
      try{
        session.current??=createGuidedTask(request,upload,file)
        const connection=connectionFor(chosen)
        const chat=async (id,asset)=>{
          projectId=id
          turn.asset_id=asset?.id
          const context=chatContext(turns,prompt,scope,asset,share)
          const onDelta=text=>{turn.answer+=text;updateLast({answer:turn.answer})}
          if(context.workflow){
            await request('/validate','POST',context.workflow)
            onDelta('已找回上次的计划。请确认本次使用的模型和步骤。')
            return {status:'draft',workflow:context.workflow,resumed:true,local:true}
          }
          if(!context.localOnly){
            const eligible=chatSummaryTurns(turns,scope,asset)
            const older=eligible.slice(0,-12)
            if(older.length>summaryCountRef.current){
              try{
                const next=await summarizeHistory({connection,key:chosen.key,previous:summaryRef.current,turns:older.slice(summaryCountRef.current),signal:abort.signal})
                commitSummary(next, older.length)
              }catch{/* 摘要失败时保留旧摘要，继续对话 */}
            }else if(older.length<summaryCountRef.current){
              commitSummary('',0)
            }
          }
          const result=await streamChat({...context,connection,key:chosen.key,projectId,summary:summaryRef.current||undefined,
            signal:abort.signal,onDelta})
          if(result.usage)turn.usage=result.usage
          if(result.dropped)turn.dropped=result.dropped
          if(online && extractOn && result.status==='reply' && !result.needs_context && turn.answer){
            request('/memory/extract','POST',{connection,project_id:projectId,turns:[
              {role:'user',content:turn.prompt},
              {role:'assistant',content:turn.answer.slice(0,6000)},
            ]},chosen.key).then(()=>loadMemories()).catch(error=>console.warn('记忆提取失败', error))
          }
          if(result.needs_context){
            onDelta('供应商已切换。要将此前最多 6 轮对话发送给 '+chosen.name+'（'+chosen.base_url+'）并继续吗？')
          }
          return result
        }
        const next=await session.current.prepare({mode,task:online?prompt:task,connection,key:chosen.key,chat:online?chat:null,signal:abort.signal})
        abort.signal.throwIfAborted()
        turn.complete=true
        if(next.local || next.needs_context)turn.model=null
        if(online && next.status==='draft')turn.workflow=next.workflow
        updateLast({...turn})
        if(online)persist([...turns,turn],projectId)
        if(next.needs_context){
          setStep('share')
        }else if(next.status==='draft'){
          setPlan(next)
          setStep('confirm')
        }else{
          selected.current=null
          setStep('reply')
        }
      }catch(error){
        const reason=abort.signal.aborted?'已停止生成。':error.message
        updateLast({...turn,error:reason})
        message(reason)
        if(online)persist([...turns,{...turn,error:reason}],projectId)
        selected.current=null
        setStep('feedback')
      }finally{lock.current=false;controller.current=null}
    }
    async function run(){
      if(lock.current)return
      lock.current=true
      setOutcome('');message('');progressTo(null);setStep('running')
      const chosen=selected.current
      try{
        const result=await session.current.run(plan,{onProgress:progressTo,retry:true,
          connection:chosen&&connectionFor(chosen),key:chosen?.key})
        if(result.status==='FAILED'||result.status==='INTERRUPTED'){
          const failure=result.steps.find(s=>s.status==='FAILED'||s.status==='INTERRUPTED')
          setOutcome(failure?.error?.replace(/^\w+Error:\s*/,'') || '任务未完成，可在运行记录中查看已完成的步骤。')
          setStep('failed')
          return
        }
        await enter(true,true)
      }catch(error){setOutcome(error.message);setStep('retry')}
      finally{lock.current=false}
    }
    function retry(){
      selected.current=mode==='online'?profile:null
      setOutcome('');setStep('confirm')
    }
    async function enter(results,automatic=false){
      try{
        await refresh()
        if(automatic&&!isHome()){
          setOutcome('任务已完成');setStep('done')
          return
        }
        openProject(plan.id,results,plan.resumed&&!results?{status:'draft',workflow:plan.workflow}:null)
        reset()
      }catch{
        message('暂时无法打开项目，已保存的任务可在“我的项目”中查看。')
        setStep('feedback')
      }
    }
    function reset(){
      setOutcome('')
      conversation.current=null
      session.current=null
      setTurns([])
      setPlan(null)
      selected.current=null
      commitSummary('',0)
      setStep('')
      message('')
    }
    function close(){
      if(lock.current)return
      setOutcome('')
      setTask(mode==='online'?turns.at(-1)?.prompt||'':'')
      if(mode==='online'){
        selected.current=null
        setPlan(null)
        message('')
        setStep('reply')
      }else{setTurns([]);setStep('');setPlan(null);message('')}
      refresh().catch(()=>{})
    }
    function clearSummary(){
      commitSummary('',0)
      persist(turns, file?.projectId)
    }
    const [memories,setMemories]=useState([])
    const [memOpen,setMemOpen]=useState(false)
    const [extractOn,setExtractOn]=useState(()=>{
      try{return localStorage.getItem('flowpilot.memory.extract')!=='off'}catch{return true}
    })
    function toggleExtract(){
      setExtractOn(v=>{
        const next=!v
        try{localStorage.setItem('flowpilot.memory.extract',next?'on':'off')}catch{}
        return next
      })
    }
    function loadMemories(){
      const q=file?.projectId?'?project_id='+encodeURIComponent(file.projectId):''
      request('/memory'+q).then(setMemories).catch(()=>{})
    }
    function addMemory(category,content){
      if(!content.trim())return
      request('/memory','PUT',{category,content:content.trim(),project_id:file?.projectId||null})
        .then(loadMemories).catch(()=>message('记忆保存失败，请检查本机服务。'))
    }
    function removeMemory(id){
      request('/memory/'+id,'DELETE').then(loadMemories).catch(()=>{})
    }
    return {step,turns,plan,share:()=>prepare(selected.current,true),retry,notice:outcome||notice,progress,prepare,run,enter,close,reset,restore,saveError,flush:()=>writes.current,profile:selected.current,
      summary:summaryView,summaryCount:summaryCountView,clearSummary,
      memories,memOpen,setMemOpen,loadMemories,addMemory,removeMemory,extractOn,toggleExtract,
      busy:step==='preparing'||step==='running',stop:()=>controller.current?.abort()}
  }

  function MemoryPanel({guide:g}){
    const {memories,addMemory,removeMemory,extractOn,toggleExtract}=g
    const [memCategory,setMemCategory]=useState('preference')
    const [memText,setMemText]=useState('')
    const [memFilter,setMemFilter]=useState('all')
    const visibleMemories=memories.filter(m=>memFilter==='all'||m.category===memFilter)
    const conflicting=conflictingIds(memories)
    return h('section',{className:'chat-memory'},
      h('div',{className:'memory-head'},
        h('strong',null,'长期记忆'),
        h('div',{className:'memory-head-actions'},
          h('label',{className:'memory-toggle'},
            h('input',{type:'checkbox',checked:extractOn,onChange:toggleExtract}),
            '自动提炼'),
          h('select',{value:memFilter,onChange:e=>setMemFilter(e.target.value),'aria-label':'按类别筛选记忆'},
            h('option',{value:'all'},'全部'),
            MEMORY_CATEGORIES.map(([v,label])=>h('option',{value:v,key:v},label))))),
      visibleMemories.length?h('ul',{className:'memory-list'},
        visibleMemories.map(m=>h('li',{key:m.id,className:conflicting.has(m.id)?'memory-conflict':undefined},
          h('span',{className:'memory-tag'},(MEMORY_CATEGORIES.find(c=>c[0]===m.category)||[m.category,m.category])[1]),
          h('span',{className:'memory-text'},m.content),
          conflicting.has(m.id)&&h('span',{className:'memory-conflict-badge'},'冲突'),
          h(Button,{type:'button',size:'sm',onClick:()=>removeMemory(m.id)},'删除')))):
        h('p',{className:'trial-note'},memories.length?'这个类别下还没有记忆。':'还没有记忆。可添加用户偏好、项目约定、已做决定等，之后对话会自动带上。'),
      h('div',{className:'memory-add'},
        h('select',{value:memCategory,onChange:e=>setMemCategory(e.target.value)},
          MEMORY_CATEGORIES.map(([v,label])=>h('option',{value:v,key:v},label))),
        h('input',{value:memText,placeholder:(MEMORY_CATEGORIES.find(c=>c[0]===memCategory)||MEMORY_CATEGORIES[0])[2],onChange:e=>setMemText(e.target.value)}),
        h(Button,{type:'button',size:'sm',variant:'filled',onClick:()=>{addMemory(memCategory,memText);setMemText('')}},'添加')))
  }

  function Guide({guide:g,tools,mode,logo,newChat}){
    const {step,turns,plan,profile,notice,progress,summary,summaryCount,clearSummary,memOpen,setMemOpen,loadMemories}=g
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
      mode==='online'&&h('p',null,'发送“继续”或点击“确认并运行”即可执行。'),
      h('p',null,labels.includes('生成报告')?'完成后可预览并下载 Markdown 报告。':'完成后可在结果页查看各步骤的输出。'),
      h('ol',null,labels.map((label,i)=>h('li',{key:i},label))),
      h('p',{className:'trial-note'},plan.external?
        '确认后将向 '+profile.name+'（'+profile.base_url+'）发送所需正文或原文摘录，使用 '+profile.model+'，可能产生费用。':
        '接下来的步骤仅在本机运行，不会发送文件正文。'))
    const status=step==='running'?
      progress?'后台运行中，可切换页面 · 已完成 '+finished+' / '+labels.length+' 步 '+running.filter(Boolean).map(n=>tools[n.tool].label).join('、'):'正在提交后台任务…':
      step==='preparing'&&!last.answer?(mode==='online'?'正在思考':'正在检查文件和任务步骤'):''
    const actions=step==='confirm'||step==='failed'||step==='retry'||step==='feedback'||step==='done'
    return h(React.Fragment,null,
      h('header',{className:'chat-header'},h('strong',null,mode==='online'?'对话':last.prompt),
        !g.busy&&mode==='online'&&h(React.Fragment,null,
          button('记忆',()=>{setMemOpen(!memOpen);if(!memOpen)loadMemories()}),
          button('新对话',newChat))),
      summary&&h('details',{className:'chat-summary'},
        h('summary',null,'已压缩 '+summaryCount/2+' 轮旧上下文'),
        h('p',null,summary),
        h('div',{className:'chat-actions'},button('清除摘要',clearSummary))),
      memOpen&&h(MemoryPanel,{guide:g}),
      h('div',{className:'chat-log',role:'log','aria-label':'对话记录',ref:log,
        onScroll:e=>{const el=e.currentTarget;follow.current=el.scrollHeight-el.clientHeight-el.scrollTop<64}},
        ...turns.map((turn,i)=>h('article',{className:'chat-turn',key:i},
          h('div',{className:'chat-user'},turn.file&&h('small',null,turn.file),turn.prompt),
          h('div',{className:'chat-assistant'},
            h('div',{className:'chat-author'},logo,h('strong',null,'FlowPilot'),turn.model&&h('small',null,turn.model),turn.usage&&h('small',null,'≈ '+turn.usage.total_tokens+' tokens'),turn.dropped&&h('small',null,'已截断 '+turn.dropped+' 条历史')),
            turn.answer&&h('div',{className:'chat-text'+(turn===last&&step==='preparing'?' streaming':'')},turn.answer),
            turn.error&&(turn!==last||!notice)&&h('details',{className:'chat-error'},
              h('summary',null,'查看中断原因'),h('p',null,turn.error)),
            turn===last&&h(React.Fragment,null,
              status&&h('div',{role:'status',className:'chat-wait'},status),
              planCard,
              step==='share'&&h('div',{className:'chat-actions'},button('取消',g.close),button('发送上文并继续',g.share,true)),
              notice&&h('p',{role:'status'},notice),
              actions&&h('div',{className:'chat-actions'},
                button(step==='confirm'?'返回修改':mode==='online'?'重新编辑':'返回首页',g.close),
                step==='confirm'&&button('编辑工作流',()=>g.enter(false)),
                step==='confirm'&&button('确认并运行',g.run,true),
                step==='done'&&button('查看结果',()=>g.enter(true),true),
                step==='failed'&&button('查看运行详情',()=>g.enter(true)),
                step==='failed'&&button('重新执行',g.retry,true),
                step==='retry'&&button('查询并继续',g.run,true))))))))
  }
  return {useGuide,Guide,MemoryPanel}
}
