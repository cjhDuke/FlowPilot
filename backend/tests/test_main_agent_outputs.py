import json
import sqlite3
from contextlib import contextmanager

import main_agent_outputs
import main_agents
from test_main_agents import WORKBENCH, service


def _database(tmp_path):
    path = tmp_path / "outputs.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        main_agents.init_tables(conn)

    @contextmanager
    def connect():
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    return connect


def _read_all(connect, agent_id, output_id):
    parts = []
    offset = 0
    with connect() as conn:
        while True:
            page = main_agent_outputs.read_output(
                conn, agent_id, output_id, offset=offset, limit=777,
            )
            assert page is not None
            parts.append(page["text"])
            offset = page["next_offset"]
            if not page["has_more"]:
                break
    return "".join(parts)


def test_tool_output_is_stored_separately_and_read_in_pages(tmp_path):
    connect = _database(tmp_path)
    full_output = "pytest started\n" + ("x" * 5000) + "\nFAILED test_case"
    with connect() as conn:
        message_id = main_agents._insert_message(
            conn,
            "agent-1",
            "tool",
            full_output,
            {
                "event": "command_result",
                "command": "pytest -q",
                "exit_code": 1,
                "status": "failed",
            },
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM wb_main_agent_message WHERE id=?", (message_id,),
        ).fetchone()
        metadata = json.loads(row["metadata"])
        assert len(row["content"]) < 1000
        assert "x" * 1000 not in row["content"]
        assert metadata["has_raw_output"] is True
        assert metadata["output"]["has_raw"] is True
        assert metadata["output"]["stored"] is True
        assert metadata["output"]["agent_id"] == "agent-1"
        assert metadata["output"]["kind"] == "test_log"
        stored = conn.execute(
            "SELECT * FROM wb_main_agent_output WHERE id=?",
            (metadata["output_id"],),
        ).fetchone()
        assert stored["source"] == "message"
        assert stored["chars"] == len(full_output)
        assert "x" * 1000 not in metadata["result"] if "result" in metadata else True

        messages = main_agents._messages(conn, "agent-1")
        assert messages[0]["has_raw_output"] is True
        assert messages[0]["output_id"] == metadata["output_id"]
        assert len(messages[0]["content"]) < 1000

    assert _read_all(connect, "agent-1", metadata["output"]["id"]) == full_output


def test_harness_event_data_is_summarized_and_full_payload_is_on_demand(tmp_path):
    connect = _database(tmp_path)
    stdout = "stdout-head\n" + ("o" * 5000) + "\nstdout-tail"
    stderr = "stderr-head\n" + ("e" * 5000) + "\nstderr-tail"
    event = {
        "id": "event-large",
        "agent_id": "agent-1",
        "turn_message_id": "turn-1",
        "kind": "tool_result",
        "actor": "main_agent",
        "title": "tool finished",
        "detail": "ok=False",
        "data": {
            "name": "run_command",
            "result": {"ok": False, "stdout": stdout, "stderr": stderr, "exit_code": 1},
        },
        "created": "2026-12-24T00:00:00+00:00",
    }
    main_agents._record_harness_event(connect, event)
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM wb_main_agent_event WHERE id=?", ("event-large",),
        ).fetchone()
        data = json.loads(row["data"])
        serialized = json.dumps(data, ensure_ascii=False)
        assert data["has_raw_output"] is True
        assert data["output"]["stored"] is True
        assert data["output"]["agent_id"] == "agent-1"
        assert data["result"]["ok"] is False
        assert data["result"]["exit_code"] == 1
        assert len(serialized) < 5000
        assert "o" * 1000 not in serialized
        assert "e" * 1000 not in serialized
        output_id = data["output_id"]

    raw = _read_all(connect, "agent-1", output_id)
    assert stdout in raw
    assert stderr in raw
    assert '"exit_code": 1' in raw


def test_long_subagent_text_result_keeps_full_output_for_lazy_reading(tmp_path):
    connect = _database(tmp_path)
    full_text = "子 Agent 结论开头\n" + ("内" * 2400) + "\n子 Agent 结论结尾"
    main_agents._record_harness_event(connect, {
        "id": "subtask-result-test",
        "agent_id": "agent-1",
        "task_id": "task-1",
        "turn_message_id": "turn-1",
        "actor": "sub_agent",
        "kind": "text",
        "title": "子任务结果",
        "detail": full_text,
        "data": {"event": "subtask_result"},
    })
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM wb_main_agent_event WHERE id=?",
            ("subtask-result-test",),
        ).fetchone()
        data = json.loads(row["data"])
        assert len(row["detail"]) < 1000
        assert data["has_raw_output"] is True
        assert data["output"]["stored"] is True
        output_id = data["output_id"]

    raw = _read_all(connect, "agent-1", output_id)
    assert raw.startswith(full_text)
    assert '"event": "subtask_result"' in raw


