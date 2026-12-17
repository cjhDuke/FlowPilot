"""Interactive pseudoterminal manager using Windows ConPTY (winpty) with subprocess.Popen fallback."""
from datetime import datetime, timezone
import asyncio
import os
import re
import secrets
import subprocess
import threading
import time
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

try:
    import winpty
    HAS_WINPTY = True
except ImportError:
    HAS_WINPTY = False

BUFFER_LIMIT = 131072  # 128KB


class PtySession:
    def __init__(self, session_id: str, workstream_id: str, cwd: str, command: str | None = None, cols: int = 100, rows: int = 30):
        self.session_id = session_id
        self.workstream_id = workstream_id
        self.cwd = cwd
        self.command = command or ("powershell.exe -NoLogo" if os.name == "nt" else "bash")
        self.cols = cols
        self.rows = rows
        self.alive = True
        self.exit_code: int | None = None
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.last_output_at = self.created_at
        self.agent_state: Literal["idle", "running", "waiting_input", "error", "exited"] = "running"
        self.waiting_reason = ""
        self.buffer = ""
        self._lock = threading.Lock()
        self._subscribers: list[asyncio.Queue] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        
        self.proc = None
        self.use_winpty = False
        self._start_process()

    def _start_process(self):
        env = os.environ.copy()
        env["TERM"] = "xterm-256color"
        
        if HAS_WINPTY:
            try:
                proc = winpty.PtyProcess.spawn(
                    self.command,
                    cwd=self.cwd if os.path.exists(self.cwd) else None,
                    dimensions=(self.rows, self.cols),
                    env=env
                )
                if proc.isalive():
                    self.proc = proc
                    self.use_winpty = True
            except Exception:
                self.use_winpty = False

        if not self.use_winpty:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            self.proc = subprocess.Popen(
                self.command,
                shell=True,
                cwd=self.cwd if os.path.exists(self.cwd) else None,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=creationflags
            )

        threading.Thread(target=self._reader_loop, daemon=True).start()

    def _detect_agent_state(self, chunk: str):
        with self._lock:
            lower_chunk = chunk.lower()
            trimmed = chunk.strip()
            if any(p in lower_chunk for p in ["(y/n)", "[y/n]", "[y/n]", "approve", "allow", "press enter", "continue?", "confirm", "是否继续", "请选择"]):
                self.agent_state = "waiting_input"
                self.waiting_reason = trimmed[-80:] if trimmed else "Waiting for user input"
            elif trimmed.endswith(">") or trimmed.endswith("PS ") or trimmed.endswith("$") or trimmed.endswith("#"):
                self.agent_state = "idle"
                self.waiting_reason = ""
            else:
                self.agent_state = "running"
                self.waiting_reason = ""

    def _broadcast(self, msg: dict):
        with self._lock:
            subs = list(self._subscribers)
        if not subs:
            return
        for q in subs:
            if self._loop and self._loop.is_running():
                try:
                    self._loop.call_soon_threadsafe(q.put_nowait, msg)
                except Exception:
                    pass

    def _reader_loop(self):
        try:
            while self.alive:
                chunk = ""
                if self.use_winpty:
                    try:
                        data = self.proc.read(1024)
                        if data:
                            if isinstance(data, bytes):
                                chunk = data.decode("utf-8", errors="replace")
                            else:
                                chunk = data
                    except Exception:
                        break
                else:
                    if self.proc.stdout:
                        raw = os.read(self.proc.stdout.fileno(), 1024)
                        if raw:
                            chunk = raw.decode("utf-8", errors="replace")
                        else:
                            break
                    else:
                        break

                if not chunk:
                    if self.use_winpty:
                        if not self.proc.isalive():
                            break
                    else:
                        if self.proc.poll() is not None:
                            break
                    time.sleep(0.05)
                    continue

                now_str = datetime.now(timezone.utc).isoformat()
                with self._lock:
                    self.last_output_at = now_str
                    self.buffer += chunk
                    if len(self.buffer) > BUFFER_LIMIT:
                        self.buffer = self.buffer[-BUFFER_LIMIT:]
                
                self._detect_agent_state(chunk)
                self._broadcast({"type": "output", "data": chunk})
                self._broadcast({"type": "state", **self.snapshot()})
        except Exception:
            pass
        finally:
            with self._lock:
                self.alive = False
                if self.use_winpty:
                    try:
                        self.exit_code = self.proc.exitstatus
                    except Exception:
                        self.exit_code = 0
                else:
                    self.exit_code = self.proc.poll() if self.proc else 0
                if self.exit_code is None:
                    self.exit_code = 0
                self.agent_state = "exited" if self.exit_code == 0 else "error"
            self._broadcast({"type": "state", **self.snapshot()})

    def write(self, data: str):
        with self._lock:
            if not self.alive:
                return
        if self.use_winpty:
            try:
                self.proc.write(data)
            except Exception:
                pass
        else:
            if self.proc and self.proc.stdin:
                try:
                    normalized = data.replace("\r\n", "\n").replace("\r", "\n")
                    self.proc.stdin.write(normalized.encode("utf-8"))
                    self.proc.stdin.flush()
                except Exception:
                    pass

    def resize(self, cols: int, rows: int):
        with self._lock:
            self.cols = cols
            self.rows = rows
        if self.use_winpty:
            try:
                self.proc.setwinsize(rows, cols)
            except Exception:
                pass

    def interrupt(self):
        self.write("\x03")

    def terminate(self):
        with self._lock:
            self.alive = False
            self.agent_state = "exited"
        if self.use_winpty:
            try:
                self.proc.terminate()
            except Exception:
                pass
        else:
            if self.proc:
                try:
                    self.proc.terminate()
                except Exception:
                    pass
        self._broadcast({"type": "state", **self.snapshot()})

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "session_id": self.session_id,
                "workstream_id": self.workstream_id,
                "cwd": self.cwd,
                "command": self.command,
                "cols": self.cols,
                "rows": self.rows,
                "alive": self.alive,
                "exit_code": self.exit_code,
                "created_at": self.created_at,
                "last_output_at": self.last_output_at,
                "agent_state": self.agent_state,
                "waiting_reason": self.waiting_reason,
            }

    def subscribe(self, q: asyncio.Queue, loop: asyncio.AbstractEventLoop):
        self._loop = loop
        with self._lock:
            self._subscribers.append(q)

    def unsubscribe(self, q: asyncio.Queue):
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)


