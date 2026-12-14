"""Codex App Server stdio client. A thread has no environment, filesystem tools or approvals requested."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Timer
from contextlib import contextmanager

from agents import AnalysisReport

DISABLED = """shell_tool unified_exec apps plugins hooks multi_agent multi_agent_v2
memories in_app_browser code_mode_host sleep_tool shell_snapshot incremental_tools
incremental_tools_legacy incremental_tools_legacy_gcp""".split()


class ProtocolError(RuntimeError):
    pass


def check_thread(result):
    thread = result["thread"]
    policy = result["sandbox"]
    if (thread.get("environments") != [] or result.get("instructionSources") != []
            or result.get("runtimeWorkspaceRoots") != [] or result.get("approvalPolicy") != "never"
            or policy.get("type") != "readOnly" or policy.get("networkAccess") is not False
            or result.get("modelProvider") != "fixture" or not thread.get("id")):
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

    def start(self, cwd):
        self.rpc("initialize", dict(clientInfo=dict(name="flowpilot", version="1.2.0"),
                                    capabilities=dict(experimentalApi=True)))
        self.send({"method": "initialized"})
        return check_thread(self.rpc("thread/start", dict(
            environments=[], runtimeWorkspaceRoots=[], selectedCapabilityRoots=[], dynamicTools=[],
            baseInstructions="Analyze only provided text.", developerInstructions="",
            ephemeral=True, sandbox="read-only", approvalPolicy="never", cwd=cwd, modelProvider="fixture")))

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
