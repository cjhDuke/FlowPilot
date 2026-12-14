"""Run Codex against a single-use loopback provider. No CLI packet is forwarded."""
import secrets
from http.server import HTTPServer
from threading import Thread

from codex_diagnostic import LocalRequest, answer_events
from codex_rpc import ProtocolError, offline_session


class ApprovedRequest(LocalRequest):
    def respond(self, isolated):
        server = self.server
        if isolated != {"input": server.sample, "tools": []}:
            raise ProtocolError("未匹配本次预览")
        # LocalRequest has already consumed the one request slot. The callback
        # takes zero arguments and can only send the immutable approved preview.
        try:
            server.answer, server.usage = server.invoke()
        except Exception as exc:
            server.failure = exc
            raise ProtocolError("模型请求失败") from None
        return answer_events(server.answer)


def analyze(binary, prompt, invoke):
    if not binary:
        raise ProtocolError("找不到 Codex")
    with HTTPServer(("127.0.0.1", 0), ApprovedRequest) as server:
        server.sample = secrets.token_hex(24) + "\n" + prompt
        server.audit = server.answer = server.failure = None
        server.invoke = invoke
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with offline_session(binary, server.server_port, timeout=120) as (session, thread):
                raw = session.analyze(thread, server.sample)
                if not server.audit or raw != server.answer:
                    raise ProtocolError("Codex 返回内容与模型报告不一致")
                return raw, server.usage
        finally:
            server.shutdown()
            worker.join()
            if server.failure:
                raise server.failure