class PtyManager:
    def __init__(self):
        self._sessions: dict[str, PtySession] = {}
        self._lock = threading.Lock()

    def start_session(self, ws_id: str, cwd: str, command: str | None = None, cols: int = 100, rows: int = 30, initial_input: str | None = None, force_restart: bool = False) -> PtySession:
        with self._lock:
            existing = self._sessions.get(ws_id)
            if existing and existing.alive and not force_restart:
                return existing
            if existing:
                existing.terminate()
            
            session_id = uuid4().hex
            session = PtySession(session_id=session_id, workstream_id=ws_id, cwd=cwd, command=command, cols=cols, rows=rows)
            self._sessions[ws_id] = session
            
        if initial_input:
            def delayed_input():
                time.sleep(0.5)
                session.write(initial_input + "\n")
            threading.Thread(target=delayed_input, daemon=True).start()
            
        return session

    def get_session(self, ws_id: str) -> PtySession | None:
        with self._lock:
            return self._sessions.get(ws_id)

    def list_sessions(self) -> list[dict]:
        with self._lock:
            return [s.snapshot() for s in self._sessions.values()]

    def write(self, ws_id: str, data: str):
        session = self.get_session(ws_id)
        if session:
            session.write(data)

    def resize(self, ws_id: str, cols: int, rows: int):
        session = self.get_session(ws_id)
        if session:
            session.resize(cols, rows)

    def interrupt(self, ws_id: str):
        session = self.get_session(ws_id)
        if session:
            session.interrupt()

    def close_session(self, ws_id: str):
        with self._lock:
            session = self._sessions.pop(ws_id, None)
        if session:
            session.terminate()

    def close_all(self):
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            s.terminate()


pty_manager = PtyManager()


class StartPtyRequest(BaseModel, extra="forbid"):
    cwd: str | None = None
    mode: Literal["shell", "agent"] = "shell"
    agent: str | None = None
    model: str | None = None
    initial_prompt: str | None = None
    cols: int = 100
    rows: int = 30
    force_restart: bool = False


class InputRequest(BaseModel, extra="forbid"):
    data: str


class ResizeRequest(BaseModel, extra="forbid"):
    cols: int
    rows: int


