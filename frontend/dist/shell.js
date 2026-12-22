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
import {createCollaborationMap} from './collaboration-map.js'
import {createConflictAgent} from './conflict-agent.js'
import {createConflictFeedback} from './conflict-chat.js'
import {createMainAgents, request as workbenchRequest} from './main-agents.js'
import {createMainAgentRules} from './main-agent-rules.js'
import {loadUiSettings, useUiSettings, createUnifiedSettings} from './app-settings.js'
import {createHomeCode} from './home-code.js'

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
  merge:'M6 7v10M6 7a2.5 2.5 0 1 1 .01 0M6 22a2.5 2.5 0 1 1 .01 0M18 17a2.5 2.5 0 1 0 .01 0M18 17C18 9 6 15 6 7',
  flow:'M3 3H10V10H3ZM14 14H21V21H14ZM10 6H18V14',
  clock:'M3 12a9 9 0 1 0 0-.1M12 7V12L16 14',
  code:'M8 9l-3 3 3 3M16 9l3 3-3 3M14 6l-4 12',
  branch:'M6 4v12a3 3 0 0 0 3 3h3M6 9h6a3 3 0 0 1 3 3v1M6 21a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM15 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z',
  settings:'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1Z'
}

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
  
  const {useModels,Selectors,Settings,ModelSettingsForm}=createModelSettings(React,glass,Choice,request)
  const UnifiedSettings = createUnifiedSettings(React, glass, Choice, ModelSettingsForm)
  const RunActions=createRunActions(React,glass)
  const {useGuide,Guide,MemoryPanel}=createGuide(React,glass,request,upload)
  const TrialDialog = createTrialDialog(React,glass,request)
  const Kanban=createKanban(React,glass,request,Choice)
  const GitTree=createGitTree(React,glass,request,Choice)
  const CollaborationMap=createCollaborationMap(React,glass,workbenchRequest)
  const ConflictAgent=createConflictAgent(React,glass,Choice,workbenchRequest)
  const {useConflictSessions, ReviewNotice}=createConflictFeedback(React,glass,workbenchRequest)
  const MainAgents=createMainAgents(React,glass,Choice)
  const MainAgentRules=createMainAgentRules(React,glass,Choice)
  const {useHomeCode, BindRepoModal, HomeCodeThread} = createHomeCode(React, glass, Choice)

  const logo = h('svg',{viewBox:'0 0 40 40',fill:'currentColor','aria-hidden':true},
    h('path',{d:'M4 35V15Q4 4 15 4H37L30 12H16Q12 12 12 16V27ZM16 16H31L24 24H16Z'}))
  const compact=matchMedia('(max-width:740px)')

  const deliverySteps = [
    ['选择仓库', '需求看板', 5, '先打开「项目仓库」，选中本地 Git 仓库。小组协作时选择 GitHub Issues，确认登录账号后同步需求。', '看板顶部显示正确的项目名，列表中能找到目标需求。'],
    ['领取需求', '需求看板', 5, '阅读待办卡的要求与依赖。点击「领取」，核对分支名和工作树根目录后确认。工作树是这条需求独立的开发目录。', '卡片进入「开发中」，显示对应分支和目录。落后的 main 会在工作树干净时自动快进。若主线分叉或有本地改动，先到 Git 树处理。'],
    ['配置执行器', 'Agent 规则', 7, '在「执行器」中点「添加执行器」，将已配置的模型或 CLI 加入规则表。按任务选择只读或可修改权限。', '返回主 Agent，选中对应需求，选择主执行器。只读模式可以分析代码，不能修改文件。'],
    ['开始协作', '主 Agent', 6, '进入会话，说明目标、允许修改的范围和验收条件。需要分工时，在「任务路由」检查子任务是否有可用执行器。', '发送后查看进度、子任务和最终回复。发现失败时展开详情，修正后再发送。'],
    ['核对与验收', 'Git 树', 8, '在工作树管理中核对需求分支和路径，逐项查看差异。在对应目录运行项目测试，并按需求手工验证。', '记录测试结果和未解决问题。检查改动中没有密钥、本地数据库或其他需求的文件。'],
    ['提交与交付', '主 Agent', 6, '先在主 Agent 会话点「Commit」：调用该需求绑定的主 Agent 执行器和模型，以当前未提交改动的真实差异为主、最近对话为辅生成提交标题和说明。再点「PR」：综合当前分支相对 main 的全部 commit 与完整代码差异生成标题和正文，写明新增、修改、删除的功能、兼容性与测试结果。分析在临时只读会话中进行，不写入原对话；PR 创建或更新成功后需求自动进入「待合并」。', '在「待合并」卡片点击 PR，进入冲突合并 Agent。核对测试后合并，需求自动进入「已完成」，之后可在主会话清理工作树。'],
  ]

  function DeliveryGuide({start, close, jump}) {
    const [index, select] = useState(start)
    const [title, destination, target, instructions, check] = deliverySteps[index]
    return h(Modal, {className:'fp-dialog fp-delivery', open:true, title:'从领取到交付',
      onOpenChange: open => { if (!open) close() },
      footer:h(React.Fragment,null,
        btn('上一步',()=>select(index-1),{disabled:!index}),
        index < deliverySteps.length-1 ? btn('下一步',()=>select(index+1)) : btn('关闭指南',close),
        btn('前往'+destination,()=>jump(target),{variant:'filled'}))},
      h('div',{className:'fp-delivery-layout'},
        h('nav',{'aria-label':'交付步骤'},deliverySteps.map(([name],i)=>
          h('button',{key:name,type:'button','aria-current':i===index?'step':undefined,onClick:()=>select(i)},
            h('span',null,'0'+(i+1)),name))),
        h('section',{'aria-live':'polite'},
          h('small',null,'步骤 ',index+1,' / ',deliverySteps.length),
          h('h3',null,title),
          h('p',null,instructions),
          h('div',{className:'fp-checkpoint'},h('strong',null,'如何确认'),h('p',null,check)))))
  }

  function Navigation({page,go,openSettings,proMode,openGuide}) {
    const [mobile,setMobile]=useState(compact.matches)
    const strip=useRef(null)
    useEffect(()=>{
      if(mobile) strip.current?.querySelector('[aria-selected=true]')?.scrollIntoView({block:'nearest',inline:'nearest'})
    },[mobile,page])
    useEffect(()=>{
      const resize=()=>setMobile(compact.matches)
      compact.addEventListener('change',resize)
      return ()=>compact.removeEventListener('change',resize)
    },[])

    // 0: 首页, 1: 流程图, 2: 项目, 3: 对话历史, 4: 协作工作台,
    // 5: 需求看板, 6: 主 Agent, 7: Agent 规则, 8: Git 树, 9: 冲突合并 Agent
    const allPages = [
      {value: '8', label: 'Git 树', icon: icon('branch')},
      {value: '5', label: '需求看板', icon: icon('list')},
      {value: '7', label: 'Agent 规则', icon: icon('key')},
      {value: '6', label: '主 Agent', icon: icon('flow')},
      {value: '9', label: mobile ? '冲突合并' : '冲突合并 Agent', icon: icon('merge')},
      {value: '0', label: '首页', icon: icon('new')},
      {value: '1', label: '流程图', icon: icon('flow')},
      {value: '4', label: '协作工作台', icon: icon('code')},
      {value: '2', label: '项目', icon: icon('folder')},
      {value: '3', label: '对话历史', icon: icon('clock')}
    ]

    const activePages = proMode
      ? allPages
      : allPages.filter(item => item.value !== '3')

    const nav={value:String(page),onValueChange:v=>go(Number(v)),'aria-label':'主导航'}
    const brand=btn(null,()=>go(0),{className:'fp-brand',icon:logo,title:'FlowPilot','aria-label':'FlowPilot',tint:'#4176e6'})
    const settingsBtn = btn(mobile?null:'设置',openSettings,{icon:icon('settings'),size:'md',className:'fp-key',
      title:'统一设置','aria-label':'统一设置'})

    if(mobile) return h('header',{className:'mobile-nav'},brand,
      h('div',{ref:strip,className:'mobile-pages'},h(TabBar,{...nav,items:activePages})),settingsBtn)
    return h(Sidebar,{...nav,collapsible:'none',className:'main-nav'},
      h(SidebarHeader,null,h('div',{className:'product'},brand,h('span',null,'FlowPilot'))),
      h(SidebarContent,null,h(SidebarGroup,null,h(SidebarGroupContent,null,
        h(SidebarMenu,null,...activePages.map(item=>h(SidebarMenuItem,{key:item.value},
          h(SidebarMenuButton,{value:item.value},item.icon,h('span',null,item.label)))))))),
      h(SidebarFooter,null,btn('使用指南',openGuide,{className:'fp-key',size:'md',icon:icon('list')}),settingsBtn))
  }

  return function Shell(props) {
    const {navigation:nav} = props
    const models=useModels(), profile=models.active
    const {settings, updateSettings} = useUiSettings(React)
    const proMode = settings.proMode

    const [mode,setMode]=useState(settings.homeMode || 'online')
    const online = mode === 'online'
    useEffect(() => {
      setMode(settings.homeMode || 'online')
    }, [settings.homeMode])

    const homeCode = useHomeCode({
      codeTool: settings.codeTool,
      openSettings: () => setSettingsOpen(true)
    })

    const resume=useRef(false)
    const unsaved=useRef(false)
    const [switchTo,requestSwitch]=useState(null)
    const [destination,show]=useState({})
    const [page,go] = useState(0)
    const [guideStep,setGuideStep] = useState(null)
    const openGuide = () => setGuideStep(({5:1,6:3,7:2,8:4,9:5})[page] ?? 0)
    const [mainAgentTarget,setMainAgentTarget] = useState('')
    const [conflictReqId,setConflictReqId] = useState('')
    const [conflictSessionId,setConflictSessionId] = useState('')
    const conflictSessions=useConflictSessions(page===9)
    const [mainAgentView,setMainAgentView] = useState('conversation')
    const openConflictAgent = React.useCallback(cardOrId => { const id=typeof cardOrId==='object'?(cardOrId.requirement_id||cardOrId.id):cardOrId; setConflictSessionId('');setConflictReqId(String(id||''));go(9) }, [])
    const openConflictSession = React.useCallback(id => {
      setConflictReqId('')
      setConflictSessionId(id)
      go(9)
    }, [])
    const openMainAgent = React.useCallback((id,configured=true) => {
      setMainAgentTarget(String(id || ''))
      setMainAgentView(configured?'conversation':'setup')
      go(6)
    }, [])

    useEffect(() => {
      const onCustomEvent = e => {
        if (e.detail?.agentId) {
          openMainAgent(e.detail.agentId, true)
        }
      }
      window.addEventListener('fp-open-main-agent', onCustomEvent)
      return () => window.removeEventListener('fp-open-main-agent', onCustomEvent)
    }, [openMainAgent])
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
    
    // Unified settings modal state
    const [settingsOpen, setSettingsOpen] = useState(false)
    const [settingsInitialTab, setSettingsInitialTab] = useState('general')

    const picker = useRef(null), sky = useRef(null), codeFrameRef = useRef(null)
    React.useLayoutEffect(()=>paintSky(sky.current),[])
    useEffect(()=>installPressMotion(sky.current.parentElement),[])
    const pageRef=useRef(page)
    pageRef.current=page

    useEffect(()=>{
      const onMsg = e => {
        if (e.origin === window.location.origin) {
          if (e.data?.type === 'fp-open-key') {
            setSettingsInitialTab('models')
            setSettingsOpen(true)
          }
        }
      }
      window.addEventListener('message', onMsg)
      return () => window.removeEventListener('message', onMsg)
    },[])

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
    const [collaborationView,setCollaborationView] = useState('map')
    const showCode = page === 4 && collaborationView === 'code'
    const [codeMounted, setCodeMounted] = useState(false)
    useEffect(() => {
      if (showCode) setCodeMounted(true)
    }, [showCode])

    const chatting=page===0 && (guide.turns.length>0 || homeCode.activeRun)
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
      homeCode.cancelRun()
      requestAnimationFrame(()=>input.current?.focus())
    }

    function sendKey(e){
      if(e.key!=='Enter'||e.shiftKey||e.nativeEvent.isComposing||e.keyCode===229)return
      e.preventDefault()
      if(!e.repeat)start()
    }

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
      // 如果用户选中了代码项目，并且当前在首页，调用 homeCode.submitCodePrompt
      if (homeCode.selectedRepoId) {
        if (!task.trim()) return
        homeCode.submitCodePrompt(task)
        setTask('')
        return
      }

      if(!online&&!file){picker.current.click();return}
      if(online&&!task.trim())return
      if(online&&(!profile.key || !profile.model)){
        setSettingsInitialTab('models')
        setSettingsOpen(true)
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

    // Repo choice items for the Home dropdown
    const repoChoiceItems = [
      {value: '', label: '📁 通用对话'},
      ...homeCode.repos.map(r => {
        const rawPath = String(r.root || r.path || r.name || r.id || '')
        const shortLabel = r.name || rawPath.replace(/[\\/]+$/, '').split(/[/\\]/).pop() || String(r.id)
        return {value: String(r.id), label: shortLabel, title: rawPath}
      }),
      {value: 'add_repo', label: '＋ 添加本地代码项目'}
    ]

    return h('div',{className:'fp-shell'+(desk?' is-desk':''),'data-theme':'light','data-page':page},
      h('canvas',{ref:sky,width:1440,height:900,className:'fp-sky','data-glisse-backdrop':'','aria-hidden':true}),
      h(SidebarProvider,{shortcut:false,breakpoint:0},
        h(Navigation,{page,go,proMode,openGuide,openSettings:()=>{setSettingsInitialTab('general');setSettingsOpen(true)}}),
        h(SidebarInset,{className:'fp-inset'},
          // 右上角轻量历史按钮 (仅在非desk非workbench页展示，或按需常驻)
          page===0 && h('div',{className:'fp-top-actions',style:{position:'absolute',top:'20px',right:'24px',zIndex:10}},
            compact.matches && btn('使用指南',openGuide,{size:'sm'}),
            !chatting && btn(guide.memOpen?'收起记忆':'记忆',()=>{guide.setMemOpen(!guide.memOpen);if(!guide.memOpen)guide.loadMemories()},{size:'sm',variant:'outline'}),
            btn('历史',()=>go(3),{size:'sm',variant:'outline',icon:icon('clock'),title:'查看对话历史'})
          ),
          (page===4 || codeMounted) && h('section',{className:'collab-page collab-workbench',hidden:page!==4},
            page===4 && h('div',{className:'collab-head'},
              h('div',{className:'collab-title'},h('h1',null,'协作工作台')),
              h(glass.SegmentedControl,{className:'collab-switch',size:'lg',
                items:[{value:'map',label:'协作流程'},{value:'code',label:'代码工作台'}],
                value:collaborationView,onValueChange:setCollaborationView,'aria-label':'协作工作台视图'})),
            page===4 && !showCode && h(CollaborationMap,{onOpenMainAgent:openMainAgent,onOpenConflictSession:openConflictSession}),
            codeMounted && h('iframe',{src:'/workbench/?embedded=1',className:'fp-code-frame',title:'代码工作台',allowTransparency:'true',hidden:!showCode})),
          page===5 && h('section',{className:'collab-page'},
            h(Kanban,{models, onOpenConflictAgent:openConflictAgent, onGuide:openGuide, onGit:()=>go(8), onOpenMainAgent:openMainAgent})),
          page===6 && h(MainAgents,{initialAgentId:mainAgentTarget,sideChatApiReady:Boolean(profile?.model && profile?.key),onSessionChange:setMainAgentTarget,onOpenAgentRules:id=>{setMainAgentTarget(id);go(7)},view:mainAgentView,onViewChange:setMainAgentView,onOpenKanban:()=>go(5)}),
          page===7 && h(MainAgentRules,{onOpenMainAgents:()=>openMainAgent(mainAgentTarget,true)}),
          page===8 && h('section',{className:'collab-page'},h(GitTree,{models})),
          page===9 && h('div',{className:'ca-page'},h(ConflictAgent,{
            initialRequirementId:conflictReqId,onConsumedRequirement:()=>setConflictReqId(''),
            initialSessionId:conflictSessionId,onConsumedSession:()=>setConflictSessionId(''),
            sessionIndex:conflictSessions,onOpenKanban:()=>go(5)
          })),
          !desk && page<4 && h('main',{key:page,className:'fp-home'+(chatting?' chat-screen':'')},
            page===0 && h(React.Fragment,null,
              chatting?h(React.Fragment,null,
                h('div',{className:'chat-header-minimal',style:{marginBottom:'16px',display:'flex',justifyContent:'space-between',alignItems:'center'}},
                  h('h2',{style:{fontSize:'20px',fontWeight:'600'}}, '有什么可以帮你？'),
                  btn('新对话',newChat,{size:'sm',variant:'outline'})
                ),
                h(Guide,{guide,tools:props.tools,mode,logo,newChat}),
                h(HomeCodeThread,{
                  activeRun: homeCode.activeRun,
                  onConfirm: homeCode.confirmRun,
                  onCancel: homeCode.cancelRun,
                  onSwitchToEdit: homeCode.switchToEditWithPlan,
                  onAcceptChange: homeCode.acceptChange,
                  onDiscardChange: homeCode.discardChange
                })
              ):h(React.Fragment,null,
                h('h1',null,'有什么可以帮你？'),
                homeCode.activeRun && h(HomeCodeThread,{
                  activeRun: homeCode.activeRun,
                  onConfirm: homeCode.confirmRun,
                  onCancel: homeCode.cancelRun,
                  onSwitchToEdit: homeCode.switchToEditWithPlan,
                  onAcceptChange: homeCode.acceptChange,
                  onDiscardChange: homeCode.discardChange
                })
              ),
              (models.warning||guide.saveError||homeCode.error||error)&&h('div',{role:'alert',className:'fp-inline-notice',style:{padding:'10px 14px',marginBottom:'12px',borderRadius:'8px',background:'#fef2f2',color:'#dc2626',border:'1px solid #fecaca',fontSize:'13px',display:'flex',justifyContent:'space-between',alignItems:'center'}},
                h('span',null,models.warning||guide.saveError||homeCode.error||error),
                btn('×',()=>fail(''),{size:'sm'})
              ),
              homeCode.notice&&h('div',{role:'status',className:'fp-inline-notice',style:{padding:'10px 14px',marginBottom:'12px',borderRadius:'8px',background:'#f0fdf4',color:'#059669',border:'1px solid #bbf7d0',fontSize:'13px',display:'flex',justifyContent:'space-between',alignItems:'center'}},
                h('span',null,homeCode.notice),
                btn('×',()=>homeCode.setNotice(''),{size:'sm'})
              ),
              (!chatting||online)&&h('div',{className:'fp-prompt',style:{background:'rgba(255,255,255,0.85)',backdropFilter:'blur(12px)',borderRadius:'16px',padding:'12px',border:'1px solid rgba(229,231,235,0.8)'}},
                h(Glass,{className:'prompt-surface','aria-hidden':true}),
                // 对话框底部工具栏极简 3 件套
                h('textarea',{ref:input,rows:1,'aria-label':'输入消息',placeholder:homeCode.selectedRepoId?(homeCode.codeAction==='ask'?'输入你想向代码库询问的问题…':'输入你想实现的修改要求…'):(chatting?'继续提问或补充要求…':'输入问题，或告诉我你想怎样处理文件…'),
                  maxLength:2000,value:task,onChange:e=>setTask(e.target.value),onKeyDown:sendKey}),
                h('div',{className:'fp-tools',style:{display:'flex',alignItems:'center',gap:'8px',marginTop:'8px',flexWrap:'wrap'}},
                  // 1. [📁 通用对话 / <项目名> ▾]
                  h(Choice,{
                    'aria-label':'选择项目或通用对话',
                    value: String(homeCode.selectedRepoId || ''),
                    items: repoChoiceItems,
                    onValueChange: id => {
                      if (id === 'add_repo') {
                        homeCode.setShowBindModal(true)
                      } else {
                        homeCode.setSelectedRepoId(id)
                      }
                    }
                  }),
                  // 2. 选了代码项目时显示 [问代码 | 改代码]；未选项目时显示 [📎 添加文件]
                  homeCode.selectedRepoId ? h(glass.SegmentedControl,{
                    'aria-label':'代码模式',
                    items: [{value:'ask',label:'问代码'},{value:'edit',label:'改代码'}],
                    value: homeCode.codeAction,
                    onValueChange: homeCode.setCodeAction
                  }) : h(React.Fragment,null,
                    h('input',{type:'file',hidden:true,ref:picker,accept:documentTypes,onChange:chooseFile}),
                    btn(h('span',{className:'file-caption'},file?file.name:'添加文件'),()=>picker.current.click(),
                      {size:'md',disabled:locked,icon:icon('clip'),title:file?.name||documentHint}),
                    file&&btn('×',()=>setFile(null),{size:'sm',disabled:locked,'aria-label':'移除文件'})
                  ),
                  // 2.5 模型供应商 & 具体模型选择（通用在线对话模式）
                  !homeCode.selectedRepoId && online && h(Selectors,{
                    models,
                    disabled: locked,
                    onOpenSettings: () => {
                      setSettingsInitialTab('models')
                      setSettingsOpen(true)
                    }
                  }),
                  // 2.6 思考强度 4 档滑块（默认 / 低 / 中 / 高）
                  (homeCode.selectedRepoId || online) && (() => {
                    const levels = ['auto', 'low', 'medium', 'high']
                    const levelLabels = ['默认', '低', '中', '高']
                    const idx = Math.max(0, levels.indexOf(settings.reasoningEffort || 'auto'))
                    return h('div', {className: 'fp-effort-slider', title: '调整模型思考强度（默认 / 低 / 中 / 高）'},
                      h('span', {
                        className: 'fp-effort-label',
                        onClick: () => updateSettings({reasoningEffort: levels[(idx + 1) % levels.length]})
                      }, '思考 · ' + levelLabels[idx]),
                      h('input', {
                        type: 'range',
                        min: 0,
                        max: 3,
                        step: 1,
                        value: idx,
                        disabled: locked,
                        'aria-label': '思考强度',
                        onChange: e => updateSettings({reasoningEffort: levels[Number(e.target.value)] || 'auto'})
                      })
                    )
                  })(),
                  // 3. 最右侧 [↑] 发送按钮
                  homeCode.selectedRepoId ? btn(null,()=> {
                    if(!task.trim())return;
                    homeCode.submitCodePrompt(task);
                    setTask('');
                  },{className:'prepare-task chat-send',variant:'filled',icon:icon('up'),'aria-label':'发送代码任务',disabled:!task.trim()}) :
                  (online? (
                    guide.step==='preparing'?
                      btn(null,guide.stop,{className:'prepare-task chat-stop',variant:'filled',icon:icon('stop'),'aria-label':'停止生成',title:'停止生成'}):
                      btn(null,start,{className:'prepare-task chat-send',variant:'filled',icon:icon('up'),'aria-label':'发送消息',
                        title:'发送消息（Enter），Shift + Enter 换行',disabled:blocked||guide.step==='retry'||!task.trim()})
                  ): btn('预览计划',start,{className:'prepare-task',variant:'filled',disabled:blocked||!file}))
                )
              ),
              !chatting && guide.memOpen && h(MemoryPanel,{guide})
            ),
            page===3&&h(React.Fragment,null,
              heading('对话历史',btn('新对话',()=>{newChat();setMode('online');go(0)},{icon:icon('new'),disabled:blocked})),
              !history?h('p',null,'正在读取…'):!history.length?h('p',null,'还没有对话'):history.map(item=>
                h('div',{key:item.id,className:'history-entry'},
                  h('button',{type:'button',className:'fp-row',disabled:blocked,onClick:()=>resumeChat(item.id)},
                    icon('clock'),h('span',null,item.title),h('small',null,new Date(item.updated).toLocaleString('zh-CN',{hour12:false}))),
                  item.project_id&&btn('打开项目',()=>open(item.project_id),{size:'sm',disabled:blocked})))),
            page===2&&h(React.Fragment,null,
              heading('我的项目',btn('新建项目',blank,{size:'md',icon:icon('new'),disabled:blocked})),
              h(SearchField,{className:'fp-search',placeholder:'搜索项目…','aria-label':'搜索我的项目',value:query,onValueChange:search}),
              ...rows.map(p=>row(p.id,p.name,p.id===nav.selected?'当前项目':'')),
              !rows.length && h('p',null,query?'没有匹配的项目':'还没有项目。'),
              heading('示例回放'),
              ...['team','course','requirements','branches'].map(id=>row(id,samples[id].name,'',true)))
          ),
          h('div',{className:'fp-work',inert:desk?undefined:'','aria-hidden':!desk},
            h(Workspace,{...props,RunActions,unsaved,apiKey:profile.key,connection:connectionFor(profile),providerName:profile.name,
              openSettings:()=>{setSettingsInitialTab('models');setSettingsOpen(true)},DraftButton,railFolded,setRailFolded,railScroll,
              confirmReplace:apply=>askReplace(()=>apply),
              initialPlan:destination.id===nav.selected?destination.draft:null,
              key:destination.id===nav.selected?destination.version:nav.selected,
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
      guideStep!==null && h(DeliveryGuide,{start:guideStep,close:()=>setGuideStep(null),jump:target=>{
        setGuideStep(null)
        if(target===6){setMainAgentView('conversation')}
        go(target)
      }}),
      // 统一设置弹窗
      h(UnifiedSettings, {
        open: settingsOpen,
        onClose: () => setSettingsOpen(false),
        initialTab: settingsInitialTab,
        settings,
        updateSettings,
        models,
        onModelSave: (chosen) => {
          if (resume.current && chosen.key && chosen.model) guide.prepare(chosen)
          resume.current = false
        }
      }),
      // 绑定本地代码仓库弹窗
      h(BindRepoModal, {
        open: homeCode.showBindModal,
        onClose: () => homeCode.setShowBindModal(false),
        onBind: homeCode.bindRepoPath,
        onPick: homeCode.pickAndBindRepo,
        pathInput: homeCode.bindPathInput,
        setPathInput: homeCode.setBindPathInput
      }),
      page!==0 && ['running','failed','retry','done'].includes(guide.step) &&
        h('div',{className:'fp-run-status',role:'status'},
          btn({running:'后台运行中 · 查看进度',failed:'任务失败 · 查看并重试',retry:'查询运行状态',done:'任务完成 · 查看结果'}[guide.step],
            ()=>go(0),{variant:'filled'})),
      h(ReviewNotice,{sessions:conflictSessions.sessions,onOpen:id=>{
        setConflictReqId('')
        setConflictSessionId(id)
        go(9)
      }}),
      !modal && error && h('div',{role:'alert',className:'fp-warning'},error,btn('关闭',()=>fail(''))),
      h(TrialDialog,{open:trial,close:()=>setTrial(false),refresh:nav.refresh,openProject:open}),
      h(Modal,{className:'fp-dialog',open:!!modal,onOpenChange:open=>{if(!open)close()},size:'lg',
        closeButton:false,dismissible:!busy,title:'新建项目',
        footer:h(React.Fragment,null,btn('取消',close,{disabled:busy}),
          h(Button,{type:'submit',form:'fp-project-form',variant:'filled',loading:busy,disabled:!name.trim()},'创建'))},
        h('form',{id:'fp-project-form',onSubmit:create},
          h(Input,{placeholder:'项目名称','aria-label':'新项目名称',maxLength:100,value:name,onValueChange:rename}),
          error && h('p',{role:'alert',style:{color:'#dc2626',marginTop:'8px'}},error))))
  }
}
