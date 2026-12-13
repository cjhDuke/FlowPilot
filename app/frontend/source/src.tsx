/// <reference types="vite/client" />
import {useEffect,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {Button,ConfigProvider} from 'antd'
import {ReactFlow,Background,Controls,MiniMap,applyNodeChanges,applyEdgeChanges,type Edge,type Connection,type ReactFlowInstance} from '@xyflow/react'
import {AppstoreOutlined,ArrowRightOutlined,BookOutlined,BranchesOutlined,CheckCircleOutlined,CloudUploadOutlined,CopyOutlined,DatabaseOutlined,DeploymentUnitOutlined,DownloadOutlined,FileTextOutlined,FolderOpenOutlined,FolderOutlined,HistoryOutlined,ImportOutlined,PlayCircleOutlined,PlusOutlined,ProjectOutlined,SaveOutlined,SearchOutlined,SlidersOutlined} from '@ant-design/icons'
import '@xyflow/react/dist/style.css'
import './style.css'
import {externalTransfers} from './transfers'
import {samples,ToolIcon,ToolNode,Queue,RunLog,stateNames,type CanvasNode,type Flow,type Item,type Run,type RunHeader,type Sample,type Tool} from './workbench'

type Plan={status:'draft',workflow:Flow}|{status:'clarify'|'unsupported',message:string}
const nodeTypes={tool:ToolNode}
const fields:Record<string,string>={file_id:'来源文件',heading:'小节标题',title:'报告标题',level:'筛选级别（全部/高/中/低）'}
const groups=[{name:'文件与输出',keys:['read','report']},{name:'内容处理',keys:['section','join','aggregate','prioritize']},{name:'AI 工具',keys:['extract','summarize']}]
const hints:Record<string,string>={extract:'从原文提取任务',summarize:'按章节整理知识点',prioritize:'按规则计算优先级',join:'按入边顺序合并文本'}
async function api(path:string,method='GET',value?:unknown,apiKey?:string){
  const response=await fetch('/api'+path,{method,headers:{...(value===undefined?{}:{'Content-Type':'application/json'}),...(apiKey?{Authorization:'Bearer '+apiKey}:{})},body:value===undefined?undefined:JSON.stringify(value)})
  if(!response.ok){const error=await response.json();throw Error(typeof error.detail==='string'?error.detail:JSON.stringify(error.detail))}
  return response.status===204?null:response.json()
}
async function upload(path:string,name:string,body:Blob){
  const response=await fetch('/api'+path+'/files?name='+encodeURIComponent(name),{method:'POST',body})
  if(!response.ok)throw Error((await response.json()).detail)
  return response.json() as Promise<Item>
}
function download(text:string,name:string,type:string){
  const url=URL.createObjectURL(new Blob([text],{type}))
  const link=document.createElement('a');link.href=url;link.download=name;link.click()
  setTimeout(()=>URL.revokeObjectURL(url),5000)
}
function App(){
  const [projects,setProjects]=useState<Item[]>([]),[selected,select]=useState(''),[name,setName]=useState(''),[query,setQuery]=useState('')
  const [tools,setTools]=useState<Record<string,Tool>>({}),[error,setError]=useState(''),[managing,setManaging]=useState(false),[deleting,setDeleting]=useState(false)
  const [apiKey,setApiKey]=useState('')
  const sample=samples[selected], project=projects.find(item=>item.id===selected)
  const ready=Object.keys(tools).length>0
  async function refresh(){const list:Item[]=await api('/projects');setProjects(list);return list}
  useEffect(()=>{Promise.all([refresh(),api('/tools')]).then(([list,registry])=>{
    const last=sessionStorage.getItem('flowpilot.current')
    select(last&&(samples[last]||list.some(p=>p.id===last))?last:list[0]?.id??'course')
    setTools(registry)
  }).catch(err=>setError(String(err)))},[])
  function choose(id:string){select(id);sessionStorage.setItem('flowpilot.current',id);setDeleting(false);setError('')}
  async function manage(action:'new'|'rename'|'delete'|'copy'){
    setManaging(true);setError('')
    try{
      if(action==='new'||action==='copy'){
        const copy=action==='copy'?sample:undefined
        let body:Blob|undefined
        if(copy){
          const result=await fetch(copy.url)
          if(!result.ok)throw Error('无法读取随程序提供的样例文件')
          body=await result.blob()
        }
        const item:Item=await api('/projects','POST',{name:copy?.name??name.trim()})
        if(copy&&body){
          try{
            const path='/projects/'+item.id
            const asset=await upload(path,copy.filename,body)
            const draft=structuredClone(copy.run.snapshot)
            draft.nodes.filter(n=>n.tool==='read').forEach(n=>n.params.file_id=asset.id)
            await api(path+'/workflow','PUT',draft)
          }finally{await refresh();choose(item.id)}
        }else{await refresh();choose(item.id)}
        setQuery('')
      }else if(action==='rename'){await api('/projects/'+selected,'PATCH',{name:name.trim()});await refresh()}
      else{await api('/projects/'+selected,'DELETE');const list=await refresh();choose(list[0]?.id??'course')}
      setName('')
    }catch(err){setError(String(err))}finally{setManaging(false)}
  }
  const filtered=projects.filter(item=>item.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))
  return <div className="app"><header className="top"><div className="brand"><span className="brand-icon"><BranchesOutlined/></span>FlowPilot</div><span className="header-divider"/><span className="top-tab"><AppstoreOutlined/> 工作台</span><span className="header-space"/><span className="runtime"><i className={ready?'dot':'dot idle'}/>{ready?'本地服务已连接':'连接本地服务'}</span></header>
    <div className="key-bar"><label htmlFor="model-key">本次 DeepSeek API Key</label><input id="model-key" type="password" autoComplete="off" spellCheck={false} value={apiKey} onChange={e=>setApiKey(e.target.value.trim())}/><button disabled={!apiKey} onClick={()=>setApiKey('')}>清除</button><small>仅本页有效，刷新或关闭后重新输入。</small></div>
    <main className="workspace"><aside className="rail"><div className="rail-title"><FolderOpenOutlined/><h2>工作空间</h2></div>
      <label className="search"><SearchOutlined/><input aria-label="搜索项目" placeholder="搜索项目…" value={query} onChange={e=>setQuery(e.target.value)}/></label>
      <div className="rail-scroll"><div className="eyebrow">我的项目 <code>{projects.length}</code></div>
        {filtered.map(item=><button className={'project-card '+(selected===item.id?'current':'')} key={item.id} onClick={()=>choose(item.id)}><FolderOutlined/><span><b>{item.name}</b><small>本地工作流</small></span></button>)}
        {!filtered.length&&<p className="rail-empty">{projects.length?'没有匹配的项目':'尚未创建项目'}</p>}
        <div className="eyebrow library">示例回放 <code>{Object.keys(samples).length}</code></div>
        {Object.entries(samples).map(([id,item])=><button className={'project-card example '+(selected===id?'current':'')} key={id} onClick={()=>choose(id)}>
          <span className="project-name">{id==='course'?<BookOutlined/>:<ProjectOutlined/>}<b>{item.name}</b></span><small>{item.description}</small><span className="sample-summary"><span><i className="dot"/> 已完成</span><code>{item.run.steps.length} 节点</code></span>
        </button>)}
      </div><div className="manage"><label htmlFor="project-name">项目管理</label><input id="project-name" aria-label="项目名称" placeholder="输入项目名称" value={name} maxLength={100} onChange={e=>setName(e.target.value)}/>
        <Button type="primary" icon={<PlusOutlined/>} disabled={managing||!ready||!name.trim()} onClick={()=>manage('new')}>新建项目</Button>
        {project&&<div className="text-actions"><button disabled={managing||!name.trim()} onClick={()=>manage('rename')}>重命名</button><button disabled={managing} onClick={()=>setDeleting(!deleting)}>删除项目</button></div>}
        {deleting&&project&&<div className="delete-check">删除「{project.name}」和全部运行记录？<button disabled={managing} onClick={()=>manage('delete')}>确认删除</button><button onClick={()=>setDeleting(false)}>取消</button></div>}
        {error&&<p role="alert">{error}</p>}</div></aside>
      {ready&&(sample||project)?<Desk key={selected} apiKey={apiKey} project={selected} name={sample?.name??project!.name} sample={sample} tools={tools} copying={managing} copy={()=>manage('copy')}/>:<p className="loading">{error||'正在加载工作空间…'}</p>}
    </main></div>
}
function Desk({project,name,sample,tools,copying,copy,apiKey}:{apiKey:string,project:string,name:string,sample?:Sample,tools:Record<string,Tool>,copying:boolean,copy:()=>void}){
  const path='/projects/'+project
  const [files,setFiles]=useState<Item[]>([]),[nodes,setNodes]=useState<CanvasNode[]>([]),[edges,setEdges]=useState<Edge[]>([])
  const [active,setActive]=useState(''),[source,setSource]=useState(''),[target,setTarget]=useState('')
  const [runs,setRuns]=useState<RunHeader[]>([]),[run,setRun]=useState<Run|null>(null),[notice,setNotice]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false),[executing,setExecuting]=useState(false)
  const [prompt,setPrompt]=useState(''),[plan,setPlan]=useState<Plan|null>(null),[review,setReview]=useState<Flow|null>(null)
  const instance=useRef<ReactFlowInstance<CanvasNode,Edge>|null>(null), inspector=useRef<HTMLDivElement>(null)
  const node=nodes.find(item=>item.id===active)
  const flow=():Flow=>({version:1,nodes:nodes.map(item=>({id:item.id,tool:item.data.tool,params:item.data.params,x:item.position.x,y:item.position.y})),edges:edges.map(({source,target})=>({source,target}))})
  function fit(){requestAnimationFrame(()=>instance.current?.fitView({maxZoom:1.12,padding:.14}))}
  function restore(saved:Flow){
    setActive('');setSource('');setTarget('')
    setNodes(saved.nodes.map(n=>({id:n.id,type:'tool',position:{x:n.x,y:n.y},data:{tool:n.tool,label:tools[n.tool]?.label??n.tool,params:n.params}})))
    setEdges(saved.edges.map(e=>({...e,id:e.source+'>'+e.target})));fit()
  }
  async function task(fn:()=>Promise<void>){setBusy(true);setError('');setNotice('');try{await fn()}catch(err){setError(String(err))}finally{setBusy(false)}}
  useEffect(()=>{
    if(sample){
      const id=sample.run.snapshot.nodes.find(n=>n.tool==='read')!.params.file_id
      setFiles([{id,name:sample.filename}]);restore(sample.run.snapshot);setRun(sample.run);setRuns([sample.run]);return
    }
    void task(async()=>{const [assets,saved,history]=await Promise.all([api(path+'/files'),api(path+'/workflow'),api(path+'/runs')]);setFiles(assets);restore(saved);setRuns(history);if(history[0])setRun(await api('/runs/'+history[0].id))})
  },[project])
  function add(tool:string,position?:{x:number,y:number}){
    let count=1;while(nodes.some(n=>n.id===tool+count))count++
    const id=tool+count,params:Record<string,string>={}
    for(const param of tools[tool].params)params[param]=param==='file_id'?files[0]?.id??'':param==='level'?'全部':param==='heading'?'文档内容':'文档报告'
    setNodes(old=>[...old,{id,type:'tool',position:position??{x:30+(old.length%3)*220,y:70+Math.floor(old.length/3)*132},data:{tool,params,label:tools[tool].label}}])
    setActive(id);if(!position)fit()
  }
  function connect(pair:Pick<Connection,'source'|'target'>){if(pair.source&&pair.target&&!edges.some(e=>e.source===pair.source&&e.target===pair.target))setEdges(old=>[...old,{id:pair.source+'>'+pair.target,source:pair.source,target:pair.target}])}
  function change(param:string,value:string){setNodes(old=>old.map(n=>n.id===active?{...n,data:{...n.data,params:{...n.data.params,[param]:value}}}:n))}
  function dropNode(id:string){setNodes(old=>old.filter(n=>n.id!==id));setEdges(old=>old.filter(e=>e.source!==id&&e.target!==id));setActive('')}
  function currentKey(){
    if(!apiKey){document.getElementById('model-key')?.focus();throw Error('请先输入本次 DeepSeek API Key。')}
    if(!/^[!-~]+$/.test(apiKey))throw Error('API Key 包含无效字符，请重新输入。')
    return apiKey
  }
  function generate(){return task(async()=>{setPlan(null);setReview(null);setPlan(await api(path+'/plan','POST',{task:prompt.trim()},currentKey()))})}
  async function execute(approved:Flow){
    const external=approved.nodes.some(n=>tools[n.tool]?.external)
    const key=external?currentKey():undefined
    setReview(null);setExecuting(true)
    try{const result=await api(path+'/runs','POST',{confirmed:true,allow_external:external,workflow:approved},key);setRun(result);setRuns(await api(path+'/runs'));setNotice('运行结束：'+result.status)}
    finally{setExecuting(false)}
  }
  const current=flow()
  const sameDefinition=(other:Flow)=>JSON.stringify(current)===JSON.stringify({version:other.version,nodes:other.nodes.map(n=>({id:n.id,tool:n.tool,params:n.params,x:n.x,y:n.y})),edges:other.edges})
  const approved=review&&sameDefinition(review)?review:null
  const matches=run&&sameDefinition(run.snapshot)
  const displayNodes:CanvasNode[]=nodes.map(n=>{const {tool,params}=n.data;return {...n,data:{...n.data,hint:files.find(f=>f.id===params.file_id)?.name||params.title||params.heading||params.level||hints[tool],status:matches?run.steps.find(s=>s.node===n.id)?.status:undefined}}})
  const locked=busy||!!sample
  return <div className="desk"><div className="desk-title"><div><div className="breadcrumb">工作空间 <span>/</span> {sample?'示例回放':'我的项目'}</div><h1>{name}</h1></div><div className="title-actions">{sample?<button className="primary" disabled={copying} onClick={copy}><CopyOutlined/>使用此流程</button>:<><button disabled={busy} onClick={()=>task(async()=>{await api(path+'/workflow','PUT',flow());setNotice('已保存工作流')})}><SaveOutlined/>保存工作流</button><button className="primary" disabled={busy||!nodes.length} onClick={()=>task(async()=>{const draft=flow();await api('/validate','POST',draft);setReview(draft);inspector.current?.scrollTo(0,0)})}><PlayCircleOutlined/>{executing?'执行中…':'检查并准备执行'}</button></>}</div></div>
    <div className="bench"><div className="studio"><div className="editor"><aside className="palette"><div className="panel-head"><AppstoreOutlined/><h2>工具库</h2></div><div className="palette-body">
      {groups.map(group=><div key={group.name}><h3>{group.name}</h3>{group.keys.filter(key=>tools[key]).map(key=><button key={key} aria-label={tools[key].label} className="tool-btn" disabled={locked} draggable={!locked} onDragStart={e=>e.dataTransfer.setData('flow-tool',key)} onClick={()=>add(key)}><ToolIcon tool={key}/>{tools[key].label}</button>)}</div>)}
      <div className="assets"><h3>项目文件</h3>{files.map(f=><div className="file-row" key={f.id} title={f.name}><FileTextOutlined/>{f.name}</div>)}{!sample&&<label className="file-action"><CloudUploadOutlined/> 上传文档<input type="file" aria-label="上传 TXT / PDF（不超过 2 MiB）" accept=".txt,.pdf" disabled={busy} onChange={e=>{const file=e.target.files?.[0];if(file)void task(async()=>{await upload(path,file.name,file);setFiles(await api(path+'/files'));setNotice('已上传：'+file.name)})}}/></label>}</div>
    </div></aside><div className="canvas-column"><div className="panel-head canvas-head"><DeploymentUnitOutlined/><h2>流程画布</h2><span className="panel-meta">{nodes.length} 节点 · {edges.length} 连线</span></div>
      <div className="canvas" onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();const tool=e.dataTransfer.getData('flow-tool');if(!locked&&tools[tool])add(tool,instance.current?.screenToFlowPosition({x:e.clientX,y:e.clientY}))}}>
        <ReactFlow nodes={displayNodes} edges={edges} nodeTypes={nodeTypes} onInit={inst=>{instance.current=inst;fit()}} onNodeClick={(_,n)=>setActive(n.id)} onPaneClick={()=>setActive('')} onNodesChange={changes=>setNodes(old=>applyNodeChanges(locked?changes.filter(c=>c.type==='dimensions'||c.type==='select'):changes,old))} onEdgesChange={changes=>{if(!locked)setEdges(old=>applyEdgeChanges(changes,old))}} nodesDraggable={!locked} nodesConnectable={!locked} deleteKeyCode={locked?null:['Backspace','Delete']} onConnect={connect} minZoom={.18} maxZoom={2} defaultEdgeOptions={{type:'smoothstep'}} fitView fitViewOptions={{maxZoom:1.12,padding:.14}}>
          <Background color="#c5d1cb" gap={18} size={1.15}/><Controls showInteractive={false}/><MiniMap style={{width:100,height:65}} pannable zoomable nodeColor="#42a77a" maskColor="rgba(235,242,238,.76)"/>
        </ReactFlow>{!nodes.length&&!busy&&<div className="canvas-empty"><DeploymentUnitOutlined/><strong>开始编排工作流</strong><small>从工具库添加节点，或输入任务生成草稿。</small></div>}</div>
      {!sample&&<div className="canvas-actions"><button disabled={busy} onClick={()=>task(async()=>{const result=await api('/validate','POST',flow());setNotice('校验通过：'+result.order.join(' → '))})}><CheckCircleOutlined/>校验</button><button disabled={busy} onClick={()=>task(async()=>{restore(await api(path+'/workflow'));setNotice('已重新加载')})}><HistoryOutlined/>重新加载</button><button onClick={()=>download(JSON.stringify(flow(),null,2),'workflow.json','application/json')}><DownloadOutlined/>导出 JSON</button><label className="file-action"><ImportOutlined/>导入 JSON<input aria-label="导入 JSON" type="file" accept=".json" disabled={busy} onChange={e=>{const file=e.target.files?.[0];if(file)void task(async()=>{const data=JSON.parse(await file.text());await api('/validate','POST',data);restore(data);setNotice('已导入')})}}/></label></div>}
    </div></div>
    {!sample&&<div className="composer"><form onSubmit={e=>{e.preventDefault();if(!busy&&prompt.trim())void generate()}}><span className="ai-symbol">✦</span><input aria-label="任务描述" maxLength={2000} placeholder="描述任务，让 DeepSeek 生成可编辑工作流…" value={prompt} disabled={busy} onChange={e=>{setPrompt(e.target.value);setPlan(null)}}/><button disabled={busy||!prompt.trim()}>生成草稿 <ArrowRightOutlined/></button></form><small>规划时发送任务、文件名、ID 和工具清单，正文留在本地。</small>
    {plan&&(plan.status==='draft'?<div className="plan-result" role="status">草稿含 {plan.workflow.nodes.length} 个节点。<button onClick={()=>{restore(plan.workflow);setPlan(null);setReview(null);setNotice('草稿已载入画布，尚未保存或执行。')}}>{nodes.length?'用草稿替换当前画布':'载入草稿到画布'}</button></div>:<p role="status">{plan.message}</p>)}</div>}
    <RunLog run={run} tools={tools} executing={executing}/></div>
    <aside className="inspector" ref={inspector}><div className="panel-head"><SlidersOutlined/><h2>任务队列</h2><span className="panel-meta"><code>{run?.steps.length??0}</code></span></div>
      {approved&&<section className="review" aria-label="确认本次运行"><h3>待确认执行</h3><ul>{approved.nodes.map(n=><li key={n.id}>{tools[n.tool].label} · {Object.entries(n.params).map(([k,v])=>k==='file_id'?(files.find(f=>f.id===v)?.name??v):v).join('，')||n.id}</li>)}</ul>{approved.nodes.some(n=>tools[n.tool]?.external)&&<p role="note">确认后，以下节点的上游正文将发送至 DeepSeek：{externalTransfers(approved,tools,files).map(t=>t.id+'（'+t.sources.join('、')+'）').join('；')}。</p>}<p>确认后将节点结果写入运行历史。</p><button disabled={busy} className="primary" onClick={()=>task(()=>execute(approved))}>确认并执行</button> <button disabled={busy} onClick={()=>setReview(null)}>取消执行</button></section>}
      {node&&<section className="node-properties"><div className="minor-heading"><h3>节点参数</h3><button aria-label="关闭节点参数" onClick={()=>setActive('')}>×</button></div><code>{node.id}</code>{Object.entries(node.data.params).map(([k,v])=><label key={k}>{fields[k]??k}{k==='file_id'?<select value={v} disabled={locked} onChange={e=>change(k,e.target.value)}><option value="">请选择文件</option>{files.map(f=><option value={f.id} key={f.id}>{f.name}</option>)}</select>:<input value={v} disabled={locked} onChange={e=>change(k,e.target.value)}/>}</label>)}{!sample&&<button disabled={busy} onClick={()=>dropNode(node.id)}>删除节点</button>}</section>}
      <div className="queue-body"><label className="history"><HistoryOutlined/>运行历史<select aria-label="运行历史" value={run?.id??''} disabled={busy||!!sample||!runs.length} onChange={e=>{const id=e.target.value;void task(async()=>setRun(await api('/runs/'+id)))}}><option value="" disabled>暂无运行</option>{runs.map(r=><option key={r.id} value={r.id}>{r.created} UTC · {stateNames[r.status]??r.status}</option>)}</select></label>
      <Queue run={run} tools={tools}/>{run?.steps.filter(s=>s.status==='SUCCESS'&&run.snapshot.nodes.some(n=>n.id===s.node&&n.tool==='report')).map(s=>sample?<button key={s.node} className="report-link" onClick={()=>download(s.output??'',name+'.md','text/markdown')}><DownloadOutlined/>下载示例报告</button>:<a className="report-link" key={s.node} href={'/api/runs/'+run.id+'/reports/'+encodeURIComponent(s.node)}><DownloadOutlined/>下载 Markdown 报告 · {s.node}</a>)}</div>
      {!sample&&<div className="wire"><h3><BranchesOutlined/> 连线编辑</h3>{(['起点','终点'] as const).map((label,i)=><label key={label}>{label}<select value={i?target:source} onChange={e=>(i?setTarget:setSource)(e.target.value)}><option value="">选择节点</option>{nodes.map(n=><option key={n.id}>{n.id}</option>)}</select></label>)}<button disabled={busy||!source||!target} onClick={()=>connect({source,target})}>添加连线</button>{edges.map(e=><button className="edge-delete" key={e.id} title="删除此连线" disabled={busy} onClick={()=>setEdges(old=>old.filter(edge=>edge.id!==e.id))}>{e.source} → {e.target} ×</button>)}</div>}
    </aside></div>
    <footer><span className="footer-mode"><i className="dot"/>{sample?'历史示例回放':'本地工作区'}</span><span className="message" aria-live="polite">{error?<span role="alert">{error}</span>:notice||(busy?'正在处理…':'就绪')}</span><span className="footer-engine"><DatabaseOutlined/> SQLite <span>·</span> DAG 引擎</span></footer>
  </div>
}
createRoot(document.getElementById('root')!).render(<ConfigProvider theme={{token:{colorPrimary:'#203c2c',borderRadius:6}}}><App/></ConfigProvider>)

