import json
import os
from pathlib import Path
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

import conflict_agent
import main_agents


def _run_git(path, *args):
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return result.stdout.strip()


def _database(
    tmp_path,
    *,
    source_kind="requirement",
    repo_root="D:/repo",
    worktree_path="D:/repo-worktree",
    isolated_path="D:/isolated-clone",
):
    conn = sqlite3.connect(tmp_path / "conflict-subagents.sqlite3")
    conn.row_factory = sqlite3.Row
    conflict_agent._init(conn)
    main_agents.init_tables(conn)
    conn.execute(
        "INSERT INTO wb_conflict_session("
        "id,requirement_id,source_kind,requirement_title,repo_root,worktree_path,branch,"
        "repo_lock_cli_path,pr_title,pr_body,cli_id,created,updated"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "conflict-session", "req-1", source_kind, "修复冲突", repo_root,
            worktree_path, "conflict/pr-1", isolated_path,
            "PR 标题", "PR 验收要求", "codex", "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        ),
    )
    conn.commit()
    return conn


def _connect(tmp_path):
    database = tmp_path / "conflict-subagents.sqlite3"

    def connect():
        conn = sqlite3.connect(database)
        conn.row_factory = sqlite3.Row
        return conn

    return connect


def _private_clone(tmp_path):
    root = tmp_path / "repo"
    parent = tmp_path / "conflict-candidate"
    clone = tmp_path / "edit-parent"
    root.mkdir()
    _run_git(root, "init", "-b", "main")
    _run_git(root, "config", "user.name", "Test")
    _run_git(root, "config", "user.email", "test@example.test")
    (root / "README.md").write_text("seed\n", encoding="utf-8")
    _run_git(root, "add", "README.md")
    _run_git(root, "commit", "-m", "seed")
    _run_git(root, "worktree", "add", "-b", "conflict/pr-1", str(parent), "main")
    _run_git(
        tmp_path, "clone", "--shared", "--no-tags", "--single-branch",
        "-b", "conflict/pr-1", "--", str(parent), str(clone),
    )
    _run_git(clone, "remote", "remove", "origin")
    _run_git(clone, "config", "user.name", "Test")
    _run_git(clone, "config", "user.email", "test@example.test")
    (clone / "private.txt").write_text("private clone\n", encoding="utf-8")
    _run_git(clone, "add", "private.txt")
    _run_git(clone, "commit", "-m", "private clone commit")
    return root, parent, clone


def test_conflict_session_reuses_main_agent_delegation_parent(tmp_path):
    conn = _database(tmp_path)
    parent = main_agents._delegation_parent(conn, "conflict:conflict-session")

    assert parent["agent_kind"] == "conflict"
    assert parent["conflict_mode"] == "requirement"
    assert parent["context_packet"]["workspace"]["conflict_mode"] == "requirement"
    assert parent["repo_root"] == "D:/repo"
    assert parent["context_packet"]["workspace"]["repo_root"] == "D:/repo"
    assert parent["worktree_path"] == "D:/isolated-clone"
    assert parent["executor_id"] == "codex"
    assert parent["context_packet"]["workspace"]["branch"] == "conflict/pr-1"
    tool = main_agents._execute_tool(
        lambda: conn, parent, "turn-1", "update_context_notes",
        json.dumps({"notes": "已核对冲突范围"}), {},
    )
    assert tool["ok"] is True
    assert conn.execute(
        "SELECT context_summary FROM wb_conflict_session WHERE id='conflict-session'",
    ).fetchone()[0] == "已核对冲突范围"


def test_only_thin_conflict_parents_carry_git_isolation_mode(tmp_path):
    conn = _database(tmp_path)
    requirement_parent = main_agents._delegation_parent(
        conn, "conflict:conflict-session",
    )
    assert requirement_parent["conflict_mode"] == "requirement"
    assert main_agents.conflict_git_isolation_env(
        str(requirement_parent.get("conflict_mode") or ""),
    )["GIT_ALLOW_PROTOCOL"] == "file"

    conn.execute(
        "INSERT INTO wb_main_agent("
        "id,requirement_id,requirement_title,repo_root,branch,worktree_path,"
        "base_commit,context_json,created,updated"
        ") VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            "legacy-main", "legacy-requirement", "旧主 Agent", "D:/repo", "main",
            "D:/repo-worktree", "", "{}", "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        ),
    )
    main_parent = main_agents._delegation_parent(conn, "legacy-main")
    assert "conflict_mode" not in main_parent
    assert main_agents.conflict_git_isolation_env(
        str(main_parent.get("conflict_mode") or ""),
    ) == {}

    for mode in ("local_worktree", "batch", "github_pr", "requirement"):
        conn.execute(
            "UPDATE wb_conflict_session SET source_kind=? WHERE id=?",
            (mode, "conflict-session"),
        )
        parent = main_agents._delegation_parent(conn, "conflict:conflict-session")
        assert parent["conflict_mode"] == mode
        assert parent["context_packet"]["workspace"]["conflict_mode"] == mode
        assert main_agents.conflict_git_isolation_env(mode) == {
            "GIT_ALLOW_PROTOCOL": "file",
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "Never",
            "GIT_CONFIG_COUNT": "3",
            "GIT_CONFIG_KEY_0": "credential.helper",
            "GIT_CONFIG_VALUE_0": "",
            "GIT_CONFIG_KEY_1": "core.hooksPath",
            "GIT_CONFIG_VALUE_1": os.devnull,
            "GIT_CONFIG_KEY_2": "commit.gpgsign",
            "GIT_CONFIG_VALUE_2": "false",
        }


