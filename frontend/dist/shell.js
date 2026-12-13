import {installPressMotion} from './press.js'
import {paintSky} from './sky.js'
import {createTrialDialog} from './trial-dialog.js'

const paths = {
  play:'M8 5.8a1 1 0 0 1 1.5-.87l10 6.2a1 1 0 0 1 0 1.74l-10 6.2A1 1 0 0 1 8 18.2Z',
  new:'M12 4v16M4 12h16',
  folder:'M2 6Q2 4 4 4H9L12 7H20Q22 7 22 9V18Q22 20 20 20H4Q2 20 2 18ZM2 10H22',
  key:'M14 14a6 6 0 1 0-4-4L2 18v4h4v-3h3v-3h3z M16 8h.1',
  up:'M12 20V4m-7 7 7-7 7 7',
  clip:'M20 11 11 20A6 6 0 0 1 3 12L13 2A4 4 0 0 1 19 8L9 18A2 2 0 0 1 6 15L15 6',
  book:'M12 6Q7 3 2 5V20Q7 18 12 21Q17 18 22 20V5Q17 3 12 6V21',
  list:'M4 5h1m4 0h11M4 12h1m4 0h11M4 19h1m4 0h11',
  flow:'M3 3H10V10H3ZM14 14H21V21H14ZM10 6H18V14',
  clock:'M3 12a9 9 0 1 0 0-.1M12 7V12L16 14'
}

