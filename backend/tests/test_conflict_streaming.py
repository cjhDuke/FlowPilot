import json
import os
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

import check_runner
import conflict_agent as ca
from test_conflict_resolution import (
    _advance_base, _client, _repo, _requirement, requirement_lock_remote,
)


API = "/api/workbench/conflict-agents"


@pytest.fixture(scope="session", autouse=True)
def _leave_pytest_temps_removable(tmp_path_factory):
    yield
    if os.name == "nt":
        check_runner._make_tree_writable(tmp_path_factory.getbasetemp())


def test_stream_events_are_idempotent_sanitized_and_hide_thinking():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        ca._init(conn)
        events = [
            {
                "id": "visible",
                "kind": "text",
                "title": "模型消息",
                "detail": "使用 Bearer top-secret，token=raw-token",
                "data": {
                    "command": "curl -H 'Authorization: Bearer top-secret'",
                    "api_key": "hidden-key",
                    "accessToken": "hidden-access-token",
                    "secret": "hidden-secret",
                    "reasoning": "private-reasoning",
                    "reasoningContent": "private-camel-reasoning",
                    "headers": {
                        "Authorization": "Basic dXNlcjpwYXNz",
                    },
                    "blocks": [
                        {"type": "text", "text": "可展示内容"},
                        {"type": "thinking", "text": "private-nested-thinking"},
                    ],
                },
            },
            {
                "id": "thinking",
                "kind": "thinking",
                "title": "思考",
                "detail": "private-thinking",
            },
            {
                "id": "analysis",
                "kind": "text",
                "title": "分析",
                "detail": "private-analysis",
                "data": {"channel": "analysis"},
            },
            {
                "id": "camel-analysis",
                "kind": "text",
                "title": "分析",
                "detail": "private-camel-analysis",
                "data": {"itemType": "analysisDelta"},
            },
        ]
        ca._insert_events(conn, "s1", events)
        ca._insert_events(conn, "s1", events)

        rows = ca._events(conn, "s1")
        assert [row["id"] for row in rows] == ["visible"]
        stored = json.dumps(rows, ensure_ascii=False)
        assert "top-secret" not in stored
        assert "raw-token" not in stored
        assert "hidden-key" not in stored
        assert "hidden-access-token" not in stored
        assert "hidden-secret" not in stored
        assert "private-reasoning" not in stored
        assert "private-camel-reasoning" not in stored
        assert "private-nested-thinking" not in stored
        assert "dXNlcjpwYXNz" not in stored
        assert "private-thinking" not in stored
        assert "private-analysis" not in stored
        assert "private-camel-analysis" not in stored
        data = json.loads(rows[0]["data"])
        assert data["api_key"] == "[已隐藏]"
        assert data["accessToken"] == "[已隐藏]"
        assert data["secret"] == "[已隐藏]"
        assert "reasoning" not in data
        assert "reasoningContent" not in data
        assert data["headers"] == {"Authorization": "[已隐藏]"}
        assert data["blocks"] == [{"type": "text", "text": "可展示内容"}]


def test_live_turn_forwards_visible_events_in_order(monkeypatch):
    persisted = []
    state = {"persist_event": persisted.append}
    monkeypatch.setitem(ca._ACTIVE_RUNS, "stream-live", state)
    turn_events = []

    with ca._live_turn("stream-live", turn_events, "处理冲突") as capture:
        capture({"id": "text-1", "kind": "text", "detail": "第一段"})
        capture({
            "id": "command-1", "kind": "command", "detail": "pytest -q",
            "data": {"phase": "started", "item_id": "cmd-1"},
        })
        capture({"id": "progress-1", "kind": "progress", "title": "CLI 执行", "detail": "准备中"})
        capture({
            "id": "raw-1", "kind": "progress", "title": "CLI 输出",
            "detail": '{"type":"assistant"}', "data": {"raw_line": "{}"},
        })
        capture({"id": "thinking-1", "kind": "thinking", "detail": "私有思考"})
        capture({"id": "text-2", "kind": "text", "detail": "第二段"})

    assert [event["id"] for event in persisted] == [
        "text-1", "command-1", "progress-1", "text-2",
    ]
    data = [event["data"] for event in persisted]
    assert len({item["turn_id"] for item in data}) == 1
    assert [item["sequence"] for item in data] == sorted(
        item["sequence"] for item in data
    )
    assert all(item["source"] == "cli" for item in data)
    assert all(event["_captured_at"] for event in persisted)
    assert "live" not in state