def test_conflict_parent_creates_task_through_existing_router(tmp_path, monkeypatch):
    conn = _database(tmp_path)
    parent = main_agents._delegation_parent(conn, "conflict:conflict-session")
    routed = []
    monkeypatch.setattr(main_agents, "executor_catalog", lambda *args, **kwargs: {"executors": []})
    monkeypatch.setattr(main_agents, "_task_route_map", lambda conn: {})
    monkeypatch.setattr(main_agents, "_delegation_settings", lambda conn: {"modules": []})
    monkeypatch.setattr(main_agents, "_performance", lambda conn: {})

    def resolve(*args, **kwargs):
        routed.append(kwargs["current_executor"])
        return {
            "selected": {"kind": "cli", "id": "codex", "name": "Codex", "selected_model": ""},
            "permission": "readonly", "reason": "只读路由", "task_title": "代码调研",
            "expected_output": "结论与路径",
        }

    monkeypatch.setattr(main_agents, "_resolve_task_route", resolve)
    result = main_agents._create_subtask(
        conn, parent, "turn-1",
        {
            "title": "核对调用方", "task_type": "code_research",
            "instruction": "只读检查调用方", "scope": "backend",
        },
    )

    assert result["ok"] is True
    assert "交付候选前须收齐" in result["next"]
    assert "先结束当前回合" not in result["next"]
    assert routed == [parent]
    task = conn.execute(
        "SELECT agent_id,executor_id,permission FROM wb_main_agent_task WHERE id=?",
        (result["task_id"],),
    ).fetchone()
    assert task["agent_id"] == "conflict:conflict-session"
    assert task["executor_id"] == "codex"
    assert task["permission"] == "readonly"


def test_writable_conflict_subtask_imports_private_clone_commit(tmp_path):
    root = tmp_path / "repo"
    parent = tmp_path / "conflict-candidate"
    clone = tmp_path / "edit-parent"
    root.mkdir()
    _run_git(root, "init", "-b", "main")
    _run_git(root, "config", "user.name", "Test")
    _run_git(root, "config", "user.email", "test@example.test")
    (root / "README.md").write_text("seed\n", encoding="utf-8")
    _run_git(root, "add", "README.md")
    _run_git(root, "commit", "-m", "seed")
    _run_git(root, "worktree", "add", "-b", "conflict/pr-1", str(parent), "main")
    _run_git(
        tmp_path, "clone", "--shared", "--no-tags", "--single-branch",
        "-b", "conflict/pr-1", "--", str(parent), str(clone),
    )
    _run_git(clone, "remote", "remove", "origin")
    _run_git(clone, "config", "user.name", "Test")
    _run_git(clone, "config", "user.email", "test@example.test")
    (clone / "change.txt").write_text("only in private clone\n", encoding="utf-8")
    _run_git(clone, "add", "change.txt")
    _run_git(clone, "commit", "-m", "private clone commit")
    private_head = _run_git(clone, "rev-parse", "HEAD")

    workspace, base = main_agents._new_subtask_workspace(
        lambda: None,
        {
            "repo_root": str(root),
            "worktree_path": str(clone),
            "branch": "conflict/pr-1",
        },
        "task-merge",
    )

    assert base == private_head
    assert _run_git(workspace, "rev-parse", "HEAD") == private_head
    assert (Path(workspace) / "change.txt").read_text(encoding="utf-8") == "only in private clone\n"
    assert _run_git(root, "rev-parse", "refs/flowpilot/subtasks/task-merge") == private_head


