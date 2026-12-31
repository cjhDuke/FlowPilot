import {createProjectSettings} from './project-settings.js?v=jelly2'
import {createModelSettings} from './model-settings.js'
import {installPressMotion} from './press.js?v=classic1'
import {installDisclosureMotion, installOriginTracker, installOutsideDismiss, wrapAnimatedModal} from './sheet-motion.js'
import {paintSky} from './sky.js?v=jelly8'
import {useNotice} from './notice.js'
import {createKanban, preloadKanban} from './kanban.js?v=jelly8'
import {createGitTree, focusPinsBranch, preloadTopology} from './git-tree.js?v=jelly7'
import {createConflictFeedback} from './conflict-chat.js?v=classic3'
import {createConflictAgent} from './conflict-agent.js?v=jelly9'
import {createMainAgents, request as workbenchRequest} from './main-agents.js'
import {subscribePreviewEvents} from './main-agent-previews.js'
import {CLAIM_NOTICE_EVENT} from './claim-notice.js'
import {createMainAgentRules} from './main-agent-rules.js?v=jelly6'
import {createUnifiedSettings} from './app-settings.js'
import {createUsageGuide} from './usage-guide.js?v=classic2'
import {createPanorama} from './panorama.js'
import {createLogExport} from './log-export.js'
import {
  pendingWorktreeDeleteNotices,
  readWorktreeDeleteNotices,
  rememberWorktreeDeleteNotices,
  resolveWorktreeDeleteNotices,
  subscribeWorktreeDeleteNotices,
  worktreeDeleteNoticeSummary,
} from './worktree-delete-notice.js?v=1'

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
  chart:'M4 19V5M4 19H20M8 15l3-4 3 3 4-6',
  branch:'M6 4v12a3 3 0 0 0 3 3h3M6 9h6a3 3 0 0 1 3 3v1M6 21a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM15 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z',
  download:'M12 3v12m0 0 4-4m-4 4-4-4M4 17v3h16v-3',
  settings:'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1Z'
}

