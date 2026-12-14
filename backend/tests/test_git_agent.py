import json
import sqlite3
from contextlib import closing, contextmanager

import pytest
from fastapi.testclient import TestClient

import git_agent
import git_tree
import providers
from main import create_app
from test_git_tree import _conflict, git, repository

CONFIG = {"protocol": "openai", "base_url": "https://gateway.example.com/v1",
          "model": "test-model"}
AUTH = {"Authorization": "Bearer ephemeral-test-key"}
SESSION = "agent-test-session"


def _connection():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    git_tree.init(conn)
    return conn


def _task(conn, repo):
    task = git_tree.conflict_agent_task(
        str(repo), path=str(repo), agent="Codex",
        session=SESSION, harness="model:test",
    )
    git_tree.record_agent_task(conn, task)
    return task


def _reply(content, summary="合并双方改动"):
    return {"choices": [{"message": {"content": json.dumps({
        "status": "resolved",
        "summary": summary,
        "files": [{"file": "README.md", "content": content}],
    }, ensure_ascii=False)}}]}


def test_model_executor_writes_file_continues_git_and_creates_verify_task(
        repository, monkeypatch):
    repo, worktree = repository
    _conflict(repo, worktree)
    conn = _connection()
    _task(conn, repo)
    prompts = []

    def complete(connection, key, messages, max_tokens, **options):
        prompts.append(messages[-1]["content"])
        assert connection.model == "test-model"
        assert key == "ephemeral-test-key"
        return _reply("merged version\n")

    monkeypatch.setattr(providers, "complete", complete)
    result = git_agent.resolve_conflict(
        conn, repo=str(repo), session=SESSION, executor="model",
        connection=providers.Connection(**CONFIG),
        key="ephemeral-test-key", max_rounds=3,
    )

    assert result["ok"] is True
    assert "重放基线" not in prompts[0]
    assert "当前分支" in prompts[0]
    assert "feature version" in prompts[0]
    assert (repo / "README.md").read_text(encoding="utf-8") == "merged version\n"
    assert git(repo, "status", "--porcelain") == ""
    assert git_tree.operation_state(str(repo))["in_progress"] is False
    assert result["rounds"][0]["files"] == ["README.md"]
    assert result["verification_task"]["phase"] == "verify"
    session = result["session"]
    assert session["changed_files"] == ["README.md"]
    assert session["validation"]["passed"] is False
    assert session["validation"]["status"] == "not_run"
    backup = result["rounds"][0]["backup_dir"]
    assert backup
    assert "feature version" in (
        repo / ".git" / "flowpilot-agent" / SESSION / "README.md"
    ).read_text(encoding="utf-8")


def test_model_executor_rejects_conflict_markers_and_marks_failed(
        repository, monkeypatch):
    repo, worktree = repository
    _conflict(repo, worktree)
    conn = _connection()
    _task(conn, repo)
    monkeypatch.setattr(
        providers, "complete",
        lambda *args, **kwargs: _reply(
            "<<<<<<< HEAD\nmain\n=======\nfeature\n>>>>>>> feature\n"),
    )

    with pytest.raises(git_tree.GitError, match="冲突标记"):
        git_agent.resolve_conflict(
            conn, repo=str(repo), session=SESSION, executor="model",
            connection=providers.Connection(**CONFIG),
            key="ephemeral-test-key", max_rounds=2,
        )

    session = git_tree.get_agent_session(conn, repo=str(repo), session=SESSION)
    assert session["status"] == "failed"
    assert git_tree.operation_state(str(repo))["in_progress"] is True


def test_model_executor_can_read_and_search_repository_context(
        repository, monkeypatch):
    repo, worktree = repository
    _conflict(repo, worktree)
    conn = _connection()
    _task(conn, repo)
    calls = []

    def complete(connection, key, messages, max_tokens, **options):
        calls.append(messages[-1]["content"])
        if len(calls) == 1:
            return {"choices": [{"message": {"content": json.dumps({
                "action": "read", "path": "README.md", "start": 1, "end": 20,
            })}}]}
        if len(calls) == 2:
            return {"choices": [{"message": {"content": json.dumps({
                "action": "search", "query": "main agent test", "glob": "*.md",
            })}}]}
        return {"choices": [{"message": {"content": json.dumps({
            "action": "write", "summary": "读取上下文后合并",
            "files": [{"file": "README.md", "content": "context merged\n"}],
        })}}]}

    monkeypatch.setattr(providers, "complete", complete)
    result = git_agent.resolve_conflict(
        conn, repo=str(repo), session=SESSION, executor="model",
        connection=providers.Connection(**CONFIG),
        key="ephemeral-test-key", max_rounds=2,
    )

    assert result["ok"] is True
    assert result["rounds"][0]["tools"] == ["read", "search"]
    assert "TOOL_RESULT" in calls[1]
    assert "main version" in calls[1]
    assert (repo / "README.md").read_text(encoding="utf-8") == "context merged\n"


def test_cli_executor_is_reserved_but_records_blocked_state(repository):
    repo, worktree = repository
    _conflict(repo, worktree)
    conn = _connection()
    _task(conn, repo)

    with pytest.raises(git_agent.AgentExecutionError, match="接口已预留"):
        git_agent.resolve_conflict(
            conn, repo=str(repo), session=SESSION, executor="cli")

    session = git_tree.get_agent_session(conn, repo=str(repo), session=SESSION)
    assert session["status"] == "blocked"
    assert "CLI Agent" in session["summary"]


def test_api_resolve_uses_existing_model_key_route(repository, tmp_path, monkeypatch):
    repo, worktree = repository
    _conflict(repo, worktree)
    database = tmp_path / "agent.sqlite3"
    monkeypatch.setattr(
        providers, "complete",
        lambda *args, **kwargs: _reply("api merged\n"),
    )

    with TestClient(create_app(database)) as client:
        task = client.post("/api/git/agent/task", json={
            "repo": str(repo), "path": str(repo), "phase": "conflict",
            "agent": "Codex", "session": SESSION, "harness": "model:test",
        })
        assert task.status_code == 200
        resolved = client.post("/api/git/agent/resolve", headers=AUTH, json={
            "repo": str(repo), "session": SESSION, "executor": "model",
            "connection": CONFIG, "max_rounds": 3,
        })
        assert resolved.status_code == 200, resolved.text
        body = resolved.json()
        assert body["ok"] is True
        assert body["session"]["status"] == "verification_pending"
        assert (repo / "README.md").read_text(encoding="utf-8") == "api merged\n"


def test_agent_session_routes_expose_status_without_json_task(repository, tmp_path):
    repo, worktree = repository
    _conflict(repo, worktree)
    database = tmp_path / "sessions.sqlite3"

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    from fastapi import FastAPI
    app = FastAPI()
    with connect() as conn:
        git_tree.init(conn)
    git_tree.register(app, connect)
    with TestClient(app) as client:
        task = client.post("/api/git/agent/task", json={
            "repo": str(repo), "path": str(repo), "phase": "conflict",
            "agent": "Codex", "session": SESSION,
        }).json()
        assert task["session"] == SESSION
        session = client.get(f"/api/git/agent/session/{SESSION}",
                             params={"repo": str(repo)})
        assert session.status_code == 200
        assert session.json()["status"] == "task_ready"
        paused = client.post("/api/git/agent/pause", json={
            "repo": str(repo), "session": SESSION, "note": "人工接管",
        })
        assert paused.status_code == 200
        assert paused.json()["status"] == "paused"
        executors = client.get("/api/git/agent/executors").json()
        assert {item["kind"] for item in executors["executors"]} == {"model", "cli"}
