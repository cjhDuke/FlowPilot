import React, {useEffect,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {Button,ConfigProvider} from 'antd'
import {ReactFlow,Background,Controls,Position,applyNodeChanges,applyEdgeChanges, type Node,type Edge,type Connection,type ReactFlowInstance} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import './style.css'
import {externalTransfers} from './transfers'

type Item={id:string,name:string}
type Tool={label:string,params:string[],inputs:number[],output:string,external?:boolean}
type CanvasNode=Node<{tool:string,params:Record<string,string>,label:string}>
type Flow={version:1,nodes:{id:string,tool:string,params:Record<string,string>,x:number,y:number}[],edges:{source:string,target:string}[]}
type Plan={status:'draft',workflow:Flow}|{status:'clarify'|'unsupported',message:string}
type Run={id:string,status:string,created:string,snapshot:Flow,steps:{node:string,status:string,inputs:string[],output:string|null,error:string|null,ms:number|null}[]}
const titles:Record<string,string>={file_id:'来源文件',heading:'小节标题',title:'报告标题',level:'筛选级别（全部/高/中/低）'}
async function api(path:string,method='GET',value?:unknown){
  const response=await fetch('/api'+path,{method,headers:value===undefined?{}:{'Content-Type':'application/json'},body:value===undefined?undefined:JSON.stringify(value)})
  if(!response.ok){const error=await response.json();throw Error(typeof error.detail==='string'?error.detail:JSON.stringify(error.detail))}
  return response.status===204?null:response.json()
}
function App(){
  const [projects,setProjects]=useState<Item[]>([]),[key,setKey]=useState(''),[name,setName]=useState('')
  const [tools,setTools]=useState<Record<string,Tool>>({}),[error,setError]=useState('')
  const refresh=async()=>{const list:Item[]=await api('/projects');setProjects(list);return list}
  useEffect(()=>{Promise.all([refresh(),api('/tools')]).then(([list,registry])=>{setKey(list[0]?.id??'');setTools(registry)}).catch(err=>setError(err.message))},[])
  async function manage(action:string){try{
    if(action==='new'){const item=await api('/projects','POST',{name:name.trim()});await refresh();setKey(item.id)}
    else if(action==='rename'){await api('/projects/'+key,'PATCH',{name:name.trim()});await refresh()}
    else{if(!confirm('删除此项目及其文件和全部运行记录？'))return;await api('/projects/'+key,'DELETE');const list=await refresh();setKey(list[0]?.id??'')}
    setName('');setError('')
  }catch(err){setError(String(err))}}
  return <><header><strong>FlowPilot</strong><span>工作流实验台</span><small>AI 规划 · 本地执行</small></header>
  <main><section className="project"><label>当前项目 <select value={key} onChange={event=>setKey(event.target.value)}><option value="" disabled>请选择项目</option>{projects.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
  <input aria-label="项目名称" placeholder="项目名称" value={name} maxLength={100} onChange={event=>setName(event.target.value)}/><Button disabled={!name.trim()} onClick={()=>manage('new')}>新建项目</Button><Button disabled={!key||!name.trim()} onClick={()=>manage('rename')}>重命名</Button><Button disabled={!key} danger onClick={()=>manage('delete')}>删除项目</Button></section>
  {error&&<p role="alert">{error}</p>}{key?<Desk key={key} project={key} tools={tools}/>:<section><h2>创建第一个项目</h2><p>输入项目名称后，上传文档并开始连接工具节点。</p></section>}</main></>
}
function Desk({project,tools}:{project:string,tools:Record<string,Tool>}){
  const path='/projects/'+project
  const [files,setFiles]=useState<Item[]>([]),[nodes,setNodes]=useState<CanvasNode[]>([]),[edges,setEdges]=useState<Edge[]>([])
  const [active,setActive]=useState(''),[source,setSource]=useState(''),[target,setTarget]=useState('')
  const [runs,setRuns]=useState<Run[]>([]),[run,setRun]=useState<Run|null>(null),[notice,setNotice]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false)
  const instance=useRef<ReactFlowInstance<CanvasNode,Edge>|null>(null)
  const node=nodes.find(item=>item.id===active)
  const [prompt,setPrompt]=useState(''),[plan,setPlan]=useState<Plan|null>(null),[review,setReview]=useState<Flow|null>(null)
  const flow=():Flow=>({version:1,nodes:nodes.map(item=>({id:item.id,tool:item.data.tool,params:item.data.params,x:item.position.x,y:item.position.y})),edges:edges.map(({source,target})=>({source,target}))})
  function restore(saved:Flow){setActive('');setSource('');setTarget('');setNodes(saved.nodes.map(item=>({id:item.id,position:{x:item.x,y:item.y},sourcePosition:Position.Right,targetPosition:Position.Left,data:{tool:item.tool,params:item.params,label:(tools[item.tool]?.label??item.tool)+' · '+item.id}})));setEdges(saved.edges.map(edge=>({...edge,id:edge.source+'>'+edge.target})));requestAnimationFrame(()=>instance.current?.fitView({maxZoom:1}))}
  async function task(fn:()=>Promise<void>){setBusy(true);setError('');setNotice('');try{await fn()}catch(err){setError(String(err))}finally{setBusy(false)}}
  useEffect(()=>{void task(async()=>{const [assets,saved,history]=await Promise.all([api(path+'/files'),api(path+'/workflow'),api(path+'/runs')]);setFiles(assets);restore(saved);setRuns(history);if(history[0])setRun(await api('/runs/'+history[0].id))})},[project])
  function add(tool:string,position?:{x:number,y:number}){
    let count=1;while(nodes.some(item=>item.id===tool+count))count++
    const id=tool+count,params:Record<string,string>={}
    for(const param of tools[tool].params)params[param]=param==='file_id'?files[0]?.id??'':param==='level'?'全部':param==='heading'?'文档内容':'文档报告'
    setNodes(old=>[...old,{id,position:position??{x:30+(old.length%3)*195,y:70+Math.floor(old.length/3)*105},sourcePosition:Position.Right,targetPosition:Position.Left,data:{tool,params,label:tools[tool].label+' · '+id}}]);setActive(id)
  }
  function connect(pair:Pick<Connection,'source'|'target'>){if(pair.source&&pair.target&&!edges.some(item=>item.source===pair.source&&item.target===pair.target))setEdges(old=>[...old,{id:pair.source+'>'+pair.target,source:pair.source,target:pair.target}])}
  function change(param:string,value:string){setNodes(old=>old.map(item=>item.id===active?{...item,data:{...item.data,params:{...item.data.params,[param]:value}}}:item))}
  function dropNode(id:string){setNodes(old=>old.filter(item=>item.id!==id));setEdges(old=>old.filter(item=>item.source!==id&&item.target!==id));setActive('')}
  function download(){const url=URL.createObjectURL(new Blob([JSON.stringify(flow(),null,2)],{type:'application/json'}));const link=document.createElement('a');link.href=url;link.download='workflow.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),500)}
  return <><section><h2>01　文件与工具</h2><label>上传 TXT / PDF（不超过 2 MiB） <input type="file" accept=".txt,.pdf" onChange={event=>{const file=event.target.files?.[0];if(file)void task(async()=>{const res=await fetch('/api'+path+'/files?name='+encodeURIComponent(file.name),{method:'POST',body:file});if(!res.ok)throw Error((await res.json()).detail);setFiles(await api(path+'/files'));setNotice('已上传：'+file.name)})}}/></label><p>{files.length?files.map(item=>item.name).join(' · '):'尚未上传文档'}</p>
  <div className="bar">{Object.entries(tools).map(([tool,spec])=><Button key={tool} draggable onDragStart={event=>event.dataTransfer.setData('flow-tool',tool)} onClick={()=>add(tool)}>{spec.label}</Button>)}</div></section>
  <section><h2>用一句话生成工作流</h2>
  <label>任务描述 <input style={{width:'min(100%, 44em)'}} maxLength={2000} placeholder="例如：读取需求样例.txt，生成标题为「需求汇总」的报告" value={prompt} disabled={busy} onChange={event=>{setPrompt(event.target.value);setPlan(null)}}/></label>
  <p>生成时向 DeepSeek 发送任务描述、当前项目的文件名和 ID、工具清单，不发送文件正文。生成不会保存或执行。</p>
  <Button disabled={busy||!prompt.trim()} onClick={()=>task(async()=>{setPlan(null);setReview(null);const reply:Plan=await api(path+'/plan','POST',{task:prompt.trim()});setPlan(reply)})}>生成草稿</Button>
  {plan&&(plan.status==='draft'?<div role="status"><p>待编辑草稿：{plan.workflow.nodes.map(item=>tools[item.tool]?.label??item.tool).join('、')}。载入后可修改节点和参数。</p><Button disabled={busy} onClick={()=>{restore(plan.workflow);setPlan(null);setReview(null);setNotice('草稿已载入画布，尚未保存或执行。')}}>{nodes.length?'用草稿替换当前画布':'载入草稿到画布'}</Button></div>:<p role="status">{plan.status==='clarify'?'需要补充信息：':'当前工具不支持：'}{plan.message}</p>)}</section>
  <section><h2>02　工作流画布</h2><p>点击或拖入工具，连接端口；也可在画布下方选择起点和终点。点击节点修改参数。</p>
  <div className="layout"><div className="canvas" onDragOver={event=>event.preventDefault()} onDrop={event=>{event.preventDefault();const tool=event.dataTransfer.getData('flow-tool');if(tools[tool])add(tool,instance.current?.screenToFlowPosition({x:event.clientX,y:event.clientY}))}}>
  <ReactFlow nodes={nodes} edges={edges} onInit={inst=>{instance.current=inst}} onNodeClick={(_,item)=>setActive(item.id)} onNodesChange={changes=>setNodes(old=>applyNodeChanges(changes,old))} onEdgesChange={changes=>setEdges(old=>applyEdgeChanges(changes,old))} onConnect={connect} fitView><Background/><Controls/></ReactFlow></div>
  <aside><h3>节点参数</h3>{node?<><b>{node.id}</b>{Object.entries(node.data.params).map(([param,value])=><label key={param}>{titles[param]}{param==='file_id'?<select value={value} onChange={event=>change(param,event.target.value)}><option value="">请选择文件</option>{files.map(file=><option value={file.id} key={file.id}>{file.name}</option>)}</select>:<input value={value} onChange={event=>change(param,event.target.value)}/>}</label>)}<Button danger onClick={()=>dropNode(node.id)}>删除节点</Button></>:<p>请选择一个节点</p>}</aside></div>
  <div className="bar">{(['起点','终点'] as const).map((label,index)=><label key={label}>{label} <select value={index?target:source} onChange={event=>(index?setTarget:setSource)(event.target.value)}><option value="">选择节点</option>{nodes.map(item=><option key={item.id}>{item.id}</option>)}</select></label>)}<Button disabled={!nodes.some(n=>n.id===source)||!nodes.some(n=>n.id===target)} onClick={()=>connect({source,target})}>添加连线</Button>{edges.map(edge=><button key={edge.id} title="删除此连线" onClick={()=>setEdges(old=>old.filter(item=>item.id!==edge.id))}>{edge.source} → {edge.target} ×</button>)}</div>
  <div className="bar"><Button disabled={busy} onClick={()=>task(async()=>{const res=await api('/validate','POST',flow());setNotice('校验通过：'+res.order.join(' → '))})}>校验</Button><Button disabled={busy} onClick={()=>task(async()=>{await api(path+'/workflow','PUT',flow());setNotice('已保存工作流')})}>保存工作流</Button><Button disabled={busy} onClick={()=>task(async()=>{restore(await api(path+'/workflow'));setNotice('已重新加载')})}>重新加载</Button><Button onClick={download}>导出 JSON</Button><label>导入 JSON <input type="file" accept=".json" onChange={event=>{const file=event.target.files?.[0];if(file)void task(async()=>{const data=JSON.parse(await file.text());await api('/validate','POST',data);restore(data);setNotice('已导入')})}}/></label>
  <Button type="primary" disabled={busy||!nodes.length} onClick={()=>task(async()=>{const draft=flow();await api('/validate','POST',draft);setReview(draft)})}>检查并准备执行</Button></div>
  {review&&JSON.stringify(review)===JSON.stringify(flow())&&<div role="region" aria-label="确认本次运行"><h3>待确认执行</h3><ul>{review.nodes.map(item=><li key={item.id}>{item.id} · {tools[item.tool]?.label??item.tool}：{Object.entries(item.params).map(([key,value])=>key==='file_id'?(files.find(file=>file.id===value)?.name??value):value).join('，')||'无额外参数'}</li>)}</ul>{review.nodes.some(item=>tools[item.tool]?.external)&&<p role="note">外部模型调用：{externalTransfers(review,tools,files).map(item=>item.id+'（'+item.sources.join('、')+'）').join('；')} 将把其上游文本（可能包含完整文档）发送至 DeepSeek。来源文件见上述读取节点；点击确认即同意发送。</p>}<p>确认后才会运行这些工具，并将节点输出及报告写入本地历史。</p><Button disabled={busy} onClick={()=>setReview(null)}>取消执行</Button> <Button type="primary" disabled={busy} onClick={()=>task(async()=>{const approved=review;setReview(null);const result=await api(path+'/runs','POST',{confirmed:true,allow_external:approved.nodes.some(item=>tools[item.tool]?.external),workflow:approved});setRun(result);setRuns(await api(path+'/runs'));setNotice('运行结束：'+result.status)})}>确认并执行</Button></div>}</section>
  <div aria-live="polite">{error?<p role="alert">{error}</p>:<p>{notice}</p>}</div>
  <section><h2>03　运行详情</h2><label>运行历史 <select value={run?.id??''} onChange={event=>{const id=event.target.value;void task(async()=>setRun(await api('/runs/'+id)))}}><option value="" disabled>暂无运行</option>{runs.map(item=><option key={item.id} value={item.id}>{item.created} UTC · {item.status} · {item.id.slice(0,8)}</option>)}</select></label>
  {run?.steps.map(step=><details key={run.id+step.node} open={!!step.error}><summary>{step.node} · {step.status} · {step.ms?.toFixed(1)??'—'} ms</summary><p>{step.error}</p><b>输入</b><pre>{JSON.stringify(step.inputs,null,2)}</pre><b>输出</b><pre>{step.output??'无输出'}</pre></details>)}
  {run?.steps.filter(step=>step.status==='SUCCESS'&&run.snapshot.nodes.some(n=>n.id===step.node&&n.tool==='report')).map(step=><a key={step.node} href={'/api/runs/'+run.id+'/reports/'+encodeURIComponent(step.node)}>下载 Markdown 报告 · {step.node}</a>)}</section></>
}
createRoot(document.getElementById('root')!).render(<ConfigProvider theme={{token:{colorPrimary:'#136653',borderRadius:6}}}><App/></ConfigProvider>)
