import React, { useEffect, useState, useCallback } from 'react';

export function DecisionGateBar({ planId, workstreams = [], call, onTakeover }) {
  const [gates, setGates] = useState([]);
  const [loading, setLoading] = useState(false);

  const fetchGates = useCallback(async () => {
    if (!planId) return;
    setLoading(true);
    try {
      const data = await call(`/collab/plans/${planId}/gates?status=pending`);
      const list = Array.isArray(data) ? data : (data?.gates || []);
      setGates(list);
    } catch (err) {
      console.error('Failed to fetch decision gates:', err);
    } finally {
      setLoading(false);
    }
  }, [planId, call]);

  useEffect(() => {
    fetchGates();
  }, [fetchGates]);

  const handleResolve = async (gateId, action, workstreamId) => {
    try {
      await call(`/collab/gates/${gateId}/resolve`, {
        method: 'POST',
        body: JSON.stringify({
          action,
          note: `Resolved with action: ${action}`,
          inject_pty: true,
        }),
      });
      if (action === 'takeover' && workstreamId && onTakeover) {
        onTakeover(workstreamId);
      }
      fetchGates();
    } catch (err) {
      console.error('Failed to resolve decision gate:', err);
    }
  };

  if (!gates || gates.length === 0) return null;

  return (
    <div className="decision-gate-bar">
      <div className="gate-bar-title">🚨 待决策门禁 ({gates.length})</div>
      <div className="gate-bar-list">
        {gates.map((g) => {
          const wsName = workstreams.find(w => w.id === g.workstream_id)?.name || g.workstream_id || '全局门禁';
          return (
            <div key={g.id || g.gate_id} className="decision-gate-card">
              <div className="gate-info">
                <span className="gate-ws">[{wsName}]</span>
                <strong>{g.title}</strong>
                <span className="gate-reason">{g.reason}</span>
              </div>
              <div className="gate-actions">
                <button className="btn-approve" onClick={() => handleResolve(g.id || g.gate_id, 'approve', g.workstream_id)}>通过</button>
                <button className="btn-takeover" onClick={() => handleResolve(g.id || g.gate_id, 'takeover', g.workstream_id)}>接管终端</button>
                <button className="btn-reject" onClick={() => handleResolve(g.id || g.gate_id, 'reject', g.workstream_id)}>拒绝</button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function CollabMessageDrawer({ planId, workstreams = [], call, Choice, onClose }) {
  const [messages, setMessages] = useState([]);
  const [recipient, setRecipient] = useState('@all');
  const [msgType, setMsgType] = useState('chat');
  const [content, setContent] = useState('');
  const [injectPty, setInjectPty] = useState(true);
  const [loading, setLoading] = useState(false);

  const fetchMessages = useCallback(async () => {
    if (!planId) return;
    setLoading(true);
    try {
      const data = await call(`/collab/plans/${planId}/messages`);
      const list = Array.isArray(data) ? data : (data?.messages || []);
      setMessages(list);
    } catch (err) {
      console.error('Failed to fetch messages:', err);
    } finally {
      setLoading(false);
    }
  }, [planId, call]);

  useEffect(() => {
    fetchMessages();
  }, [fetchMessages]);

  const handleSendMessage = async (e) => {
    e.preventDefault();
    if (!content.trim()) return;
    try {
      await call(`/collab/plans/${planId}/messages`, {
        method: 'POST',
        body: JSON.stringify({
          sender: 'user',
          recipient,
          msg_type: msgType,
          content,
          inject_pty: injectPty,
        }),
      });
      setContent('');
      fetchMessages();
    } catch (err) {
      console.error('Failed to send collab message:', err);
    }
  };

  const recipientItems = [
    { value: '@all', label: '@all (所有人)' },
    { value: '@coordinator', label: '@coordinator (主调度)' },
    ...(workstreams || []).map(w => ({
      value: `@ws:${w.ws_key || w.id}`,
      label: `@ws:${w.name || w.ws_key || w.id}`
    }))
  ];

  return (
    <div className="collab-message-drawer-overlay">
      <div className="collab-message-drawer">
        <div className="drawer-header">
          <h3>团队协作消息与智能体对话</h3>
          <button className="close-drawer-btn" onClick={onClose}>×</button>
        </div>

        <div className="drawer-body">
          <div className="messages-stream">
            {messages.length === 0 ? (
              <p className="empty-hint">暂无协作消息</p>
            ) : (
              messages.map((m, idx) => (
                <div key={m.id || idx} className={`collab-msg-item sender-${m.sender}`}>
                  <div className="msg-meta">
                    <span className="msg-sender">{m.sender}</span>
                    <span className="msg-recipient">→ {m.recipient}</span>
                    <span className="msg-time">{m.timestamp || ''}</span>
                  </div>
                  <div className="msg-content">{m.content}</div>
                </div>
              ))
            )}
          </div>

          <form onSubmit={handleSendMessage} className="send-message-form">
            <div className="form-row">
              <label>接收方:</label>
              {Choice ? (
                <Choice
                  value={recipient}
                  items={recipientItems}
                  onValueChange={setRecipient}
                  aria-label="消息接收方"
                />
              ) : null}
            </div>

            <div className="form-row">
              <label>类型:</label>
              {Choice ? (
                <Choice
                  value={msgType}
                  items={[
                    { value: 'chat', label: '普通聊天' },
                    { value: 'directive', label: '指令干预' },
                    { value: 'feedback', label: '返工反馈' }
                  ]}
                  onValueChange={setMsgType}
                  aria-label="消息类型"
                />
              ) : null}
            </div>

            <textarea
              className="msg-textarea"
              placeholder="输入协作消息或向子代理发送指令..."
              value={content}
              onChange={e => setContent(e.target.value)}
              rows={3}
            />

            <div className="form-actions">
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={injectPty}
                  onChange={e => setInjectPty(e.target.checked)}
                />
                注入 PTY 会话
              </label>
              <button type="submit" className="btn-send-msg">发送消息</button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
}