RESTRICTED_GIT_ENV = {
    "GIT_ALLOW_PROTOCOL": "file",
    "GIT_TERMINAL_PROMPT": "0",
    "GCM_INTERACTIVE": "Never",
    "GIT_CONFIG_COUNT": "3",
    "GIT_CONFIG_KEY_0": "credential.helper",
    "GIT_CONFIG_VALUE_0": "",
    "GIT_CONFIG_KEY_1": "core.hooksPath",
    "GIT_CONFIG_VALUE_1": os.devnull,
    "GIT_CONFIG_KEY_2": "commit.gpgsign",
    "GIT_CONFIG_VALUE_2": "false",
}


def _run_conflict_subtask_case(tmp_path, monkeypatch, *, source_kind, permission):
    root, parent, clone = _private_clone(tmp_path)
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _run_git(remote, "init", "--bare")
    _run_git(root, "remote", "add", "origin", remote.as_uri())

    stored = _database(
        tmp_path,
        source_kind=source_kind,
        repo_root=str(root),
        worktree_path=str(parent),
        isolated_path=str(clone),
    )
    stored.close()
    connect = _connect(tmp_path)
    task_id = f"task-{source_kind}-{permission}"
    stamp = main_agents.now()
    with connect() as conn:
        conn.execute(
            """INSERT INTO wb_main_agent_task(
                   id,agent_id,title,task_type,instruction,scope,expected_output,
                   permission,executor_kind,executor_id,executor_name,model,
                   reasoning_effort,status,created,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'queued',?,?)""",
            (
                task_id, "conflict:conflict-session", "核对隔离边界",
                "implementation_general", "检查并完成授权改动", "backend",
                "结果与边界证据", permission, "cli", "codex", "Codex",
                "", "", stamp, stamp,
            ),
        )
        conn.commit()

    observed = {}

    def run_cli(**kwargs):
        observed.update(kwargs)
        child_env = os.environ.copy()
        for key in RESTRICTED_GIT_ENV:
            child_env.pop(key, None)
        child_env.update({
            str(key): str(value)
            for key, value in (kwargs.get("env_overrides") or {}).items()
        })
        local_result = subprocess.run(
            [
                "git", "-C", str(kwargs["worktree_path"]), "ls-remote",
                remote.as_uri(),
            ],
            capture_output=True, text=True, encoding="utf-8", env=child_env,
        )
        network_result = subprocess.run(
            [
                "git", "-C", str(kwargs["worktree_path"]), "ls-remote",
                "https://example.invalid/flowpilot/repo.git",
            ],
            capture_output=True, text=True, encoding="utf-8", env=child_env,
        )
        observed["local_file_returncode"] = local_result.returncode
        observed["local_file_stderr"] = local_result.stderr
        observed["network_returncode"] = network_result.returncode
        observed["network_stderr"] = network_result.stderr
        return SimpleNamespace(
            ok=True, text="隔离边界核对完成", error="", exit_code=0,
            commands=[], file_changes=[], metadata={},
        )

    monkeypatch.setattr(main_agents.harness, "run_cli_harness", run_cli)
    main_agents._run_subtask(
        connect, "conflict:conflict-session", task_id,
    )
    with connect() as conn:
        row = conn.execute(
            "SELECT status,result,worktree_path FROM wb_main_agent_task WHERE id=?",
            (task_id,),
        ).fetchone()
    assert row["status"] == "done", row["result"]
    return observed, row, clone


@pytest.mark.parametrize(
    "source_kind", ["local_worktree", "batch", "github_pr", "requirement"],
)
@pytest.mark.parametrize("permission", ["readonly", "code"])
def test_thin_conflict_subtask_inherits_remote_free_git_env(
    tmp_path, monkeypatch, source_kind, permission,
):
    observed, row, clone = _run_conflict_subtask_case(
        tmp_path, monkeypatch, source_kind=source_kind, permission=permission,
    )
    env = observed["env_overrides"]
    for key, value in RESTRICTED_GIT_ENV.items():
        assert env[key] == value
    assert "本子任务禁止访问远端 Git" in observed["prompt"]
    assert observed["local_file_returncode"] == 0, observed["local_file_stderr"]
    assert observed["network_returncode"] != 0
    assert "not allowed" in observed["network_stderr"].lower()
    if permission == "readonly":
        assert Path(observed["worktree_path"]).resolve() == clone.resolve()
    else:
        assert Path(observed["worktree_path"]).resolve() != clone.resolve()
        assert (Path(row["worktree_path"]) / "private.txt").read_text(
            encoding="utf-8",
        ) == "private clone\n"
