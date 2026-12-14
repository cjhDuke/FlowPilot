import json
import sqlite3

import pytest

import aliyun_adapter
import repositories
import change_agent


ROOT = r"C:\private\checkout\example"
HEAD = "a" * 40
PATH = "src/example.py"
SOURCE = "before = 1\nselected = old\nafter = 3\n"
SELECTED = "selected = old"


@pytest.fixture
def setup(monkeypatch):
    conn = sqlite3.connect(":memory:")
    caps = {"ready": True, "model": "test-model", "destination": "https://mock.invalid",
            "fingerprint": "fingerprint-1"}
    adapter_calls = []
    snapshots = []

    def snapshot(root, head, files):
        snapshots.append((root, head, files))
        return {PATH: SOURCE}

    def adapter_execute(conn, fingerprint, body):
        adapter_calls.append((fingerprint, body))
        return json.dumps({"replacement": "selected = new"}), {"total_tokens": 5}

    monkeypatch.setattr(aliyun_adapter, "probe", lambda conn: dict(caps))
    monkeypatch.setattr(aliyun_adapter, "execute", adapter_execute)
    monkeypatch.setattr(repositories, "snapshot", snapshot)
    task = {"root": ROOT, "head": HEAD, "goal": "replace selected assignment",
            "acceptance": "preserve other lines", "selection": {"path": PATH, "start": 2, "end": 2}}
    return conn, task, caps, adapter_calls, snapshots


def test_prepare_sends_only_selected_fragment_without_local_path_or_tools(setup):
    conn, task, _, _, snapshots = setup

    prepared = change_agent.prepare(conn, task)

    assert set(prepared) == {"model", "destination", "messages", "max_tokens", "fingerprint"}
    assert prepared["model"] == "test-model"
    assert prepared["destination"] == "https://mock.invalid"
    assert prepared["max_tokens"] == 1600
    assert snapshots == [(ROOT, HEAD, [PATH])]
    serialized = json.dumps(prepared["messages"], ensure_ascii=False)
    assert SELECTED in serialized
    assert "before = 1" not in serialized and "after = 3" not in serialized
    assert ROOT not in serialized
    assert PATH in serialized
    assert "private" not in serialized
    assert "tools" not in serialized.lower() and "tool_calls" not in serialized.lower()


def test_execute_returns_only_replacement_for_selected_lines(setup):
    conn, task, _, calls, _ = setup
    prepared = change_agent.prepare(conn, task)
    task["agent"] = prepared

    ops, usage = change_agent.execute(conn, task)

    assert calls[0][0] == "fingerprint-1"
    assert usage == {"total_tokens": 5}
    assert len(ops) == 1
    assert ops[0]["path"] == PATH
    assert ops[0]["kind"] == "modify"
    assert ops[0]["content"] == SOURCE.replace(SELECTED, "selected = new")


def test_execute_blocks_when_model_configuration_changes(setup, monkeypatch):
    conn, task, caps, calls, _ = setup
    task["agent"] = change_agent.prepare(conn, task)
    caps["fingerprint"] = "fingerprint-2"

    with pytest.raises(ValueError):
        change_agent.execute(conn, task)

    assert calls == []


@pytest.mark.parametrize("response", [
    {"replacement": "  \n"},
    {"replacement": SELECTED},
    {"replacement": "selected = new", "path": PATH},
])
def test_execute_rejects_blank_unchanged_or_extra_response_fields(setup, monkeypatch, response):
    conn, task, _, calls, _ = setup
    monkeypatch.setattr(aliyun_adapter, "execute",
                        lambda conn, fingerprint, body: (json.dumps(response), None))
    task["agent"] = change_agent.prepare(conn, task)

    with pytest.raises(ValueError):
        change_agent.execute(conn, task)

    assert len(calls) == 0


@pytest.mark.parametrize("selection", [
    {"path": PATH, "start": 0, "end": 1},
    {"path": PATH, "start": 1, "end": 5},
    {"path": PATH, "start": 3, "end": 2},
])
def test_prepare_rejects_selection_outside_valid_line_range(setup, selection):
    conn, task, _, _, _ = setup
    task["selection"] = selection

    with pytest.raises(ValueError):
        change_agent.prepare(conn, task)
