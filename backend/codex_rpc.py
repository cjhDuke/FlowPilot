"""Codex App Server stdio clients.

``Session`` is the deliberately isolated analysis client. ``MainAgentSession`` is a
separate structured client for FlowPilot main-agent threads, where dynamic tool
calls are expected and every access mode is checked explicitly.
"""
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
from threading import Lock, Thread, Timer
from time import monotonic
from contextlib import contextmanager

from agents import AnalysisReport

DISABLED = """shell_tool unified_exec apps plugins hooks multi_agent multi_agent_v2
memories in_app_browser code_mode_host sleep_tool shell_snapshot incremental_tools
incremental_tools_legacy""".split()

MAIN_AGENT_DISABLED = """multi_agent multi_agent_v2 in_app_browser apps plugins hooks
memories sleep_tool incremental_tools incremental_tools_legacy
""".split()


class ProtocolError(RuntimeError):
    pass


DEFERRED_SERVER_REQUEST = object()


def check_thread(result, *, expected_provider="fixture", codex_home=None):
    thread = result.get("thread", {})
    policy = result.get("sandbox", {})
    if (thread.get("environments") != []
            or result.get("runtimeWorkspaceRoots") != []
            or result.get("approvalPolicy") != "never"
            or policy.get("type") != "readOnly"
            or policy.get("networkAccess") is not False
            or result.get("modelProvider") != expected_provider
            or not thread.get("id")):
        raise ProtocolError("会话隔离条件不符合要求")
    
    instruction_sources = result.get("instructionSources", [])
    if expected_provider == "fixture":
        if instruction_sources != []:
            raise ProtocolError("会话隔离条件不符合要求")
    elif expected_provider == "openai":
        if instruction_sources:
            if not codex_home:
                raise ProtocolError("会话隔离条件不符合要求")
            home_path = Path(codex_home).resolve()
            for p in instruction_sources:
                try:
                    resolved_p = Path(p).resolve()
                    if not resolved_p.is_relative_to(home_path):
                        raise ProtocolError("会话隔离条件不符合要求")
                except Exception:
                    raise ProtocolError("会话隔离条件不符合要求")
    return thread["id"]


class Session:
    def __init__(self, process):
        self.process = process
        self.number = 0

    def send(self, message):
        self.process.stdin.write(json.dumps(message, allow_nan=False).encode() + b"\n")
        self.process.stdin.flush()

    def next_message(self):
        raw = self.process.stdout.readline(1024 * 1024)
        if not raw.endswith(b"\n"):
            raise ProtocolError("会话中断或事件超限")
        event = json.loads(raw)
        if not isinstance(event, dict) or ("method" in event and "id" in event):
            # No server-initiated approval, authentication or dynamic tool calls.
            raise ProtocolError("拒绝未授权的服务端请求")
        return event

    def rpc(self, method, params):
        self.number += 1
        self.send(dict(method=method, params=params, id=self.number))
        while True:
            event = self.next_message()
            if "method" in event:
                if event["method"] in {"error", "turn/completed"}:
                    raise ProtocolError("请求完成前会话异常结束")
                continue
            if event.get("id") != self.number or "result" not in event:
                raise ProtocolError("App Server 请求失败或响应不匹配")
            return event["result"]

    def start(self, cwd, *, model_provider="fixture", codex_home=None):
        init_res = self.rpc("initialize", dict(clientInfo=dict(name="flowpilot", version="1.2.0"),
                                              capabilities=dict(experimentalApi=True)))
        self.send({"method": "initialized"})
        
        thread_params = dict(
            environments=[], runtimeWorkspaceRoots=[], selectedCapabilityRoots=[], dynamicTools=[],
            baseInstructions="Analyze only provided text. Do not invoke any tools. Return valid JSON matching the output schema.",
            developerInstructions="",
            ephemeral=True, sandbox="read-only", approvalPolicy="never", cwd=cwd
        )
        if model_provider == "fixture":
            thread_params["modelProvider"] = "fixture"
            
        res = self.rpc("thread/start", thread_params)
        resolved_codex_home = codex_home or init_res.get("codexHome")
        return check_thread(res, expected_provider=model_provider, codex_home=resolved_codex_home)

    def analyze(self, thread, prompt):
        response = self.rpc("turn/start", dict(
            threadId=thread, environments=[], input=[dict(type="text", text=prompt)],
            outputSchema=AnalysisReport.model_json_schema()))
        turn = response["turn"]["id"]
        answer = None
        while True:
            event = self.next_message()
            kind = event.get("method")
            args = event.get("params", {})
            if kind == "error" or args.get("threadId", thread) != thread or args.get("turnId", turn) != turn:
                raise ProtocolError("会话事件归属异常")
            if kind in {"item/started", "item/completed"}:
                item = args["item"]
                if item["type"] not in {"userMessage", "agentMessage", "reasoning"}:
                    raise ProtocolError("拒绝非文本操作")
                if kind == "item/completed" and item["type"] == "agentMessage":
                    if answer is not None or args.get("turnId") != turn or args.get("threadId") != thread:
                        raise ProtocolError("报告重复或归属不明")
                    answer = item["text"]
            if kind == "turn/completed":
                final = args["turn"]
                if (args.get("threadId") != thread or final["id"] != turn
                        or final["status"] != "completed" or not answer):
                    raise ProtocolError("未收到完整报告")
                return answer


