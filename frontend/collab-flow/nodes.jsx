// frontend/collab-flow/nodes.jsx
import React from 'react';
import { Handle, Position } from '@xyflow/react';

export function MainAgentNode({ data }) {
  const { agent, stateInfo, subtaskStats, conflictCount, focused, expandedAll, isCurrent } = data || {};
  const requirementTitle = agent?.requirement_title || agent?.title || agent?.goal || agent?.name || `主 Agent #${agent?.id || '?'}`;
  const executorName = agent?.executor_name || agent?.executor_id || agent?.executor || '未选执行器';
  const modelName = agent?.effective_model || agent?.model || '';
  const branchName = agent?.branch || agent?.branch_name || agent?.worktree_name || '';

  return (
    <div className={`flow-node fw-main-agent-node ${focused ? 'focused' : ''} ${isCurrent ? 'is-current' : ''} ${stateInfo?.tone || 'idle'}`}>
      <Handle type="target" position={Position.Top} className="fw-handle" />
      <div className="fw-node-header">
        <div className={`fw-node-status ${stateInfo?.tone || 'idle'}`}>
          <span className={`dot ${stateInfo?.tone || 'idle'}`} />
          <span>{stateInfo?.label || '空闲'}</span>
        </div>
        {branchName && <span className="fw-type-pill branch-tag">{branchName}</span>}
      </div>

      <div className="fw-node-title" title={requirementTitle}>
        {requirementTitle}
      </div>

      <div className="fw-node-meta">
        <span>{executorName}</span>{modelName ? <> · <span>{modelName}</span></> : null}
      </div>

      <div className="fw-node-footer">
        {focused ? (
          <div className="fw-focused-badge-row" onClick={(e) => e.stopPropagation()}>
            <div className="fw-focused-tip-line" style={{ fontSize: '11px', color: '#2563eb', fontWeight: 600, marginBottom: '4px' }}>
              再次点击返回总览
            </div>
            <span className="fw-subtask-capsule">
              子任务 {subtaskStats?.total || 0} · 运行 {subtaskStats?.running || 0} {conflictCount > 0 ? `· 冲突 ${conflictCount}` : ''}
            </span>
            <div className="fw-inline-btns">
              <button 
                className="fw-mini-btn primary"
                onClick={(e) => { e.stopPropagation(); data.onOpenConversation && data.onOpenConversation(agent); }}
                title="进入对话"
              >
                进入对话
              </button>
              <button 
                className="fw-mini-btn"
                onClick={(e) => { e.stopPropagation(); data.onOpenDetail && data.onOpenDetail(agent, 'main'); }}
                title="详情"
              >
                详情
              </button>
            </div>
          </div>
        ) : (
          <div className="fw-overview-badge-row">
            <span className="fw-subtask-capsule">
              子任务 {subtaskStats?.total || 0} ({subtaskStats?.running || 0}运/{subtaskStats?.done || 0}成) {conflictCount > 0 ? `· 冲突 ${conflictCount}` : ''}
            </span>
            <div className="fw-right-actions">
              <button 
                className="fw-icon-btn"
                onClick={(e) => { e.stopPropagation(); data.onOpenDetail && data.onOpenDetail(agent, 'main'); }}
                title="查看详情"
              >
                ⚙
              </button>
              <span className="fw-expand-hint">{expandedAll ? '点击聚焦此组' : '点击展开流程'}</span>
            </div>
          </div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="fw-handle" />
    </div>
  );
}

export function SubAgentNode({ data }) {
  const { task, stateInfo, parentAgent } = data || {};
  const taskTitle = task?.title || task?.name || task?.instruction || '子任务';
  const instruction = task?.instruction || task?.prompt || task?.description || '';
  const errorMsg = task?.error || task?.last_error || '';
  const subMeta = task?.executor_name || task?.model ? [task?.executor_name, task?.model].filter(Boolean).join(' · ') : '';

  return (
    <div className={`flow-node fw-sub-agent-node ${stateInfo?.tone || 'idle'} ${errorMsg ? 'has-error' : ''}`}>
      <Handle type="target" position={Position.Top} className="fw-handle" />
      <div className="fw-node-header">
        <div className={`fw-node-status ${stateInfo?.tone || 'idle'}`}>
          <span className={`dot ${stateInfo?.tone || 'idle'}`} />
          <span>{stateInfo?.label || '子任务'}</span>
        </div>
        <span className="fw-type-pill">子代理</span>
      </div>

      <div className="fw-node-title" title={taskTitle}>
        {taskTitle}
      </div>

      {subMeta && (
        <div className="fw-node-meta" style={{ fontSize: '11px', color: '#64748b', marginTop: '2px' }}>
          {subMeta}
        </div>
      )}

      {instruction && <div className="fw-node-desc truncate">{instruction}</div>}

      {errorMsg && (
        <div className="fw-node-error">
          <span className="err-txt" title={errorMsg}>错误: {errorMsg}</span>
        </div>
      )}

      <div className="fw-rf-foot">
        <span>ID: {task?.id || 'sub'}</span>
        <span className="fw-click-hint">点击看日志</span>
      </div>
      <Handle type="source" position={Position.Bottom} className="fw-handle" />
    </div>
  );
}

export function ConflictAgentNode({ data }) {
  const { conflict, stateInfo } = data || {};
  const title = conflict?.title || conflict?.requirement_title || conflict?.branch_from || '冲突合并会话';
  const prNum = conflict?.pr_number || conflict?.pr || conflict?.id || 'PR';
  const branchFlow = [conflict?.pr_head_ref || conflict?.branch, conflict?.base_branch].filter(Boolean).join(' → ') || conflict?.branch_flow || '合并处理';

  return (
    <div className={`flow-node fw-conflict-node ${stateInfo?.tone || 'blocked'}`}>
      <Handle type="target" position={Position.Top} className="fw-handle" />
      <div className="fw-node-header">
        <div className="fw-node-status blocked">
          <span className="dot blocked" />
          <span>{stateInfo?.label || '冲突阻塞'}</span>
        </div>
        <span className="fw-type-pill conflict-pill">冲突 PR {prNum}</span>
      </div>

      <div className="fw-node-title" title={title}>
        {title}
      </div>

      <div className="fw-node-meta">
        {branchFlow}
      </div>

      <div className="fw-rf-foot">
        <span className="warn-txt">需人工/智能解决冲突</span>
        <span className="fw-click-hint">查看详情</span>
      </div>
      <Handle type="source" position={Position.Bottom} className="fw-handle" />
    </div>
  );
}

export function EmptyFlowNode({ data }) {
  return (
    <div className="flow-node fw-empty-node">
      <Handle type="target" position={Position.Top} className="fw-handle" />
      <div className="fw-empty-content">
        <div className="fw-empty-icon">🌱</div>
        <div className="fw-empty-title">当前主 Agent 暂无派发子任务</div>
        <div className="fw-empty-sub">点击上方「进入对话」或下方按钮开始派发任务</div>
      </div>
      <Handle type="source" position={Position.Bottom} className="fw-handle" />
    </div>
  );
}
