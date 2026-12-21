import io
import json
from types import SimpleNamespace

import pytest

from codex_rpc import (
    MainAgentSession,
    ProtocolError,
    Session,
    check_main_agent_thread,
    check_thread,
)
from codex_diagnostic import isolate_text, local_responder


def session(*events):
    return Session(SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(
        b"".join(json.dumps(event).encode() + b"\n" for event in events))))


def thread():
    return dict(thread=dict(id="local", environments=[]), instructionSources=[],
                runtimeWorkspaceRoots=[], sandbox=dict(type="readOnly", networkAccess=False),
                approvalPolicy="never", modelProvider="fixture")


@pytest.mark.parametrize("change", [
    {"instructionSources": ["AGENTS.md"]}, {"runtimeWorkspaceRoots": ["/"]},
    {"thread": {"id": "local", "environments": None}},
    {"sandbox": {"type": "readOnly", "networkAccess": True}},
    {"approvalPolicy": "on-request"}, {"modelProvider": "other"},
])
def test_reject_nonempty_context_before_turn(change):
    with pytest.raises(ProtocolError):
        check_thread({**thread(), **change})


def test_request_never_enables_dynamic_tools():
    s = session({"id": 1, "result": {}}, {"id": 2, "result": thread()})
    assert s.start("/empty") == "local"
    params = json.loads(s.process.stdin.getvalue().splitlines()[-1])["params"]
    assert params["ephemeral"] and params["dynamicTools"] == params["environments"] == []
    assert params["sandbox"] == "read-only"


START = {"id": 1, "result": {"turn": {"id": "t"}}}
MESSAGE = dict(method="item/completed", params=dict(threadId="local", turnId="t",
                                                    item=dict(type="agentMessage", text="reply")))
END = dict(method="turn/completed", params=dict(threadId="local", turn=dict(id="t", status="completed")))


def test_output_schema_and_response_correlation():
    s = session(START, MESSAGE, END)
    assert s.analyze("local", "sample") == "reply"
    params = json.loads(s.process.stdin.getvalue())["params"]
    assert params["environments"] == []
    assert "references" in params["outputSchema"]["required"]


@pytest.mark.parametrize("events", [
    [START, {"method": "item/tool/call", "id": 2, "params": {}}],
    [START, dict(method="item/started", params=dict(item=dict(type="commandExecution")))],
    [START, {**MESSAGE, "params": {**MESSAGE["params"], "threadId": "other"}}],
    [START, {**MESSAGE, "params": {**MESSAGE["params"], "turnId": "other"}}],
    [START, MESSAGE, MESSAGE, END], [START, END], [START, MESSAGE], [{"id": 55, "result": {}}],
])
def test_reject_untrusted_or_incomplete_session(events):
    with pytest.raises(ProtocolError):
        session(*events).analyze("local", "sample")


def message(text):
    return dict(role="user", type="message", content=[dict(type="input_text", text=text)])


def test_only_exact_text_reaches_local_responder():
    raw = dict(input=[dict(role="developer", type="additional_tools", tools=[{"name": "exec"}]),
                      message("environment"), message("sample")],
               client_metadata={"path": "private"}, instructions="private", tools=[{"name": "wait"}])
    clean = isolate_text(raw, "sample")
    assert clean == {"input": "sample", "tools": []}
    audit, _ = local_responder(clean, "sample", "answer")
    assert audit["matched"] and not audit["extra"] and not audit["tools"]
    with pytest.raises(ProtocolError):
        local_responder({"input": "sample", "tools": [{"name": "exec"}]}, "sample", "answer")


def test_check_thread_openai_provider(tmp_path):
    # Valid instructionSources within codex_home
    home = tmp_path / "home"
    home.mkdir()
    sub_file = home / "instructions.md"
    sub_file.write_text("ok")

    t = dict(thread=dict(id="local", environments=[]), instructionSources=[str(sub_file)],
             runtimeWorkspaceRoots=[], sandbox=dict(type="readOnly", networkAccess=False),
             approvalPolicy="never", modelProvider="openai")
    
    assert check_thread(t, expected_provider="openai", codex_home=str(home)) == "local"

    # Invalid instructionSources outside codex_home
    outside = tmp_path / "outside.md"
    outside.write_text("bad")
    t_outside = {**t, "instructionSources": [str(outside)]}
    with pytest.raises(ProtocolError):
        check_thread(t_outside, expected_provider="openai", codex_home=str(home))

    # Reject networkAccess=True or wrong sandbox/approval
    with pytest.raises(ProtocolError):
        check_thread({**t, "sandbox": dict(type="readOnly", networkAccess=True)}, expected_provider="openai", codex_home=str(home))
    with pytest.raises(ProtocolError):
        check_thread({**t, "sandbox": dict(type="full", networkAccess=False)}, expected_provider="openai", codex_home=str(home))
    with pytest.raises(ProtocolError):
        check_thread({**t, "approvalPolicy": "always"}, expected_provider="openai", codex_home=str(home))


