"""Live App Server handshake using only synthetic data and a local, non-forwarding responder."""
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Lock, Thread

from agents import AnalysisReport
from codex_rpc import offline_session, ProtocolError
from request_audit import audit_request

_busy = Lock()


def isolate_text(request, expected):
    """Extract a single exact final user message. Never copy CLI metadata or tools."""
    items = request.get("input") if isinstance(request, dict) else None
    if not isinstance(items, list) or not items or not expected:
        raise ProtocolError("缺少待核对的正文")
    content = [{"type": "input_text", "text": expected}]
    for item in items[:-1]:
        if not isinstance(item, dict) or (item.get("role"), item.get("type")) not in {
            ("developer", "additional_tools"), ("developer", "message"), ("user", "message")
        } or item.get("content") == content:
            raise ProtocolError("请求中存在重复正文或未知操作")
    last = items[-1]
    if (not isinstance(last, dict) or last.get("type") != "message" or last.get("role") != "user"
            or set(last) - {"type", "id", "role", "content"} or last.get("content") != content):
        raise ProtocolError("末条用户消息与确认正文不符")
    return {"input": last["content"][0]["text"], "tools": []}


def local_responder(payload, sample, answer):
    audit = audit_request(payload, sample)
    if not audit["matched"] or audit["tools"] or audit["extra"]:
        raise ProtocolError("模拟服务拒绝未隔离请求")
    return audit, answer_events(answer)


def answer_events(text):
    item = dict(type="message", id="msg_fixture", role="assistant",
                content=[dict(type="output_text", text=text)])
    yield dict(type="response.created", response=dict(id="resp_fixture", status="in_progress"))
    yield dict(type="response.output_item.added", output_index=0, item={**item, "content": []})
    yield dict(type="response.output_text.delta", item_id=item["id"], output_index=0,
               content_index=0, delta=text)
    yield dict(type="response.output_item.done", output_index=0, item=item)
    yield dict(type="response.completed", response=dict(id="resp_fixture", status="completed", output=[item]))


class LocalRequest(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass

    def do_POST(self):
        size = self.headers.get("Content-Length", "")
        if (self.path != "/v1/responses" or self.server.audit is not None
                or not size.isdigit() or len(size) > 7 or not 0 < int(size) <= 2_000_000):
            return self.send_error(400)
        try:
            request = json.loads(self.rfile.read(int(size)))
        except (ValueError, RecursionError):
            return self.send_error(400)
        try:
            isolated = isolate_text(request, self.server.sample)
            self.server.audit = audit_request(request, self.server.sample)
            events = self.respond(isolated)
        except ProtocolError:
            return self.send_error(400)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in events:
            self.wfile.write(("event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n").encode())


class Fixture(LocalRequest):
    def respond(self, isolated):
        self.server.isolated, events = local_responder(isolated, self.server.sample, self.server.answer)
        return events


def check(binary):
    if not binary or not _busy.acquire(blocking=False):
        raise ProtocolError("工具不可用或检测正在运行")
    try:
        with HTTPServer(("127.0.0.1", 0), Fixture) as server:
            server.audit = None
            server.sample = "synthetic_fixture_" + secrets.token_hex(16)
            server.answer = json.dumps(dict(summary="Synthetic", plan=["review"], checks=["read"],
                                            references=[dict(path="fixture.txt", line=1, reason="test")],
                                            unknowns=[]))
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with offline_session(binary, server.server_port) as (session, thread):
                    raw = session.analyze(thread, server.sample)
                    AnalysisReport.checked(raw, {"fixture.txt": server.sample})
                    if raw != server.answer or not server.audit:
                        raise ProtocolError("无法核对合成报告")
                    return dict(transport="app-server", environment_empty=True, report_valid=True,
                                audit=server.audit, isolated=server.isolated, ready=False)
            finally:
                server.shutdown()
                worker.join()
    finally:
        _busy.release()
