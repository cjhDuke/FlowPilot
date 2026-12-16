import {createRunActions} from './run-actions.js'
import {createModelSettings} from './model-settings.js'
import {connectionFor} from './model-profiles.js'
import {createGuide,modes} from './guide.js'
import {installPressMotion} from './press.js'
import {paintSky} from './sky.js'
import {createTrialDialog} from './trial-dialog.js'
import {documentError,documentHint,documentTypes} from './documents.js'
import {useNotice} from './notice.js'
import {createKanban} from './kanban.js?v=glisse9'
import {createGitTree} from './git-tree.js?v=glisse9'
import {createCollaboration} from './collaboration.js'

const paths = {
  play:'M8 5.8a1 1 0 0 1 1.5-.87l10 6.2a1 1 0 0 1 0 1.74l-10 6.2A1 1 0 0 1 8 18.2Z',
  new:'M12 4v16M4 12h16',
  folder:'M2 6Q2 4 4 4H9L12 7H20Q22 7 22 9V18Q22 20 20 20H4Q2 20 2 18ZM2 10H22',
  key:'M14 14a6 6 0 1 0-4-4L2 18v4h4v-3h3v-3h3z M16 8h.1',
  stop:'M6 6h12v12H6z',
  up:'M12 20V4m-7 7 7-7 7 7',
  clip:'M20 11 11 20A6 6 0 0 1 3 12L13 2A4 4 0 0 1 19 8L9 18A2 2 0 0 1 6 15L15 6',
  book:'M12 6Q7 3 2 5V20Q7 18 12 21Q17 18 22 20V5Q17 3 12 6V21',
  list:'M4 5h1m4 0h11M4 12h1m4 0h11M4 19h1m4 0h11',
  flow:'M3 3H10V10H3ZM14 14H21V21H14ZM10 6H18V14',
  clock:'M3 12a9 9 0 1 0 0-.1M12 7V12L16 14',
  code:'M8 9l-3 3 3 3M16 9l3 3-3 3M14 6l-4 12',
  branch:'M6 4v12a3 3 0 0 0 3 3h3M6 9h6a3 3 0 0 1 3 3v1M6 21a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM15 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z'
}