def test_cli_event_command_output_is_restored_once_from_data_output(tmp_path):
    connect = _database(tmp_path)
    output = "command-head\n" + ("c" * 5000) + "\ncommand-tail"
    event = {
        "id": "event-command",
        "agent_id": "agent-1",
        "kind": "command",
        "actor": "main_agent",
        "title": "命令结束",
        "detail": "pytest -q\n退出码 1",
        "data": {
            "command": "pytest -q",
            "exit_code": 1,
            "status": "failed",
            "output": output,
        },
    }
    main_agents._record_harness_event(connect, event)
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM wb_main_agent_event WHERE id=?",
            ("event-command",),
        ).fetchone()
        data = json.loads(row["data"])
        assert "c" * 1000 not in json.dumps(data, ensure_ascii=False)
        output_id = data["output_id"]
        assert data["output"]["kind"] == "test_log"
        assert data["exit_code"] == 1
        assert data["output"]["id"] == output_id

    raw = _read_all(connect, "agent-1", output_id)
    assert raw.count(output) == 1
    assert raw.startswith("pytest -q\n退出码 1")
    assert '"exit_code": 1' in raw


def test_legacy_records_are_summarized_without_mutating_the_source():
    full_output = "old-output\n" + ("z" * 4000) + "\nold-tail"
    item = {
        "id": "legacy-message",
        "agent_id": "agent-legacy",
        "role": "tool",
        "content": full_output,
        "metadata": {"event": "command_result", "command": "pytest -q"},
    }
    summary = main_agent_outputs.summarize(item)
    assert item["content"] == full_output
    assert len(summary["content"]) < 1000
    assert summary["output"]["source"] == "message"
    assert summary["output"]["stored"] is False
    assert summary["output"]["agent_id"] == "agent-legacy"
    assert summary["metadata"]["output_id"] == "legacy-message"


def test_legacy_route_reads_original_message_without_full_detail_payload(tmp_path):
    client, _ = service(tmp_path)
    full_output = "legacy-route\n" + ("r" * 5000) + "\nlegacy-end"
    with client.app.state.connect() as conn:
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id,requirement_id,requirement_title,repo_root,branch,worktree_path,
                base_commit,context_json,created,updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "agent-legacy", "req-legacy", "legacy", str(tmp_path), "main",
                str(tmp_path / "worktree"), "base", "{}", "", "",
            ),
        )
        conn.execute(
            """
            INSERT INTO wb_main_agent_message(id,agent_id,role,content,metadata,created)
            VALUES(?,?,?,?,?,?)
            """,
            (
                "message-legacy", "agent-legacy", "tool", full_output,
                json.dumps({"event": "command_result", "command": "pytest"}),
                "2026-12-24T00:00:00+00:00",
            ),
        )
        conn.commit()

    detail = client.get(WORKBENCH + "/main-agents/agent-legacy")
    assert detail.status_code == 200
    message = detail.json()["messages"][0]
    assert len(message["content"]) < 1000
    assert message["output"]["source"] == "message"
    assert message["output"]["has_raw"] is True
    assert message["output"]["agent_id"] == "agent-legacy"

    response = client.get(
        WORKBENCH + "/main-agents/agent-legacy/outputs/message-legacy",
        params={"offset": 0, "limit": 777},
    )
    assert response.status_code == 200
    page = response.json()
    assert page["text"].startswith("legacy-route\n")
    assert page["has_more"] is True
    assert page["next_offset"] == len(page["text"])

    raw = page["text"]
    offset = page["next_offset"]
    while page["has_more"]:
        page = client.get(
            WORKBENCH + "/main-agents/agent-legacy/outputs/message-legacy",
            params={"offset": offset, "limit": 777},
        ).json()
        raw += page["text"]
        offset = page["next_offset"]
    assert full_output in raw


def test_cleanup_removes_output_files_and_orphan_rows(tmp_path):
    connect = _database(tmp_path)
    base_dir = tmp_path / "attachment-store"
    with connect() as conn:
        reference = main_agent_outputs.store_output(
            conn,
            "agent-clean",
            "full-output",
            kind="tool_output",
            source="message",
            source_id="missing-message",
            base_dir=base_dir,
        )
        conn.commit()
        row = conn.execute(
            "SELECT storage_path FROM wb_main_agent_output WHERE id=?",
            (reference["id"],),
        ).fetchone()
        storage_path = row["storage_path"]
        assert storage_path.startswith(str(base_dir.resolve()))

        assert main_agent_outputs.cleanup_orphans(conn, base_dir=base_dir) == 1
        assert conn.execute("SELECT count(*) FROM wb_main_agent_output").fetchone()[0] == 0
        assert not (tmp_path / "attachment-store" / "agent-clean" / reference["id"]).exists()

        second = main_agent_outputs.store_output(
            conn,
            "agent-clean",
            "another-output",
            source="message",
            source_id="missing-message",
            base_dir=base_dir,
        )
        conn.commit()
        assert main_agent_outputs.cleanup_agent(
            conn, "agent-clean", base_dir=base_dir,
        ) == 1
        assert conn.execute(
            "SELECT count(*) FROM wb_main_agent_output WHERE id=?",
            (second["id"],),
        ).fetchone()[0] == 0