export function createShell(React, Workspace, samples, request, upload, glass, Choice) {
  const {createElement:h, useState, useRef, useEffect} = React
  const {Button, SidebarProvider, Sidebar, SidebarInset,
    SidebarMenu, SidebarMenuItem, SidebarMenuButton, SidebarHeader, SidebarContent, SidebarGroup,
    SidebarGroupContent, SidebarFooter, TabBar} = glass
  const icon = name => h('svg',{viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    strokeWidth:1.7,strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true},h('path',{d:paths[name]}))
  const btn = (label,onClick,props={}) => h(Button,{type:'button',onClick,...props},label)
  const animatedGlass = glass?.Modal ? {...glass, Modal: wrapAnimatedModal(React, glass.Modal)} : glass
  const Modal = animatedGlass?.Modal || glass?.Modal
  const {useModels,ModelSettingsForm}=createModelSettings(React,animatedGlass,Choice,request)
  const UnifiedSettings = createUnifiedSettings(React, animatedGlass, ModelSettingsForm, workbenchRequest)
  const useProjectSettings = createProjectSettings(React, animatedGlass, request, Choice)
  const Kanban=createKanban(React,animatedGlass,request,Choice)
  const Panorama=createPanorama(React,request,Choice,animatedGlass)
  const GitTree=createGitTree(React,animatedGlass,request,Choice)
  const ConflictAgent=createConflictAgent(React,animatedGlass,Choice,workbenchRequest,request)
  const {useConflictSessions, ReviewNotice}=createConflictFeedback(React,animatedGlass,workbenchRequest)
  const MainAgents=createMainAgents(React,animatedGlass,Choice)
  const MainAgentRules=createMainAgentRules(React,animatedGlass,Choice)
  const UsageGuide=createUsageGuide(React,animatedGlass)
  const LogExport=createLogExport(React,animatedGlass,workbenchRequest)

  const logo = h('svg',{viewBox:'0 0 40 40',fill:'currentColor','aria-hidden':true},
    h('path',{d:'M4 35V15Q4 4 15 4H37L30 12H16Q12 12 12 16V27ZM16 16H31L24 24H16Z'}))
  const compact=matchMedia('(max-width:740px)')

  function Navigation({workspace,page,go,openSettings,openLogExport}) {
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

    const allPages = [
      {value: '8', label: 'Git 树', icon: icon('branch')},
      {value: '5', label: '需求看板', icon: icon('list')},
      {value: '7', label: 'Agent 规则', icon: icon('code')},
      {value: '6', label: '主 Agent', icon: icon('flow')},
      {value: '9', label: '冲突合并', title: '冲突合并 Agent', icon: icon('merge')},
      {value: '11', label: '需求分析', icon: icon('chart')}
    ]
    const mobilePages = [...allPages, {value: '10', label: '使用指南', icon: icon('book')}]

    function warmPage(value) {
      const repo = workspace.repo || ''
      if (!repo || typeof request !== 'function') return
      if (String(value) === '8') preloadTopology(request, repo)
      if (String(value) === '5' && workspace.project?.repo) {
        preloadKanban(request, {
          repo: workspace.project.repo,
          source: workspace.project.source || 'local',
          github_remote: workspace.project.github_remote || 'upstream',
        })
      }
    }
    const warmProps = value => ({
      onPointerEnter: () => warmPage(value),
      onFocus: () => warmPage(value),
      onPointerDown: () => warmPage(value),
    })
    function warmMobileTab(event) {
      const tab = event.target?.closest?.('.lg-tab')
      if (!tab) return
      const tabs = Array.from(event.currentTarget.querySelectorAll('.lg-tab-labels > .lg-tab'))
      const item = mobilePages[tabs.indexOf(tab)]
      if (item) warmPage(item.value)
    }
    const mobileWarmProps = {
      onPointerOverCapture: warmMobileTab,
      onFocusCapture: warmMobileTab,
      onPointerDownCapture: warmMobileTab,
    }

    const nav={value:String(page),onValueChange:v=>go(Number(v)),'aria-label':'主导航'}
    const brand=btn(null,()=>go(8),{className:'fp-brand',icon:logo,title:'FlowPilot','aria-label':'FlowPilot',tint:'#4176e6',...warmProps('8')})
    const settingsBtn = btn(mobile?null:'设置',openSettings,{icon:icon('settings'),size:'md',className:'fp-key',
      title:'设置','aria-label':'设置'})
    const guideBtn = btn('使用指南', () => go(10), {
      icon:icon('book'), size:'md',
      className:'fp-key fp-guide-key' + (page===10 ? ' active' : ''),
      title:'使用指南', 'aria-label':'使用指南', 'aria-current': page===10 ? 'page' : undefined})
    const logExportBtn = btn(mobile ? null : '导出日志', openLogExport, {
      icon:icon('download'), size:'md', className:'fp-key fp-log-export-key',
      title:'导出脱敏日志', 'aria-label':'导出脱敏日志'})

    const {project, repo, status} = workspace
    const projectName = repo.split(/[\\/]/).pop()
    const projectLabel = mobile ? null : h('span',{className:'fp-key-label fp-project-label'},
      h('span',{className:'fp-project-tag'},'项目'),
      h('span',{className:'fp-project-name' + (projectName ? '' : ' is-empty')},projectName || '未设置'))
    const projectBtn = btn(projectLabel, () => workspace.open(), {
      className:'fp-key fp-project', size:'md', icon:icon('folder'), disabled:!project,
      'aria-label':'项目设置', title:repo ? '项目设置 · ' + repo : '项目设置'})
    const account = !status ? '检查 GitHub…' : status.unavailable ? 'GitHub 状态未知'
      : status.connected ? '@' + (status.account?.login || 'GitHub')
      : status.needs_reconnect ? '重新登录 GitHub' : '连接 GitHub'
    const accountState = !status ? 'checking' : status.connected ? 'online'
      : (status.needs_reconnect || status.unavailable) ? 'warn' : 'offline'
    const accountDot = h('span',{className:'fp-account-dot is-' + accountState,'aria-hidden':true})
    const accountLabel = mobile ? null : h('span',{className:'fp-key-label fp-account-label'},
      accountDot,
      h('span',{className:'fp-account-key','aria-hidden':true},icon('key')),
      h('span',{className:'fp-account-text'},account))
    const accountBtn = btn(accountLabel, workspace.openAccount, {
      className:'fp-key fp-account is-' + accountState + (status?.connected ? ' connected' : ''),
      size:'md', ...(mobile ? {icon:icon('key')} : {}),
      title:account, 'aria-label':'GitHub 登录状态 · ' + account})

    if(mobile) return h('header',{className:'mobile-nav'},brand,
      h('div',{ref:strip,className:'mobile-pages'},h(TabBar,{...nav,items:mobilePages,...mobileWarmProps})),
      projectBtn,accountBtn,logExportBtn,settingsBtn)
    return h(Sidebar,{...nav,collapsible:'none',className:'main-nav'},
      h(SidebarHeader,null,h('div',{className:'product'},brand,h('span',null,'FlowPilot')),projectBtn),
      h(SidebarContent,null,h(SidebarGroup,null,h(SidebarGroupContent,null,
        h(SidebarMenu,null,...allPages.map(item=>h(SidebarMenuItem,{key:item.value},
          h(SidebarMenuButton,{value:item.value,...warmProps(item.value),...(item.title ? {title:item.title} : {})},item.icon,h('span',null,item.label)))))))),
      h(SidebarFooter,null,accountBtn,guideBtn,logExportBtn,settingsBtn))
  }

  return function Shell(props) {
    const {navigation:nav} = props
    const models=useModels(), profile=models.active
    const [page,go] = useState(8)
    const openGuide = () => go(10)
    const [mainAgentTarget,setMainAgentTarget] = useState('')
    const [conflictSessionId,setConflictSessionId] = useState('')
    const conflictSessions=useConflictSessions(page===9)
    const [mainAgentView,setMainAgentView] = useState('conversation')
    const [previewNotice,setPreviewNotice] = useState(null)
    const [claimNotices,setClaimNotices] = useState([])
    const [shellProgress,setShellProgress] = useState(null)
    const shellProgressVerb = shellProgress?.kind === 'save'
      ? '保存' : shellProgress?.kind === 'create' ? '创建' : '领取'
    const [deleteNoticeItems,setDeleteNoticeItems] = useState([])
    const [deleteReveal,setDeleteReveal] = useState(null)
    const dismissedClaims = useRef(new Set())
    const deleteRevealSeq = useRef(0)
    const openConflictSession = React.useCallback(id => {
      setConflictSessionId(id)
      go(9)
    }, [])
    const openMainAgent = React.useCallback((id,configured=true,view='') => {
      setMainAgentTarget(String(id || ''))
      setMainAgentView(view || (configured?'conversation':'setup'))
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
    useEffect(() => subscribePreviewEvents(event => {
      if (page === 6 && mainAgentView !== 'collab') return
      setPreviewNotice({...event})
    }), [page, mainAgentView])
    useEffect(() => {
      const onClaimNotice = event => {
        const notice = event.detail
        if (!notice?.itemId || !notice.message) return
        if (notice.phase === 'progress' && dismissedClaims.current.has(notice.itemId)) return
        if (notice.phase !== 'progress') dismissedClaims.current.delete(notice.itemId)
        setClaimNotices(current => {
          const index = current.findIndex(item => item.itemId === notice.itemId)
          if (index < 0) return [...current, {...notice}]
          const next = [...current]
          next[index] = {...notice}
          return next
        })
        setShellProgress(current => {
          if (!current || current.itemId !== notice.itemId) return current
          return notice.phase === 'progress' ? {...notice} : null
        })
      }
      window.addEventListener(CLAIM_NOTICE_EVENT, onClaimNotice)
      return () => window.removeEventListener(CLAIM_NOTICE_EVENT, onClaimNotice)
    }, [])
    useEffect(() => {
      if (page === 6 && mainAgentView !== 'collab') setPreviewNotice(null)
    }, [page, mainAgentView])
    const [error,fail] = useNotice(React)
    const workspace = useProjectSettings(fail)
    const [settingsOpen, setSettingsOpen] = useState(false)
    const [logExportOpen, setLogExportOpen] = useState(false)
    const pendingDeleteNotices = pendingWorktreeDeleteNotices(deleteNoticeItems)
    const pendingDeleteKey = pendingDeleteNotices.map(item => item.job_id).join('|')

    useEffect(() => {
      if (!pendingDeleteKey) return undefined
      const timer = window.setTimeout(() => {
        resolveWorktreeDeleteNotices(
          workspace.repo || '',
          pendingDeleteKey.split('|'),
          'auto',
        )
      }, 10000)
      return () => window.clearTimeout(timer)
    }, [workspace.repo, pendingDeleteKey])

    useEffect(() => {
      const repo = workspace.repo || ''
      setDeleteNoticeItems(readWorktreeDeleteNotices(repo))
      return subscribeWorktreeDeleteNotices(repo, setDeleteNoticeItems)
    }, [workspace.repo])

    useEffect(() => {
      const repo = workspace.repo || ''
      if (!repo || typeof request !== 'function') return undefined
      let live = true
      let busy = false
      let timer = 0
      const query = `?repo=${encodeURIComponent(repo)}`
      async function pollDeleteJobs() {
        if (!live || busy) return
        busy = true
        try {
          const result = await request(`/git/worktrees/delete/jobs${query}`)
          if (!live) return
          const items = Array.isArray(result?.items) ? result.items : []
          if (items.length) rememberWorktreeDeleteNotices(repo, items)
        } catch {
          // Background polling is best-effort; explicit Git tree actions surface errors.
        } finally {
          busy = false
          if (live) timer = window.setTimeout(pollDeleteJobs, 1200)
        }
      }
      pollDeleteJobs()
      return () => {
        live = false
        window.clearTimeout(timer)
      }
    }, [workspace.repo, request])

    const boardRepo = workspace.project?.repo || ''
    const boardSource = workspace.project?.source || 'local'
    const boardGithubRemote = workspace.project?.github_remote || 'upstream'
    useEffect(() => {
      const repo = workspace.repo || ''
      if (!repo || typeof request !== 'function') return undefined
      let idle = 0
      let timer = 0
      const warm = () => {
        preloadTopology(request, repo)
        if (boardRepo) {
          preloadKanban(request, {
            repo: boardRepo,
            source: boardSource,
            github_remote: boardGithubRemote,
          })
        }
      }
      if (typeof window.requestIdleCallback === 'function') {
        idle = window.requestIdleCallback(warm, {timeout: 1200})
      } else {
        timer = window.setTimeout(warm, 450)
      }
      return () => {
        if (idle && typeof window.cancelIdleCallback === 'function') window.cancelIdleCallback(idle)
        window.clearTimeout(timer)
      }
    }, [workspace.repo, boardRepo, boardSource, boardGithubRemote, request])

    const sky = useRef(null)
    React.useLayoutEffect(()=>paintSky(sky.current),[])
    useEffect(()=>installPressMotion(sky.current.parentElement),[])
    useEffect(()=>installOriginTracker(document),[])
    useEffect(()=>installDisclosureMotion(document),[])
    useEffect(()=>installOutsideDismiss(document),[])

    useEffect(()=>{
      const onMsg = e => {
        if (e.origin === window.location.origin && e.data?.type === 'fp-open-key') {
          setSettingsOpen(true)
        }
      }
      window.addEventListener('message', onMsg)
      return () => window.removeEventListener('message', onMsg)
    },[])

    useEffect(()=>{ window.scrollTo(0,0) },[page])

    function dismissClaimNotice(itemId) {
      setShellProgress(current => current?.itemId === itemId ? null : current)
      setClaimNotices(current => {
        const target = current.find(item => item.itemId === itemId)
        if (target?.phase === 'progress') dismissedClaims.current.add(itemId)
        else dismissedClaims.current.delete(itemId)
        return current.filter(item => item.itemId !== itemId)
      })
    }

    function dismissDeleteNotices(resolution) {
      resolveWorktreeDeleteNotices(
        workspace.repo || '',
        pendingDeleteNotices.map(item => item.job_id),
        resolution,
      )
    }

    function revealDeleteBranch(notice) {
      if (!notice?.job_id) return
      resolveWorktreeDeleteNotices(workspace.repo || '', [notice.job_id], 'view-branch')
      if (!notice.branch) return
      deleteRevealSeq.current += 1
      setDeleteReveal({branch: notice.branch, seq: deleteRevealSeq.current})
      go(8)
    }

    function clearDeleteReveal(seq) {
      setDeleteReveal(current => current?.seq === seq ? null : current)
    }

    function claimNoticeView(notice) {
      const progress = notice.phase === 'progress'
      const agentClickable = notice.phase === 'success' && Boolean(notice.agentId)
      const clickable = progress || agentClickable
      const label = notice.phase === 'progress'
        ? `${notice.message} · 已用时 ${notice.elapsed || 0} 秒`
        : agentClickable ? `${notice.message}点击打开主 Agent。` : notice.message
      return h('div', {
        key: notice.itemId,
        className: 'fp-agent-notice ' + (notice.tone || 'success'),
        role: notice.tone === 'error' ? 'alert' : 'status',
        'aria-live': notice.tone === 'busy' ? 'polite' : undefined,
      },
        h(clickable ? 'button' : 'div', {
          type: clickable ? 'button' : undefined,
          className: 'fp-agent-notice-main' + (clickable ? '' : ' is-static'),
          title: progress ? '查看处理进度' : agentClickable ? '打开主 Agent 会话' : undefined,
          onClick: clickable ? () => {
            if (progress) {
              setShellProgress({...notice})
              return
            }
            setClaimNotices(current => current.filter(item => item.itemId !== notice.itemId))
            openMainAgent(notice.agentId, notice.configured !== false)
          } : undefined,
        },
          notice.tone === 'busy'
            ? h('span', {className: 'fp-agent-notice-spinner', 'aria-hidden': true})
            : h('i', {'aria-hidden': true}),
          h('span', null, label)),
        h('button', {
          type: 'button',
          className: 'fp-agent-notice-close',
          'aria-label': '关闭提示',
          title: '关闭',
          onClick: () => dismissClaimNotice(notice.itemId),
        }, '×'))
    }

    return h('div',{className:'fp-shell','data-theme':'light','data-page':page},
      h('canvas',{ref:sky,width:1440,height:900,className:'fp-sky','data-glisse-backdrop':'','aria-hidden':true}),
      h(SidebarProvider,{shortcut:false,breakpoint:0},
        h(Navigation,{workspace,page,go,openSettings:()=>setSettingsOpen(true),openLogExport:()=>setLogExportOpen(true)}),
        h(SidebarInset,{className:'fp-inset'},
          page===11 && h(Panorama,{profile,go,settings:()=>setSettingsOpen(true),Choice}),
          page===5 && h('section',{className:'collab-page'},
            workspace.project && h(Kanban,{project:workspace.project, models, githubLogin:workspace.status?.account?.login || '', onGuide:openGuide, onGit:()=>go(8), onOpenMainAgent:openMainAgent, onOpenConflict:()=>go(9)})),
          page===6 && h(MainAgents,{initialAgentId:mainAgentTarget,onSessionChange:setMainAgentTarget,onOpenAgentRules:id=>{setMainAgentTarget(id);go(7)},view:mainAgentView,onViewChange:setMainAgentView,onOpenKanban:()=>go(5),onOpenConflictSession:openConflictSession,onOpenGit:()=>go(8)}),
          page===7 && h(MainAgentRules,{onOpenMainAgents:()=>openMainAgent(mainAgentTarget,true)}),
          page===8 && h('section',{className:'collab-page'},
            workspace.repo ? h(GitTree,{key:workspace.repo, models, path:workspace.repo,
              githubStatus:workspace.status, loadGitHubStatus:workspace.refresh, onOpenPath:workspace.open,
              revealBranch:deleteReveal, onRevealHandled:clearDeleteReveal})
              : h('p',{className:'git-empty'},workspace.project ? '请先在侧栏的项目设置中选择 Git 仓库。' : '正在读取项目…')),
          page===9 && h('div',{className:'ca-page'},h(ConflictAgent,{
            projectRepo:workspace.repo,
            initialSessionId:conflictSessionId,onConsumedSession:()=>setConflictSessionId(''),
            sessionIndex:conflictSessions
          })),
          page===10 && h(UsageGuide,{onNavigate:go})
        )),
      // 统一设置弹窗
      h(UnifiedSettings, {
        open: settingsOpen,
        onClose: () => setSettingsOpen(false),
        models,
        onOpenAgentRules: () => {
          setSettingsOpen(false)
          go(7)
        }
      }),
      shellProgress && h(Modal, {
        className: 'fp-dialog kanban-dialog kanban-claim-progress-dialog',
        open: true,
        title: `正在${shellProgressVerb}需求`,
        closeButton: true,
        dismissible: true,
        onOpenChange: open => { if (!open) setShellProgress(null) },
        footer: btn('关闭', () => setShellProgress(null), {size: 'md'}),
      },
        h('div', {className: 'kanban-form'},
          h('div', {className: 'kanban-claim-summary'},
            h('div', {className: 'kanban-claim-requirement'},
              h('span', {className: 'kanban-claim-requirement-label'}, '需求标题'),
              h('strong', {className: 'kanban-claim-title'}, shellProgress.title || '')),
            h('p', {className: 'kanban-claim-copy'},
              `后台正在处理${shellProgressVerb}，可以关闭此窗口；关闭不会中止任务。`)),
          h('div', {className: 'kanban-claim-progress', role: 'status', 'aria-live': 'polite'},
            h('span', {className: 'kanban-claim-spinner', 'aria-hidden': true}),
            h('div', {className: 'kanban-claim-progress-copy'},
              h('strong', null, shellProgress.message || `正在${shellProgressVerb}需求…`),
              h('span', null, `已用时 ${shellProgress.elapsed || 0} 秒`))),
          h('p', {className: 'kanban-agent-note'},
            '完成后会在右下角提示；再次点击右下角处理中的提示可查看最新进度。'))),
      h(LogExport, {
        open: logExportOpen,
        onClose: () => setLogExportOpen(false),
      }),
      h('div', {
        className: 'fp-claim-notices' + (previewNotice && page !== 6 ? ' with-preview' : ''),
      }, ...claimNotices.map(claimNoticeView),
        pendingDeleteNotices.length > 0 && h('div', {
          className: 'fp-agent-notice success fp-worktree-delete-notice',
          role: 'status',
          'aria-live': 'polite',
        },
          h('div', {className: 'fp-agent-notice-main is-static'},
            h('i', {'aria-hidden': true}),
            h('span', {className: 'fp-worktree-delete-copy'},
              worktreeDeleteNoticeSummary(pendingDeleteNotices))),
          pendingDeleteNotices.length === 1 && pendingDeleteNotices[0].branch && h('button', {
            type: 'button',
            className: 'fp-worktree-delete-branch',
            onClick: () => revealDeleteBranch(pendingDeleteNotices[0]),
          }, focusPinsBranch(workspace.repo, pendingDeleteNotices[0].branch) ? '定位分支' : '查看分支'),
          h('button', {
            type: 'button',
            className: 'fp-agent-notice-close',
            'aria-label': '关闭工作树清理通知',
            title: '关闭',
            onClick: () => dismissDeleteNotices('dismiss'),
          }, '×')),
        h(ReviewNotice,{sessions:conflictSessions.sessions,onOpen:openConflictSession,hidden:page===9})),
      previewNotice && page!==6 && h('div', {
        className:'fp-agent-notice ' + (previewNotice.tone === 'error' ? 'error' : 'success'),
        role: previewNotice.tone === 'error' ? 'alert' : 'status',
      },
        h('button', {
          type:'button',
          className:'fp-agent-notice-main',
          title:'点击返回主 Agent 查看',
          onClick:() => {
            const target = previewNotice.agentId
            setPreviewNotice(null)
            if (target) openMainAgent(target, true)
          },
        }, h('i', {'aria-hidden':true}), h('span', null, previewNotice.message)),
        h('button', {
          type:'button',
          className:'fp-agent-notice-close',
          'aria-label':'关闭提示',
          title:'关闭',
          onClick:() => setPreviewNotice(null),
        }, '×')),
      error && h('div',{role:'alert',className:'fp-warning'},error,btn('关闭',()=>fail(''))),
      workspace.dialogs)
  }
}
