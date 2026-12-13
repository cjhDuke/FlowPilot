import {createTrial} from './trial.js'

const steps = [
  '从校园器材借用系统的样例中提取需求。',
  '逐条检查风险，列出验收操作和预期结果。',
  '汇总为一份可以下载的 Markdown 报告。'
]

export function createTrialDialog(React,{Modal,Button},request) {
  const {createElement:h,useEffect,useRef,useState} = React

  function Report({run,report}) {
    const [summary,...items] = report.output.trim().split(/^## /m)
    const time = new Date(run.created.replace(' ','T')+'Z')
    return h('section',{className:'trial-report'},
      h('p',{className:'trial-source'},'需求样例.txt · 本次运行 ',
        h('time',{dateTime:time.toISOString()},time.toLocaleString('zh-CN',{hour12:false}))),
      h('p',{role:'status'},summary.replace(/^# .*\n/,'').trim()),
      ...items.map((item,index)=>{
        const [name,...lines]=item.trim().split('\n')
        return h('details',{key:index,open:index===0},
          h('summary',null,name),
          ...lines.filter(Boolean).map((line,n)=>h('p',{key:n},line.replace(/^- /,''))))
      }))
  }

  return function TrialDialog({open,close,refresh,openProject}) {
    const trial = useRef(null), running = useRef(false)
    const [stage,setStage]=useState('loading')
    const [status,setStatus]=useState('')
    const [result,setResult]=useState(null)
    const [listState,setListState]=useState('pending')
    const [attempt,reload]=useState(0)
    useEffect(()=>{
      if(!open) return
      const current = createTrial(request)
      trial.current=current
      setStage('loading')
      setResult(null)
      setListState('pending')
      current.preview().then(()=>{
        if(trial.current===current) setStage('ready')
      }).catch(()=>{
        if(trial.current!==current) return
        setStatus('暂时无法读取本地样例。请检查本地服务后重试。')
        setStage('unavailable')
      })
      return ()=>{trial.current=null}
    },[open,attempt])

    async function start() {
      if(running.current || !trial.current) return
      running.current=true
      setListState('pending')
      setStage('running')
      setStatus('正在准备本地样例…')
      try {
        const next=await trial.current.run(setStatus)
        const {run}=next
        const reportId=run.snapshot.nodes.find(node=>node.tool==='report')?.id
        const report=run.steps.find(s=>s.node===reportId && s.status==='SUCCESS' && s.output)
        setResult({...next,report})
        if(run.status==='SUCCESS' && report) {
          setStage('done')
        } else if(run.status==='RUNNING') {
          setStatus('本次任务还在运行，请稍后查询进度。')
          setStage('retry')
        } else {
          const failed=run.steps.find(s=>s.status==='FAILED'||s.status==='INTERRUPTED')
          setStatus(failed?.error?.replace(/^\w+Error:\s*/,'') || '本次运行没有生成报告。')
          setStage('failed')
        }
      } catch(error) {
        setStatus(error.message || '连接中断，请检查本地服务。')
        setStage('retry')
      } finally {
        running.current=false
        const current=trial.current
        const update=value=>{if(trial.current===current) setListState(value)}
        refresh().then(()=>update('ready'),()=>update('error'))
      }
    }

    const busy=stage==='running'
    const done=stage==='done'
    const title={loading:'正在读取样例',ready:'本地试跑计划',running:'正在生成评审报告',
      done:'需求评审报告已生成',failed:'未能生成报告',retry:'请检查试跑状态',unavailable:'暂时无法试跑'}[stage]
    const button=(label,onClick,primary=false)=>h(Button,{type:'button',onClick,variant:primary?'filled':undefined},label)
    const projectLink=result && listState==='ready' && button('打开工作台',()=>{close();openProject(result.projectId)})
    const footer = h(React.Fragment,null,
      !busy && !done && button(stage==='ready'?'取消':'关闭',close),
      stage==='ready' && button('确认并运行',start,true),
      stage==='unavailable' && button('重新加载',()=>reload(n=>n+1),true),
      stage==='retry' && button('重新检查',start,true),
      (done||stage==='failed') && projectLink,
      done && h('a',{className:'trial-download',download:'需求评审报告.md',
        href:'/api/runs/'+encodeURIComponent(result.run.id)+'/reports/'+encodeURIComponent(result.report.node)},'下载报告'))
    return h(Modal,{className:'fp-dialog trial-dialog',open,size:'lg',title,footer,
      closeButton:done,dismissible:!busy,onOpenChange:visible=>{if(!visible && !running.current) close()}},
      stage==='ready' && h('div',{className:'trial-plan'},
        h('p',{className:'trial-source'},'需求样例.txt · 内置示例文件'),
        h('ol',null,steps.map(text=>h('li',{key:text},text))),
        h('p',{className:'trial-note'},'仅在本机运行，无需密钥。确认后会在“我的项目”中保存一份独立副本。')),
      done && h(Report,{run:result.run,report:result.report}),
      (busy||stage==='loading') && h('p',{role:'status'},busy?status:'正在检查本地流程…'),
      ['unavailable','retry','failed'].includes(stage) && h('p',{role:'alert'},status),
      stage==='failed' && h('p',null,'打开工作台查看运行详情，或关闭后重新试跑。'),
      listState==='error' && h('p',null,'项目列表暂未更新，请刷新后查看。'))
  }
}
