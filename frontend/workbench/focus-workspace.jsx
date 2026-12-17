import React, { useEffect, useState, useRef, useCallback } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';

export function FocusWorkspace({
  wsId,
  planId,
  workstreams = [],
  ptySessions = {},
  token,
  call,
  Choice,
  onClose,
  onOpenCollab,
}) {
  const [currentWsId, setCurrentWsId] = useState(wsId);
  const [ptyMode, setPtyMode] = useState('shell');
  const [liveState, setLiveState] = useState(null);
  const [diffData, setDiffData] = useState({ files: [], comments: [] });
  const [loadingDiff, setLoadingDiff] = useState(false);
  const [activeFileIdx, setActiveFileIdx] = useState(0);
  const [commentTarget, setCommentTarget] = useState(null); // { file_path, line_num }
  const [commentText, setCommentText] = useState('');
  const [quickInput, setQuickInput] = useState('');
  const [toast, setToast] = useState('');

  const termContainerRef = useRef(null);
  const terminalRef = useRef(null);
  const fitRef = useRef(null);
  const wsRef = useRef(null);

  useEffect(() => {
    if (wsId) setCurrentWsId(wsId);
  }, [wsId]);

  const showNotice = useCallback((msg) => {
    setToast(msg);
    setTimeout(() => setToast((prev) => (prev === msg ? '' : prev)), 3200);
  }, []);

  const fetchDiff = useCallback(async () => {
    if (!currentWsId) return;
    setLoadingDiff(true);
    try {
      const data = await call(`/collab/workstreams/${currentWsId}/diff`);
      if (data && typeof data === 'object') {
        setDiffData({
          files: Array.isArray(data.files) ? data.files : [],
          comments: Array.isArray(data.comments) ? data.comments : [],
        });
      }
    } catch {
      // ignore transient diff errors
    } finally {
      setLoadingDiff(false);
    }
  }, [currentWsId, call]);

  useEffect(() => {
    setActiveFileIdx(0);
    setCommentTarget(null);
    fetchDiff();
  }, [currentWsId, fetchDiff]);

  const connectTerminal = useCallback(
    async (forceRestart = false) => {
      if (!currentWsId || !termContainerRef.current) return;

      if (wsRef.current) {
        try { wsRef.current.close(); } catch {}
        wsRef.current = null;
      }
      if (terminalRef.current) {
        try { terminalRef.current.dispose(); } catch {}
        terminalRef.current = null;
      }

      const term = new Terminal({
        cursorBlink: true,
        fontSize: 13,
        fontFamily: 'Cascadia Code, Consolas, Menlo, Monaco, monospace',
        theme: {
          background: '#161b26',
          foreground: '#e2e8f0',
          cursor: '#60a5fa',
          black: '#334155',
          red: '#f87171',
          green: '#4ade80',
          yellow: '#fbbf24',
          blue: '#60a5fa',
          magenta: '#c084fc',
          cyan: '#22d3ee',
          white: '#f1f5f9',
        },
      });
      const fitAddon = new FitAddon();
      term.loadAddon(fitAddon);
      term.open(termContainerRef.current);
      try { fitAddon.fit(); } catch {}

      terminalRef.current = term;
      fitRef.current = fitAddon;

      try {
        const wsObj = workstreams.find((w) => w.id === currentWsId);
        const startBody = {
          mode: ptyMode,
          agent: ptyMode === 'agent' ? (wsObj?.executor || 'codex') : null,
          cols: term.cols || 100,
          rows: term.rows || 28,
          force_restart: forceRestart,
        };
        const started = await call(`/pty/${currentWsId}/start`, {
          method: 'POST',
          body: JSON.stringify(startBody),
        });
        if (started) setLiveState(started);
      } catch (err) {
        term.writeln(`\r\n[PTY 启动失败: ${err?.message || err}]`);
        return;
      }

      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl = `${proto}//${window.location.host}/api/workbench/ws/pty/${currentWsId}?token=${encodeURIComponent(token || '')}`;
      const sock = new WebSocket(wsUrl);
      wsRef.current = sock;

      sock.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type === 'replay' || msg.type === 'output') {
            if (msg.data) term.write(msg.data);
            if (msg.state) setLiveState(msg.state);
          } else if (msg.type === 'state') {
            setLiveState(msg);
          }
        } catch {
          term.write(event.data);
        }
      };

      sock.onerror = () => {
        term.writeln('\r\n[终端 WebSocket 连接异常]');
      };

      term.onData((data) => {
        if (sock.readyState === WebSocket.OPEN) {
          sock.send(JSON.stringify({ type: 'input', data }));
        }
      });
    },
    [currentWsId, ptyMode, token, call, workstreams]
  );

  useEffect(() => {
    connectTerminal(false);
    const onResize = () => {
      try {
        fitRef.current?.fit();
        const term = terminalRef.current;
        if (term && wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
          wsRef.current.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }));
        }
      } catch {}
    };
    window.addEventListener('resize', onResize);
    return () => {
      window.removeEventListener('resize', onResize);
      try { wsRef.current?.close(); } catch {}
      try { terminalRef.current?.dispose(); } catch {}
    };
  }, [connectTerminal]);

  const handleInterrupt = () => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'interrupt' }));
      showNotice('已发送 Ctrl+C 中断信号');
    }
  };

  const handleQuickSend = (e) => {
    e.preventDefault();
    if (!quickInput.trim()) return;
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'input', data: quickInput + '\r' }));
      setQuickInput('');
    }
  };

  const handleAddComment = async (e) => {
    e.preventDefault();
    if (!commentTarget || !commentText.trim()) return;
    try {
      await call(`/collab/workstreams/${currentWsId}/comments`, {
        method: 'POST',
        body: JSON.stringify({
          plan_id: planId || '',
          file_path: commentTarget.file_path,
          line_num: commentTarget.line_num,
          side: 'new',
          content: commentText.trim(),
        }),
      });
      setCommentText('');
      setCommentTarget(null);
      await fetchDiff();
      showNotice('已添加行内批注');
    } catch (err) {
      showNotice(`添加批注失败: ${err?.message || err}`);
    }
  };

  const handleDeleteComment = async (commentId) => {
    try {
      await call(`/collab/workstreams/${currentWsId}/comments/${commentId}`, { method: 'DELETE' });
      await fetchDiff();
    } catch {}
  };

  const handleDispatchComments = async () => {
    try {
      const res = await call(`/collab/workstreams/${currentWsId}/comments/dispatch`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      showNotice(`已派发 ${res?.comment_count || 0} 条批注（通道: ${res?.dispatched_via || 'pty'}）`);
      await fetchDiff();
    } catch (err) {
      showNotice(err?.message || '暂无待派发批注');
    }
  };

  const sessionInfo = liveState || ptySessions?.[currentWsId] || {};
  const agentState = sessionInfo.agent_state || 'idle';
  const stateLabelMap = {
    running: '终端运行中',
    waiting_input: '等待人工输入',
    idle: '终端就绪',
    error: '终端异常',
    exited: '已退出',
  };

  const openCommentCount = diffData.comments.filter((c) => c.status === 'open').length;
  const activeFile = diffData.files[activeFileIdx] || diffData.files[0] || null;

  return (
    <div className="fp-focus-overlay">
      <div className="fp-focus-header">
        <div className="fp-focus-header-left">
          <button type="button" className="fp-capsule-btn" onClick={onClose}>
            ← 返回流程图
          </button>
          <div className="fp-ws-capsule-strip">
            {workstreams.map((ws) => {
              const st = ptySessions?.[ws.id]?.agent_state || 'idle';
              const active = ws.id === currentWsId;
              return (
                <button
                  key={ws.id}
                  type="button"
                  className={`fp-capsule-btn ${active ? 'primary' : 'subtle'}`}
                  onClick={() => setCurrentWsId(ws.id)}
                >
                  <span className={`fp-dot fp-dot-${st}`} />
                  {ws.name || ws.ws_key || ws.id}
                </button>
              );
            })}
          </div>
        </div>

        <div className="fp-focus-header-right">
          <span className={`fp-state-pill fp-state-${agentState}`}>
            {stateLabelMap[agentState] || agentState}
          </span>
          {Choice && (
            <div style={{ width: 124 }}>
              <Choice
                value={ptyMode}
                items={[
                  { value: 'shell', label: '本机终端 Shell' },
                  { value: 'agent', label: 'Agent CLI' },
                ]}
                onValueChange={setPtyMode}
                aria-label="终端模式"
              />
            </div>
          )}
          <button type="button" className="fp-capsule-btn" onClick={() => connectTerminal(true)}>
            重启终端
          </button>
          <button type="button" className="fp-capsule-btn danger" onClick={handleInterrupt}>
            Ctrl+C 中断
          </button>
          <button type="button" className="fp-capsule-btn" onClick={fetchDiff}>
            刷新 Diff
          </button>
          {onOpenCollab && (
            <button type="button" className="fp-capsule-btn accent" onClick={onOpenCollab}>
              协作消息
            </button>
          )}
        </div>
      </div>

      {toast && <div className="fp-focus-toast">{toast}</div>}

      <div className="fp-focus-split">
        {/* Left Pane: Real xterm.js ConPTY Terminal */}
        <section className="fp-pane-terminal">
          <div className="fp-pane-bar">
            <span>交互式终端 · {currentWsId}</span>
            {agentState === 'waiting_input' && (
              <span className="fp-waiting-banner">⚡ Agent 正在等待输入或确认</span>
            )}
          </div>
          <div className="fp-xterm-host" ref={termContainerRef} />
          <form className="fp-quick-input-bar" onSubmit={handleQuickSend}>
            <input
              type="text"
              value={quickInput}
              onChange={(e) => setQuickInput(e.target.value)}
              placeholder="输入指令并回车直接发往当前终端会话..."
            />
            <button type="submit" className="fp-capsule-btn primary">发送</button>
          </form>
        </section>

        {/* Right Pane: White-background Worktree Diff Reviewer + Inline Annotations */}
        <section className="fp-pane-diff">
          <div className="fp-pane-bar fp-pane-bar-light">
            <span>
              实时 Worktree Diff（{diffData.files.length} 个文件 · {openCommentCount} 条待派发批注）
            </span>
            <button
              type="button"
              className="fp-capsule-btn primary"
              disabled={openCommentCount === 0}
              onClick={handleDispatchComments}
            >
              一键发给当前 Agent 修正 ({openCommentCount})
            </button>
          </div>

          <div className="fp-diff-file-tabs">
            {diffData.files.map((f, idx) => (
              <button
                key={f.path || idx}
                type="button"
                className={`fp-diff-file-tab ${idx === activeFileIdx ? 'active' : ''}`}
                onClick={() => setActiveFileIdx(idx)}
              >
                <span>{f.path}</span>
                <span className="fp-diff-stat-add">+{f.additions || 0}</span>
                <span className="fp-diff-stat-del">-{f.deletions || 0}</span>
              </button>
            ))}
          </div>

          <div className="fp-diff-reader">
            {loadingDiff ? (
              <div className="fp-diff-empty">正在读取 Worktree 实时差异...</div>
            ) : !activeFile ? (
              <div className="fp-diff-empty">当前 Worktree 暂无未提交变更。在左侧终端修改代码后点「刷新 Diff」即可审查。</div>
            ) : (
              (activeFile.hunks || []).map((hunk, hIdx) => (
                <div key={hIdx} className="fp-diff-hunk">
                  <div className="fp-diff-hunk-header">{hunk.header}</div>
                  {(hunk.lines || []).map((line, lIdx) => {
                    const lineNo = line.new_line || line.old_line || lIdx + 1;
                    const lineComments = diffData.comments.filter(
                      (c) => c.file_path === activeFile.path && Number(c.line_num) === Number(lineNo)
                    );
                    const isCommenting =
                      commentTarget &&
                      commentTarget.file_path === activeFile.path &&
                      commentTarget.line_num === lineNo;
                    return (
                      <React.Fragment key={lIdx}>
                        <div
                          className={`fp-diff-line fp-diff-${line.type || 'context'}`}
                          onClick={() => setCommentTarget({ file_path: activeFile.path, line_num: lineNo })}
                          title="点击添加行内批注"
                        >
                          <span className="fp-diff-ln">{line.old_line ?? ''}</span>
                          <span className="fp-diff-ln">{line.new_line ?? ''}</span>
                          <span className="fp-diff-sign">
                            {line.type === 'add' ? '+' : line.type === 'del' ? '-' : ' '}
                          </span>
                          <code className="fp-diff-code">{line.text}</code>
                          <span className="fp-diff-add-comment-hint">+ 批注</span>
                        </div>

                        {lineComments.map((c) => (
                          <div key={c.id} className={`fp-inline-comment fp-comment-${c.status}`}>
                            <div className="fp-inline-comment-meta">
                              <span>行 {c.line_num} · {c.status === 'sent' ? '已派发' : '待派发'}</span>
                              <button type="button" onClick={() => handleDeleteComment(c.id)}>删除</button>
                            </div>
                            <div className="fp-inline-comment-body">{c.content}</div>
                          </div>
                        ))}

                        {isCommenting && (
                          <form className="fp-inline-comment-form" onSubmit={handleAddComment}>
                            <input
                              type="text"
                              autoFocus
                              value={commentText}
                              onChange={(e) => setCommentText(e.target.value)}
                              placeholder={`对 ${activeFile.path} 第 ${lineNo} 行添加修改意见...`}
                            />
                            <button type="submit" className="fp-capsule-btn primary">保存批注</button>
                            <button
                              type="button"
                              className="fp-capsule-btn"
                              onClick={() => setCommentTarget(null)}
                            >
                              取消
                            </button>
                          </form>
                        )}
                      </React.Fragment>
                    );
                  })}
                </div>
              ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
