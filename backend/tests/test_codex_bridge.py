from contextlib import contextmanager
import http.client
import json

import pytest

import codex_bridge


def test_loopback_accepts_only_exact_prompt_once(monkeypatch):
    calls = []

    def approved():
        calls.append("approved")
        return "approved report", {"total_tokens": 12}

    @contextmanager
    def session(binary, port, *, timeout):
        class Client:
            def analyze(self, thread, prompt):
                def post(text):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        packet = {"input": [
                            {"role": "developer", "type": "additional_tools", "tools": [{"name": "exec"}]},
                            {"role": "user", "type": "message", "content": [{"type": "input_text", "text": text}]}
                        ], "client_metadata": {"private": "never forward"}}
                        conn.request("POST", "/v1/responses", json.dumps(packet))
                        response = conn.getresponse()
                        return response.status, response.read()
                    finally:
                        conn.close()

                assert post("incorrect")[0] == 400 and not calls
                status, payload = post(prompt)
                assert status == 200 and b"approved report" in payload
                assert post(prompt)[0] == 400
                return "approved report"

        yield Client(), "local"

    monkeypatch.setattr(codex_bridge, "offline_session", session)
    assert codex_bridge.analyze("cli", "preview", approved) == ("approved report", {"total_tokens": 12})
    assert calls == ["approved"]


def test_missing_binary_cannot_forward():
    with pytest.raises(codex_bridge.ProtocolError):
        codex_bridge.analyze(None, "preview", lambda: pytest.fail("must not send"))