def register_routes(app, router, connect, token):
    @router.get("/pty/sessions")
    def list_pty_sessions():
        return pty_manager.list_sessions()

    @router.post("/pty/{ws_id}/start")
    def start_pty_session(ws_id: str, payload: StartPtyRequest):
        cwd = payload.cwd
        if not cwd:
            with connect() as conn:
                row = conn.execute("SELECT worktree_path FROM wb_workstream WHERE id=?", (ws_id,)).fetchone()
                if row and row["worktree_path"] and os.path.exists(row["worktree_path"]):
                    cwd = row["worktree_path"]
                else:
                    repo_row = conn.execute("SELECT root FROM wb_repo LIMIT 1").fetchone()
                    if repo_row and os.path.exists(repo_row["root"]):
                        cwd = repo_row["root"]
                    else:
                        cwd = os.getcwd()
        if not os.path.exists(cwd):
            raise HTTPException(404, f"工作目录不存在: {cwd}")

        command = None
        if payload.mode == "agent" and payload.agent:
            import shutil as _shutil
            cli_bin = _shutil.which(payload.agent)
            if cli_bin:
                command = f'"{cli_bin}"'
                if payload.model and payload.agent in ("codex", "claude", "gemini"):
                    command += f" --model {payload.model}"
            else:
                command = None
                if not payload.initial_prompt:
                    payload.initial_prompt = f"Write-Host '未在本机 PATH 找到 {payload.agent} CLI，已回落到本机交互终端。'"

        session = pty_manager.start_session(
            ws_id=ws_id,
            cwd=cwd,
            command=command,
            cols=payload.cols,
            rows=payload.rows,
            initial_input=payload.initial_prompt,
            force_restart=payload.force_restart
        )
        return session.snapshot()

    @router.get("/pty/{ws_id}/status")
    def get_pty_status(ws_id: str):
        session = pty_manager.get_session(ws_id)
        if not session:
            raise HTTPException(404, "PTY 会话不存在")
        snap = session.snapshot()
        snap["buffer"] = session.buffer[-8192:]
        return snap

    @router.post("/pty/{ws_id}/input")
    def post_pty_input(ws_id: str, payload: InputRequest):
        session = pty_manager.get_session(ws_id)
        if not session:
            raise HTTPException(404, "PTY 会话不存在")
        session.write(payload.data)
        return {"status": "ok"}

    @router.post("/pty/{ws_id}/resize")
    def post_pty_resize(ws_id: str, payload: ResizeRequest):
        session = pty_manager.get_session(ws_id)
        if not session:
            raise HTTPException(404, "PTY 会话不存在")
        session.resize(payload.cols, payload.rows)
        return {"status": "ok"}

    @router.post("/pty/{ws_id}/interrupt")
    def post_pty_interrupt(ws_id: str):
        session = pty_manager.get_session(ws_id)
        if not session:
            raise HTTPException(404, "PTY 会话不存在")
        session.interrupt()
        return {"status": "ok"}

    @router.delete("/pty/{ws_id}")
    def delete_pty_session(ws_id: str):
        pty_manager.close_session(ws_id)
        return {"status": "ok"}

    @app.websocket("/api/workbench/ws/pty/{ws_id}")
    async def pty_websocket(websocket: WebSocket, ws_id: str):
        host_header = websocket.headers.get("host", "")
        origin = websocket.headers.get("origin", "")
        token_query = websocket.query_params.get("token", "")

        if not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d{1,5})?", host_header):
            await websocket.close(code=4403)
            return
        if origin and origin != f"http://{host_header}":
            await websocket.close(code=4403)
            return
        if not token or not secrets.compare_digest(token_query, token):
            await websocket.close(code=4403)
            return

        session = pty_manager.get_session(ws_id)
        if not session:
            await websocket.close(code=4404)
            return

        await websocket.accept()
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        session.subscribe(q, loop)

        try:
            await websocket.send_json({
                "type": "replay",
                "data": session.buffer,
                "state": session.snapshot()
            })

            async def send_worker():
                while True:
                    msg = await q.get()
                    await websocket.send_json(msg)

            send_task = asyncio.create_task(send_worker())

            while True:
                data = await websocket.receive_json()
                m_type = data.get("type")
                if m_type == "input":
                    session.write(data.get("data", ""))
                elif m_type == "resize":
                    session.resize(int(data.get("cols", 100)), int(data.get("rows", 30)))
                elif m_type == "interrupt":
                    session.interrupt()
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            session.unsubscribe(q)
            try:
                send_task.cancel()
            except Exception:
                pass
