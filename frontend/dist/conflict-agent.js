export function createConflictAgent(React, glass, Choice, request) {
  const h = React.createElement
  const {useEffect, useState} = React
  const {Button} = glass
  const packSession = res => ({...(res?.session || res || {}), messages:res?.messages||res?.session?.messages||[],events:res?.events||res?.session?.events||[]})
  const running = status => ['queued','running'].includes(status)
  const statusLabel = status => ({draft:'待执行',ready:'待执行',queued:'排队中',running:'执行中',completed:'已完成',failed:'失败',cancelled:'已取消',merged_cleaned:'已合并清理'})[status]||status||'待执行'
  const eventKind = kind => ({tool_call:'工具',tool_result:'结果',command:'命令',file_change:'文件',progress:'进度',thinking:'思考',error:'错误',text:'结果'})[kind]||'进度'
  const timeLabel = value => value ? new Date(value).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'}) : ''
  const parseContext = message => {
    try {
      const meta=typeof message.metadata==='string'?JSON.parse(message.metadata):(message.metadata||{})
      const val=JSON.parse(message.content||'')
      return val&&(val.title||val.head||val.base)&&(meta?.event==='pr_context_injected'||message.role==='system')?val:null
    } catch { return null }
  }
  return function ConflictAgent({initialRequirementId='',onConsumedRequirement,onOpenKanban}={}) {
    const [config,setConfig]=useState({clis:[],providers:[]}),[sessions,setSessions]=useState([])
    const [selectedId,setSelectedId]=useState(''),[detail,setDetail]=useState(null),[error,setError]=useState(''),[notice,setNotice]=useState('')
    const [cli,setCli]=useState(''),[provider,setProvider]=useState(''),[model,setModel]=useState(''),[effort,setEffort]=useState('')
    const [manual,setManual]=useState(false),[refreshing,setRefreshing]=useState(false)
    const reloadModels=async()=>{
      setRefreshing(true)
      try {
        const next=await request('/conflict-agents/config')
        setConfig(prev=>({...prev,clis:next.clis}))
        setNotice('模型列表已刷新')
        setTimeout(()=>setNotice(''),2500)
        setError('')
      } catch(e){setError(e.message)} finally {setRefreshing(false)}
    }
    const [baseUrl,setBaseUrl]=useState(''),[apiKey,setApiKey]=useState(''),[clearKey,setClearKey]=useState(false)
    const [autoTest,setAutoTest]=useState(true),[autoPush,setAutoPush]=useState(false),[autoCleanup,setAutoCleanup]=useState(false),[autoMerge,setAutoMerge]=useState(false),[instruction,setInstruction]=useState('')
    const [busy,setBusy]=useState(false),[merging,setMerging]=useState(false),[eventsExpanded,setEventsExpanded]=useState(false),[elapsed,setElapsed]=useState(0)
    const currentCli=config.clis?.find(item=>item.id===cli)||config.clis?.[0],currentProvider=config.providers?.find(item=>item.id===provider)||config.providers?.[0]
    const refresh=async()=>{const rows=await request('/conflict-agents/sessions');setSessions(rows.sessions||rows||[])}
    const load=async id=>{const value=packSession(await request(`/conflict-agents/sessions/${encodeURIComponent(id)}`));setDetail(value);setSelectedId(value.id)}
    useEffect(()=>{Promise.all([request('/conflict-agents/config'),request('/conflict-agents/sessions')]).then(([c,s])=>{const cfg=c.config||{};setConfig(c);setSessions(s.sessions||s||[]);setCli(cfg.cli_id||c.clis?.[0]?.id||'');setProvider(cfg.provider_id||(cfg.provider_mode==='official'?'official':'custom'));setModel(cfg.model||'');setEffort(cfg.reasoning_effort||'');setBaseUrl(cfg.api_base_url||'');setAutoTest(cfg.auto_test??true);setAutoPush(!!cfg.auto_commit_push);setAutoCleanup(cfg.auto_cleanup_worktree??false);setAutoMerge(!!cfg.auto_merge_pr)}).catch(e=>setError(e.message))},[])
    useEffect(()=>{if(!initialRequirementId)return;let live=true;request(`/conflict-agents/from-requirement/${encodeURIComponent(initialRequirementId)}`,{method:'POST',body:'{}'}).then(async value=>{if(!live)return;const session=packSession(value);setSelectedId(session.id);setDetail(session);await refresh();onConsumedRequirement?.()}).catch(e=>live&&setError(e.message));return()=>{live=false}},[initialRequirementId])
    useEffect(()=>{if(!detail?.id||!running(detail.status))return;let live=true;const poll=async()=>{try{const value=packSession(await request(`/conflict-agents/sessions/${encodeURIComponent(detail.id)}`));if(live)setDetail(value);await refresh()}catch(e){if(live)setError(e.message)}};poll();const timer=setInterval(poll,1500);return()=>{live=false;clearInterval(timer)}},[detail?.id,detail?.status])
    useEffect(()=>{if(!running(detail?.status)){setElapsed(0);return}const start=Date.now();const tick=()=>setElapsed(Math.max(0,Math.floor((Date.now()-start)/1000)));tick();const timer=setInterval(tick,1000);return()=>clearInterval(timer)},[detail?.id,running(detail?.status)])
    const save=async()=>{setError('');try{const body={cli_id:cli,provider_mode:currentProvider?.mode||currentProvider?.provider_mode||'official',provider_id:provider,model,reasoning_effort:effort,api_base_url:baseUrl,clear_api_key:clearKey,auto_test:autoTest,auto_commit_push:autoPush,auto_cleanup_worktree:autoCleanup,auto_merge_pr:autoMerge};if(apiKey)body.api_key=apiKey;const res=await request('/conflict-agents/config',{method:'PUT',body:JSON.stringify(body)});setConfig(prev=>({...prev,...res,config:res.config||prev.config}));setApiKey('');setClearKey(false);setNotice('配置已保存');setTimeout(()=>setNotice(''),2500)}catch(e){setError(e.message)}}
    const run=async()=>{if(!detail)return;setBusy(true);setError('');try{await request(`/conflict-agents/sessions/${encodeURIComponent(detail.id)}/run`,{method:'POST',body:JSON.stringify({cli_id:cli,provider_mode:currentProvider?.mode||'official',provider_id:provider,model,reasoning_effort:effort,instruction})});setDetail(prev=>({...prev,status:'queued'}));await refresh()}catch(e){setError(e.message)}finally{setBusy(false)}}
    const cancel=async()=>{try{await request(`/conflict-agents/sessions/${encodeURIComponent(detail.id)}/cancel`,{method:'POST',body:'{}'});await load(detail.id);await refresh()}catch(e){setError(e.message)}}
    const complete=async force=>{try{const result=packSession(await request(`/conflict-agents/sessions/${encodeURIComponent(detail.id)}/complete`,{method:'POST',body:JSON.stringify({force})}));setDetail(result);await refresh()}catch(e){if(!force&&/409|未合并/.test(e.message)&&window.confirm('远端 PR 尚未合并。仍要强制标记完成并清理工作树吗？'))return complete(true);setError(e.message)}}
    const merge=async()=>{if(!detail||merging||running(detail.status))return;const message=!detail.pr_url?'当前分支尚未关联真实 GitHub PR，点击确定将自动创建 PR 并合并到远程主分支，是否继续？':`确认将 PR #${detail.pr_number||''} (${detail.branch} → ${detail.base_branch||'main'}) 合并到远程主分支吗？仅在已开启自动清理且工作树安全时移除目录。`;if(!window.confirm(message))return;setMerging(true);setError('');try{const value=packSession(await request(`/conflict-agents/sessions/${encodeURIComponent(detail.id)}/merge`,{method:'POST',body:JSON.stringify({method:'merge'})}));setDetail(value);await refresh();setError('');setNotice(`PR #${value.merge?.number||detail.pr_number||''} 已合并到主分支，本地工作树${value.merge?.worktree_cleanup?.deleted?'已清理':'保留'}，需求已移至已完成`);setTimeout(()=>setNotice(''),5000)}catch(e){setError(e.message)}finally{setMerging(false)}}
    const options = rows => (rows||[]).map(item=>({value:item.id,label:item.name}))
    const changeCli = value => {
      const next=config.clis.find(item=>item.id===value)
      setCli(value)
      setManual(false)
      if(!next?.models?.includes(model))setModel('')
      if(!next?.reasoning_efforts?.includes(effort))setEffort('')
    }
    const models = [...new Set([...(currentCli?.models||[]),model].filter(Boolean))]
    const field = (label,items,value,onValueChange) => h('label',null,label,h(Choice,{items,value,onValueChange,'aria-label':label}))
    const modelField = manual
      ? h('label',null,'模型',h('div',{className:'ca-manual'},
          h('input',{autoFocus:true,'aria-label':'模型名称',value:model,onChange:e=>setModel(e.target.value),placeholder:'留空继承本机 CLI'}),
          h('button',{type:'button',onClick:()=>setManual(false)},'返回列表')))
      : field('模型',[
          {value:'',label:'默认（继承本机 CLI）'},
          ...models.map(value=>({value,label:value})),
          {value:null,label:'手动输入模型名…'},
        ],model,value=>value===null?setManual(true):setModel(value))
    const events=detail?.events||[],visibleEvents=eventsExpanded?events:events.slice(-15),latest=events.at(-1)
    return h('section',{className:'ca-root'},
      h('header',{className:'ca-heading'},
        h('div',null,h('h1',null,'冲突合并 Agent'),h('p',null,'选择处理 PR 的执行器，设置合并后的测试、推送与清理方式。')),
        h(Button,{type:'button',onClick:reloadModels,disabled:refreshing||!cli},refreshing?'正在读取…':'刷新 CLI 模型')),
      error&&!detail&&h('p',{className:'ca-error',role:'alert'},error),
      h('div',{className:'ca-config'},
        h('div',{className:'ca-config-grid'},
          field('本地 CLI',options(config.clis),cli,changeCli),
          field('供应商',options(config.providers),provider,setProvider),
          modelField,
          field('思考强度',[{value:'',label:'默认'},...(currentCli?.reasoning_efforts||[]).map(value=>({value,label:value}))],effort,setEffort)),
        (currentProvider?.mode==='third_party'||currentProvider?.provider_mode==='third_party')&&h('div',{className:'ca-credentials'},h('input',{placeholder:'Base URL',value:baseUrl,onChange:e=>setBaseUrl(e.target.value)}),h('input',{type:'password',placeholder:config.config?.api_key_hint||'留空保持不变',value:apiKey,onChange:e=>setApiKey(e.target.value)}),h('button',{type:'button',onClick:()=>setClearKey(true)},'清空 API Key')),
        h('div',{className:'ca-config-foot'},h('div',{className:'ca-checks'},[['合并后自动测试',autoTest,setAutoTest],['测试通过后自动 commit 并 push',autoPush,setAutoPush],['测试推送后自动合并 PR 到主分支',autoMerge,setAutoMerge],['PR 完成后自动删除本地工作树',autoCleanup,setAutoCleanup]].map(([label,value,set])=>h('label',{key:label},h('input',{type:'checkbox',checked:value,onChange:e=>set(e.target.checked)}),label))),h('div',{className:'ca-save'},h(Button,{type:'button',size:'sm',onClick:save},'保存配置'),notice&&h('span',{role:'status'},notice)))),
      h('div',{className:'ca-workspace'},
        !!sessions.length&&h('aside',{className:'ca-sessions'},sessions.map(s=>h('button',{type:'button',key:s.id,className:s.id===selectedId?'active':'',onClick:()=>load(s.id)},h('strong',null,`${s.pr_number?'PR #'+s.pr_number+' · ':''}${s.pr_title||s.requirement_title||s.title||'未命名 PR'}`),h('small',null,`${s.branch||''} · ${statusLabel(s.status)} · ${s.worktree_deleted?'工作树已清理':'工作树保留'}`)))),
        !detail&&cli&&h('div',{className:'ca-welcome',style:{gridColumn:sessions.length?'auto':'1 / -1'}},
          h('div',null,h('strong',null,sessions.length?'选择一个合并会话':'暂无合并会话'),
            h('p',null,sessions.length?'从列表打开会话，查看 PR 详情和执行记录。':'在需求看板的「待合并」列点击 PR，即可在这里处理冲突。')),
          onOpenKanban&&h(Button,{type:'button',size:'sm',onClick:onOpenKanban},'打开需求看板')),
        detail&&h('article',{className:'ca-detail'},
          h('div',{className:'ca-summary'},h('strong',null,detail.pr_url?h('a',{href:detail.pr_url,target:'_blank',rel:'noreferrer'},`PR #${detail.pr_number||'—'}`):`PR #${detail.pr_number||'—'}`,' · ',detail.pr_title||''),h('p',null,`${detail.branch||''} → ${detail.base_branch||'main'}`),h('code',null,`${detail.worktree_path||''} · ${detail.worktree_deleted||detail.worktree_exists===false?'已删除':'存在'}`),h('details',null,h('summary',null,'PR 功能描述'),h('p',null,detail.pr_body||'（无 PR 描述）'))),
          detail.status==='failed'&&detail.last_error&&h('div',{className:'ca-error-card'},h('strong',null,'执行失败'),h('p',null,detail.last_error),h('small',null,'可切换模型或 CLI 后重新执行。')),
          h('div',{className:'ca-messages'},(detail.messages||[]).map((m,i)=>{const context=parseContext(m);return context?h('div',{key:m.id||i,className:'ca-context-card'},`已注入 PR 上下文：${context.head} → ${context.base} · ${context.title}`):h('div',{key:m.id||i,className:`ca-message ca-message-${m.role||'system'}`},h('div',{className:'ca-message-head'},m.role==='user'?'你':m.role==='assistant'?'冲突合并 Agent':m.role==='system'?'系统':'记录',h('time',null,timeLabel(m.created))),h('div',{className:'ca-message-body'},m.content||''))})),
          running(detail.status)&&h('div',{className:'ca-running-banner'},h('i',null),h('span',null,`${detail.status==='queued'?'排队中':'正在执行'} · ${cli||detail.cli_id||'CLI'} / ${model||detail.model||'默认模型'} · 已运行 ${elapsed} 秒${latest?` · ${latest.title||''}`:''}`),h(Button,{type:'button',variant:'filled',onClick:cancel},'停止执行')),
          events.length>0&&h('section',{className:'ca-events'},h('div',{className:'ca-events-head'},h('strong',null,'执行过程'),h('span',null,`${events.length} 条记录`),events.length>15&&h('button',{type:'button',onClick:()=>setEventsExpanded(v=>!v)},eventsExpanded?'折叠':'展开全部')),visibleEvents.map((ev,i)=>{const info=typeof ev.detail==='string'?ev.detail:ev.detail?JSON.stringify(ev.detail,null,2):'';return h('article',{key:ev.id||`${ev.created}-${i}`,className:'ca-event'},h('div',{className:'ca-event-head'},h('span',null,eventKind(ev.kind)),h('strong',null,ev.title||'执行记录'),h('time',null,timeLabel(ev.created))),info&&h('details',{open:i>=visibleEvents.length-3},h('summary',null,i>=visibleEvents.length-3?'查看完整输出':'查看摘要与输出'),h('pre',null,info)))})),
          h('textarea',{placeholder:'补充说明，例如测试命令或合并偏好',value:instruction,onChange:e=>setInstruction(e.target.value)}),
          error&&h('p',{className:'ca-error',role:'alert'},error),notice&&h('p',{className:'ca-notice',role:'status'},notice),
          h('div',{className:'ca-actions'},h(Button,{type:'button',variant:'filled',disabled:busy||running(detail.status),onClick:run},busy||running(detail.status)?'执行中…':'开始解决冲突并测试推送'),detail.pr_state!=='merged'&&detail.status!=='merged_cleaned'&&h(Button,{type:'button',variant:'filled',disabled:running(detail.status)||merging,onClick:merge},merging?'合并中…':'合并 PR 到主分支'),h(Button,{type:'button',disabled:running(detail.status)||!!detail.worktree_deleted,onClick:()=>window.confirm('核对远端合并状态并清理工作树 '+detail.worktree_path+'？分支和提交将保留。')&&complete(false)},'标记 PR 已完成并清理工作树')))))
  }
}