@contextmanager
def subscription_session(binary, *, timeout=120):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        work = Path(td) / "work"
        work.mkdir()
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "TEMP", "TMP", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "CODEX_HOME", "HOMEDRIVE", "HOMEPATH"}
               and k.upper() not in {"OPENAI_API_KEY", "CODEX_API_KEY"}}
        args = [binary, "app-server", "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0", "-c", "mcp_servers={}"]
        for name in DISABLED:
            args.extend(["--disable", name])
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              cwd=work, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            timer = Timer(timeout, proc.kill)
            timer.start()
            try:
                session = Session(proc)
                yield session, session.start(str(work), model_provider="openai")
            finally:
                timer.cancel()
                try:
                    proc.stdin.close()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


@contextmanager
def offline_session(binary, port, *, timeout=20):
    # Fixed loopback provider, with no credential/config inheritance or fallback.
    with tempfile.TemporaryDirectory() as td:
        home = Path(td) / "home"
        work = Path(td) / "work"
        home.mkdir()
        work.mkdir()
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "TEMP", "TMP"}}
        env.update(CODEX_HOME=str(home), USERPROFILE=str(home), HOME=str(home))
        args = [binary, "app-server", "-c", 'model_provider="fixture"', "-c",
                'model_providers.fixture={name="fixture",base_url="http://127.0.0.1:%d/v1",wire_api="responses"}'
                % port, "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0"]
        for name in DISABLED:
            args.extend(["--disable", name])
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              cwd=work, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            timer = Timer(timeout, proc.kill)
            timer.start()
            try:
                session = Session(proc)
                yield session, session.start(str(work))
            finally:
                timer.cancel()
                proc.stdin.close()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def check_main_agent_thread(result, *, mode, cwd, allow_ephemeral=False):
    """Validate the workspace and sandbox of a persistent main-agent thread."""
    if mode not in ("readonly", "code", "full"):
        raise ProtocolError("主 Agent 权限模式无效")
    thread = result.get("thread") if isinstance(result, dict) else None
    if not isinstance(thread, dict) or not thread.get("id"):
        raise ProtocolError("主 Agent 外部会话未持久化或缺少 session_id")
    if thread.get("ephemeral") is True and not allow_ephemeral:
        raise ProtocolError("主 Agent 外部会话未持久化或缺少 session_id")
    expected_cwd = Path(cwd).resolve()
    actual_cwd = result.get("cwd") or thread.get("cwd")
    try:
        resolved_cwd = Path(actual_cwd).resolve()
    except (TypeError, OSError):
        raise ProtocolError("主 Agent 外部会话缺少工作目录") from None
    if resolved_cwd != expected_cwd:
        raise ProtocolError("主 Agent 外部会话未绑定到当前 Worktree")
    if result.get("approvalPolicy") != "never":
        raise ProtocolError("主 Agent 外部会话必须关闭交互审批")
    roots = result.get("runtimeWorkspaceRoots") or []
    for root in roots:
        try:
            if Path(root).resolve() != expected_cwd:
                raise ProtocolError("主 Agent 外部会话包含当前 Worktree 以外的工作区根目录")
        except OSError:
            raise ProtocolError("主 Agent 外部会话工作区路径无效") from None
    sandbox = result.get("sandbox") or {}
    sandbox_type = sandbox.get("type")
    if mode == "readonly":
        if sandbox_type != "readOnly" or sandbox.get("networkAccess") is not False:
            raise ProtocolError("只读主 Agent 的沙箱条件不符合要求")
    elif mode == "code":
        if sandbox_type != "workspaceWrite":
            raise ProtocolError("可写主 Agent 的沙箱条件不符合要求")
        writable = sandbox.get("writableRoots") or []
        if writable:
            try:
                if not any(Path(root).resolve() == expected_cwd for root in writable):
                    raise ProtocolError("可写主 Agent 的 Worktree 未获得写入范围")
            except OSError:
                raise ProtocolError("可写主 Agent 的写入范围无效") from None
    elif sandbox_type != "dangerFullAccess":
        raise ProtocolError("完全访问主 Agent 的沙箱条件不符合要求")
    return thread["id"]


