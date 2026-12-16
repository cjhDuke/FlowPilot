import React, { useEffect } from 'react';
import { Handle, Position, useUpdateNodeInternals } from '@xyflow/react';

/**
 * 工厂函数：创建并返回 5 个语义清晰的 React Flow 自定义节点组件。
 * 严格按照 UI-STANDARD.md 规范：无任何 emoji，使用浅色液态玻璃体系及语义化 CSS 类名（fw-*）。
 */
export function createFlowNodeTypes(glass = {}) {
  const GlassComponent = glass.Glass || (({ className, children, style, onClick }) => (
    <div className={`flow-node ${className || ''}`} style={style} onClick={onClick}>
      {children}
    </div>
  ));

  const ButtonComponent = glass.Button || (({ className, children, onClick, disabled, size, variant, title }) => (
    <button
      className={`fw-btn ${size ? `sm-${size}` : ''} ${variant === 'filled' ? 'filled' : ''} ${className || ''}`}
      onClick={onClick}
      disabled={disabled}
      title={title}
    >
      {children}
    </button>
  ));

  // 1. StartNode (需求入口节点)
  function StartNode({ id, data }) {
    const updateInternals = useUpdateNodeInternals();
    useEffect(() => {
      updateInternals(id);
    }, [id, updateInternals, data.outputPos]);

    const plan = data.plan || {};
    const status = plan.status || 'draft';
    const launching = data.launching || false;

    return (
      <GlassComponent className="flow-node start-node">
        <div className="fw-node-header">
          <span className="fw-node-title">需求入口</span>
          <span className={`fw-status-badge ${status === 'active' ? 'active' : 'draft'}`}>
            {status}
          </span>
        </div>

        <div className="fw-node-content">
          <div className="fw-main-text">{plan.title || plan.goal || '新建协作需求'}</div>

          {plan.data?.requirement_title && (
            <div className="fw-notice">关联需求: {plan.data.requirement_title}</div>
          )}

          {plan.acceptance_criteria && (
            <div className="fw-sub-text">验收: {plan.acceptance_criteria}</div>
          )}

          <div className="fw-meta-row">
            <span>分支: {plan.target_branch || 'main'}</span>
            <span>子任务: {plan.workstreams?.length || 0}</span>
          </div>

          {(status === 'draft' || status === 'planned') && (
            <div className="fw-action-wrap">
              <ButtonComponent
                className="nodrag nopan"
                size="sm"
                variant="filled"
                disabled={launching}
                onClick={(e) => {
                  e.stopPropagation();
                  if (data.onLaunch) data.onLaunch();
                  else if (data.onStartPlan) data.onStartPlan();
                }}
              >
                {launching ? '启动中...' : '启动协作'}
              </ButtonComponent>
            </div>
          )}
        </div>

        <Handle
          type="source"
          position={data.outputPos || Position.Right}
          className="fw-handle"
        />
      </GlassComponent>
    );
  }

  // 2. PlannerNode (主 Agent 规划与路由节点)
  function PlannerNode({ id, data }) {
    const updateInternals = useUpdateNodeInternals();
    useEffect(() => {
      updateInternals(id);
    }, [id, updateInternals, data.inputPos, data.outputPos]);

    const workstreams = data.workstreams || [];
    const readonlyCount = workstreams.filter(w => w.task_kind === 'readonly').length;
    const codingCount = workstreams.length - readonlyCount;

    return (
      <GlassComponent className="flow-node planner-node">
        <Handle
          type="target"
          position={data.inputPos || Position.Left}
          className="fw-handle"
        />

        <div className="fw-node-header">
          <span className="fw-node-title">主 Agent 路由</span>
          <span className="fw-node-badge">Planner</span>
        </div>

        <div className="fw-node-content">
          <div className="fw-sub-text">规划器: {data.plan?.planner_name || 'FlowPilot Orchestrator'}</div>

          <div className="fw-tag-row">
            <span className="fw-tag readonly">
              <span className="fw-dot blue" /> 只读: {readonlyCount}
            </span>
            <span className="fw-tag coding">
              <span className="fw-dot green" /> 编码: {codingCount}
            </span>
          </div>

          {data.plan?.interface_conventions && (
            <div className="fw-notice">接口约定已就绪</div>
          )}
        </div>

        <Handle
          type="source"
          position={data.outputPos || Position.Right}
          className="fw-handle"
        />
      </GlassComponent>
    );
  }

  // 3. AgentNode (子 Agent 执行节点)
  function AgentNode({ id, data }) {
    const updateInternals = useUpdateNodeInternals();
    useEffect(() => {
      updateInternals(id);
    }, [id, updateInternals, data.inputPos, data.outputPos]);

    const ws = data.ws || {};
    const isReadonly = ws.task_kind === 'readonly';
    const cliName = ws.cli_agent || (isReadonly ? 'Claude Code CLI' : 'Codex CLI');
    const microSteps = ws.data?.micro_steps || [];

    return (
      <GlassComponent
        className={`flow-node agent-node ${data.isSelected ? 'selected' : ''}`}
        onClick={() => data.onSelectNode && data.onSelectNode(ws)}
      >
        <Handle
          type="target"
          position={data.inputPos || Position.Left}
          className="fw-handle"
        />

        <div className="fw-node-header">
          <span className="fw-node-title">
            <span className={`fw-dot ${isReadonly ? 'blue' : 'green'}`} />
            {isReadonly ? '只读调研' : '编码实现'}
          </span>
          <span className="fw-node-badge">{cliName}</span>
        </div>

        <div className="fw-node-content">
          <div className="fw-main-text">{ws.name || ws.title || '子任务执行'}</div>

          {ws.goal && (
            <div className="fw-sub-text">{ws.goal}</div>
          )}

          {ws.routing_reason && (
            <div className="fw-routing-reason">路由: {ws.routing_reason}</div>
          )}

          {microSteps.length > 0 && (
            <div className="fw-micro-bar">
              {microSteps.map((step, idx) => (
                <div
                  key={idx}
                  title={step.name || step.title}
                  className={`fw-micro-segment ${step.status || 'pending'}`}
                />
              ))}
            </div>
          )}

          {ws.error && (
            <div className="nodrag nopan fw-error-box">
              <div className="fw-error-msg">错误: {ws.error}</div>
              <ButtonComponent
                className="nodrag nopan"
                size="sm"
                onClick={(e) => {
                  e.stopPropagation();
                  if (data.onRetry) data.onRetry(ws);
                }}
              >
                重试
              </ButtonComponent>
            </div>
          )}

          <div className="fw-meta-row footer-meta">
            {isReadonly ? (
              <>
                <span>只读报告</span>
                <span>{ws.role || 'Researcher'}</span>
              </>
            ) : (
              <>
                <span>{ws.worktree_name || 'worktree'}</span>
                <span>{ws.scope_count || 0} 文件</span>
              </>
            )}
          </div>
        </div>

        <Handle
          type="source"
          position={data.outputPos || Position.Right}
          className="fw-handle"
        />

        <Handle
          type="target"
          position={Position.Bottom}
          id="rework-in"
          className="fw-handle rework"
        />
      </GlassComponent>
    );
  }

  // 4. VerifyNode (整合与验收节点)
  function VerifyNode({ id, data }) {
    const updateInternals = useUpdateNodeInternals();
    useEffect(() => {
      updateInternals(id);
    }, [id, updateInternals, data.inputPos, data.outputPos]);

    const plan = data.plan || {};
    const workstreams = data.workstreams || [];
    const completedCount = workstreams.filter(w => w.status === 'completed' || w.status === 'success').length;
    const totalCount = workstreams.length;
    const verification = plan.data?.verification || plan.verification;
    const verifying = data.verifying || false;

    return (
      <GlassComponent className="flow-node verify-node">
        <Handle
          type="target"
          position={data.inputPos || Position.Left}
          className="fw-handle"
        />

        <div className="fw-node-header">
          <span className="fw-node-title">整合与验收</span>
          <span className="fw-node-badge">{completedCount}/{totalCount}</span>
        </div>

        <div className="fw-node-content">
          {verification ? (
            <div className="fw-verification-result">
              {verification.passed ? (
                <div className="fw-pass-text">验收通过</div>
              ) : (
                <div className="nodrag nopan fw-fail-box">
                  <div className="fw-fail-title">发现 {verification.issues?.length || 1} 项问题</div>
                  {verification.summary && (
                    <div className="fw-sub-text">{verification.summary}</div>
                  )}
                  <ButtonComponent
                    className="nodrag nopan"
                    size="sm"
                    onClick={(e) => {
                      e.stopPropagation();
                      if (data.onRework) data.onRework();
                    }}
                  >
                    带反馈返工
                  </ButtonComponent>
                </div>
              )}
            </div>
          ) : (
            <div className="nodrag nopan">
              <ButtonComponent
                className="nodrag nopan"
                size="sm"
                variant="filled"
                disabled={verifying}
                onClick={(e) => {
                  e.stopPropagation();
                  if (data.onVerify) data.onVerify();
                }}
              >
                {verifying ? '验收中...' : '整合与验收'}
              </ButtonComponent>
            </div>
          )}
        </div>

        <Handle
          type="source"
          position={data.outputPos || Position.Right}
          className="fw-handle"
        />

        <Handle
          type="source"
          position={Position.Bottom}
          id="rework-out"
          className="fw-handle rework"
        />
      </GlassComponent>
    );
  }

  // 5. ConfirmNode (交付确认节点)
  function ConfirmNode({ id, data }) {
    const updateInternals = useUpdateNodeInternals();
    useEffect(() => {
      updateInternals(id);
    }, [id, updateInternals, data.inputPos]);

    const plan = data.plan || {};
    const status = plan.status || 'pending';
    const verification = plan.data?.verification || plan.verification;
    const isPassed = verification?.passed === true;
    const confirming = data.confirming || false;

    let statusText = '等待验收';
    if (status === 'accepted' || status === 'completed') {
      statusText = '已归档';
    } else if (isPassed) {
      statusText = '待确认';
    }

    return (
      <GlassComponent className="flow-node confirm-node">
        <Handle
          type="target"
          position={data.inputPos || Position.Left}
          className="fw-handle"
        />

        <div className="fw-node-header">
          <span className="fw-node-title">交付确认</span>
          <span className={`fw-status-badge ${status === 'accepted' ? 'accepted' : 'pending'}`}>
            {statusText}
          </span>
        </div>

        {isPassed && status !== 'accepted' && status !== 'completed' && (
          <div className="nodrag nopan fw-action-column">
            <ButtonComponent
              className="nodrag nopan"
              size="sm"
              variant="filled"
              disabled={confirming}
              onClick={(e) => {
                e.stopPropagation();
                if (data.onConfirm) data.onConfirm();
              }}
            >
              {confirming ? '提交中...' : '确认交付'}
            </ButtonComponent>
            <ButtonComponent
              className="nodrag nopan"
              size="sm"
              onClick={(e) => {
                e.stopPropagation();
                if (data.onIterate) data.onIterate();
              }}
            >
              继续迭代
            </ButtonComponent>
          </div>
        )}
      </GlassComponent>
    );
  }

  return {
    startNode: StartNode,
    plannerNode: PlannerNode,
    agentNode: AgentNode,
    verifyNode: VerifyNode,
    confirmNode: ConfirmNode,
  };
}
