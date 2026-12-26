// frontend/collab-flow/nodes.jsx
import React from 'react';
import { Handle, Position } from '@xyflow/react';
import { subtaskTypeLabel } from './layout.js';

export function MainAgentNode({ data }) {
  const { agent, stateInfo, subtaskStats, conflictCount, focused, expandedAll, isCurrent } = data || {};
  const requirementTitle = agent?.requirement_title || agent?.title || agent?.goal || agent?.name || `主 Agent #${agent?.id || '?'}`;
  const executorName = agent?.executor_name || agent?.executor_id || agent?.executor || '未选执行器';
  const modelName = agent?.effective_model || agent?.model || '';
  const branchName = agent?.branch || agent?.branch_name || agent?.worktree_name || '';
  const tone = stateInfo?.tone || 'idle';
  const total = subtaskStats?.total || 0;
  const running = subtaskStats?.running || 0;
  const done = subtaskStats?.done || 0;
  const subtaskSummary = focused
    ? `子任务 ${total} · 运行 ${running}${conflictCount > 0 ? ` · 冲突 ${conflictCount}` : ''}`
    : `子任务 ${total}${running ? ` · 运行 ${running}` : ''}${done ? ` · 完成 ${done}` : ''}${conflictCount > 0 ? ` · 冲突 ${conflictCount}` : ''}`;

  return (
    <div className={`flow-node fw-main-agent-node ${focused ? 'focused' : ''} ${isCurrent ? 'is-current' : ''} ${tone}`}>
      <Handle type="target" position={Position.Top} className="fw-handle" />
      <div className="fw-node-header">
        <div className={`fw-node-status ${tone}`}>
          <span className={`dot ${tone}`} />
          <span>{stateInfo?.label || '空闲'}</span>
        </div>
        {branchName && <span className="fw-type-pill branch-tag" title={branchName}>{branchName}</span>}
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
            <div className="fw-focused-tip-line">再次点击返回总览</div>
            <span className="fw-subtask-capsule" title={subtaskSummary}>{subtaskSummary}</span>
            <div className="fw-inline-btns">
              <button
                type="button"
                className="fw-mini-btn primary"
                onClick={(e) => { e.stopPropagation(); data.onOpenConversation && data.onOpenConversation(agent); }}
                title="进入对话"
              >
                进入对话
              </button>
              <button
                type="button"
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
            <span className="fw-subtask-capsule" title={subtaskSummary}>{subtaskSummary}</span>
            <div className="fw-right-actions">
              <button
                type="button"
                className="fw-icon-btn"
                onClick={(e) => { e.stopPropagation(); data.onOpenDetail && data.onOpenDetail(agent, 'main'); }}
                aria-label="查看详情"
                title="查看详情"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="3" />
                  <path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1 1.55V21a2 2 0 1 1-4 0v-.09a1.7 1.7 0 0 0-1.1-1.55 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.7 1.7 0 0 0 .34-1.87 1.7 1.7 0 0 0-1.55-1H3a2 2 0 1 1 0-4h.09a1.7 1.7 0 0 0 1.55-1.1 1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 1.87.34h.08a1.7 1.7 0 0 0 1-1.55V3a2 2 0 1 1 4 0v.09a1.7 1.7 0 0 0 1 1.55 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87v.08a1.7 1.7 0 0 0 1.55 1H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.51 1Z" />
                </svg>
              </button>
              <span className="fw-expand-hint" title={expandedAll ? '点击聚焦此组' : '展开流程'}>
                {expandedAll ? '聚焦此组' : '展开'}
              </span>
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
  const typeLabel = subtaskTypeLabel(task);
  const instruction = task?.instruction || task?.prompt || task?.description || '';
  const errorMsg = task?.error || task?.last_error || '';
  const subMeta = task?.executor_name || task?.model ? [task?.executor_name, task?.model].filter(Boolean).join(' · ') : '';
  const tone = stateInfo?.tone || 'idle';

  return (
    <div className={`flow-node fw-sub-agent-node ${tone} ${errorMsg ? 'has-error' : ''}`}>
      <Handle type="target" position={Position.Top} className="fw-handle" />
      <div className="fw-node-header">
        <div className={`fw-node-status ${tone}`}>
          <span className={`dot ${tone}`} />
          <span>{stateInfo?.label || '子任务'}</span>
        </div>
        <span className="fw-type-pill" title={typeLabel}>{typeLabel}</span>
      </div>

      <div className="fw-node-title" title={taskTitle}>
        {taskTitle}
      </div>

      {subMeta && (
        <div className="fw-node-meta fw-sub-meta">
          {subMeta}
        </div>
      )}

      {instruction && <div className="fw-node-desc" title={instruction}>{instruction}</div>}

      {errorMsg && (
        <div className="fw-node-error">
          <span className="err-txt" title={errorMsg}>错误：{errorMsg}</span>
        </div>
      )}

      <div className="fw-rf-foot">
        <span className="fw-click-hint">点击查看详情</span>
      </div>
      <Handle type="source" position={Position.Bottom} className="fw-handle" />
    </div>
  );
}

export function ConflictAgentNode({ data }) {
  const { conflict, stateInfo } = data || {};
  const title = conflict?.title || conflict?.requirement_title || conflict?.branch_from || '冲突合并会话';
  const prNum = conflict?.pr_number || conflict?.pr || conflict?.id;
  const branchFlow = [conflict?.pr_head_ref || conflict?.branch, conflict?.base_branch].filter(Boolean).join(' → ') || conflict?.branch_flow || '合并处理';
  const tone = stateInfo?.tone || 'blocked';

  return (
    <div className={`flow-node fw-conflict-node ${tone}`}>
      <Handle type="target" position={Position.Top} className="fw-handle" />
      <div className="fw-node-header">
        <div className={`fw-node-status ${tone}`}>
          <span className={`dot ${tone}`} />
          <span>{stateInfo?.label || '冲突阻塞'}</span>
        </div>
        <span className="fw-type-pill conflict-pill">{prNum ? `冲突 PR ${prNum}` : '冲突会话'}</span>
      </div>

      <div className="fw-node-title" title={title}>
        {title}
      </div>

      <div className="fw-node-meta">
        {branchFlow}
      </div>

      <div className="fw-rf-foot">
        <span className="warn-txt">需人工或智能解决冲突</span>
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
        <div className="fw-empty-icon" aria-hidden="true">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
            <path d="M12 21v-8" />
            <path d="M12 13c0-3.3-2.7-6-6-6 0 3.3 2.7 6 6 6Z" />
            <path d="M12 11c0-2.8 2.2-5 5-5 0 2.8-2.2 5-5 5Z" />
          </svg>
        </div>
        <div className="fw-empty-title">当前主 Agent 暂无子任务</div>
        <div className="fw-empty-sub">进入对话后开始派发子任务</div>
      </div>
      <Handle type="source" position={Position.Bottom} className="fw-handle" />
    </div>
  );
}