// Use the desktop runtime's React instance and project operations.
export function createShell(React, Workspace, samples, request, upload, glass, Choice) {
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
  const {useModels,Selectors,Settings}=createModelSettings(React,glass,Choice,request)
  const RunActions=createRunActions(React,glass)
  const {useGuide,Guide,MemoryPanel}=createGuide(React,glass,request,upload)
  const TrialDialog = createTrialDialog(React,glass,request)
  const Kanban=createKanban(React,glass,request,Choice)
  const GitTree=createGitTree(React,glass,request,Choice)
  const Collaboration=createCollaboration(React,glass,Kanban,GitTree)
  const pages = ['新建任务','工作台','我的项目','对话历史','代码工作台','协作开发'].map((label,i)=>({value:String(i),label,icon:icon(['new','flow','folder','clock','code','branch'][i])}))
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
    const key=btn(mobile?null:'模型与密钥',openKey,{icon:icon('key'),size:'md',className:'fp-key',
      title:'模型与密钥','aria-label':'模型与密钥',tint:hasKey?'#245bcc':undefined})
    if(mobile) return h('header',{className:'mobile-nav'},brand,h(TabBar,{...nav,items:pages}),key)
    return h(Sidebar,{...nav,collapsible:'none',className:'main-nav'},
      h(SidebarHeader,null,h('div',{className:'product'},brand,h('span',null,'FlowPilot'))),
      h(SidebarContent,null,h(SidebarGroup,null,h(SidebarGroupContent,null,
        h(SidebarMenu,null,...pages.map(item=>h(SidebarMenuItem,{key:item.value},
          h(SidebarMenuButton,{value:item.value},item.icon,h('span',null,item.label)))))))),
      h(SidebarFooter,null,key))
  }

  return function Shell(props) {
    const {navigation:nav} = props
    const models=useModels(), profile=models.active
    const [mode,setMode]=useState('online')
    const online=mode==='online'
    const resume=useRef(false)
    const unsaved=useRef(false)
    const [switchTo,requestSwitch]=useState(null)
    const [destination,show]=useState({})
    const [page,go] = useState(0)
    // Workspace remounts per project. The tool rail belongs to this window.
    const [railFolded,setRailFolded] = useState(true)
    const railScroll = useRef({content:0,projects:0})
    const [modal,setModal] = useState('')
    const [replaceDraft,askReplace] = useState(null)
    const [task,setTask] = useState('')
    const [file,setFile] = useState(null)
    const [query,search] = useState('')
    const [name,rename] = useState('')
    const [busy,wait] = useState(false)
    const [error,fail] = useNotice(React)
    const [trial,setTrial] = useState(false)
    const [recent,setRecent] = useState({})
    const picker = useRef(null), sky = useRef(null)
    React.useLayoutEffect(()=>paintSky(sky.current),[])
    useEffect(()=>installPressMotion(sky.current.parentElement),[])
    const pageRef=useRef(page)
    pageRef.current=page
    useEffect(()=>{
      const onMsg = e => {
        if (e.origin === window.location.origin && e.data?.type === 'fp-open-key') {
          fail(''); resume.current = false; models.edit(profile)
        }
      }
      window.addEventListener('message', onMsg)
      return () => window.removeEventListener('message', onMsg)
    },[profile])
    const guide=useGuide({isHome:()=>pageRef.current===0,file,mode,task,setTask,profile,refresh:nav.refresh,openProject:(id,results,draft)=>{
      setFile(null);setTask('');open(id,results,false,draft)
    }})
    const [history,setHistory]=useState(null)
    useEffect(()=>{
      if(page!==3)return
      let stale=false
      setHistory(null)
      guide.flush().then(()=>request('/conversations')).then(items=>{
        if(!stale)setHistory(items)
      }).catch(()=>{if(!stale)fail('无法读取对话历史。')})
      return ()=>{stale=true}
    },[page,guide.step])
    async function resumeChat(id){
      if(guide.busy||busy)return
      wait(true)
      try{
        const record=await request('/conversations/'+id)
        const files=record.project_id?await request('/projects/'+record.project_id+'/files'):[]
        const last=record.turns.at(-1)
        const attachment=files.find(f=>last?.asset_id?f.id===last.asset_id:f.name===last?.file)
        setFile(attachment?{...attachment,projectId:record.project_id}:null)
        setMode('online');setTask('');guide.restore(record);go(0)
      }catch{fail('无法打开这条对话，请重试。')}
      finally{wait(false)}
    }
    const desk = page === 1
    const [codeMounted, setCodeMounted] = useState(page === 4)
    useEffect(() => {
      if (page === 4) setCodeMounted(true)
    }, [page])
    const chatting=page===0 && guide.turns.length>0
    const blocked=busy || nav.managing || guide.busy
    const locked=blocked || !!guide.plan || guide.step==='share'
    const input=useRef(null)
    React.useLayoutEffect(()=>{
      if(input.current){
        input.current.style.height='auto'
        input.current.style.height=Math.min(input.current.scrollHeight,160)+'px'
      }
    },[task,online,page,chatting])
    function newChat(){
      guide.reset();setFile(null);setTask('');fail('')
      requestAnimationFrame(()=>input.current?.focus())
    }
    function sendKey(e){
      if(e.key!=='Enter'||e.shiftKey||e.nativeEvent.isComposing||e.keyCode===229)return
      e.preventDefault()
      if(!e.repeat)start()
    }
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
    const close=()=>{if(!busy){setModal('');fail('')}}
    useEffect(()=>{ window.scrollTo(0,0) },[page])
    function open(id,results=false,confirmed=false,draft=null) {
      if(id===nav.selected&&!results&&!draft){go(1);return}
      if(unsaved.current&&!confirmed){requestSwitch({id,results,draft});return}
      if(id!==nav.selected) nav.choose(id)
      show({id,results,draft,version:crypto.randomUUID()})
      go(1)
    }
    function blank(){fail('');rename('');setModal('blank')}
    function start() {
      if(blocked||guide.step==='retry')return
      fail('')
      if(!online&&!file){picker.current.click();return}
      if(online&&!task.trim())return
      if(online&&(!profile.key || !profile.model)){
        resume.current=true
        models.edit(profile)
        return
      }
      guide.prepare()
      requestAnimationFrame(()=>input.current?.focus())
    }
    async function create(event) {
      event.preventDefault()
      if(busy || !name.trim()) return
      wait(true)
      try {
        const project=await request('/projects','POST',{name:name.trim()})
        await nav.refresh()
        open(project.id)
        setModal('')
      }catch(err){fail(String(err))}
      finally{wait(false)}
    }
    function chooseFile(event) {
      const f=event.target.files[0]
      event.target.value=''
      if(!f) return
      const problem=documentError(f)
      if(problem)return fail(problem)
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
        h(Navigation,{page,go,openKey:()=>{fail('');resume.current=false;models.edit(profile)},hasKey:!!profile.key}),
        h(SidebarInset,{className:'fp-inset'},
      codeMounted && h('iframe',{src:'/workbench/?embedded=1',className:'fp-code-frame',title:'代码工作台',allowTransparency:'true',hidden:page!==4,style:{display:page===4?'block':'none'}}),
      page===5 && h(Collaboration,{models}),
      !desk && page!==4 && page!==5 && h('main',{key:page,className:'fp-home'+(chatting?' chat-screen':'')},
        page===0 && h(React.Fragment,null,
          chatting?h(Guide,{guide,tools:props.tools,mode,logo,newChat}):h(React.Fragment,null,
            h('h1',null,'有什么可以帮你？'),
            h('p',{className:'fp-route-hint'},'整理文档、生成报告可直接使用；要理解或修改本地 Git 代码，请从左侧进入「代码工作台」。')
          ),
          (models.warning||guide.saveError)&&h('p',{role:'alert'},models.warning||guide.saveError),
          (!chatting||online)&&h('div',{className:'fp-prompt'},
            h(Glass,{className:'prompt-surface','aria-hidden':true}),
            !chatting&&h(glass.SegmentedControl,{className:'task-modes','aria-label':'任务类型',items:modes,value:mode,
              onValueChange:value=>{fail('');setMode(value)}}),
            online?h('textarea',{ref:input,rows:1,'aria-label':'输入消息',placeholder:chatting?'继续提问或补充要求…':'输入问题，或告诉我你想怎样处理文件…',
              maxLength:2000,value:task,onChange:e=>setTask(e.target.value),onKeyDown:sendKey}):
              h('div',{className:'local-help'},
                h('strong',null,mode==='review'?'检查需求风险，生成验收建议':'把文档原文整理为 Markdown 报告'),
                h('p',null,mode==='review'?'选择用 R1、R2 或数字编号的需求文档。按本地规则评审，无需密钥。':'提取文件文字并加上标题，保留原文，不做 AI 总结。无需密钥。')),
            h('div',{className:'fp-tools'},
              h('input',{type:'file',hidden:true,ref:picker,accept:documentTypes,onChange:chooseFile}),
              btn(h('span',{className:'file-caption'},file?file.name:'添加文件'),()=>picker.current.click(),
                {size:'md',disabled:locked,icon:icon('clip'),title:file?.name||documentHint}),
              file&&btn('×',()=>setFile(null),{size:'sm',disabled:locked,'aria-label':'移除文件'}),
              online&&h(Selectors,{models,disabled:locked}),
              online&&!profile.key&&btn('设置密钥',()=>models.edit(profile),{size:'sm',disabled:locked}),
              online?guide.step==='preparing'?
                btn(null,guide.stop,{className:'prepare-task chat-stop',variant:'filled',icon:icon('stop'),'aria-label':'停止生成',title:'停止生成'}):
                btn(null,start,{className:'prepare-task chat-send',variant:'filled',icon:icon('up'),'aria-label':'发送消息',
                  title:'发送消息（Enter），Shift + Enter 换行',disabled:blocked||guide.step==='retry'||!task.trim()}):
                btn('预览计划',start,{className:'prepare-task',variant:'filled',disabled:blocked||!file}))),
          !chatting&&guide.memOpen&&h(MemoryPanel,{guide}),
          !chatting&&h('div',{className:'fp-examples',style:{justifyContent:'flex-end'}},
            btn('记忆',()=>{guide.setMemOpen(!guide.memOpen);if(!guide.memOpen)guide.loadMemories()},{size:'md'}),
            btn('高级编辑',blank,{icon:icon('flow')}))),
        page===3&&h(React.Fragment,null,
          heading('对话历史',btn('新对话',()=>{newChat();setMode('online');go(0)},{icon:icon('new'),disabled:blocked})),
          !history?h('p',null,'正在读取…'):!history.length?h('p',null,'还没有对话'):history.map(item=>
            h('div',{key:item.id,className:'history-entry'},
              h('button',{type:'button',className:'fp-row',disabled:blocked,onClick:()=>resumeChat(item.id)},
                icon('clock'),h('span',null,item.title),h('small',null,new Date(item.updated).toLocaleString('zh-CN',{hour12:false}))),
              item.project_id&&btn('打开项目',()=>open(item.project_id),{size:'sm',disabled:blocked})))),
        (page===0||page===2)&&!chatting&&h(React.Fragment,null,
        (page===2||rows.length>0)&&heading(page===2?'我的项目':'最近创建',page===2?
          btn('新建项目',blank,{size:'md',icon:icon('new'),disabled:blocked}):
          btn('全部项目',()=>go(2),{size:'md'})),
        page===2 && h(SearchField,{className:'fp-search',placeholder:'搜索项目…','aria-label':'搜索我的项目',value:query,onValueChange:search}),
        ...rows.map(p=>row(p.id,p.name,page===0?recent[p.id]:p.id===nav.selected?'当前项目':'')),
        !rows.length && page===2 && h('p',null,query?'没有匹配的项目':'还没有项目，可以先打开下方示例。'),
        heading('示例回放'),
        ...['team','course','requirements','branches'].map(id=>row(id,samples[id].name,'',true)))),
      h('div',{className:'fp-work',inert:desk?undefined:'','aria-hidden':!desk},
        h(Workspace,{...props,RunActions,unsaved,apiKey:profile.key,connection:connectionFor(profile),providerName:profile.name,
          openSettings:()=>models.edit(profile),DraftButton,railFolded,setRailFolded,railScroll,
          confirmReplace:apply=>askReplace(()=>apply),
          initialPlan:destination.id===nav.selected?destination.draft:null,
          key:nav.selected+':'+(destination.id===nav.selected?destination.version:''),
          initialResults:destination.id===nav.selected&&destination.results})))),
      h(Modal,{className:'fp-dialog',open:!!replaceDraft,title:'用草稿替换当前画布？',
        onOpenChange:v=>{if(!v)askReplace(null)},closeButton:false,
        footer:h(React.Fragment,null,
          btn('取消',()=>askReplace(null)),
          btn('替换画布',()=>{replaceDraft?.();askReplace(null)},{variant:'filled'}))},
        h('p',null,'未保存的编辑将丢失。载入草稿后可以继续编辑，流程不会自动运行。')),
      h(Modal,{className:'fp-dialog',open:!!switchTo,title:'当前画布有未保存的编辑',
        onOpenChange:v=>{if(!v)requestSwitch(null)},closeButton:false,
        footer:h(React.Fragment,null,
          btn('返回编辑',()=>{requestSwitch(null);go(1)}),
          btn('放弃编辑并切换',()=>{open(switchTo.id,switchTo.results,true,switchTo.draft);requestSwitch(null)}))},
        h('p',null,'切换项目会丢失当前画布的修改。可以先返回保存，再从“我的项目”打开新任务。')),
      models.draft&&h(Settings,{models,close:()=>{models.edit(null);resume.current=false},
        onSave:chosen=>{
          if(resume.current&&chosen.key&&chosen.model)guide.prepare(chosen)
          resume.current=false
        }}),
      page!==0 && ['running','failed','retry','done'].includes(guide.step) &&
        h('div',{className:'fp-run-status',role:'status'},
          btn({running:'后台运行中 · 查看进度',failed:'任务失败 · 查看并重试',retry:'查询运行状态',done:'任务完成 · 查看结果'}[guide.step],
            ()=>go(0),{variant:'filled'})),
      !modal && error && h('div',{role:'alert',className:'fp-warning'},error,btn('关闭',()=>fail(''))),
      h(TrialDialog,{open:trial,close:()=>setTrial(false),refresh:nav.refresh,openProject:open}),
      h(Modal,{className:'fp-dialog',open:!!modal,onOpenChange:open=>{if(!open)close()},size:'lg',
        closeButton:false,dismissible:!busy,title:'新建项目',
        footer:h(React.Fragment,null,btn('取消',close,{disabled:busy}),
          h(Button,{type:'submit',form:'fp-project-form',variant:'filled',loading:busy,disabled:!name.trim()},'创建'))},
        h('form',{id:'fp-project-form',onSubmit:create},
          h(Input,{placeholder:'项目名称','aria-label':'新项目名称',maxLength:100,value:name,onValueChange:rename}),
          error && h('p',{role:'alert'},error))))
  }
}
