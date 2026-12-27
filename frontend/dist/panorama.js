import {createPanoramaCanvas} from './panorama-canvas.js'
import {connectionFor} from './model-profiles.js'
import {documentError,documentTypes,documentHint} from './documents.js'

const kinds={goal:'项目目标',module:'功能模块',requirement:'具体需求'}
const statuses={pending:'待澄清',confirmed:'已确认',deferred:'暂缓',excluded:'已排除'}
const events={chat:'对话分析',edit:'编辑',undo:'撤销',confirm:'确认需求',sync:'同步看板'}
const priorities={high:'高',medium:'中',low:'低'}
const fields={scope:'功能范围',objective:'实现目标',acceptance:'验收标准'}
const toggle=(list,id)=>list.includes(id)?list.filter(k=>k!==id):[...list,id]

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

  return function Panorama({profile,go,settings}){
    const [plan,setPlan]=useState(null),[tab,setTab]=useState('对话'),[selected,pick]=useState('')
    const [editing,edit]=useState(null),[ids,choose]=useState([]),[text,write]=useState(''),[file,attach]=useState(null)
    const [busy,wait]=useState(false),[error,fail]=useState(''),[notice,tell]=useState('')
    const [past,preview]=useState(null)
    const feed=useRef(null),upload=useRef(null),panel=useRef(null)
    useEffect(()=>{
      if(editing||selected||tab==='确认')panel.current?.scrollIntoView({block:'nearest'})
    },[editing,selected,tab])
    const reload=()=>request('/panorama').then(p=>{setPlan(p);fail('');preview(null);choose([])}).catch(e=>fail(e.message))
    useEffect(()=>{reload()},[])
    useEffect(()=>{if(feed.current) feed.current.scrollTop=feed.current.scrollHeight},[plan,tab])
    if(!plan)return h('section',{className:'pna pna-boot'},h('p',null,error||'正在载入全景图…'),error&&button('重试',reload,false,'secondary'))
    const visible=past||plan, nodes=visible.nodes, focus=nodes.find(n=>n.id===selected)
    const starting=!past&&!nodes.length&&!plan.messages.length
    const tabs=past?['历史']:['对话',...(focus?['详情']:[]),...(nodes.length?['确认']:[]),...(plan.history.length?['历史']:[])]
    const currentTab=tabs.includes(tab)?tab:tabs[0]
    const requirements=nodes.filter(n=>n.kind==='requirement')
    const pending=requirements.filter(n=>n.status==='pending')
    const confirmed=requirements.filter(n=>n.status==='confirmed')
    const locked=busy||!!past||!!editing
    const impact=nodes.filter(n=>visible.impacted.includes(n.id)&&n.kind==='requirement')
    async function act(action,extra={}){
      if(busy)return false
      wait(true);fail('');tell('')
      try{
        if(action==='chat'){
          extra={text,focus:focus?.id||'',connection:connectionFor(profile),document:file?await attachment(file):null}
        }
        const result=await request('/panorama','POST',{repo:plan.repo,revision:plan.revision,action,...extra},action==='chat'?profile.key:undefined)
        setPlan(result);choose([]);edit(null)
        if(action==='chat'){write('');attach(null)}
        if(action==='sync')tell('看板已同步，更新 '+result.changed.length+' 项卡片')
        if(action==='confirm')tell('已确认 '+extra.ids.length+' 项需求')
        if(action==='undo')tell('已撤销上一步')
        return true
      }catch(e){fail(e.message);return false}finally{wait(false)}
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
      if(!profile?.key||!profile?.model){settings();return}
      if(text.trim()||file)act('chat')
    }
    const linked=n=> {
      const c=visible.cards[n.id]
      return c&&h('div',{className:'pna-link'},'看板 · '+(c.deleted_at?'已移除':({backlog:'待开发',doing:'进行中',ready:'待验收',done:'已完成'}[c.status])),
        c.worktree&&h('div',null,'Worktree · '+c.worktree),
        c.tasks.map((t,i)=>h('div',{key:i},t.title+' · '+t.status)))
    }
    const titleOf=id=>nodes.find(n=>n.id===id)?.title||id
    function technicalPlan(n){
      const parents=n.dependsOn.map(id=>nodes.find(x=>x.id===id)?.technical).filter(Boolean)
      if(!n.technical&&!parents.length)return null
      const tech=n.technical||{files:[],shared:[],risks:[],interfaces:[]}, info=visible.planning?.[n.id]
      const group=(label,values)=>values.length>0&&h('p',null,h('b',null,label),values.join('、'))
      const inherited=parents.flatMap(parent=>parent.interfaces)
      const contracts=(apis,label)=>apis.map((api,i)=>h('div',{key:label+i,className:'pna-contract'},
        h('span',{'data-mode':api.mode},label||api.mode),h('code',null,api.name),
        h('div',null,api.contract),api.source&&h('small',null,api.source)))
      return h('section',{className:'pna-technical'},
        h('strong',null,tech.foundation?'公共前置':'技术规划'),
        info&&h('span',null,info.wave?'建议第 '+info.wave+' 批':'前置未启用'),
        h('small',null,tech.baseline?'源码基线 · '+tech.baseline:'未取得源码，需核对现有实现'),
        group('可并行候选',(info?.parallel||[]).map(titleOf)),
        group('需协调',Object.entries(info?.conflicts||{}).map(([id,paths])=>titleOf(id)+' · '+paths.join('、'))),
        group('风险与规避',tech.risks),
        group('复用前置结构与模块',parents.flatMap(parent=>parent.shared)),
        contracts(inherited,'沿用'),contracts(tech.interfaces,''),
        group('共享结构与模块',tech.shared),group('预计改动',tech.files))
    }
    const details=n=>h('article',{key:n.id,className:'pna-detail'},h('strong',null,n.title),
      h('small',null,n.kind==='requirement'?statuses[n.status]+' · '+priorities[n.priority]+'优先级':kinds[n.kind]),
      Object.entries(fields).map(([k,label])=>h('p',{key:k},h('b',null,label),n[k]||'待补充')),
      n.dependsOn.length>0&&h('p',null,'前置 · '+nodes.filter(x=>n.dependsOn.includes(x.id)).map(x=>x.title).join('、')),
      technicalPlan(n),linked(n))
    const messages=h(React.Fragment,null,
      h('div',{className:'pna-scroll',ref:feed},
        !plan.messages.length&&h('article',{className:'pna-intro'},
          h('strong',null,starting?'你想解决什么问题？':'继续梳理需求'),
          h('p',null,starting?'描述使用场景，或上传文档，生成项目目标、模块和具体需求。':'说说还需要补充的功能、约束或验收标准。'),
          !text&&!file&&button('填入示例',()=>write('为社区图书馆设计预约借书系统。读者能查库存、预约和取消，管理员能确认取书。请梳理依赖并指出需要澄清的问题。'))),
        plan.messages.map((m,i)=>h('div',{key:i,className:'pna-msg '+m.role},m.content)),
        busy&&h('small',{role:'status'},'正在处理…')),
      focus&&h('div',{className:'pna-row pna-focus'},h('span',null,'讨论 · '+focus.title),button('取消聚焦',()=>pick(''),false,'secondary')),
      h('div',{className:'pna-compose'},
        plan.repo&&h('small',null,'发送时会附上已提交代码的相对路径和符号摘要。'),
        file&&button(file.name+' ×',()=>attach(null)),
        h('textarea',{'aria-label':'需求描述',rows:starting?5:3,value:text,onChange:e=>write(e.target.value),placeholder:focus?'补充这个节点的范围或验收标准…':'描述需求，或说明要做的修改…',
          onKeyDown:e=>{if(e.ctrlKey&&e.key==='Enter')send()}}),
        h('input',{type:'file',hidden:true,ref:upload,accept:documentTypes,onChange:e=>{
          const f=e.target.files[0];e.target.value=''
          if(f){const err=documentError(f);fail(err||'');attach(err?null:f)}
        }}),
        h('div',{className:'pna-row pna-compose-row'},h('div',{className:'pna-compose-tools'},h('span',{title:documentHint},button('＋ 文档',()=>upload.current.click(),false,'secondary')),
          h('button',{type:'button',className:'model secondary',onClick:settings,
            title:'模型与密钥设置 · '+(profile?.model||'设置模型'),'aria-label':'模型与密钥设置 · '+(profile?.model||'设置模型')},
            h('span',null,profile?.model||'设置模型'))),
          button(starting?'开始分析':'发送',send,!text.trim()&&!file,'primary send'))),
      starting&&button('手动创建项目目标',()=>add('goal'),locked,'secondary pna-manual'))
    const reviewItem=n=>h('article',{key:n.id,className:'pna-check-row'},
      h('label',{className:'pna-check'},
        n.status==='pending'&&h('input',{type:'checkbox',checked:ids.includes(n.id),onChange:()=>choose(toggle(ids,n.id))}),
        n.status==='pending'?n.title:statuses[n.status]+' · '+n.title),
      h('small',null,'验收 · '+(n.acceptance||'待补充')),
      button('详情',()=>{pick(n.id);setTab('详情')},false,'secondary pna-small-btn'))
    const reviewed=requirements.filter(n=>n.status!=='pending')
    const allSelected=pending.length>0&&pending.every(n=>ids.includes(n.id))
    const review=h('div',{className:'pna-scroll'},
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
      past&&focus&&details(focus),
      plan.history.map(r=>h('div',{className:'pna-version',key:r.revision},
        button('v'+r.revision+' · '+events[r.action],async()=>{
          try{preview(await request('/panorama?revision='+r.revision))}catch(e){fail(e.message)}
        }),h('small',null,r.created))))
    const noteKind=error?'error':past?'history':plan.source!=='local'?'warn':'info'
    return h('section',{className:starting?'pna pna-start':'pna'},
      h('header',{className:'pna-head'},
        h('div',{className:'pna-head-copy'},h('h1',null,'需求分析'),h('small',{title:plan.repo},plan.repo||'默认看板',' · v'+visible.revision)),
        h('div',{className:'pna-head-actions'},
          !!requirements.length&&h('span',{className:'pna-count'},'已确认 '+confirmed.length+' / '+requirements.length),
          !past&&plan.undo!=null&&button('撤销',()=>act('undo'),locked),
          button('需求看板',()=>go(5),false,'secondary'),
          !past&&plan.source==='local'&&confirmed.length>0&&button('同步至看板',()=>act('sync'),locked,'primary'))),
      (error||notice||past||plan.source!=='local')&&h('div',{className:'pna-note '+noteKind,role:'status'},
        h('span',null,error||notice||(past?'历史版本 · 只读':'GitHub 看板仅支持规划，请切换本地看板后同步。')),
        error&&button('刷新',reload,false,'secondary'),past&&button('退出预览',()=>preview(null),false,'secondary'),(error||notice)&&button('关闭',()=>{fail('');tell('')},false,'secondary')),
      h('div',{className:'pna-body'},
        !starting&&h('div',{className:'pna-map'},
          !!nodes.length&&h('div',{className:'pna-tools'},h('strong',null,'需求全景图'),
            !past&&button('＋ 模块',()=>add('module'),locked),
            !past&&button('＋ 需求',()=>add('requirement'),locked),
            !past&&pending.length>0&&button('待澄清 '+pending.length,()=>setTab('确认'),locked,'pna-pending'),
            visible.removed.length>0&&h('small',null,'已移除 · '+visible.removed.join('、')),
            !!impact.length&&!past&&button('复核影响 · '+impact.length,()=>setTab('确认'),locked)),
          h('div',{className:'pna-space'},nodes.length?h(Canvas,{nodes,planning:visible.planning,selectedId:selected,changed:visible.changed,busy,readOnly:!!past||!!editing,
            onSelect:id=>{if(!editing){pick(id);if(!past&&id)setTab('详情')}},
            onMove:(id,x,y)=>{if(!locked)return act('edit',{nodes:nodes.map(n=>n.id===id?{...n,x,y}:n)})}}):
            h('div',{className:'pna-empty'},h('div',{className:'pna-tree','aria-hidden':true},h('i'),h('i'),h('i')),
              h('h2',null,past?'该版本没有节点':'先确定项目目标'),
              !past&&button('创建项目目标',()=>add('goal'),locked)))),
        h('fieldset',{disabled:busy,ref:panel,'aria-label':'需求分析操作'},
          editing?h(Editor,{node:editing,nodes,save,cancel:()=>edit(null),
            remove:nodes.some(n=>n.id===editing.id)&&!plan.links[editing.id]?()=>act('edit',{nodes:nodes.filter(n=>n.id!==editing.id)}):null}):
          h(React.Fragment,null,
            tabs.length>1&&(SegmentedControl
              ? h(SegmentedControl, {
                  className: 'pna-tabs-segmented',
                  size: 'md',
                  'aria-label': '需求分析视图',
                  value: currentTab,
                  onValueChange: v => { if (tabs.includes(v)) setTab(v) },
                  items: tabs.map(t => ({value: t, label: t})),
                })
              : h('nav',null,tabs.map(t=>h('button',{key:t,className:t===currentTab?'active':'',onClick:()=>setTab(t)},t)))),
            currentTab==='对话'?messages:currentTab==='确认'?review:currentTab==='历史'?history:
              h('div',{className:'pna-scroll'},focus?h(React.Fragment,null,details(focus),
                h('div',{className:'pna-row'},button('编辑',()=>edit(focus)),button('局部讨论',()=>setTab('对话')),
                  focus.kind==='requirement'&&focus.status==='pending'&&button('确认需求',()=>act('confirm',{ids:[focus.id]}),false,'primary'))):
                '在图中选择节点，查看范围、目标和验收标准。')))))
  }
}
