import {createPanoramaCanvas} from './panorama-canvas.js'
import {connectionFor} from './model-profiles.js'
import {documentError,documentTypes,documentHint} from './documents.js'

const kinds={goal:'项目目标',module:'功能模块',requirement:'具体需求'}
const statuses={pending:'待澄清',confirmed:'已确认',deferred:'暂缓',excluded:'已排除'}
const events={chat:'对话分析',edit:'编辑',undo:'撤销',confirm:'确认需求',agreement:'更新约定',sync:'同步看板',archive:'归档并新开',restore:'调出归档'}
const priorities={high:'高',medium:'中',low:'低'}
const fields={scope:'功能范围',objective:'实现目标',acceptance:'验收标准'}
export function iterationChanges(before,after){
  const old=new Map(before.map(n=>[n.id,n]))
  const changed=new Set(after.changed)
  const links=(node,list)=>node.dependsOn.map(id=>list.find(n=>n.id===id)?.title||id).join('、')||'无'
  return after.nodes.filter(n=>changed.has(n.id)).map(n=>{
    const prev=old.get(n.id)
    const dependency=prev&&(prev.dependsOn.length!==n.dependsOn.length||prev.dependsOn.some(id=>!n.dependsOn.includes(id)))
      ? '前置从「'+links(prev,before)+'」改为「'+links(n,after.nodes)+'」':''
    return {id:n.id,title:n.title,label:prev?'修改':'新增',dependency}
  }).concat(after.removed.map(title=>({title,label:'移除'})))
}
export const panoramaStarterPrompts=[
  {label:'新增一个功能',hint:'从用户场景和关键流程说起',text:'我们需要为现有产品新增一个功能。请帮我梳理用户场景、关键流程、边界条件和验收标准，并指出哪些地方需要我确认。'},
  {label:'重构已有流程',hint:'说清现状、痛点和期望',text:'现在有一个使用不顺的流程，我想重新设计。请先帮我拆分现状中的模块与问题，再整理出可渐进落地的目标、需求和验收标准。'},
  {label:'整理一份文档',hint:'上传文档后一起分析',text:'我会附上一份需求文档。请提取其中的项目目标、功能模块、具体需求和依赖关系，并标出含糊或互相冲突的地方。'},
]
const toggle=(list,id)=>list.includes(id)?list.filter(k=>k!==id):[...list,id]
const maxInterfaces=6
const blankInterface=()=>({name:'',inputs:'',outputs:'',errors:''})
const normalizedAgreement=value=>({
  standards:String(value?.standards||'').trim(),
  interfaces:Array.isArray(value?.interfaces)?value.interfaces.map(api=>({
    name:String(api?.name||'').trim(),
    inputs:String(api?.inputs||'').trim(),
    outputs:String(api?.outputs||'').trim(),
    errors:String(api?.errors||'').trim(),
  })):[],
})
const agreementSignature=value=>JSON.stringify(normalizedAgreement(value))
const agreementTextLength=value=>{
  const agreement=normalizedAgreement(value),parts=[]
  if(agreement.standards)parts.push('项目规范\n'+agreement.standards)
  agreement.interfaces.forEach(api=>parts.push(
    `通用接口 · ${api.name}\n输入 · ${api.inputs}\n输出 · ${api.outputs}\n错误与兼容 · ${api.errors}`
  ))
  return parts.reduce((total,part)=>total+part.length+2,0)
}
function validateAgreement(value){
  const agreement=normalizedAgreement(value),errors=[],names=new Set(),duplicates=new Set()
  if(agreement.standards.length>1000)errors.push('项目规范最多 1000 字。')
  agreement.interfaces.forEach((api,index)=>{
    const prefix=`通用接口 ${index+1}：`
    if(!api.name||api.name.length>100)errors.push(prefix+'名称必填，最多 100 字。')
    else if(names.has(api.name)){duplicates.add(api.name);errors.push(`接口名称“${api.name}”重复，请合并为一份契约。`)}
    else names.add(api.name)
    if(!api.inputs||api.inputs.length>180)errors.push(prefix+'输入必填，最多 180 字。')
    if(!api.outputs||api.outputs.length>180)errors.push(prefix+'输出必填，最多 180 字。')
    if(!api.errors||api.errors.length>180)errors.push(prefix+'错误与兼容必填，最多 180 字。')
  })
  if(agreement.interfaces.length>maxInterfaces)errors.push('通用接口最多 '+maxInterfaces+' 个。')
  const total=agreementTextLength(agreement)
  if(total>3000)errors.push('项目规范和通用接口合计最多 3000 字（含标题），当前 '+total+' 字。')
  return {agreement,errors,duplicates,total}
}
function agreementSummary(value){
  const agreement=normalizedAgreement(value),parts=[]
  if(agreement.standards)parts.push('项目规范 '+agreement.standards.length+' 字')
  if(agreement.interfaces.length)parts.push(agreement.interfaces.length+' 个通用接口')
  return parts.length?parts.join(' · '):'尚未设置'
}

function archiveTime(value){
  const date=new Date(value)
  if(Number.isNaN(date.getTime()))return ''
  return date.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
}

function archiveMeta(item){
  const parts=[archiveTime(item?.archived_at)]
  if(item?.requirement_count)parts.push(item.requirement_count+' 项需求')
  if(item?.message_count)parts.push(item.message_count+' 条对话')
  if(parts.filter(Boolean).length===0)parts.push('归档分析')
  return parts.filter(Boolean).join(' · ')
}

function attachment(file){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader()
    reader.onload=()=>resolve({name:file.name,base64:reader.result.split(',')[1]})
    reader.onerror=()=>reject(Error('文档读取失败'))
    reader.readAsDataURL(file)
  })
}