class MainAgentSession:
    """Queued JSON-RPC transport for a structured main-agent app-server process.

    Unlike ``Session`` this class permits server requests, but only forwards
    them to an explicit callback. The callback is responsible for rejecting
    anything other than the server-bound dynamic tools.
    """

    def __init__(
        self,
        process,
        *,
        on_server_request=None,
        on_notification=None,
        max_line_bytes: int = 8 * 1024 * 1024,
    ):
        self.process = process
        self.number = 0
        self._send_lock = Lock()
        self._events: queue.Queue = queue.Queue()
        self._ignored_responses: set[int] = set()
        self._on_server_request = on_server_request
        self._on_notification = on_notification
        self._max_line_bytes = max_line_bytes
        self._reader = Thread(
            target=self._read_loop,
            daemon=True,
            name="flowpilot-codex-main-reader",
        )
        self._reader.start()

    def _read_loop(self):
        try:
            while True:
                raw = self.process.stdout.readline(self._max_line_bytes)
                if not raw:
                    self._events.put(("eof", None))
                    return
                if len(raw) >= self._max_line_bytes or not raw.endswith(b"\n"):
                    raise ProtocolError("App Server 事件超过限制或缺少换行")
                event = json.loads(raw)
                if not isinstance(event, dict):
                    raise ProtocolError("App Server 返回了非对象事件")
                self._events.put(("message", event))
        except Exception as exc:
            self._events.put(("error", exc))

    def send(self, message):
        with self._send_lock:
            self.process.stdin.write(
                json.dumps(message, allow_nan=False).encode("utf-8") + b"\n"
            )
            self.process.stdin.flush()

    def notify(self, method, params=None):
        message = {"method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def _receive(self, timeout):
        try:
            kind, payload = self._events.get(timeout=max(0.0, timeout))
        except queue.Empty:
            raise TimeoutError("等待 App Server 事件超时") from None
        if kind == "error":
            if isinstance(payload, ProtocolError):
                raise payload
            raise ProtocolError(str(payload))
        if kind == "eof":
            raise ProtocolError("App Server 会话已结束")
        return payload

    @staticmethod
    def _rpc_error(event):
        error = event.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or "未知协议错误")
        return str(error or "未知协议错误")

    def _send_error(self, request_id, code, message):
        self.send({
            "id": request_id,
            "error": {"code": code, "message": str(message)[:1000]},
        })

    def handle_server_request(self, event):
        request_id = event.get("id")
        if not isinstance(request_id, (int, str)) or not self._on_server_request:
            self._send_error(request_id, -32601, "拒绝未授权的服务端请求")
            raise ProtocolError("拒绝未授权的服务端请求")
        try:
            response = self._on_server_request(event)
        except ProtocolError as exc:
            self._send_error(request_id, -32601, str(exc))
            raise
        except Exception as exc:
            self._send_error(request_id, -32603, str(exc))
            raise ProtocolError("处理服务端请求失败") from exc
        if response is DEFERRED_SERVER_REQUEST:
            return None
        if not isinstance(response, dict):
            self._send_error(request_id, -32603, "服务端请求响应格式无效")
            raise ProtocolError("服务端请求响应格式无效")
        self.send({"id": request_id, "result": response})
        return response

    def respond_server_request(self, request_id, result):
        if not isinstance(result, dict):
            raise ProtocolError("服务端请求响应格式无效")
        self.send({"id": request_id, "result": result})
        return result

    def rpc(self, method, params, *, timeout=120):
        self.number += 1
        request_id = self.number
        self.send({"method": method, "params": params, "id": request_id})
        deadline = monotonic() + max(0.1, timeout)
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{method} 响应超时")
            event = self._receive(remaining)
            if "method" in event:
                if "id" in event:
                    self.handle_server_request(event)
                elif self._on_notification:
                    self._on_notification(event)
                continue
            response_id = event.get("id")
            if response_id in self._ignored_responses:
                self._ignored_responses.discard(response_id)
                continue
            if response_id != request_id:
                raise ProtocolError("App Server 响应与请求不匹配")
            if "error" in event:
                raise ProtocolError(f"{method} 失败：{self._rpc_error(event)}")
            if "result" not in event:
                raise ProtocolError(f"{method} 缺少 result")
            return event["result"]

    def request_async(self, method, params):
        self.number += 1
        request_id = self.number
        self._ignored_responses.add(request_id)
        self.send({"method": method, "params": params, "id": request_id})
        return request_id

    def read_event(self, *, timeout=0.5):
        return self._receive(timeout)

    def ignore_response(self, request_id):
        if isinstance(request_id, int):
            self._ignored_responses.add(request_id)
