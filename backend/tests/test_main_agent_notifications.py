import base64
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

import desktop_notify
import main_agents
import git_tree
import key_store
from main import create_app

BASE = "http://127.0.0.1:8131"
WORKBENCH = "/api/workbench"


def git(root, *args):
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def repo_with_worktree(tmp_path, branch="requirement/test-branch"):
    root = tmp_path / "repo"
    worktree = tmp_path / "worktree"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "FlowPilot Test")
    git(root, "config", "user.email", "flowpilot@example.test")
    (root / "README.md").write_text("# test\n", encoding="utf-8")
    git(root, "add", "README.md")
    git(root, "commit", "-m", "initial")
    git(root, "worktree", "add", "-b", branch, str(worktree), "main")
    return root, worktree, branch


def service(tmp_path):
    database = tmp_path / "main-agents.sqlite3"
    client = TestClient(create_app(database), base_url=BASE)
    session = client.get(
        "/api/workbench/session",
        headers={"Origin": BASE},
    )
    assert session.status_code == 200
    client.headers.update({
        "Origin": BASE,
        "X-Workbench-Token": session.json()["token"],
    })
    return client, database


# ==========================================
# 1. desktop_notify module tests
# ==========================================

def test_desktop_notify_is_enabled(monkeypatch):
    # Pytest current test disables by default unless FLOWPILOT_DESKTOP_NOTIFY=1
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_desktop_notify_is_enabled (some test)")
    monkeypatch.delenv("FLOWPILOT_DESKTOP_NOTIFY", raising=False)
    assert desktop_notify.is_enabled() is False

    monkeypatch.setenv("FLOWPILOT_DESKTOP_NOTIFY", "1")
    assert desktop_notify.is_enabled() is True

    monkeypatch.setenv("FLOWPILOT_DESKTOP_NOTIFY", "0")
    assert desktop_notify.is_enabled() is False

    monkeypatch.delenv("FLOWPILOT_DESKTOP_NOTIFY", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    # On win32 without pytest current test, returns sys.platform == "win32"
    if sys.platform == "win32":
        assert desktop_notify.is_enabled() is True


def test_format_main_agent_notification():
    # 4 distinct final states
    statuses = [
        ("completed", "主 Agent 已完成", "info"),
        ("failed", "主 Agent 执行失败", "error"),
        ("timeout", "主 Agent 执行超时", "error"),
        ("cancelled", "主 Agent 已取消", "warning"),
    ]

    for st, expected_prefix, expected_level in statuses:
        title, body, level = desktop_notify.format_main_agent_notification(
            "测试需求标题 '中文与单引号'",
            st,
            summary="这是带有 markdown **加粗** 和 `代码` 的摘要信息。",
            deliverables=[{"name": "app.py"}, {"name": "test_app.py"}],
        )
        assert expected_prefix in title
        assert "测试需求标题" in title
        assert level == expected_level
        assert "这是带有 markdown" in body
        assert "**" not in body  # stripped markdown
        assert "`" not in body
        assert "交付产物 2 项：app.py, test_app.py" in body


def test_send_notification_bridge(monkeypatch, capsys):
    monkeypatch.setenv("FLOWPILOT_DESKTOP_NOTIFY", "1")
    monkeypatch.setenv("FLOWPILOT_DESKTOP_BRIDGE", "1")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    title = "测试标题 '单引号' & 中文"
    body = "测试正文内容"
    level = "info"
    agent_id = "agent-123"

    res = desktop_notify.send_notification(title, body, level=level, agent_id=agent_id)
    assert res is True

    # Check sys.__stdout__ output via capsys or direct write capture
    # Since desktop_notify writes to sys.__stdout__, let's capture sys.__stdout__
    class CaptureStdout:
        def __init__(self):
            self.output = ""
        def write(self, s):
            self.output += s
        def flush(self):
            pass

    cap = CaptureStdout()
    monkeypatch.setattr(sys, "__stdout__", cap)

    desktop_notify.send_notification(title, body, level=level, agent_id=agent_id)
    line = cap.output.strip()
    assert line.startswith("FLOWPILOT_NOTIFY:")
    parts = line[len("FLOWPILOT_NOTIFY:"):].split("\t")
    assert len(parts) == 4

    dec_title = base64.b64decode(parts[0].encode("ascii")).decode("utf-8")
    dec_body = base64.b64decode(parts[1].encode("ascii")).decode("utf-8")
    dec_level = parts[2]
    dec_agent = base64.b64decode(parts[3].encode("ascii")).decode("utf-8")

    assert dec_title == title
    assert dec_body == body
    assert dec_level == level
    assert dec_agent == agent_id


def test_send_notification_web_mode(monkeypatch):
    monkeypatch.setenv("FLOWPILOT_DESKTOP_NOTIFY", "1")
    monkeypatch.delenv("FLOWPILOT_DESKTOP_BRIDGE", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    called = {}
    def mock_subprocess_run(cmd, **kwargs):
        called["cmd"] = cmd
        called["kwargs"] = kwargs
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", mock_subprocess_run)

    res = desktop_notify.send_notification(
        "标题 '带单引号'", "正文内容 '单引号'", level="error", agent_id="ag-99"
    )
    assert res is True
    # Allow background thread a moment to run
    import time
    time.sleep(0.1)

    assert "cmd" in called
    assert called["cmd"][0] == "powershell.exe"
    assert called["kwargs"].get("stdin") == subprocess.DEVNULL
    assert "creationflags" in called["kwargs"]


# ==========================================
# 2. Deliverables extraction and snapshot tests
# ==========================================

def test_is_executable_path(tmp_path):
    assert main_agents._is_executable_path(tmp_path / "script.exe") is True
    assert main_agents._is_executable_path(tmp_path / "script.bat") is True
    assert main_agents._is_executable_path(tmp_path / "script.ps1") is True
    assert main_agents._is_executable_path(tmp_path / "script.cmd") is True
    assert main_agents._is_executable_path(tmp_path / "script.vbs") is True
    assert main_agents._is_executable_path(tmp_path / "script.sh") is True

    assert main_agents._is_executable_path(tmp_path / "readme.md") is False
    assert main_agents._is_executable_path(tmp_path / "script.py") is False
    assert main_agents._is_executable_path(tmp_path / "notes.txt") is False
    assert main_agents._is_executable_path(tmp_path) is False


def test_extract_paths_from_text(tmp_path):
    root, worktree, branch = repo_with_worktree(tmp_path)
    (worktree / "src").mkdir(exist_ok=True)
    f1 = worktree / "src" / "main.py"
    f1.write_text("print(1)", encoding="utf-8")
    f2 = worktree / "README.md"  # already exists

    text = f"""
    Here are the files:
    `src/main.py`
    `README.md`
    Also non-existent `src/missing.py` and https://example.com/path
    """

    paths = main_agents._extract_paths_from_text(text, str(worktree))
    resolved_paths = {p.resolve() for p in paths}
    assert f1.resolve() in resolved_paths
    assert f2.resolve() in resolved_paths
    assert not any("missing.py" in str(p) for p in resolved_paths)
    assert not any("example.com" in str(p) for p in resolved_paths)


def test_collect_turn_deliverables(tmp_path):
    root, worktree, branch = repo_with_worktree(tmp_path)
    before_snap = main_agents._snapshot_workspace_files(str(worktree))

    # Create new file, modify README.md
    new_file = worktree / "new_feature.py"
    new_file.write_text("x = 1", encoding="utf-8")

    (worktree / "README.md").write_text("# Updated test\n", encoding="utf-8")

    client, database = service(tmp_path)
    with client.app.state.connect() as conn:
        agent = {
            "id": "agent-test",
            "worktree_path": str(worktree),
        }
        deliverables = main_agents._collect_turn_deliverables(
            conn,
            agent,
            "msg-1",
            before_snap,
            text="Check `new_feature.py` and README.md",
            extra_paths=[str(worktree / "new_feature.py")],
        )

    assert len(deliverables) >= 2
    paths = {d["path"] for d in deliverables}
    assert str(new_file.resolve()) in paths
    assert str((worktree / "README.md").resolve()) in paths

    # Verify statuses
    statuses = {d["path"]: d["status"] for d in deliverables}
    assert statuses[str(new_file.resolve())] in ("created", "modified", "mentioned")


# ==========================================
# 3. POST /api/workbench/main-agents/{agent_id}/deliverables/open API test
# ==========================================

def test_deliverables_open_endpoint(tmp_path, monkeypatch):
    client, database = service(tmp_path)
    root, worktree, branch = repo_with_worktree(tmp_path)

    # Insert requirement and main agent session
    requirement_id = str(uuid4())
    agent_id = str(uuid4())
    with client.app.state.connect() as conn:
        conn.execute(
            """
            INSERT INTO requirement(
                id,title,detail,status,priority,assignee,tags,project_repo,repo,
                branch,worktree,position,created,updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                requirement_id, "测试 deliverables open", "测试",
                "doing", "high", "tester", "[]",
                str(root), str(root), branch, str(worktree), 1000,
                "2026-12-22T00:00:00+00:00", "2026-12-22T00:00:00+00:00",
            ),
        )
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repo_root, branch, worktree_path,
                base_commit, status, context_json, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                agent_id, requirement_id, "测试 deliverables open", str(root), branch, str(worktree),
                "abc", "active", "{}", "2026-12-22T00:00:00+00:00", "2026-12-22T00:00:00+00:00",
            ),
        )
        conn.commit()

    normal_file = worktree / "doc.md"
    normal_file.write_text("hello", encoding="utf-8")

    exe_file = worktree / "script.bat"
    exe_file.write_text("echo hello", encoding="utf-8")

    opened_calls = []
    monkeypatch.setattr(
        main_agents,
        "_open_local_path",
        lambda target, action: opened_calls.append((target, action)),
    )

    # 1. Action="open" normal file -> 200
    res = client.post(
        f"{WORKBENCH}/main-agents/{agent_id}/deliverables/open",
        json={"path": str(normal_file), "action": "open"},
    )
    assert res.status_code == 200, res.text
    assert len(opened_calls) == 1
    assert opened_calls[-1] == (normal_file.resolve(), "open")

    # 2. Action="reveal" normal file -> 200
    res = client.post(
        f"{WORKBENCH}/main-agents/{agent_id}/deliverables/open",
        json={"path": str(normal_file), "action": "reveal"},
    )
    assert res.status_code == 200
    assert opened_calls[-1] == (normal_file.resolve(), "reveal")

    # 3. Executable file without confirm_executable -> 409 Conflict
    res = client.post(
        f"{WORKBENCH}/main-agents/{agent_id}/deliverables/open",
        json={"path": str(exe_file), "action": "open", "confirm_executable": False},
    )
    assert res.status_code == 409
    assert "可执行文件" in res.json()["detail"]

    # 4. Executable file with confirm_executable=True -> 200
    res = client.post(
        f"{WORKBENCH}/main-agents/{agent_id}/deliverables/open",
        json={"path": str(exe_file), "action": "open", "confirm_executable": True},
    )
    assert res.status_code == 200
    assert opened_calls[-1] == (exe_file.resolve(), "open")

    # 5. Executable file reveal -> no confirmation needed, 200
    res = client.post(
        f"{WORKBENCH}/main-agents/{agent_id}/deliverables/open",
        json={"path": str(exe_file), "action": "reveal"},
    )
    assert res.status_code == 200
    assert opened_calls[-1] == (exe_file.resolve(), "reveal")

    # 6. Unauthorized path (outside worktree and not deliverables) -> 403
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("secret", encoding="utf-8")
    res = client.post(
        f"{WORKBENCH}/main-agents/{agent_id}/deliverables/open",
        json={"path": str(outside_file), "action": "open"},
    )
    assert res.status_code == 403

    # 7. Non-existent path -> 404
    missing_file = worktree / "missing.txt"
    res = client.post(
        f"{WORKBENCH}/main-agents/{agent_id}/deliverables/open",
        json={"path": str(missing_file), "action": "open"},
    )
    assert res.status_code == 404


# ==========================================
# 4. Main agent final state integration test
# ==========================================

def test_main_agent_final_state_notifications(tmp_path, monkeypatch):
    client, database = service(tmp_path)
    root, worktree, branch = repo_with_worktree(tmp_path)

    notified = []
    monkeypatch.setattr(
        desktop_notify,
        "notify_main_agent_finished",
        lambda title, status, summary="", deliverables=None, agent_id="": notified.append((title, status, agent_id)),
    )

    requirement_id = str(uuid4())
    agent_id = str(uuid4())
    with client.app.state.connect() as conn:
        conn.execute(
            """
            INSERT INTO requirement(
                id,title,detail,status,priority,assignee,tags,project_repo,repo,
                branch,worktree,position,created,updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                requirement_id, "通知集成测试需求", "测试",
                "doing", "high", "tester", "[]",
                str(root), str(root), branch, str(worktree), 1000,
                "2026-12-22T00:00:00+00:00", "2026-12-22T00:00:00+00:00",
            ),
        )
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repo_root, branch, worktree_path,
                base_commit, status, run_status, context_json, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                agent_id, requirement_id, "通知集成测试需求", str(root), branch, str(worktree),
                "abc", "active", "idle", "{}", "2026-12-22T00:00:00+00:00", "2026-12-22T00:00:00+00:00",
            ),
        )
        conn.commit()

    # 1. Missing executor -> _execute_turn notifies 'failed'
    msg_id = str(uuid4())
    with client.app.state.connect() as conn:
        conn.execute(
            "INSERT INTO wb_main_agent_message(id, agent_id, role, content, metadata, created) VALUES(?,?,?,?,?,?)",
            (msg_id, agent_id, "user", "执行任务", "{}", "2026-12-22T00:00:00+00:00"),
        )
        conn.commit()

    class DummyScheduler:
        def is_cancelled(self, identifier):
            return False

        def register_process(self, identifier, pid=None, proc=None):
            pass

    main_agents._execute_turn(client.app.state.connect, str(database), agent_id, msg_id, DummyScheduler())
    assert len(notified) == 1
    assert notified[0][0] == "通知集成测试需求"
    assert notified[0][1] == "failed"
    assert notified[0][2] == agent_id

    # 2. Timeout / Cancelled / Completed via _execute_turn with mocked harness
    import codex_main_agent
    import harness

    monkeypatch.setattr(
        main_agents,
        "_validate_selection",
        lambda *args, **kwargs: ("cli", "Claude", "", "low", "code", "claude"),
    )
    with client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_main_agent SET executor_kind='cli', executor_id='claude', harness_type='cli_oneshot', status='waiting' WHERE id=?",
            (agent_id,),
        )
        conn.commit()

    from types import SimpleNamespace

    def fake_ok(**kwargs):
        (worktree / "deliverable_note.md").write_text("# 报告\n", encoding="utf-8")
        return SimpleNamespace(ok=True, text="已完成报告 `deliverable_note.md`", exit_code=0, error="", file_changes=["deliverable_note.md"], commands=[])

    monkeypatch.setattr(harness, "cli_supports_mcp", lambda _cid: False)
    monkeypatch.setattr(harness, "run_cli_harness", fake_ok)
    main_agents._execute_turn(client.app.state.connect, str(database), agent_id, msg_id, DummyScheduler())
    assert notified[-1][1] == "completed"
    assert notified[-1][2] == agent_id

    def fake_timeout(**kwargs):
        raise codex_main_agent.MainAgentTimeout("执行超时")

    monkeypatch.setattr(harness, "run_cli_harness", fake_timeout)
    main_agents._execute_turn(client.app.state.connect, str(database), agent_id, msg_id, DummyScheduler())
    assert notified[-1][1] == "timeout"

    def fake_cancel(**kwargs):
        raise codex_main_agent.MainAgentCancelled("已取消")

    monkeypatch.setattr(harness, "run_cli_harness", fake_cancel)
    main_agents._execute_turn(client.app.state.connect, str(database), agent_id, msg_id, DummyScheduler())
    assert notified[-1][1] == "cancelled"

    # 3. Verify deliverables were persisted on the completed assistant message
    with client.app.state.connect() as conn:
        row = conn.execute(
            "SELECT metadata FROM wb_main_agent_message WHERE agent_id=? AND role='assistant' ORDER BY rowid DESC LIMIT 1",
            (agent_id,),
        ).fetchone()
        assert row is not None
        meta = json.loads(row["metadata"])
        assert any(item["name"] == "deliverable_note.md" for item in meta.get("deliverables", []))


def test_open_local_path_windows(tmp_path, monkeypatch):
    sample_file = tmp_path / "dir with space" / "demo_result.md"
    sample_file.parent.mkdir(parents=True, exist_ok=True)
    sample_file.write_text("hello", encoding="utf-8")

    started = []
    popens = []

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "startfile", lambda p: started.append(p), raising=False)
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda cmd, **kwargs: popens.append((cmd, kwargs)),
    )

    main_agents._open_local_path(sample_file, "open")
    assert started == [os.path.normpath(str(sample_file))]

    main_agents._open_local_path(sample_file, "reveal")
    assert len(popens) == 1
    assert popens[0][0] == ["explorer.exe", "/select,", os.path.normpath(str(sample_file))]
    assert popens[0][1].get("stdin") == subprocess.DEVNULL

    main_agents._open_local_path(sample_file.parent, "reveal")
    assert len(popens) == 2
    assert popens[1][0] == ["explorer.exe", os.path.normpath(str(sample_file.parent))]
    assert popens[1][1].get("stdin") == subprocess.DEVNULL
