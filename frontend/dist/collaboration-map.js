import {history} from './monitor-history.js'
import {conflictStatusLabel} from './conflict-agent.js'
import {runStatusOf, statusOf} from './main-agents.js'

function pathKey(path) {
  const normalized = path.replaceAll('\\', '/').replace(/\/+$/, '')
  return /^[a-z]:\/|^\/\//i.test(normalized) ? normalized.toLowerCase() : normalized
}

export function worktreeGroups(agents, sessions) {
  const groups = new Map()
  const requirements = new Map()

  function groupFor(record, kind) {
    const {repo_root: repo, worktree_path: path, branch} = record
    const key = path ? JSON.stringify([pathKey(repo || ''), pathKey(path)]) : kind + ':' + record.id
    if (!groups.has(key)) {
      groups.set(key, {key, repo, path, branch, agents: [], sessions: [], related: []})
    }
    return groups.get(key)
  }

  for (const agent of agents) {
    const group = groupFor(agent, 'main')
    group.agents.push(agent)
    if (agent.requirement_id) requirements.set(agent.requirement_id, group)
  }
  for (const session of sessions) {
    const group = groupFor(session, 'conflict')
    group.sessions.push(session)
    const requirementId = session.source_kind === 'github_pr'
      ? session.kanban_requirement_id : session.requirement_id
    const source = requirements.get(requirementId)
    if (source && source !== group) source.related.push({session, worktreeKey: group.key})
  }
  return [...groups.values()]
}

export function conflictProgress(session) {
  if (session.pr_state === 'merged' || session.status === 'merged_cleaned') {
    return {step: 3, label: session.worktree_deleted || session.status === 'merged_cleaned' ? '已合并清理' : '已合并', tone: 'ready'}
  }
  switch (session.status) {
    case 'awaiting_acceptance': return {step: 2, label: conflictStatusLabel(session.status), tone: 'setup'}
    case 'completed': return {step: 1, label: '本地处理完成', tone: 'ready'}
    case 'running': return {step: 1, label: conflictStatusLabel(session.status), tone: 'busy'}
    case 'ready':
    case 'queued':
    case 'draft': return {step: 0, label: conflictStatusLabel(session.status), tone: 'idle'}
    case 'failed': return {step: -1, label: conflictStatusLabel(session.status), tone: 'error'}
    default: return {step: -1, label: conflictStatusLabel(session.status), tone: 'idle'}
  }
}