// Use the desktop runtime's React instance and project operations.
export function createShell(React, Workspace, samples, request, upload, glass) {
  const {createElement:h, useState, useRef, useEffect} = React
  const {Button, Glass, Modal, Input, SearchField, SidebarProvider, Sidebar, SidebarInset,
    SidebarMenu, SidebarMenuItem, SidebarMenuButton, SidebarHeader, SidebarContent, SidebarGroup,
    SidebarGroupContent, SidebarFooter, TabBar} = glass
  const icon = name => h('svg',{viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    strokeWidth:1.7,strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true},h('path',{d:paths[name]}))
  const btn = (label,onClick,props={}) => h(Button,{type:'button',onClick,...props},label)
  function DraftButton({onClick,disabled,loading=false}) {
    const label=loading?'正在生成草稿':'生成草稿'
    return h(Button,{type:onClick?'button':'submit',onClick,disabled,loading,icon:icon('up'),
      className:'fp-send',variant:'filled','aria-label':label,
      title:onClick?'生成草稿 (Ctrl + Enter)':label})
  }
  const TrialDialog = createTrialDialog(React,glass,request)
  const pages = ['新建任务','工作台','我的项目'].map((label,i)=>({value:String(i),label,icon:icon(['new','flow','folder'][i])}))
  const logo = h('svg',{viewBox:'0 0 40 40',fill:'currentColor','aria-hidden':true},
    h('path',{d:'M4 35V15Q4 4 15 4H37L30 12H16Q12 12 12 16V27ZM16 16H31L24 24H16Z'}))
  const compact=matchMedia('(max-width:740px)')
  function Navigation({page,go,openKey,hasKey}) {
    const [mobile,setMobile]=useState(compact.matches)
    useEffect(()=>{
      const resize=()=>setMobile(compact.matches)
      compact.addEventListener('change',resize)
      return ()=>compact.removeEventListener('change',resize)
    },[])
    const nav={value:String(page),onValueChange:v=>go(Number(v)),'aria-label':'主导航'}
    const brand=btn(null,()=>go(0),{className:'fp-brand',icon:logo,title:'FlowPilot','aria-label':'FlowPilot',tint:'#4176e6'})
    const key=btn(mobile?null:'密钥',openKey,{icon:icon('key'),size:'md',className:'fp-key',
      title:hasKey?'已设置密钥':'DeepSeek API Key','aria-label':'DeepSeek API Key',tint:hasKey?'#245bcc':undefined})
    if(mobile) return h('header',{className:'mobile-nav'},brand,h(TabBar,{...nav,items:pages}),key)
    return h(Sidebar,{...nav,collapsible:'none',className:'main-nav'},
      h(SidebarHeader,null,h('div',{className:'product'},brand,h('span',null,'FlowPilot'))),
      h(SidebarContent,null,h(SidebarGroup,null,h(SidebarGroupContent,null,
        h(SidebarMenu,null,...pages.map(item=>h(SidebarMenuItem,{key:item.value},
          h(SidebarMenuButton,{value:item.value},item.icon,h('span',null,item.label)))))))),
      h(SidebarFooter,null,key))
  }

  return function Shell(props) {
    const {apiKey,setApiKey,navigation:nav} = props
    const [page,go] = useState(0)
    // Workspace remounts per project. The tool rail belongs to this window.
    const [railFolded,setRailFolded] = useState(true)
    const railScroll = useRef({content:0,projects:0})
    const [modal,setModal] = useState('')
    const [task,setTask] = useState('')
    const [file,setFile] = useState(null)
    const [query,search] = useState('')
    const [name,rename] = useState('')
    const [busy,wait] = useState(false)
    const [error,fail] = useState('')
    const [draft,setDraft] = useState(null)
    const [trial,setTrial] = useState(false)
    const [recent,setRecent] = useState({})
    const picker = useRef(null), lastForm = useRef("blank"), sky = useRef(null)
    React.useLayoutEffect(()=>paintSky(sky.current),[])
    useEffect(()=>installPressMotion(sky.current.parentElement),[])
    const desk = page === 1
    const blocked = busy || nav.managing
    useEffect(()=>{if(modal)lastForm.current=modal},[modal])
    useEffect(()=>{
      if(page!==0) return
      let stale=false
      setRecent({})
      for(const {id} of nav.projects.slice(-3)){
        request('/projects/'+id+'/runs').then(([latest])=>{
          if(stale) return
          const label=latest?({SUCCESS:'已完成',FAILED:'运行失败',RUNNING:'执行中',INTERRUPTED:'已中断'})[latest.status]:'尚未运行'
          setRecent(old=>({...old,[id]:label}))
        }).catch(()=>{}) // Keep projects accessible even when history is unavailable.
      }
      return ()=>{stale=true}
    },[page,nav.projects])
    const form=modal||lastForm.current
    const close=()=>{if(!busy){setModal('');fail('')}}
    useEffect(()=>{ window.scrollTo(0,0) },[page])
    useEffect(()=>{ if(draft && draft.id!==nav.selected) setDraft(null) },[nav.selected])
    function open(id) {
      if(id!==nav.selected) nav.choose(id)
      go(1)
    }
    function start(generate) {
      fail('')
      if(generate && !/^[!-~]+$/.test(apiKey)) {
        fail('请先输入本次 DeepSeek API Key。')
        setModal('key')
        return
      }
      rename(generate ? file?.name.replace(/\.[^.]+$/,'') || task.trim().slice(0,28) : '')
      setModal(generate?'generate':'blank')
    }
    async function create(event) {
      event.preventDefault()
      if(busy || !name.trim()) return
      wait(true)
      let project
      const generate = modal==='generate'
      let plan=null, warning=''
      try {
        project = await request('/projects','POST',{name:name.trim()})
        if(generate) {
          const path='/projects/'+project.id
          if(file) await upload(path,file)
          plan=await request(path+'/plan','POST',{task:task.trim()},apiKey)
        }
      } catch(err) {
        warning=String(err)
      }
      try {
        if(project) {
          await nav.refresh()
          setDraft({id:project.id,task:generate?task:'',plan})
          open(project.id)
          setModal('')
          if(generate && !warning){ setFile(null); setTask('') }
        }
      } catch(err) { warning='项目已创建，请刷新后查看。'+String(err) }
      finally { fail(warning); wait(false) }
    }
    function chooseFile(event) {
      const f=event.target.files[0]
      event.target.value=''
      if(!f) return
      if(!/\.(pdf|txt)$/i.test(f.name)||f.size>2097152) return fail('请选择不超过 2 MiB 的 TXT 或 PDF 文件。')
      fail('');setFile(f)
    }
    const projects=[...nav.projects].reverse().filter(p=>page!==2||p.name.toLowerCase().includes(query.trim().toLowerCase()))
    const rows=page===2?projects:projects.slice(0,3)
    const row=(id,title,note,sample=false)=>h('button',{key:id,className:'fp-row',onClick:()=>open(id),disabled:blocked},
      icon(sample?'clock':'folder'),h('span',{title},title),note && h('small',null,note),h('span',{className:'row-arrow','aria-hidden':true},'›'))
    const heading = (title,action) => h('div',{className:'fp-heading'},h('h2',null,title),action)
    return h('div',{className:'fp-shell'+(desk?' is-desk':''),'data-theme':'light','data-page':page},
      h('canvas',{ref:sky,width:1440,height:900,className:'fp-sky','data-glisse-backdrop':'','aria-hidden':true}),
      h(SidebarProvider,{shortcut:false,breakpoint:0},
        h(Navigation,{page,go,openKey:()=>{fail('');setModal('key')},hasKey:!!apiKey}),
        h(SidebarInset,{className:'fp-inset'},
      !desk && h('main',{key:page,className:'fp-home'},
        page===0 && h(React.Fragment,null,
          h('h1',null,'你想完成什么任务？'),
          h('div',{className:'fp-prompt'},
            h(Glass,{className:'prompt-surface','aria-hidden':true}),
            h('textarea',{'aria-label':'新任务',placeholder:'描述你的任务，例如将课程资料按章节整理成复习提纲…',maxLength:2000,value:task,
              onChange:e=>setTask(e.target.value),onKeyDown:e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'&&task.trim()) start(true)}}),
            h('div',{className:'fp-tools'},
              h('input',{type:'file',hidden:true,ref:picker,accept:'.txt,.pdf',onChange:chooseFile}),
              btn(h('span',{className:'file-caption'},file?file.name:'添加文件'),()=>picker.current.click(),{size:'md',icon:icon('clip'),title:'TXT 或 PDF，最大 2 MiB'}),
              file && btn('×',()=>setFile(null),{size:'sm','aria-label':'移除文件'}),
              h('small',{className:'fp-plan-note'},apiKey?'已设置 DeepSeek 密钥':'在线规划需 DeepSeek 密钥'),
              h(DraftButton,{onClick:()=>start(true),disabled:!task.trim()||blocked}))),
          h('div',{className:'fp-examples'},
            h('button',{type:'button',className:'fp-try',disabled:blocked,onClick:()=>{fail('');setTrial(true)}},
              h('span',{className:'fp-play'},icon('play')),
              h('span',null,h('strong',null,'用示例文件本地试跑'),h('small',null,'无需密钥，生成一份需求评审报告'))),
            btn('空白画布',()=>start(false),{icon:icon('flow')}))),
        (page===2||rows.length>0)&&heading(page===2?'我的项目':'最近创建',page===2?
          btn('新建项目',()=>start(false),{size:'md',icon:icon('new'),disabled:blocked}):
          btn('全部项目',()=>go(2),{size:'md'})),
        page===2 && h(SearchField,{className:'fp-search',placeholder:'搜索项目…','aria-label':'搜索我的项目',value:query,onValueChange:search}),
        ...rows.map(p=>row(p.id,p.name,page===0?recent[p.id]:p.id===nav.selected?'当前项目':'')),
        !rows.length && page===2 && h('p',null,query?'没有匹配的项目':'还没有项目，可以先打开下方示例。'),
        heading('看示例结果',h('small',null,'只读回放，不会运行')),
        ...['team','course','requirements','branches'].map(id=>row(id,samples[id].name,'',true))),
      h('div',{className:'fp-work',inert:desk?undefined:'','aria-hidden':!desk},
        h(Workspace,{...props,DraftButton,railFolded,setRailFolded,railScroll,key:nav.selected,
          initialTask:draft?.id===nav.selected?draft.task:'',initialPlan:draft?.id===nav.selected?draft.plan:null})))),
      !modal && error && h('div',{role:'alert',className:'fp-warning'},error,btn('关闭',()=>fail(''))),
      h(TrialDialog,{open:trial,close:()=>setTrial(false),refresh:nav.refresh,openProject:open}),
      h(Modal,{className:'fp-dialog',open:!!modal,onOpenChange:open=>{if(!open)close()},size:'lg',
        closeButton:false,dismissible:!busy,title:form==='key'?'本次 DeepSeek API Key':form==='generate'?'创建项目并生成草稿':'新建项目',
        footer:h(React.Fragment,null,
          form==='key'?btn('清除',()=>setApiKey(''),{disabled:!apiKey}):btn('取消',close,{disabled:busy}),
          h(Button,{type:'submit',form:'fp-project-form',variant:'filled',loading:busy,disabled:form!=='key'&&!name.trim()},
            form==='key'?'完成':form==='generate'?'生成草稿':'创建'))},
        h('form',{id:'fp-project-form',onSubmit:form==='key'?e=>{e.preventDefault();close()}:create},
          form==='key'?h(React.Fragment,null,
            h(Input,{key:'key',type:'password',autoComplete:'off','aria-label':'密钥',placeholder:'DeepSeek API Key',
              value:apiKey,onValueChange:value=>{setApiKey(value.trim());fail('')}}),
            h('p',null,'仅本页有效，刷新或关闭后清除。')):
            h(React.Fragment,null,h(Input,{key:'name',placeholder:'项目名称','aria-label':'新项目名称',maxLength:100,value:name,onValueChange:rename}),
            form==='generate' && h('p',null,'文件保存在本地。规划时会向 DeepSeek 发送任务、文件名、ID 和工具清单，文件正文留在本地。')),
          error && h('p',{role:'alert'},error))))
  }
}
