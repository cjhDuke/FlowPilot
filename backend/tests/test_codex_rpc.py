import io
import json
from types import SimpleNamespace

import pytest

from codex_rpc import Session, ProtocolError, check_thread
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


@pytest.mark.parametrize("items", [
    [], [message("prefix sample")], [message("sample"), message("sample")],
    [message("sample"), message("changed")], [dict(type="function_call"), message("sample")],
    [{**message("sample"), "tools": []}], [{**message("sample"), "role": "developer"}],
])
def test_isolation_rejects_ambiguous_or_changed_messages(items):
    with pytest.raises(ProtocolError):
        isolate_text({"input": items}, "sample")