export function createPanorama(React,request,Choice,glass){
  const {createElement:h,useState,useEffect,useRef}=React
  const SegmentedControl = glass?.SegmentedControl
  const Canvas=createPanoramaCanvas(React)
  const button=(label,onClick,disabled=false,className='')=>h('button',{type:'button',onClick,disabled,className},label)

  function Editor({node,nodes,save,cancel,remove}){
    const [draft,set]=useState(node)
    const update=(key,value)=>set({...draft,[key]:value})
    const control=key=>({value:draft[key]||'',onChange:e=>update(key,e.target.value)})
    const select=(key,label,values)=>{
      const items = Object.entries(values).map(([value,label])=>({value,label}))
      return h('label',null,label,h(Choice,{items,value:draft[key]||'',onValueChange:v=>update(key,v),'aria-label':label}))
    }
    const parents=nodes.filter(n=>n.kind!=='requirement'&&n.id!==draft.id)
    const deps=nodes.filter(n=>n.kind==='requirement'&&n.id!==draft.id)
    return h('div',{className:'pna-form'},
      h('strong',null,kinds[node.kind]),
      h('label',null,'名称',h('input',{value:draft.title||'',onChange:e=>update('title',e.target.value),autoFocus:true,maxLength:200})),
      node.kind!=='goal'&&select('parentId','所属目标或模块',Object.fromEntries(parents.map(n=>[n.id,n.title]))),
      ...Object.entries(fields).map(([key,label])=>h('label',{key},label,h('textarea',{value:draft[key]||'',onChange:e=>update(key,e.target.value),rows:3,maxLength:1500}))),
      node.kind==='requirement'&&h(React.Fragment,null,
        h('div',{className:'pna-row'},select('priority','优先级',priorities),
          select('status','状态',Object.fromEntries(Object.entries(statuses).filter(([k])=>k!=='confirmed'||node.status===k)))),
        deps.length>0&&h('details',{open:!!draft.dependsOn.length},h('summary',null,'前置需求 · '+draft.dependsOn.length),
          deps.map(n=>h('label',{key:n.id,className:'pna-check'},h('input',{type:'checkbox',checked:draft.dependsOn.includes(n.id),
            onChange:()=>update('dependsOn',toggle(draft.dependsOn,n.id))}),n.title)))),
      node.status==='confirmed'&&h('small',null,'修改内容后需重新确认，已同步的卡片暂时保持原版本。'),
      h('div',{className:'pna-row'},button('保存',()=>save(draft),!draft.title.trim(),'primary'),button('取消',cancel),
        remove&&button('删除',remove,false,'danger')))
  }

  function AgreementContent({agreement,usage,emptyText='尚未设置项目约定。可先留空开始分析，也可以补充项目规范和通用接口。'}){
    const value=normalizedAgreement(agreement)
    if(!value.standards&&!value.interfaces.length)return h('p',{className:'pna-agreement-empty'},emptyText)
    return h('div',{className:'pna-agreement-content'},
      value.standards&&h('section',{className:'pna-agreement-section'},
        h('strong', null, '项目规范'),h('p',null,value.standards)),
      value.interfaces.length>0&&h('section',{className:'pna-agreement-section'},
        h('strong',null,'通用接口'),
        h('div',{className:'pna-shared-interfaces'},value.interfaces.map((api,index)=>
          h('article',{key:index,className:'pna-shared-interface'},
            h('div',{className:'pna-shared-interface-head'},h('span',null,'通用接口 '+(index+1)),h('code',null,api.name)),
            usage?.(api.name),
            h('div',{className:'pna-shared-interface-fields'},
              [['inputs','输入'],['outputs','输出'],['errors','错误与兼容']].map(([key,label])=>
                h('div',{key,className:'pna-shared-interface-field'},h('b',null,label),h('span',null,api[key])))))))))
  }

  function AgreementForm({draft,onChange,onCancel,onReview,dirty,errors,duplicates,total}){
    const change=(key,value)=>onChange({...draft,[key]:value})
    const changeInterface=(index,key,value)=>onChange({
      ...draft,
      interfaces:draft.interfaces.map((api,i)=>i===index?{...api,[key]:value}:api),
    })
    const field=(index,key,label,hint,placeholder,max,multiline=false)=>{
      const value=draft.interfaces[index]?.[key]||''
      const attrs={
        value,
        'aria-label':`接口 ${index+1} ${label}`,
        'aria-invalid':key==='name'&&duplicates.has(value.trim())?'true':undefined,
        placeholder,
        maxLength:max,
        onChange:e=>changeInterface(index,key,e.target.value),
      }
      return h('label',null,
        h('span',{className:'pna-field-head'},h('span',null,label),h('small',null,value.length+' / '+max)),
        multiline?h('textarea',{...attrs,rows:2}):h('input',attrs),
        h('small',{className:'pna-field-hint'},hint))
    }
    return h('div',{className:'pna-form pna-agreement-form'},
      h('div',{className:'pna-agreement-explainer'},
        h('strong',null,'先确定跨需求的共同规则'),
        h('p',null,'项目约定在需求分析前填写，会随每次分析和看板卡片一起使用。节点的“技术规划”由分析结果生成，描述具体改哪些文件、如何实现和有哪些风险；这里只定义项目级规范与通用接口。')),
      h('label',null,
        h('span',{className:'pna-field-head'},h('span',null,'项目规范（可选）'),h('small',null,(draft.standards||'').length+' / 1000')),
        h('textarea',{
          value:draft.standards||'',
          'aria-label':'项目规范（可选）',
          rows:5,
          maxLength:1000,
          placeholder:'例如：日期统一使用 UTC；接口失败保留业务错误码；跨模块调用必须经过已有服务层；不新增外部依赖。',
          onChange:e=>change('standards',e.target.value),
        }),
        h('small',{className:'pna-field-hint'},'写跨需求共同遵守的约束，不写某个具体需求的实现步骤。')),
      h('div',{className:'pna-agreement-list-head'},
        h('strong',null,'通用接口（可选）'),
        h('small',null,draft.interfaces.length+' / '+maxInterfaces+' 个')),
      !draft.interfaces.length&&h('small',{className:'pna-field-hint'},'没有共享接口时可以不填。添加后，每项都要说明输入、输出、错误与兼容边界。'),
      draft.interfaces.map((api,index)=>h('section',{key:index,className:'pna-interface-card'},
        h('div',{className:'pna-interface-card-head'},
          h('strong',null,'通用接口 '+(index+1)),
          h('button',{
            type:'button',
            className:'danger pna-small-btn',
            'aria-label':'移除接口 '+(index+1),
            onClick:()=>onChange({...draft,interfaces:draft.interfaces.filter((_,i)=>i!==index)}),
          },'移除')),
        field(index,'name','名称','接口或能力标识','例如：GET /stock 或 StockService.count',100),
        field(index,'inputs','输入','入参、类型与必填项','例如：bookId（字符串，必填）；includeReserved（布尔，可选，默认 false）',180,true),
        field(index,'outputs','输出','返回字段、类型与状态','例如：{available: number, reserved: boolean}',180,true),
        field(index,'errors','错误与兼容','错误码、兼容边界和重试约定','例如：404 库存不存在；409 已借出；保留旧字段 reserved，至少兼容两个版本',180,true))),
      button('＋ 添加通用接口',()=>onChange({...draft,interfaces:[...draft.interfaces,blankInterface()]}),draft.interfaces.length>=maxInterfaces,'secondary pna-add-interface'),
      h('div',{className:'pna-agreement-meter'},
        h('small',null,'接口 '+draft.interfaces.length+' / '+maxInterfaces+' 个'),
        h('small',{className:total>3000?'over':''},'约定合计 '+total+' / 3000 字（含标题）')),
      errors.length>0&&h('div',{className:'pna-form-errors',role:'alert'},
        errors.map((message,index)=>h('p',{key:index},message))),
      h('div',{className:'pna-row pna-form-actions'},
        button(dirty?'放弃草稿':'取消',onCancel,false,'secondary'),
        button('复核约定',onReview,false,'primary')))
  }

  return function Panorama({profile,go,settings}){
    const [plan,setPlan]=useState(null),[tab,setTab]=useState('对话'),[selected,pick]=useState('')
    const [editing,edit]=useState(null),[ids,choose]=useState([]),[text,write]=useState(''),[file,attach]=useState(null)
    const [busy,wait]=useState(false),[error,fail]=useState(''),[notice,tell]=useState('')
    const [past,preview]=useState(null),[changes,setChanges]=useState(null)
    const [pastSelection,selectPast]=useState('')
    const [agreementMode,setAgreementMode]=useState('view'),[agreementDraft,setAgreementDraft]=useState(null)
    const [restoreTarget,setRestoreTarget]=useState('')
    const feed=useRef(null),upload=useRef(null),panel=useRef(null)
    const inFlight=useRef(false),historyToken=useRef(0),draftGuard=useRef(false)
    useEffect(()=>{
      if(editing||selected||tab==='确认')panel.current?.scrollIntoView({block:'nearest'})
    },[editing,selected,tab])
    const reload=()=>{
      const token=++historyToken.current
      return request('/panorama').then(p=>{
        if(token!==historyToken.current)return
        setPlan(p);fail('');preview(null);choose([]);setRestoreTarget('');setChanges(null)
      }).catch(e=>{if(token===historyToken.current)fail(e.message)})
    }
    useEffect(()=>{reload()},[])
    useEffect(()=>()=>{historyToken.current++},[])
    useEffect(()=>{if(feed.current) feed.current.scrollTop=feed.current.scrollHeight},[plan,tab])
    if(!plan)return h('section',{className:'pna pna-boot'},h('p',null,error||'正在载入全景图…'),error&&button('重试',reload,false,'secondary'))
    const visible=past||plan, nodes=visible.nodes, activeId=past?pastSelection:selected, focus=nodes.find(n=>n.id===activeId)
    const starting=!past&&!nodes.length&&!plan.messages.length
    const archives=Array.isArray(plan.archives)?plan.archives:[]
    const hasAnalysis=!!(nodes.length||plan.messages.length)
    const savedAgreement=normalizedAgreement(plan.agreement)
    const agreementCheck=validateAgreement(agreementDraft||savedAgreement)
    const hasAgreementDraft=agreementMode!=='view'&&!!agreementDraft&&
      agreementSignature(agreementDraft)!==agreementSignature(plan.agreement)
    draftGuard.current=hasAgreementDraft
    const tabs=past?['历史']:['对话',...(nodes.length?['详情']:[]),'约定',...(nodes.length?['确认']:[])]
    const currentTab=!past&&((tab==='历史'&&plan.history.length)||(tab==='归档'&&archives.length))?tab:tabs.includes(tab)?tab:tabs[0]
    const requirements=nodes.filter(n=>n.kind==='requirement')
    const pending=requirements.filter(n=>n.status==='pending')
    const confirmed=requirements.filter(n=>n.status==='confirmed')
    const locked=busy||!!past||!!editing||hasAgreementDraft
    const impact=nodes.filter(n=>visible.impacted.includes(n.id)&&n.kind==='requirement')
    async function act(action,extra={}){
      if(inFlight.current)return false
      if(draftGuard.current&&action!=='agreement'){
        setTab('约定');fail('项目约定有未保存草稿，请先复核保存或放弃草稿。');tell('')
        return false
      }
      inFlight.current=true
      historyToken.current++
      wait(true);fail('');tell('')
      try{
        if(action==='chat'){
          extra={text,focus:focus?.id||'',connection:connectionFor(profile),document:file?await attachment(file):null}
        }
        const result=await request('/panorama','POST',{repo:plan.repo,revision:plan.revision,action,...extra},action==='chat'?profile.key:undefined)
        setPlan(result);choose([]);preview(null)
        setChanges(action==='chat'?iterationChanges(nodes,result):null)
        if(!result.nodes.some(n=>n.id===selected))pick('')
        if(action==='example'){pick('stock');setTab('详情')}
        if(action==='agreement'||action==='archive'||action==='restore'){setAgreementMode('view');setAgreementDraft(null)}
        else edit(null)
        if(action==='archive'||action==='restore'){
          pick('');edit(null);write('');attach(null);setTab('对话');setRestoreTarget('')
        }
        if(action==='chat'){write('');attach(null);setTab('对话')}
        if(action==='agreement'){
          const reset=result.changed?.length||0
          const linked=result.nodes.filter(n=>n.kind==='requirement'&&result.links[n.id]).length
          const parts=['项目约定已保存']
          if(reset)parts.push(reset+' 项已确认需求已退回待复核')
          if(linked)parts.push(linked+' 项已同步卡片保持旧版，复核确认后需再次同步')
          tell(parts.join('；')+'。')
        }
        if(action==='sync')tell('看板已同步，更新 '+result.changed.length+' 项卡片')
        if(action==='confirm')tell('已确认 '+extra.ids.length+' 项需求')
        if(action==='undo')tell('已撤销上一步')
        if(action==='archive')tell('本次分析已归档，可以开始新一轮设计；旧分析可在“归档”中随时调出。')
        if(action==='restore')tell(result.swapped?'已调出归档分析；调出前的当前分析也已自动归档并保留。':'已调出归档分析。')
        return true
      }catch(e){fail(e.message);return false}finally{inFlight.current=false;wait(false)}
    }
    function add(kind){
      const parent=focus?.kind==='requirement'?focus.parentId:focus?.id
      edit({id:crypto.randomUUID(),kind,parentId:kind==='goal'?'':parent||nodes.find(n=>n.kind==='goal').id,
        title:'',priority:'medium',status:'pending',dependsOn:[],scope:'',objective:'',acceptance:''})
    }
    function save(n){
      const next=nodes.some(x=>x.id===n.id)?nodes.map(x=>x.id===n.id?n:x):[...nodes,n]
      act('edit',{nodes:next}).then(ok=>{if(ok){pick(n.id);setTab('详情')}})
    }
    function send(){
      if(draftGuard.current){
        setTab('约定');fail('项目约定有未保存草稿，请先复核保存或放弃草稿。');tell('')
        return
      }
      if(!profile?.key||!profile?.model){settings();return}
      if(text.trim()||file)act('chat')
    }
    function editAgreement(){
      if(!agreementDraft)setAgreementDraft(normalizedAgreement(plan.agreement))
      setAgreementMode('edit');setTab('约定');fail('');tell('')
    }
    function cancelAgreement(){
      setAgreementMode('view');setAgreementDraft(null);fail('');tell('')
    }
    function reviewAgreement(){
      if(agreementCheck.errors.length){fail(agreementCheck.errors[0]);return}
      fail('');tell('');setAgreementMode('review')
    }
    function saveAgreement(){
      if(!agreementDraft||agreementCheck.errors.length||
        agreementSignature(agreementDraft)===agreementSignature(plan.agreement))return Promise.resolve(false)
      return act('agreement',{agreement:agreementCheck.agreement})
    }
    async function previewRevision(revision){
      const token=++historyToken.current
      try{
        const result=await request('/panorama?revision='+revision)
        if(token===historyToken.current){fail('');tell('');selectPast(activeId);preview(result)}
      }catch(e){if(token===historyToken.current)fail(e.message)}
    }
    function exitPreview(){historyToken.current++;preview(null)}
    function restoreArchive(archiveId){
      if(!archiveId||busy||inFlight.current)return
      return act('restore',{archive_id:archiveId})
    }
    const linked=n=> {
      const c=visible.cards[n.id]
      return c&&h('div',{className:'pna-link'},'看板 · '+(c.deleted_at?'已移除':({backlog:'待开发',doing:'进行中',ready:'待验收',done:'已完成'}[c.status])),
        c.worktree&&h('div',null,'Worktree · '+c.worktree),
        c.tasks.map((t,i)=>h('div',{key:i},t.title+' · '+t.status)))
    }
    const titleOf=id=>nodes.find(n=>n.id===id)?.title||id
    const visibleAgreement=normalizedAgreement(visible.agreement)
    const hasSavedAgreement=!!savedAgreement.standards||savedAgreement.interfaces.length>0
    const agreementDirty=!!agreementDraft&&
      agreementSignature(agreementDraft)!==agreementSignature(plan.agreement)
    const agreementLabel=agreementMode==='review'&&agreementDirty?'等待复核':
      agreementDirty?'有未保存草稿':hasSavedAgreement?'已设置':'尚未设置'
    const agreementScope=()=>h('div',{className:'pna-agreement-explainer'},
      h('strong',null,'项目规范与共用接口'),
      h('p',null,'对话分析和看板卡片共用以下约定。各需求的接口变更和前置契约可在节点详情中查看。'))
    const agreementReference=()=>h('section',{className:'pna-agreement-ref','aria-label':'项目约定入口'},
      h('div',{className:'pna-agreement-ref-copy'},
        h('strong',null,'项目共用接口'),
        h('small',null,agreementSummary(visibleAgreement)),
        visibleAgreement.interfaces.map(api=>h('code',{key:api.name},api.name))),
      !past&&button('查看约定',()=>setTab('约定'),false,'secondary pna-small-btn'))
    const agreementCallout=leading=>{
      const action=agreementDirty?(agreementMode==='review'?'继续复核':'继续编辑'):
        hasSavedAgreement?'查看约定':'设置项目约定'
      const open=()=>{
        if(agreementMode==='view'&&!hasSavedAgreement)editAgreement()
        else setTab('约定')
      }
      const description=agreementDirty?
        '草稿尚未保存。开始分析、确认或同步前，需要先复核保存或明确放弃。':
        hasSavedAgreement?agreementSummary(savedAgreement)+'。'+
          (leading?'下次分析会使用这份约定，仍可继续修改。':'修改后需复核，已同步卡片不会自动更新。'):
        leading?'先写跨需求的共同规范和通用接口，可留空；它和节点的技术规划分开管理。':
        '尚未设置。可先补充共同规范与接口，也可留空直接分析。'
      return h('article',{className:'pna-agreement-callout'+(leading?' pna-agreement-leading':'')+(agreementDirty?' is-dirty':'')},
        h('div',{className:'pna-agreement-callout-copy'},
          h('small',null,leading?'分析前可设置 · 项目约定':'项目约定'),
          h('strong',null,agreementLabel),
          h('small',null,description)),
        button(action,open,false,(agreementDirty?'primary':'secondary')+' pna-small-btn'))
    }
    const archiveCard=item=>h('article',{key:item.id,className:'pna-archive-card'},
      h('div',{className:'pna-archive-card-main'},
        h('strong',null,item.title||'未命名分析'),
        h('small',null,archiveMeta(item))),
      restoreTarget===item.id
        ? h('div',{className:'pna-archive-confirm',role:'group','aria-label':'确认调出归档分析'},
            h('small',null,hasAnalysis
              ? '调出后，当前分析会先自动归档，不会丢失。'
              : '这份分析会调回当前工作区。'),
            button('确认调出',()=>restoreArchive(item.id),busy,'primary pna-small-btn'),
            button('取消',()=>setRestoreTarget(''),false,'secondary pna-small-btn'))
        : button('调出',()=>setRestoreTarget(item.id),busy||past,'secondary pna-small-btn'))
    const archivePanel=leading=>h('section',{className:'pna-archive-panel'+(leading?' pna-archive-leading':'')},
      h('div',{className:'pna-archive-head'},
        h('div',null,
          h('strong',null,'已归档分析'),
          h('small',null,'归档会保留当前节点与对话，并开启一次新的设计；调出时如果当前已有分析，会先自动归档。')),
        h('span',{className:'pna-archive-count'},archives.length+' 份')),
      archives.length
        ? h('div',{className:'pna-archive-list'},archives.map(archiveCard))
        : h('p',{className:'pna-archive-empty'},'还没有归档分析。完成一次梳理后，可以在页面顶部选择“归档并新开”。'))
    function inspect(id){
      if(past){selectPast(id);return}
      pick(id);setTab('详情')
    }
    function interfaceUsage(name){
      const matches=requirements.filter(n=>n.technical?.interfaces.some(api=>api.name===name))
      if(!matches.length)return h('small',null,'暂无同名接口的技术规划')
      const dependents=requirements.filter(n=>n.dependsOn.some(id=>matches.some(x=>x.id===id)))
      const links=(label,list)=>list.length>0&&h('div',{className:'pna-row'},h('b',null,label),
        list.map(n=>h('button',{key:n.id,type:'button',className:'pna-small-btn',onClick:()=>inspect(n.id)},n.title)))
      return h('div',{className:'pna-api-usage'},links('同名接口规划',matches),links('直接依赖这些需求',dependents))
    }
    function relations(n){
      const upstream=n.dependsOn.map(id=>nodes.find(x=>x.id===id)).filter(Boolean)
      const downstream=nodes.filter(x=>x.dependsOn.includes(n.id))
      const group=(label,list)=>h('div',null,h('b',null,label+' · '+list.length),
        list.map(x=>h('button',{key:x.id,type:'button',onClick:()=>inspect(x.id)},
          x.title,h('small',null,(statuses[x.status]&&x.kind==='requirement'?statuses[x.status]:kinds[x.kind])+' ›'))))
      return h('section',{className:'pna-relations'},
        n.parentId&&button('上级 · '+titleOf(n.parentId),()=>inspect(n.parentId)),
        n.kind==='requirement'?h(React.Fragment,null,group('需先完成',upstream),group('依赖本项',downstream)):
          group('直接下级',nodes.filter(x=>x.parentId===n.id)))
    }
    function technicalPlan(n){
      const parents=nodes.filter(x=>n.dependsOn.includes(x.id)&&(x.technical?.interfaces.length||x.technical?.shared.length))
      if(n.kind!=='requirement')return null
      const tech=n.technical||{files:[],shared:[],risks:[],interfaces:[]}, info=visible.planning?.[n.id]
      const group=(label,values)=>values.length>0&&h('p',null,h('b',null,label),values.join('、'))
      const contracts=apis=>apis.map((api,i)=>h('div',{key:i,className:'pna-contract'},
        h('span',{'data-mode':api.mode},api.mode),h('code',null,api.name),
        h('div',null,api.contract),api.source&&h('small',null,api.source)))
      return h('section',{className:'pna-technical'},
        h('strong',null,tech.foundation?'公共前置':'技术规划'),
        info&&h('span',null,info.wave?'建议第 '+info.wave+' 批':'前置未启用'),
        parents.map(parent=>h('div',{key:parent.id,className:'pna-origin'},
          h('b',null,'前置提供 · '+parent.title),contracts(parent.technical.interfaces),
          group('共享结构与模块',parent.technical.shared))),
        tech.interfaces.length>0&&h('div',null,h('b',null,'本项接口'),contracts(tech.interfaces)),
        n.technical&&h('small',null,tech.baseline?'源码基线 · '+tech.baseline:'未取得源码，需核对现有实现'),
        group('可并行候选',(info?.parallel||[]).map(titleOf)),
        group('需协调',Object.entries(info?.conflicts||{}).map(([id,paths])=>titleOf(id)+' · '+paths.join('、'))),
        group('风险与规避',tech.risks),
        group('共享结构与模块',tech.shared),group('预计改动',tech.files))
    }
    const details=n=>h('article',{key:n.id,className:'pna-detail'},h('strong',null,n.title),
      h('small',null,n.kind==='requirement'?statuses[n.status]+' · '+priorities[n.priority]+'优先级':kinds[n.kind]),
      relations(n),
      Object.entries(fields).map(([k,label])=>h('p',{key:k},h('b',null,label),n[k]||'待补充')),
      technicalPlan(n),agreementReference(),linked(n))
    const agreementPanel=()=>{
      if(agreementMode==='edit'){
        const draft=agreementDraft||savedAgreement
        return h(AgreementForm,{
          draft,
          onChange:setAgreementDraft,
          onCancel:cancelAgreement,
          onReview:reviewAgreement,
          dirty:agreementSignature(draft)!==agreementSignature(plan.agreement),
          errors:agreementCheck.errors,
          duplicates:agreementCheck.duplicates,
          total:agreementCheck.total,
        })
      }
      if(agreementMode==='review'){
        const draft=agreementDraft||savedAgreement
        const linkedCount=requirements.filter(n=>plan.links[n.id]).length
        return h('div',{className:'pna-scroll pna-agreement-review'},
          agreementScope(),
          h('article',{className:'pna-agreement-review-card'},
            h('div',{className:'pna-agreement-card-head'},
              h('strong',null,'复核将要保存的项目约定'),
              h('small',null,'当前尚未写入，可以返回继续修改。')),
            h(AgreementContent,{agreement:draft,emptyText:'当前草稿会清空项目规范和全部通用接口。'})),
          h('section',{className:'pna-agreement-impact','aria-label':'保存影响'},
            h('strong',null,'保存后的影响'),
            !agreementDirty?h('p',null,'内容与已保存版本一致，无需再次保存。'):h(React.Fragment,null,
              h('p',null,'项目约定变更后，分析会使用新版本；已有需求与卡片不会被静默改写。'),
              confirmed.length>0&&h('p',null,confirmed.length+' 项已确认需求会退回待澄清，需要重新复核确认。'),
              linkedCount>0&&h('p',null,linkedCount+' 项已同步卡片保持旧版，复核确认后仍需再次同步。'),
              !confirmed.length&&!linkedCount&&h('p',null,'当前没有已确认或已同步需求，新约定会用于后续分析与卡片。'))),
          h('div',{className:'pna-row pna-form-actions'},
            button('返回修改',()=>setAgreementMode('edit'),false,'secondary'),
            button(agreementDirty?'确认保存':'无需保存',saveAgreement,busy||!agreementDirty,'primary')))
      }
      return h('div',{className:'pna-scroll pna-agreement-view'},
        agreementScope(),
        h('article',{className:'pna-agreement-saved'},
          h('div',{className:'pna-agreement-card-head'},
            h('div',null,h('strong',null,'当前项目约定'),h('small',null,agreementLabel+' · v'+plan.revision)),
            button(hasSavedAgreement?'编辑约定':'填写约定',editAgreement,false,'primary pna-small-btn')),
          h(AgreementContent,{agreement:savedAgreement,usage:interfaceUsage})),
        h('small',{className:'pna-agreement-footnote'},'修改约定要先复核再保存；保存会退回已确认需求，已同步卡片需重新确认并再次同步后才更新。'))
    }
    const startSteps=[
      ['01','描述目标','输入想法或上传文档'],
      ['02','看图讨论','选中节点，补充范围、接口和依赖'],
      ['03','确认并同步','逐项复核，再同步到需求看板'],
    ]
    const startStage=h('div',{className:'pna-start-stage'},
      h('section',{className:'pna-start-hero'},
        h('div',{className:'pna-start-copy'},
          h('span',{className:'pna-start-kicker'},'需求分析工作区'),
          h('strong',null,'把想法梳理成清晰、可执行的需求'),
          h('p',null,'先说说谁在什么场景下遇到了什么问题。每轮讨论后，都可以在图上查看变化。')),
        h('ol',{className:'pna-start-flow'},startSteps.map(([number,title,description])=>
          h('li',{key:number},h('b',null,number),h('div',null,h('strong',null,title),h('small',null,description)))))))
    const examples=h('section',{className:'pna-start-examples','aria-label':'需求示例'},
        h('div',{className:'pna-start-examples-head'},
          h('strong',null,'不知道从哪开始？先点一个示例'),
          h('small',null,'点击后会填入输入框，可以继续修改再发送。')),
        h('div',{className:'pna-start-prompt-grid'},panoramaStarterPrompts.map(item=>
          h('button',{key:item.label,type:'button',className:'pna-start-prompt',disabled:busy,
            onClick:()=>{write(item.text);panel.current?.querySelector('textarea')?.focus()}},h('b',null,item.label),h('span',null,item.hint)))))
    const messages=h(React.Fragment,null,
      !past&&!starting&&agreementDirty&&agreementCallout(false),
      starting?startStage:h('div',{className:'pna-scroll',ref:feed},
        !plan.messages.length&&h('article',{className:'pna-intro'},
          h('strong',null,'继续梳理需求'),
          h('p',null,'说说还需要补充的功能、约束或验收标准。'),
          !text&&!file&&button('填入示例',()=>write('为社区图书馆设计预约借书系统。读者能查库存、预约和取消，管理员能确认取书。请梳理依赖并指出需要澄清的问题。'))),
        plan.messages.map((m,i)=>h('div',{key:i,className:'pna-msg '+m.role},m.content)),
        changes&&h('section',{className:'pna-delta','aria-label':'本轮变化'},
          h('strong',null,'v'+plan.revision+' · '+(changes.length?'本轮变化 '+changes.length+' 项':'本轮仅讨论，拓扑未变')),
          changes.map((item,i)=>item.id?h('button',{type:'button',key:i,onClick:()=>inspect(item.id)},
            item.label+' · '+item.title,item.dependency&&h('small',null,item.dependency)):
            h('small',{key:i},'移除 · '+item.title))),
        busy&&h('small',{role:'status'},'正在处理…')),
      !starting&&h('div',{className:'pna-row pna-focus'},h('span',null,focus?'讨论 · '+focus.title:'讨论整个项目'),
        focus&&button('取消聚焦',()=>pick(''),false,'secondary')),
      h('div',{className:'pna-compose'+(starting?' pna-compose-start':'')},
        plan.repo&&h('small',null,starting?'描述目标、使用场景或问题；也可以上传需求文档。':'发送时会附上已提交代码的相对路径和符号摘要。'),
        file&&button(file.name+' ×',()=>attach(null)),
        h('textarea',{'aria-label':'需求描述',rows:starting?6:3,value:text,onChange:e=>write(e.target.value),placeholder:focus?'补充这个节点的范围或验收标准…':starting?'例如：为社区图书馆设计预约借书系统，读者可以查询库存、预约和取消，管理员可以确认取书…':'描述需求，或说明要做的修改…',
          onKeyDown:e=>{if(e.ctrlKey&&e.key==='Enter')send()}}),
        h('input',{type:'file',hidden:true,ref:upload,accept:documentTypes,onChange:e=>{
          const f=e.target.files[0];e.target.value=''
          if(f){const err=documentError(f);fail(err||'');attach(err?null:f)}
        }}),
        h('div',{className:'pna-row pna-compose-row'},h('div',{className:'pna-compose-tools'},h('span',{title:documentHint},button('＋ 文档',()=>upload.current.click(),false,'secondary')),
          h('button',{type:'button',className:'model secondary',onClick:settings,
            title:'模型与密钥设置 · '+(profile?.model||'设置模型'),'aria-label':'模型与密钥设置 · '+(profile?.model||'设置模型')},
            h('span',null,profile?.model||'设置模型'))),
          button(starting?'开始分析':'发送并更新图',send,(!text.trim()&&!file)||hasAgreementDraft,'primary send'))),
      starting&&h('div',{className:'pna-row'},
        button('不经过 AI，手动创建项目目标',()=>add('goal'),locked,'secondary pna-manual'),
        plan.exampleAvailable&&button('加载图书馆示例（离线）',()=>act('example'),locked,'secondary')),
      starting&&examples,
      starting&&agreementCallout(true),
      starting&&archives.length>0&&archivePanel(true))
    const reviewItem=n=>h('article',{key:n.id,className:'pna-check-row'},
      h('label',{className:'pna-check'},
        n.status==='pending'&&h('input',{type:'checkbox',checked:ids.includes(n.id),onChange:()=>choose(toggle(ids,n.id))}),
        n.status==='pending'?n.title:statuses[n.status]+' · '+n.title),
      h('small',null,'验收 · '+(n.acceptance||'待补充')),
      n.dependsOn.length>0&&h('small',null,'前置 · '+n.dependsOn.map(id=>titleOf(id)+'（'+statuses[nodes.find(x=>x.id===id)?.status]+'）').join('、')),
      button('详情',()=>{pick(n.id);setTab('详情')},false,'secondary pna-small-btn'))
    const reviewed=requirements.filter(n=>n.status!=='pending')
    const allSelected=pending.length>0&&pending.every(n=>ids.includes(n.id))
    const review=h('div',{className:'pna-scroll'},
      agreementCallout(false),
      impact.length>0&&h('article',{className:'pna-impact-wrap'},h('strong',null,'影响分析 · '+impact.length+' 项'),
        impact.map(n=>h('div',{key:n.id,className:'pna-impact'},n.title,
          visible.links[n.id]?.acceptance&&visible.links[n.id].acceptance!==n.acceptance&&
            h('small',null,'原验收 · '+visible.links[n.id].acceptance),
          h('small',null,'复核验收 · '+(n.acceptance||'未填写')),linked(n)))),
      pending.length?h('div',{className:'pna-row pna-batch'},button(allSelected?'取消全选':'全选待澄清',()=>choose(allSelected?[]:pending.map(n=>n.id))),
        button('确认所选 ('+ids.length+')',()=>act('confirm',{ids}),!ids.length,'primary')):
        h('p',null,requirements.length?'没有待澄清的需求。':'添加具体需求后可在这里确认。'),
      pending.map(reviewItem),
      reviewed.length>0&&h('details',{open:!pending.length},h('summary',null,'已确认、暂缓或排除 · '+reviewed.length),reviewed.map(reviewItem)),
      h('small',null,'同步仅更新已确认的卡片。暂缓或排除不会撤回已有卡片，也不会中断运行中的任务。'))
    const history=h('div',{className:'pna-scroll'},
      past&&h('section',{className:'pna-agreement-history','aria-label':'此版本的项目约定'},
        h('div',{className:'pna-agreement-card-head'},
          h('div',null,h('strong',null,'该版本的项目约定'),h('small',null,'历史快照 · v'+visible.revision)),
          h('span',{className:'pna-readonly-badge'},'只读')),
        h(AgreementContent,{agreement:visibleAgreement,emptyText:'该版本没有设置项目约定。'})),
      past&&focus&&details(focus),
      plan.history.map(r=>h('div',{className:'pna-version',key:r.revision},
        button('v'+r.revision+' · '+(events[r.action]||r.action),()=>previewRevision(r.revision),busy),
        h('small',null,r.created))))
    const noteKind=error?'error':past?'history':plan.source!=='local'?'warn':'info'
    return h('section',{className:starting?'pna pna-start':'pna'},
      h('header',{className:'pna-head'},
        h('div',{className:'pna-head-copy'},h('h1',null,'需求分析'),h('small',{title:plan.repo},plan.repo||'默认看板',' · v'+visible.revision)),
        h('div',{className:'pna-head-actions'},
          !!requirements.length&&h('span',{className:'pna-count'},'已确认 '+confirmed.length+' / '+requirements.length),
          !past&&plan.undo!=null&&button('撤销',()=>act('undo'),locked),
          !past&&plan.history.length>0&&button('历史',()=>setTab('历史'),locked,'secondary'),
          !past&&hasAnalysis&&button('归档并新开',()=>act('archive'),locked,'secondary pna-archive-action'),
          !past&&archives.length>0&&button('已归档 '+archives.length,()=>setTab('归档'),locked,'secondary'),
          button('需求看板',()=>go(5),false,'secondary'),
          !past&&plan.source==='local'&&confirmed.length>0&&button('同步至看板',()=>act('sync'),locked,'primary'))),
      (error||notice||past||plan.source!=='local')&&h('div',{className:'pna-note '+noteKind,role:'status'},
        h('span',null,error||notice||(past?'历史版本 · 只读':'GitHub 看板仅支持规划，请切换本地看板后同步。')),
        error&&button('刷新',reload,false,'secondary'),past&&button('退出预览',exitPreview,false,'secondary'),(error||notice)&&button('关闭',()=>{fail('');tell('')},false,'secondary')),
      h('div',{className:'pna-body'},
        !starting&&h('div',{className:'pna-map'},
          !!nodes.length&&h('div',{className:'pna-tools'},h('strong',null,'需求全景图'),
            focus&&currentTab!=='对话'&&button('取消聚焦',()=>past?selectPast(''):pick(''),busy||!!editing,'secondary'),
            !past&&button('＋ 模块',()=>add('module'),locked),
            !past&&button('＋ 需求',()=>add('requirement'),locked),
            !past&&pending.length>0&&button('待澄清 '+pending.length,()=>setTab('确认'),locked,'pna-pending'),
            visible.removed.length>0&&h('small',null,'已移除 · '+visible.removed.join('、')),
            !!impact.length&&!past&&button('复核影响 · '+impact.length,()=>setTab('确认'),locked)),
          h('div',{className:'pna-space'},nodes.length?h(Canvas,{nodes,planning:visible.planning,selectedId:activeId,
            changed:visible.revision===1?[]:visible.changed,busy,readOnly:!!past||!!editing||hasAgreementDraft,
            onSelect:id=>{if(!editing&&!busy)inspect(id)},
            onMove:(id,x,y)=>{if(!locked)return act('edit',{nodes:nodes.map(n=>n.id===id?{...n,x,y}:n)})}}):
            h('div',{className:'pna-empty'},h('div',{className:'pna-tree','aria-hidden':true},h('i'),h('i'),h('i')),
              h('h2',null,past?'该版本没有节点':'先确定项目目标'),
              !past&&button('创建项目目标',()=>add('goal'),locked)))),
        h('fieldset',{disabled:busy,ref:panel,'aria-label':'需求分析操作',className:starting?'pna-start-fieldset':''},
          editing?h(Editor,{node:editing,nodes,save,cancel:()=>edit(null),
            remove:nodes.some(n=>n.id===editing.id)&&!plan.links[editing.id]?()=>act('edit',{nodes:nodes.filter(n=>n.id!==editing.id)}):null}):
          h(React.Fragment,null,
            !past&&['历史','归档'].includes(currentTab)
              ? h('div',{className:'pna-row'},button('返回对话',()=>setTab('对话')),h('strong',null,currentTab))
              : tabs.length>1&&(SegmentedControl
              ? h(SegmentedControl, {
                  className: 'pna-tabs-segmented',
                  size: 'md',
                  'aria-label': '需求分析视图',
                  value: currentTab,
                  onValueChange: v => { if (tabs.includes(v)) setTab(v) },
                  items: tabs.map(t => ({value: t, label: t})),
                })
              : h('nav',null,tabs.map(t=>h('button',{key:t,className:t===currentTab?'active':'',onClick:()=>setTab(t)},t)))),
            currentTab==='约定'?agreementPanel():currentTab==='对话'?messages:currentTab==='确认'?review:currentTab==='归档'?archivePanel():currentTab==='历史'?history:
              focus?h(React.Fragment,null,
                h('div',{className:'pna-row'},button('讨论此项',()=>setTab('对话'),false,'primary'),button('编辑',()=>edit(focus),locked),
                  focus.kind==='requirement'&&focus.status==='pending'&&button('确认需求',()=>act('confirm',{ids:[focus.id]}),locked)),
                h('div',{className:'pna-scroll',key:focus.id},details(focus))):
                h('div',{className:'pna-scroll pna-delta'},h('strong',null,'选择节点查看依赖与接口'),
                  nodes.map(n=>h('button',{key:n.id,type:'button',onClick:()=>inspect(n.id)},kinds[n.kind]+' · '+n.title)))))))
  }
}