const keyOf = row => row.kind + ':' + row.data.id
const stamp = time => new Date(time).toLocaleString('zh-CN', {month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'})
const duration = ms => ms < 60000 ? Math.ceil(ms/1000)+' 秒' : ms < 3600000 ? Math.round(ms/60000)+' 分钟' : (ms/3600000).toFixed(1)+' 小时'
const format = value => typeof value === 'string' ? value : JSON.stringify(value,null,2)
const titleOf = d => d.requirement_title || d.pr_title || d.goal || d.title || d.summary || d.branch || d.id

// Queue entries use attempt IDs, while inbox entries identify the underlying task.
export function attachCodeProjects(groups, overview) {
  const projects = new Map((overview?.projects || []).map(p=>[p.id,p]))
  const items = new Map()
  for (const t of [...(overview?.recent_results || []),...(overview?.queue || []),...(overview?.inbox || [])]) {
    const id = JSON.stringify([t.repository_id,t.kind,t.item_id || t.id])
    if (!projects.has(t.repository_id)) projects.set(t.repository_id,{id:t.repository_id,name:t.repository_name})
    const previous = items.get(id)
    const data = {...(t.updated ? previous : {}),...t,id,item_id:t.item_id || t.id}
    if (!previous || t.updated || t.status==='running' || t.status==='queued' || !previous.ended || Date.parse(t.ended)>Date.parse(previous.ended)) items.set(id,data)
  }
  const rows = []
  for (const project of projects.values()) {
    let group = project.root && groups.find(g=>g.path && pathKey(g.path)===pathKey(project.root))
    if (!group) {
      group = {key:'project:'+project.id,projectOnly:true,path:project.root,branch:project.branch || project.name,
        agents:[],sessions:[],related:[]}
      groups.push(group)
    }
    const tasks = [...items.values()].filter(t=>t.repository_id===project.id)
    const data = {...project,context_packet:{tasks}}
    group.projects ??= []
    group.projects.push(data)
    rows.push({kind:'code',data})
  }
  return rows
}

function codeHistory(project,now) {
  const events = [], spans = []
  for (const task of project.context_packet.tasks) {
    const taskId = task.id
    const created = Date.parse(task.created), start = Date.parse(task.started), end = Date.parse(task.ended)
    const [tone,label] = stateOf('code',task)
    const add = (time,label)=>{ if (Number.isFinite(time)) events.push({time,label,taskId}) }
    add(created,'代码任务入队')
    add(start,'开始执行代码任务')
    add(end,task.error || '代码任务执行结束')
    add(Date.parse(task.updated),label)
    const queuedUntil = task.status==='queued' ? now : start
    if (created < queuedUntil) spans.push({start:created,end:queuedUntil,label:task.wait_reason || '等待执行',tone:'wait',taskId})
    const until = task.status==='running' ? now : end
    if (start <= until) spans.push({start,end:until,label:'代码任务执行',tone:tone==='user'?'done':tone,taskId})
  }
  return {events,spans}
}

export function stateOf(kind,d) {
  if (kind==='code') {
    if (d.context_packet) return d.write_lock_blocked ? ['blocked','写锁阻塞'] : ['done','项目']
    if (['produced','pending_confirm'].includes(d.status)) return ['user','待人工验收']
    if (d.status==='interrupted') return ['failed','执行中断']
    const label = {accepted:'已接受',draft:'草稿',kept:'已保留',discarded:'已放弃',uncertain:'状态未知',cancel_uncertain:'取消待核实',completed:'已完成',succeeded:'已完成'}[d.status]
    if (label) return ['done',label]
  }
  if (kind === 'conflict') {
    const p = conflictProgress(d)
    if (p.step === 3) return ['merged','已合并']
    return [{busy:'running',error:'failed',setup:'user'}[p.tone] || 'done',p.label]
  }
  const state = d.run_status && d.run_status !== 'idle' ? runStatusOf(d) : statusOf(d)
  if (d.status === 'waiting' && d.run_status === 'completed' && !d.local_accepted_at && !['ready','done'].includes(d.requirement_status)) return ['user','等待用户']
  if (state.tone === 'error') return ['failed',state.label]
  if (state.tone === 'busy') return ['running',state.label]
  if (d.pr_state === 'merged') return ['merged','已合并']
  if (d.status === 'awaiting_acceptance' || d.requirement_status === 'ready') return ['user',d.requirement_status === 'ready' ? '待合并' : '待人工验收']
  return ['done',state.label]
}

export function createCollaborationMap(React, glass, request) {
  const {createElement:h, useEffect, useState} = React
  const action = (label,onClick) => h(glass.Button,{type:'button',size:'sm',variant:'outline',onClick},label)
  const badge = ([tone,label]) => h('span',{className:'cm-badge','data-state':tone},label)

  // Bound detail requests and reuse unchanged inactive sessions across polls.
  function useMonitor() {
    const [snapshot,set] = useState({rows:[],loading:true,errors:[]})
    const [revision,refresh] = useState(0)
    useEffect(()=>{
      let stopped = false, timer
      let cache = new Map()
      async function poll() {
        const errors = []
        async function read(path,label) {
          try { return await request(path) }
          catch (e) { errors.push(label+' · '+e.message); return null }
        }
        const [main,conflict,overview] = await Promise.all([
          read('/main-agents?view=all','主 Agent'),
          read('/conflict-agents/sessions?include_archived=true','冲突会话'),
          read('/overview','代码任务')])
        const rows = [
          ...(main?.items || []).map(data=>({kind:'main',data})),
          ...(conflict?.sessions || []).map(data=>({kind:'conflict',data}))]
        let index = 0
        async function worker() {
          while (!stopped && index < rows.length) {
            const row = rows[index++], d = row.data
            const previous = cache.get(keyOf(row))
            const signature = JSON.stringify([d.updated,d.status,d.run_status,d.pr_state,d.requirement_status])
            const active = stateOf(row.kind,d)[0] === 'running'
            if (!active && previous?.signature === signature && Date.now()-previous.loaded < 60000) {
              Object.assign(row,previous)
              continue
            }
            const path = row.kind === 'main' ? '/main-agents/' : '/conflict-agents/sessions/'
            const detail = await read(path+encodeURIComponent(d.id),titleOf(d))
            if (detail) {
              row.data = {...d,...detail.session,...detail}
              row.signature = signature
              row.loaded = Date.now()
            } else row.incomplete = true
          }
        }
        await Promise.all(Array.from({length:4},worker))
        if (stopped) return
        cache = new Map(rows.map(row=>[keyOf(row),row]))
        set({rows,overview,errors})
        timer = setTimeout(poll,6000)
      }
      poll()
      return ()=>{ stopped = true; clearTimeout(timer) }
    },[revision])
    return [snapshot,()=>refresh(v=>v+1)]
  }

  function CodeInspector({row,task,onKanban,onGit}) {
    const project = row.data
    const [summary,setSummary] = useState('')
    useEffect(()=>{
      if (!task || !['analyze','change','check','peer_review'].includes(task.kind)) return
      let active = true
      request('/items/'+task.kind+'/'+encodeURIComponent(task.item_id)+'/handoff')
        .then(data=>{if (active) setSummary(data.markdown || data.content)})
        .catch(e=>{if (active) setSummary(e.message)})
      return ()=>{active=false}
    },[task?.id,task?.status])
    return h('aside',{className:'cm-panel cm-inspector'},
      h('small',null,task ? '代码任务 · '+project.name : '代码项目'),
      h('h3',null,task ? titleOf(task) : project.name),
      h('small',null,project.root || '未记录项目路径'),
      badge(stateOf('code',task || project)),
      h('p',null,'运行 '+(project.running_count || 0)+' · 排队 '+(project.queued_count || 0)+' · 待办 '+(project.inbox_count || 0)),
      h('div',{className:'cm-actions'},action('需求看板',onKanban),action('Git 树',onGit)),
      task && h(React.Fragment,null,
        task.position>0 && h('p',null,'队列位置 · '+task.position),
        h('p',null,task.wait_reason || task.reason),
        task.error && h('p',{role:'alert'},task.error),
        summary && h('details',{open:true},h('summary',null,'交接摘要'),h('pre',null,summary))))
  }

  function Inspector({row,task,onOpenMainAgent,onOpenConflictSession,onGit,onKanban}) {
    const d = row.data, conflict = row.kind === 'conflict'
    const events = (d.events || []).filter(e=>!task || e.task_id === task.id)
    const tasks = d.context_packet?.tasks || []
    const logs = events.map(e=>[e.title,e.detail].filter(Boolean).join('\n'))
    if (!task) for (const message of d.messages || []) {
      if (message.content) logs.push(message.content)
    }
    const files = task ? [task.metadata?.file_changes || task.metadata?.files] : [
      ...(d.messages || []).map(m=>m.metadata?.file_changes || m.metadata?.changes),
      ...tasks.map(t=>t.metadata?.file_changes || t.metadata?.files),d.changed_files]
    const section = (label,values,open=false)=>{
      const lines = [...new Set(values.flat().filter(Boolean).map(format))]
      return h('details',{open},h('summary',null,label+' · '+lines.length),
        h('pre',null,lines.join('\n') || '暂无记录'))
    }
    return h('aside',{className:'cm-panel cm-inspector'},
      h('small',null,task ? '子 Agent' : conflict ? '冲突合并 Agent' : '主 Agent'),
      h('h3',null,task?.title || titleOf(d)),
      h('p',null,[ (task || d).executor_name,(task || d).model,d.branch].filter(Boolean).join(' · ')),
      h('div',{className:'cm-actions'},
        conflict ? action('打开冲突会话',()=>onOpenConflictSession(d.id))
          : action('打开主 Agent',()=>onOpenMainAgent(d.id,d.status !== 'needs_selection')),
        action('需求看板',onKanban),action('Git 树',onGit)),
      section('任务说明',[task ? task.instruction : d.context_packet?.requirement?.detail || d.pr_title || d.requirement_title,task?.scope],true),
      section('错误',[task ? task.error : d.last_error,events.filter(e=>e.kind==='error').map(e=>e.detail || e.title)],!!(task ? task.error : d.last_error)),
      section('修改文件',files),
      section('冲突文件',events.filter(e=>e.title==='已识别冲突文件').map(e=>e.detail)),
      section('验证与反馈',[d.triage,task?.result,...logs.filter(l=>/测试|验证|评审|验收|检查|test/i.test(l)),
        ...(!task ? tasks.map(t=>t.result) : []),...(!task ? (d.messages || []).filter(m=>m.role==='assistant').map(m=>m.content) : [])]),
      section('执行日志',logs))
  }

  const paths = {
    tree:'M6 4v11a4 4 0 0 0 4 4h7M6 12h6a5 5 0 0 0 5-5 M4 2h4v4H4z M15 3h4v4h-4z M17 17h4v4h-4z',
    agent:'M12 3v4M9 3h6M5 7h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2 M9 12v2m6-2v2',
    board:'M4 4h16v16H4z M9 4v16m5-16v16',
    merge:'M6 6v12M18 18v-4c0-6-12-2-12-8M4 2h4v4H4zM4 18h4v4H4zM16 18h4v4h-4z',
    code:'M7 7l-5 5 5 5m10-10 5 5-5 5M14 4l-4 16'
  }
  function glyph(name) {
    return h('svg',{width:21,height:21,viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',strokeWidth:1.7,strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true},
      h('path',{d:paths[name]}))
  }

  function Canvas({children,empty,loading,props}) {
    const [zoom,setZoom] = useState(100)
    const [focus,setFocus] = useState(false)
    const viewport = React.useRef(null)
    const drag = React.useRef(null)
    const control = (label,text,onClick,disabled=false)=>h('button',{type:'button',title:label,'aria-label':label,onClick,disabled},text)
    const guide = [['board','需求看板',props.onKanban],['agent','主 Agent',props.onAgents],['merge','冲突合并',props.onConflicts]]
    function begin(e) {
      if (e.pointerType==='touch' || e.button!==0 || e.target.closest('button')) return
      const el=e.currentTarget
      el.setPointerCapture(e.pointerId)
      drag.current={x:e.clientX+el.scrollLeft,y:e.clientY+el.scrollTop}
    }
    function move(e) {
      if (drag.current) e.currentTarget.scrollTo(drag.current.x-e.clientX,drag.current.y-e.clientY)
    }
    return h('section',{className:'cm-panel cm-canvas'+(focus?' cm-focus':''),onKeyDown:e=>{if(e.key==='Escape') setFocus(false)}},
      h('header',null,h('h2',null,'全局协作图'),
        h('div',{className:'cm-controls'},
          !empty && control('缩小','−',()=>setZoom(zoom-10),zoom<=40),
          !empty && control('重置画布',zoom+'%',()=>{setZoom(100);viewport.current.scrollTo(0,0)}),
          !empty && control('放大','+',()=>setZoom(zoom+10),zoom>=180),
          control(focus?'退出聚焦':'聚焦画布',focus?'退出聚焦':'聚焦',()=>setFocus(!focus)))),
      h('div',{className:'cm-viewport',ref:viewport,onPointerDown:begin,onPointerMove:move,onLostPointerCapture:()=>{drag.current=null}},
        empty ? h('div',{className:'cm-guide'},
          h('small',null,'协作入口'),
          h('div',null,guide.map(([icon,label,onClick])=>h('button',{type:'button',key:icon,onClick},glyph(icon),label))),
          h('strong',{role:'status'},loading?'正在读取协作状态…':'暂无协作记录'),
          h('small',null,'从需求看板进入主 Agent，任务启动后可在这里跟踪进度。'))
          : h('div',{className:'cm-grid',style:{zoom:zoom/100},onClick:e=>{if(e.target.closest('button')) setFocus(false)}},children)),
      h('footer',null,[['running','执行中'],['user','待验收'],['failed','失败'],['merged','已合并'],['blocked','阻塞']].map(([tone,label])=>
        h('span',{key:tone,'data-state':tone},label))))
  }

  return function CollaborationMap(props) {
    const [{rows:agents,overview,loading,errors},refresh] = useMonitor()
    const [selection,select] = useState({})
    const [requested,setFilter] = useState('')
    const [limit,setLimit] = useState(80)
    const inspector = React.useRef(null)
    const mains = agents.filter(r=>r.kind==='main').map(r=>r.data)
    const conflicts = agents.filter(r=>r.kind==='conflict').map(r=>r.data)
    const groups = worktreeGroups(mains,conflicts)
    const rows = [...agents,...attachCodeProjects(groups,overview)]
    const scoped = groups.find(g=>g.key===requested)
    const filter = scoped?.key || ''
    const selected = rows.find(r=>keyOf(r)===selection.key) ||
      (scoped && rows.find(r=>scoped.agents.includes(r.data) || scoped.sessions.includes(r.data) || scoped.projects?.includes(r.data))) || rows[0]
    const task = selected?.data.context_packet?.tasks?.find(t=>t.id===selection.id)
    const choose = (row,id)=>{
      select({key:keyOf(row),id})
      if (window.matchMedia('(max-width: 900px)').matches) inspector.current?.scrollIntoView({block:'start'})
      else if (inspector.current) inspector.current.scrollTop=0
    }
    const rowFor = d=>rows.find(r=>r.data===d)
    const visible = groups.filter(g=>!filter || g.key===filter)
    const now = Date.now()
    const events = [], spans = []
    for (const g of visible) for (const d of [...g.agents,...g.sessions,...(g.projects || [])]) {
      const row = rowFor(d)
      const trace = row.kind==='code' ? codeHistory(d,now) : history(row.kind,d,now)
      for (const item of trace.events) events.push({...item,row})
      for (const item of trace.spans) spans.push({...item,row})
    }
    events.sort((a,b)=>b.time-a.time)
    spans.sort((a,b)=>a.start-b.start)
    const start = Math.min(...spans.map(s=>s.start)), end = Math.max(...spans.map(s=>s.end))
    const percent = ms=>100*ms/Math.max(1,end-start)+'%'
    const actor = item=>titleOf(item.row.data.context_packet?.tasks?.find(t=>t.id===item.taskId) || {}) ||
      (item.row.kind==='main'?'主 Agent · ':'冲突 · ')+titleOf(item.row.data)
    function node(d,label,child) {
      const row = rowFor(d)
      return h('button',{type:'button',key:child?.id || keyOf(row),className:'cm-node',
        'aria-pressed':row===selected && child===task,onClick:()=>choose(row,child?.id)},
        glyph(row.kind==='code'?'code':row.kind==='main'?'agent':'merge'),h('span',null,label),badge(stateOf(row.kind,child || d)))
    }
    function group(g) {
      return h('article',{className:'cm-tree',key:g.key},
        h('strong',null,glyph('tree'),g.branch || '未记录分支'),
        h('small',null,g.path || '缺少 Worktree 路径'),
        [...g.agents,...g.sessions,...(g.projects || [])].map(d=>{
          const row = rowFor(d)
          if (row.kind==='code') return h('div',{className:'cm-branch',key:keyOf(row)},
            node(d,'代码项目 · '+(d.name || d.id)),
            h('div',{className:'cm-children'},d.context_packet.tasks.map(t=>node(d,'代码任务 · '+titleOf(t),t))))
          const cleaned = d.workspace_released || d.worktree_deleted || d.status==='merged_cleaned'
          const missing = d.workspace_exists===false || d.worktree_exists===false
          const source = groups.find(s=>s.related.some(r=>r.session===d))
          return h('div',{className:'cm-branch',key:keyOf(row)},
            (cleaned || missing || row.incomplete) && h('small',null,'环境 · ',
              [cleaned?'Worktree 已清理':missing?'Worktree 不可用':'',row.incomplete && '详情缺失'].filter(Boolean).join(' · ')),
            row.kind==='main' ? h(React.Fragment,null,
              h('b',null,'需求 · ',titleOf(d)),
              node(d,'主 Agent · '+(d.executor_name || d.executor_id || d.id)),
              h('div',{className:'cm-children'},(d.context_packet?.tasks || []).map(t=>node(d,'子 Agent · '+t.title,t))))
              : h(React.Fragment,null,
                h('small',null,'来源 ',source?.path || d.pr_head_ref || d.branch || '未知',' → ',
                  d.pr_number?'PR #'+d.pr_number:'本地合并',' → ',d.base_branch || '目标分支未知'),
                node(d,'冲突合并 Agent · '+titleOf(d)),
                conflictProgress(d).step===3 ? badge(['merged','已解除阻塞']) :
                  ['completed','cancelled'].includes(d.status) ? badge(['done','合并状态待核实']) : badge(['blocked','阻塞合并'])))}),
        g.related.map(({session})=>node(session,'↳ 冲突 · '+(session.pr_number?'PR #'+session.pr_number:'本地合并')+' → '+(session.base_branch || '目标分支未知')+' · '+(session.worktree_path || '路径缺失'))))
    }
    const scheduler = overview?.scheduler || {}
    return h('div',{className:'collab-map cm'},
      h('div',{className:'cm-stats'},
        [['tree','个 Worktree',groups.filter(g=>!g.projectOnly).length],['agent','个主 Agent',mains.length],
          ['merge','个冲突会话',conflicts.length],['code','个代码任务',rows.filter(r=>r.kind==='code').reduce((n,r)=>n+r.data.context_packet.tasks.length,0)]]
          .map(([icon,label,count])=>h('div',{key:icon},glyph(icon),h('span',null,h('b',null,count),' '+label)))),
      h('div',{className:'cm-actions'},
        h('span',null,'代码任务　运行 '+(overview?.running_count ?? scheduler.running_count ?? 0)+'　排队 '+(overview?.queued_count ?? scheduler.queued_count ?? 0)+'　待办 '+(overview?.inbox?.length || 0)),
        h('div',{className:'cm-filter'},h(props.Choice,{'aria-label':'筛选 Worktree',value:filter || 'all',
          onValueChange:key=>{setFilter(key);select({});setLimit(80)},
          items:[{value:'all',label:'全部 Worktree'},...groups.map(g=>({value:g.key,label:(g.branch || '未记录分支')+' · '+(g.path || g.key)}))]})),
        action('刷新',refresh)),
      errors.map((e,i)=>h('p',{key:i,role:'alert'},e)),
      h('div',{className:'cm-layout'},
        h('main',null,
          h(Canvas,{empty:!rows.length,loading,props},visible.map(group)),
          h('section',{className:'cm-panel'},h('h2',null,'并行时间线'),
            h('small',null,spans.length ? stamp(start)+' — '+stamp(end)+' · 同一时间轴上的重叠区间表示并行' : '暂无可用时间记录'),
            h('div',{className:'cm-scroll'},spans.map((s,i)=>h('button',{key:i,className:'cm-span',type:'button',
              title:actor(s)+' · '+stamp(s.start)+' — '+stamp(s.end),onClick:()=>choose(s.row,s.taskId)},
              h('span',null,actor(s)),h('div',null,h('i',{'data-state':s.tone,style:{left:percent(s.start-start),width:percent(s.end-s.start)}})),
              h('span',null,s.label+' · '+duration(s.end-s.start)))))),
          h('section',{className:'cm-panel'},h('h2',null,'交互过程'),
            h('small',null,'最新在前 · 每个主 Agent 最多展示近期 20 个子任务、120 条事件，冲突会话最多 200 条事件'),
            h('div',{className:'cm-scroll'},events.length ? events.slice(0,limit).map((e,i)=>h('button',{key:i,type:'button',className:'cm-event',onClick:()=>choose(e.row,e.taskId)},
              h('time',null,stamp(e.time)),h('span',null,actor(e)),h('span',null,e.label.length>160 ? e.label.slice(0,160)+'…' : e.label))) : '暂无交互记录'),events.length>limit && action('显示更早记录',()=>setLimit(v=>v+80)))),
        h('div',{className:'cm-side',ref:inspector},!selected ? h('aside',{className:'cm-panel cm-inspector cm-placeholder'},
          h('h3',null,'节点详情'),glyph('tree'),h('p',null,'选择节点或时间段，查看任务说明、修改文件和验证结果。'),
          action('查看 Git 树',props.onGit)) : h(selected.kind==='code'?CodeInspector:Inspector,{...props,key:keyOf(selected)+(task?.id || ''),row:selected,task}))))
  }
}
