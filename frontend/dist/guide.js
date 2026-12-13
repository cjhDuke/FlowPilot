import {createGuidedTask} from './guided-task.js'
import {connectionFor} from './model-profiles.js'

export const modes=[
  {value:'online',label:'自定义任务'},
  {value:'review',label:'需求评审'},
  {value:'report',label:'原文转报告'}
]

export function createGuide(React,{Button,Modal},request,upload) {
  const {createElement:h,useState,useRef,useEffect}=React
  function useGuide({file,mode,task,profile,refresh,openProject}) {
    const session=useRef(null), lock=useRef(false)
    const [step,setStep]=useState('')
    const [plan,setPlan]=useState(null)
    const [notice,message]=useState('')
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
      message('');setPlan(null);setStep('preparing')
      selected.current=mode==='online'?chosen:null
      try{
        session.current??=createGuidedTask(request,upload,file)
        const next=await session.current.prepare({mode,task,connection:connectionFor(chosen),key:chosen.key})
        if(next.status==='draft'){
          setPlan(next)
          setStep('confirm')
        }else{
          message(next.message||'请补充任务描述后重试。')
          setStep('feedback')
        }
      }catch(error){
        message(error.message)
        setStep('feedback')
      }finally{lock.current=false}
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
        openProject(plan.id,results)
        session.current=null
        selected.current=null
        setStep('')
        message('')
      }catch{
        message('暂时无法打开项目，已保存的任务可在“我的项目”中查看。')
        setStep('feedback')
      }
    }
    function close(){
      selected.current=null
      setStep('')
      message('')
      refresh().catch(()=>{})
    }
    return {step,plan,notice,progress,prepare,run,enter,close,profile:selected.current}
  }

  function Guide({guide:g,tools,file,mode}){
    const {step,plan,profile,notice,progress}=g
    const busy=step==='preparing'||step==='running'
    const titles={preparing:'正在准备计划',confirm:'确认任务计划',running:'正在处理文件',
      feedback:'请检查任务信息',failed:'任务未完成',retry:'查询本次运行'}
    const button=(name,onClick,primary=false)=>h(Button,{type:'button',onClick,variant:primary?'filled':undefined},name)
    const labels=plan?.workflow.nodes.map(n=>tools[n.tool].label)
    const running=progress?.steps.filter(s=>s.status==='RUNNING').map(s=>plan.workflow.nodes.find(n=>n.id===s.node))
    const finished=progress?.steps.filter(s=>s.status==='SUCCESS').length
    return h(Modal,{className:'fp-dialog guide-dialog',size:'lg',open:!!step,title:titles[step],
      dismissible:!busy,closeButton:false,onOpenChange:v=>{if(!v&&!busy)g.close()},
      footer:busy?null:h(React.Fragment,null,
        button(step==='confirm'?'返回修改':'返回首页',g.close),
        step==='confirm'&&button('编辑工作流',()=>g.enter(false)),
        step==='confirm'&&button('确认并运行',g.run,true),
        step==='failed'&&button('查看运行详情',()=>g.enter(true),true),
        step==='retry'&&button('查询并继续',g.run,true))},
      busy&&h('p',{role:'status'},step==='preparing'?
        mode==='online'?'正在根据任务和文件信息生成计划，尚未执行。':'正在检查文件和任务步骤…':
        progress?'已完成 '+finished+' / '+labels.length+' 步 '+running.filter(Boolean).map(n=>tools[n.tool].label).join('、'):'已提交，正在等待结果…'),
      step==='confirm'&&h('section',{className:'trial-plan'},
        h('p',{className:'trial-source'},file?.name||'本次任务'),
        h('p',null,labels.includes('生成报告')?'完成后可预览并下载 Markdown 报告。':'完成后可在结果页查看各步骤的输出。'),
        h('ol',null,labels.map((label,i)=>h('li',{key:i},label))),
        h('p',{className:'trial-note'},plan.external?
          '确认后将向 '+profile.name+'（'+profile.base_url+'）发送所需正文或原文摘录，使用 '+profile.model+'，可能产生费用。':
          '接下来的步骤仅在本机运行，不会发送文件正文。')),
      notice&&h('p',{role:busy?'status':'alert'},notice))
  }
  return {useGuide,Guide}
}