def test_final_reply_links_only_visible_text_body():
    events = [
        {
            "id": "body-1", "kind": "text", "detail": "第一段",
            "_turn_id": "turn-1",
        },
        {
            "id": "body-2", "kind": "text", "detail": "第二段",
            "_turn_id": "turn-1",
        },
        {
            "id": "result", "kind": "result", "detail": "第一段\n\n第二段",
            "_turn_id": "turn-1",
        },
        {
            "id": "stderr", "kind": "text", "detail": "第一段\n\n第二段",
            "data": {"stream": "stderr"}, "_turn_id": "turn-1",
        },
        {
            "id": "raw", "kind": "text", "detail": "第一段\n\n第二段",
            "data": {"raw_line": "{}"}, "_turn_id": "turn-1",
        },
        {
            "id": "private", "kind": "text", "detail": "第一段\n\n第二段",
            "data": {"channel": "analysis"}, "_turn_id": "turn-1",
        },
    ]
    ids, turn_id = ca._final_reply_stream_links(events, "第一段\n\n第二段")
    assert ids == ["body-1", "body-2"]
    assert turn_id == "turn-1"


def test_conflict_agent_persists_stream_events_before_turn_finishes(
    tmp_path, monkeypatch, requirement_lock_remote,
):
    client = _client(tmp_path)
    client.put(API + "/config", json={"auto_test": False})
    root, worktree = _repo(tmp_path)
    _advance_base(root)
    requirement_id = _requirement(client, root, worktree)
    session_id = client.post(
        f"{API}/from-requirement/{requirement_id}"
    ).json()["session"]["id"]
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: kwargs["runner"]()

    snapshots = []

    def events_now():
        with client.app.state.connect() as conn:
            return ca._events(conn, session_id)

    def fake_harness(**kwargs):
        def emit(event):
            kwargs["on_event"](event)
            snapshots.append([row["id"] for row in events_now()])

        emit({
            "id": "stream-text-1", "kind": "text", "title": "模型消息",
            "detail": "第一段", "data": {"item_type": "assistant_message"},
        })
        emit({
            "id": "stream-command", "kind": "command", "title": "命令开始",
            "detail": "pytest -q", "data": {"phase": "started", "item_id": "cmd-1"},
        })
        emit({
            "id": "stream-text-2", "kind": "text", "title": "模型消息",
            "detail": "第二段", "data": {"item_type": "assistant_message"},
        })
        emit({
            "id": "stream-thought", "kind": "thinking", "title": "思考",
            "detail": "不应落库",
        })
        return SimpleNamespace(
            ok=True, text="第一段\n\n第二段", error="", status="completed",
        )

    monkeypatch.setattr(ca, "run_cli_harness", fake_harness)
    monkeypatch.setattr(
        ca.triage, "verify",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("stream captured")),
    )
    response = client.post(
        f"{API}/sessions/{session_id}/run", json={"cli_id": "codex"},
    )
    assert response.status_code == 202, response.text

    visible = {"stream-text-1", "stream-command", "stream-text-2"}
    assert [item for item in snapshots[0] if item in visible] == ["stream-text-1"]
    assert [item for item in snapshots[1] if item in visible] == [
        "stream-text-1", "stream-command",
    ]
    assert [item for item in snapshots[2] if item in visible] == [
        "stream-text-1", "stream-command", "stream-text-2",
    ]
    assert all("stream-thought" not in item for item in snapshots)

    payload = client.get(f"{API}/sessions/{session_id}").json()
    events = payload["events"]
    assert [event["id"] for event in events if event["id"] in visible] == [
        "stream-text-1", "stream-command", "stream-text-2",
    ]
    assert len({event["id"] for event in events}) == len(events)
    assert all(event["id"] != "stream-thought" for event in events)

    text_events = [
        event for event in events if event["id"] in ("stream-text-1", "stream-text-2")
    ]
    stream_data = [json.loads(event["data"]) for event in text_events]
    assert len({item["turn_id"] for item in stream_data}) == 1
    assert [item["sequence"] for item in stream_data] == sorted(
        item["sequence"] for item in stream_data
    )
    assert all(item["final_reply"] is True for item in stream_data)
    message = next(
        item for item in payload["messages"]
        if item["role"] == "assistant" and item["content"] == "第一段\n\n第二段"
    )
    metadata = json.loads(message["metadata"])
    assert metadata["stream_event_ids"] == ["stream-text-1", "stream-text-2"]
    assert metadata["stream_turn_id"] == stream_data[0]["turn_id"]
    assert all(
        item["assistant_message_id"] == message["id"] for item in stream_data
    )
