import {Handle, Position, type Node, type NodeProps} from '@xyflow/react'
import {ApartmentOutlined, AuditOutlined, BranchesOutlined, CheckOutlined, ClockCircleOutlined, CloseOutlined, FileMarkdownOutlined, FileSearchOutlined, FilterOutlined, NodeIndexOutlined, OrderedListOutlined, ReadOutlined, SnippetsOutlined} from '@ant-design/icons'
import requirements from '../../04-测试与验收/demo-52b85900/A.json?raw'
import course from '../../04-测试与验收/demo-52b85900/B.json?raw'
import requirementsUrl from '../../04-测试与验收/样例/需求样例.txt?url'
import courseUrl from '../../04-测试与验收/样例/课程资料.pdf?url'

export type Item={id:string,name:string}
export type Tool={label:string,params:string[],inputs:number[],output:string,external?:boolean}
export type DefinitionNode={id:string,tool:string,params:Record<string,string>,x:number,y:number}
export type Flow={version:number,nodes:DefinitionNode[],edges:{source:string,target:string}[]}
export type RunHeader={id:string,status:string,created:string}
export type Run=RunHeader & {snapshot:Flow,steps:{node:string,status:string,inputs:string[],output:string|null,error:string|null,ms:number|null}[]}
export type CanvasNode=Node<{tool:string,label:string,params:Record<string,string>,hint?:string,status?:string},'tool'>
export type Sample={name:string,filename:string,url:string,run:Run,description:string}
export const samples:Record<string,Sample>={
  course:{name:'课程复习提纲',filename:'课程资料.pdf',url:courseUrl,run:JSON.parse(course).run,description:'按章提炼知识点，生成复习提纲'},
  requirements:{name:'需求开发计划',filename:'需求样例.txt',url:requirementsUrl,run:JSON.parse(requirements).run,description:'提取需求、排序并生成开发计划'},
}
export const stateNames:Record<string,string>={SUCCESS:'已完成',FAILED:'失败',SKIPPED:'已跳过',PENDING:'等待中',RUNNING:'执行中'}
const icons={read:FileSearchOutlined,extract:AuditOutlined,summarize:ReadOutlined,section:SnippetsOutlined,join:BranchesOutlined,prioritize:OrderedListOutlined,aggregate:FilterOutlined,report:FileMarkdownOutlined}
export function ToolIcon({tool}:{tool:string}){
  const Icon=icons[tool as keyof typeof icons]??ApartmentOutlined
  return <span aria-hidden="true" className={'tool-icon icon-'+tool}><Icon/></span>
}
export function StepIcon({status}:{status:string}){
  if(status==='SUCCESS')return <CheckOutlined/>
  if(status==='FAILED')return <CloseOutlined/>
  return <ClockCircleOutlined/>
}
export function ToolNode({id,data,selected}:NodeProps<CanvasNode>){
  return <div className={'flow-node '+(selected?'picked ':'')+(data.status??'')}>
    {data.tool!=='read'&&<Handle type="target" position={Position.Left}/>}
    <div className="node-title"><ToolIcon tool={data.tool}/><strong>{data.label}</strong></div>
    <div className="node-hint" title={data.hint}>{data.hint||id}</div>
    <div className="node-foot"><code>{id}</code><span>{data.status?<><StepIcon status={data.status}/> {stateNames[data.status]??data.status}</>:'待执行'}</span></div>
    <Handle type="source" position={Position.Right}/>
  </div>
}
export function RunLog({run,tools,executing}:{run:Run|null,tools:Record<string,Tool>,executing:boolean}){
  return <section className="log-panel"><div className="panel-head"><span className="terminal-mark">›_</span><h2>执行日志</h2><code className="log-id">{run?.id.slice(0,8)}</code><span className="panel-meta">{executing?'执行中':(run?.steps.length??0)+' 条记录'}</span></div>
    <div className="log-lines">{run?.steps.map(step=>{
      const tool=run.snapshot.nodes.find(n=>n.id===step.node)?.tool
      return <div className="log-line" key={step.node}><code className="muted">{step.ms==null?'—':step.ms.toFixed(1)+' ms'}</code><code className={'tag '+step.status}>{step.status}</code><span>{tools[tool??'']?.label??tool} <code>{step.node}</code></span></div>
    })}{!run&&<p className="subtle">确认执行后，这里会记录每个节点的结果和耗时。</p>}</div>
  </section>
}
export function Queue({run,tools}:{run:Run|null,tools:Record<string,Tool>}){
  if(!run)return <div className="queue-empty"><NodeIndexOutlined/><p>暂无运行记录</p><small>可在画布中准备并确认执行。</small></div>
  const done=run.steps.filter(step=>step.status==='SUCCESS').length
  return <><div className="queue-progress"><span>已完成节点</span><code>{done} / {run.steps.length}</code><progress value={done} max={run.steps.length||1}/></div>
    {run.steps.map(step=>{
      const tool=run.snapshot.nodes.find(n=>n.id===step.node)?.tool??''
      return <details className={'queue-card '+step.status} key={run.id+step.node} open={step.status==='FAILED'||undefined}><summary>
        <span className="step-glyph"><StepIcon status={step.status}/></span><span><b>{tools[tool]?.label??tool}</b><code>{step.node}</code><small>{stateNames[step.status]??step.status} · {step.ms?.toFixed(1)??'—'} ms</small></span>
      </summary><div className="step-detail">{step.error&&<p>{step.error}</p>}<b>输入</b><pre>{JSON.stringify(step.inputs,null,2)}</pre><b>输出</b><pre>{step.output??'无输出'}</pre></div></details>
    })}
  </>
}