def test_conflict_subtask_status_and_events_sync_to_chat(tmp_path):
    conn = _database(tmp_path)
    parent_id = "conflict:conflict-session"
    task = {
        "id": "task-1", "title": "核对调用方", "task_type": "code_research",
        "task_title": "代码调研", "executor_kind": "cli", "executor_id": "codex",
        "executor_name": "Codex",
    }

    main_agents._record_subtask_status(conn, parent_id, task, "running")
    message = conn.execute(
        "SELECT role,content,metadata FROM wb_conflict_message WHERE session_id=?",
        ("conflict-session",),
    ).fetchone()
    metadata = json.loads(message["metadata"])
    assert message["role"] == "system"
    assert metadata["event"] == "subtask_status"
    assert metadata["task_id"] == "task-1"
    assert metadata["status"] == "running"

    main_agents._record_harness_event(lambda: conn, {
        "id": "event-1",
        "agent_id": parent_id,
        "task_id": "task-1",
        "actor": "sub_agent",
        "kind": "progress",
        "title": "搜索代码",
        "detail": "定位项目设置弹窗",
    })
    event = conn.execute(
        "SELECT kind,title,data FROM wb_conflict_event WHERE id='event-1'",
    ).fetchone()
    event_data = json.loads(event["data"])
    assert event["title"] == "搜索代码"
    assert event_data["actor"] == "sub_agent"
    assert event_data["task_id"] == "task-1"


def test_conflict_subtask_detail_returns_only_its_trace(tmp_path):
    conn = _database(tmp_path)
    parent_id = "conflict:conflict-session"
    conn.execute(
        "INSERT INTO wb_main_agent_task("
        "id,agent_id,title,task_type,instruction,scope,permission,executor_kind,"
        "executor_id,executor_name,status,result,created,updated,finished"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "task-detail", parent_id, "核对调用方", "code_research",
            "只读检查调用方", "backend", "readonly", "cli", "codex", "Codex",
            "done", "调用方检查完成", "2026-01-01T00:00:00Z",
            "2026-01-01T00:01:00Z", "2026-01-01T00:01:00Z",
        ),
    )
    main_agents._record_harness_event(lambda: conn, {
        "id": "task-detail-command",
        "agent_id": parent_id,
        "task_id": "task-detail",
        "actor": "sub_agent",
        "kind": "command",
        "title": "运行定向测试",
        "detail": "pytest -q backend/tests/test_conflict_subagents.py",
    })
    main_agents._record_harness_event(lambda: conn, {
        "id": "other-task-command",
        "agent_id": parent_id,
        "task_id": "task-other",
        "actor": "sub_agent",
        "kind": "command",
        "title": "其他子任务",
        "detail": "pytest -q",
    })
    conn.commit()

    detail = conflict_agent._session_task_detail(conn, "conflict-session", "task-detail")

    assert detail["task"]["id"] == "task-detail"
    assert detail["task"]["instruction"] == "只读检查调用方"
    assert detail["task"]["result"] == "调用方检查完成"
    assert [event["id"] for event in detail["events"]] == ["task-detail-command"]
    assert detail["events"][0]["data"]["task_id"] == "task-detail"
    assert detail["more"] is False
    assert conflict_agent._session_task_detail(conn, "conflict-session", "missing") is None


def test_finished_conflict_turn_closes_unfinished_children(tmp_path):
    conn = _database(tmp_path)
    parent_id = "conflict:conflict-session"
    conn.execute(
        "INSERT INTO wb_main_agent_task("
        "id,agent_id,title,task_type,instruction,executor_kind,executor_id,"
        "status,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            "task-2", parent_id, "检查接口", "code_research", "只读检查",
            "cli", "codex", "running", "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        ),
    )
    killed = []

    class FakeProcess:
        pid = None

        def poll(self):
            return None if not killed else 0

        def kill(self):
            killed.append(True)

        def wait(self, timeout=None):
            return 0

    active = main_agents._register_active_subtask("task-2", parent_id)
    active["proc"] = FakeProcess()

    assert not killed

    changed = main_agents.settle_conflict_subtasks(
        conn, parent_id, "父 Agent 本轮已结束",
    )
    row = conn.execute(
        "SELECT status,error FROM wb_main_agent_task WHERE id='task-2'",
    ).fetchone()

    assert changed == 1
    assert killed == [True]
    assert active["cancel"].is_set()
    assert row["status"] == "cancelled"
    assert row["error"] == "父 Agent 本轮已结束"
    messages = [
        json.loads(item["metadata"])
        for item in conn.execute(
            "SELECT metadata FROM wb_conflict_message WHERE session_id=?",
            ("conflict-session",),
        )
    ]
    assert sum(item.get("event") == "subtask_status" for item in messages) == 1
