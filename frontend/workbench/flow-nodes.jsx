import React from 'react';
import { Handle, Position } from '@xyflow/react';
import { truncateBrief } from './flow-layout.js';

export function createFlowNodeTypes(glass = {}, Choice = null) {
  const Glass = glass.Glass || (({ className, children, onClick }) => <div className={`flow-node ${className || ''}`} onClick={onClick}>{children}</div>);
  const Button = glass.Button || ((props) => <button {...props} />);
  const badge = (text, status) => <span className={`fw-status-badge ${status}`}>{text}</span>;
  const select = (value, items, onValueChange, label) => Choice ? <div className="nodrag nopan" onClick={e => e.stopPropagation()}><Choice value={value} items={items} onValueChange={onValueChange} aria-label={label} /></div> : <span>{items.find(x => x.value === value)?.label || value}</span>;

  function AssignNode({ id, data }) {
    const p = data.plan || {}, state = p.status || 'draft';
    const status = ({draft:'待启动',planned:'待启动',running:'执行中',completed:'已完成',accepted:'已完成',failed:'失败'})[state] || '待启动';
    const brief = p.goal || '输入需求拆解任务';
    return <Glass className="flow-node assign-node" onClick={() => data.onSelectNode?.({ kind:'plan', plan:p })}>
      <div className="fw-node-header"><span className="fw-type-pill">任务分配型</span><strong>{p.title || '任务分配与拆解'}</strong>{badge(status,state)}</div>
      <div className="fw-node-content"><div className="fw-main-text" title={brief}>{truncateBrief(brief,15)}</div>
        <div className="fw-meta-row"><span>{p.data?.planner_provider || p.planner_tool || '自动规划'}</span><span>{p.data?.planner_model || '默认模型'}</span><span>子任务 {p.workstreams?.length || 0}</span></div>
        {(p.error || p.data?.planner_warning) && <div className="fw-error-box">{p.error || p.data.planner_warning}</div>}
        {['draft','planned'].includes(state) && <Button className="nodrag nopan" variant="filled" onClick={e => {e.stopPropagation();data.onLaunch?.();}}>启动协作</Button>}
      </div><Handle type="source" position={Position.Right} className="fw-handle" />
    </Glass>;
  }

  function ExecuteNode({ id, data }) {
    const ws = data.ws || {}, agents = Array.isArray(data.cliAgents) ? data.cliAgents : [];
    const pty = data.ptyState || {};
    const executor = ws.executor || 'codex';
    const agentItems = agents.map(a => ({ value: a.id, label: a.name || a.id }));
    if (!agentItems.some(a => a.value === executor)) agentItems.push({ value: executor, label: executor });
    const agent = agents.find(a => a.id === executor) || {};
    const modelItems = [{ value: '', label: '默认模型' }, ...(agent.models || []).map(m => typeof m === 'string' ? { value: m, label: m } : { value: m.id || m.value, label: m.name || m.label || m.id || m.value })];
    if (ws.model && !modelItems.some(m => m.value === ws.model)) modelItems.push({ value: ws.model, label: ws.model });
    const brief = ws.brief || ws.goal || ws.name || '';
    const status = ({ pending: '待执行', queued: '待执行', running: '执行中', completed: '已完成', success: '已完成', failed: '失败', interrupted: '已中断' })[ws.status] || '待执行';
    const setAgent = next => data.onChangeAgentModel?.(ws, next, agents.find(a => a.id === next)?.default_model || '');
    const setModel = next => data.onChangeAgentModel?.(ws, executor, next);

    // PTY state badge mapping
    const ptyState = pty.agent_state || pty.status;
    const ptyBadgeInfo = {
      waiting_input: { text: '等待输入', cls: 'badge-warning pulse' },
      running: { text: '终端运行中', cls: 'badge-running' },
      idle: { text: '终端就绪', cls: 'badge-success' },
      error: { text: '终端异常', cls: 'badge-error' },
    }[ptyState] || (ptyState ? { text: ptyState, cls: 'badge-neutral' } : null);

    return <Glass className={`flow-node execute-node ${data.isSelected ? 'selected' : ''}`} onClick={() => data.onSelectNode?.(ws)}>
      <Handle type="target" position={Position.Left} className="fw-handle" />
      <div className="fw-node-header">
        <span className="fw-type-pill">任务执行型</span>
        <strong>{ws.name || ws.title || '子任务执行'}</strong>
        {badge(status, ws.status)}
        {ptyBadgeInfo && <span className={`fw-pty-status-badge ${ptyBadgeInfo.cls}`}>{ptyBadgeInfo.text}</span>}
      </div>
      <div className="fw-node-content">
        <div className="fw-main-text" title={brief}>{truncateBrief(brief, 15)}</div>
        <div className="nodrag nopan fw-agent-model-row" onClick={e => e.stopPropagation()}>
          {select(executor, agentItems, setAgent, '执行 Agent')}
          {select(ws.model || '', modelItems, setModel, '执行模型')}
        </div>
        {(ws.error || ws.status === 'failed') && (
          <div className="fw-error-box">
            <span>{ws.error || '任务执行失败'}</span>
            <Button className="nodrag nopan" onClick={e => { e.stopPropagation(); data.onRetry?.(ws); }}>重试</Button>
          </div>
        )}
        <div className="fw-node-footer-actions nodrag nopan" style={{ marginTop: '8px' }}>
          <Button
            className="nodrag nopan"
            size="sm"
            onClick={e => {
              e.stopPropagation();
              data.onOpenWorkspace?.(ws);
            }}
          >
            终端 / Diff
          </Button>
        </div>
      </div>
      <Handle type="source" position={Position.Right} className="fw-handle" />
      <Handle type="target" position={Position.Bottom} id="rework-in" className="fw-handle rework" />
    </Glass>;
  }

  function VerifyNode({ id, data }) {
    const p = data.plan || {}, workstreams = data.workstreams || [], verification = p.data?.verification || p.verification;
    const done = workstreams.filter(w => ['completed', 'success'].includes(w.status)).length, total = workstreams.length;
    const label = verification ? (verification.passed ? '验收通过' : '需返工') : (data.verifying ? '验收中' : '待验收');
    return <Glass className="flow-node verify-node" onClick={() => data.onSelectNode?.({ kind: 'verify', plan: p })}>
      <Handle type="target" position={Position.Left} className="fw-handle" />
      <div className="fw-node-header"><span className="fw-type-pill">任务验收型</span><strong>主工作台验收与交付</strong>{badge(label, verification?.passed ? 'completed' : data.verifying ? 'running' : 'pending')}<span>{done}/{total}</span></div>
      <div className="fw-node-content"><div className="fw-main-text" title={p.data?.verify_prompt || p.acceptance}>{truncateBrief(p.data?.verify_prompt || p.acceptance || '汇总产出并验收交付', 15)}</div>
        <div className="fw-meta-row"><span>{p.data?.verify_executor || '主工作台静态验收'}</span><span>{p.data?.verify_model || '默认模型'}</span></div>
        {!verification && <Button className="nodrag nopan" variant="filled" disabled={data.verifying} onClick={e => { e.stopPropagation(); data.onVerify?.(); }}>开始验收</Button>}
        {verification && !verification.passed && <div className="fw-error-box">发现 {verification.issues?.length || 1} 项问题：{verification.summary || '请查看失败摘要'}<Button className="nodrag nopan" onClick={e => { e.stopPropagation(); data.onRework?.(); }}>带反馈返工</Button></div>}
        {verification?.passed && <div className="fw-verify-passed"><div>{verification.summary || '验收通过'}</div><div className="nodrag nopan fw-action-row"><Button onClick={e => { e.stopPropagation(); data.onOpenReport?.(); }}>查看报告</Button>{!['accepted', 'completed'].includes(p.status) && <Button onClick={e => { e.stopPropagation(); data.onConfirm?.(); }}>确认交付</Button>}<Button onClick={e => { e.stopPropagation(); data.onIterate?.(); }}>继续迭代</Button><Button onClick={e => { e.stopPropagation(); data.onVerify?.(); }}>重新验收</Button></div></div>}
      </div><Handle type="source" position={Position.Bottom} id="rework-out" className="fw-handle rework" />
    </Glass>;
  }
  return { assignNode: AssignNode, executeNode: ExecuteNode, verifyNode: VerifyNode, startNode: AssignNode, plannerNode: AssignNode, agentNode: ExecuteNode, confirmNode: VerifyNode };
}