def test_subscription_session_environment(monkeypatch):
    import codex_rpc
    import codex_adapter

    captured = {}

    class FakeProc:
        def __init__(self, args, **kwargs):
            captured["args"] = args
            captured["env"] = kwargs["env"]
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO(
                json.dumps({"id": 1, "result": {"codexHome": "/fake/home"}}).encode() + b"\n"
                + json.dumps({
                    "id": 2,
                    "result": dict(
                        thread=dict(id="sub-1", environments=[]),
                        instructionSources=[],
                        runtimeWorkspaceRoots=[],
                        sandbox=dict(type="readOnly", networkAccess=False),
                        approvalPolicy="never",
                        modelProvider="openai",
                    ),
                }).encode() + b"\n"
            )

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    monkeypatch.setenv("OPENAI_API_KEY", "secret_openai")
    monkeypatch.setenv("CODEX_API_KEY", "secret_codex")
    monkeypatch.setattr(codex_rpc.subprocess, "Popen", FakeProc)

    with codex_rpc.subscription_session("fake-codex", timeout=5) as (sess, tid):
        assert tid == "sub-1"
    assert "OPENAI_API_KEY" not in captured["env"]
    assert "CODEX_API_KEY" not in captured["env"]
    assert 'web_search="disabled"' in captured["args"]
    assert "mcp_servers={}" in captured["args"]

    monkeypatch.setattr(codex_adapter, "probe", lambda: dict(ready=False, reason="未登录"))
    with pytest.raises(RuntimeError, match="未登录"):
        codex_adapter.execute("hello")


def main_thread_result(
    *, mode="readonly", cwd="/work", ephemeral=False, **overrides,
):
    if mode == "readonly":
        sandbox = {"type": "readOnly", "networkAccess": False}
    elif mode == "full":
        sandbox = {"type": "dangerFullAccess"}
    else:
        sandbox = {
            "type": "workspaceWrite",
            "writableRoots": [cwd],
            "networkAccess": False,
            "excludeTmpdirEnvVar": True,
            "excludeSlashTmp": True,
        }
    return {
        "thread": {"id": "thread-main", "ephemeral": ephemeral, "cwd": cwd},
        "cwd": cwd,
        "runtimeWorkspaceRoots": [cwd],
        "approvalPolicy": "never",
        "sandbox": sandbox,
        **overrides,
    }


def test_main_agent_thread_check_enforces_bound_worktree_and_mode():
    assert check_main_agent_thread(
        main_thread_result(), mode="readonly", cwd="/work",
    ) == "thread-main"
    assert check_main_agent_thread(
        main_thread_result(mode="code"), mode="code", cwd="/work",
    ) == "thread-main"
    assert check_main_agent_thread(
        main_thread_result(mode="full"), mode="full", cwd="/work",
    ) == "thread-main"

    with pytest.raises(ProtocolError):
        check_main_agent_thread(
            main_thread_result(cwd="/other"), mode="readonly", cwd="/work",
        )
    with pytest.raises(ProtocolError):
        check_main_agent_thread(
            main_thread_result(mode="code"), mode="readonly", cwd="/work",
        )
    with pytest.raises(ProtocolError):
        check_main_agent_thread(
            main_thread_result(mode="code"), mode="full", cwd="/work",
        )
    with pytest.raises(ProtocolError):
        check_main_agent_thread(
            main_thread_result(approvalPolicy="on-request"),
            mode="readonly",
            cwd="/work",
        )


def test_main_agent_thread_check_allows_ephemeral_draft_threads_only_explicitly():
    result = main_thread_result(ephemeral=True)
    with pytest.raises(ProtocolError):
        check_main_agent_thread(result, mode="readonly", cwd="/work")
    assert check_main_agent_thread(
        result,
        mode="readonly",
        cwd="/work",
        allow_ephemeral=True,
    ) == "thread-main"


def test_main_agent_session_routes_only_explicit_dynamic_tool_requests():
    request = {
        "method": "item/tool/call",
        "id": 77,
        "params": {
            "threadId": "thread-main",
            "turnId": "turn-main",
            "callId": "call-1",
            "namespace": None,
            "tool": "delegate_task",
            "arguments": {"title": "test"},
        },
    }
    process = SimpleNamespace(
        stdin=io.BytesIO(),
        stdout=io.BytesIO(
            json.dumps(request).encode() + b"\n"
            + json.dumps({"id": 1, "result": {"turn": {"id": "turn-main"}}}).encode() + b"\n"
        ),
    )
    received = []
    session = MainAgentSession(
        process,
        on_server_request=lambda event: (
            received.append(event),
            {
                "contentItems": [{"type": "inputText", "text": "{\"ok\":true}"}],
                "success": True,
            },
        )[1],
    )
    assert session.rpc("turn/start", {"threadId": "thread-main"}) == {
        "turn": {"id": "turn-main"},
    }
    assert received[0]["params"]["tool"] == "delegate_task"
    sent = [json.loads(line) for line in process.stdin.getvalue().splitlines()]
    assert sent[-1] == {
        "id": 77,
        "result": {
            "contentItems": [{"type": "inputText", "text": "{\"ok\":true}"}],
            "success": True,
        },
    }


def test_main_agent_session_rejects_unregistered_server_requests():
    process = SimpleNamespace(
        stdin=io.BytesIO(),
        stdout=io.BytesIO(
            json.dumps({
                "method": "item/commandExecution/requestApproval",
                "id": 9,
                "params": {},
            }).encode() + b"\n"
            + json.dumps({"id": 1, "result": {}}).encode() + b"\n"
        ),
    )
    with pytest.raises(ProtocolError, match="拒绝未授权"):
        MainAgentSession(process).rpc("turn/start", {})
    sent = [json.loads(line) for line in process.stdin.getvalue().splitlines()]
    assert sent[-1]["id"] == 9
    assert sent[-1]["error"]["code"] == -32601

