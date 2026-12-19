import json
import subprocess
import os
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

import conflict_agent
import kanban
import main_agents
import github_pr
import harness
from main import create_app


def test_workspace_uses_origin_without_upstream(monkeypatch, tmp_path):
    origin = {"full_name": "owner/repo", "owner": "owner", "name": "repo", "default_branch": "main"}
    monkeypatch.setattr(github_pr.git_tree, "_repo", lambda repo: tmp_path)
    monkeypatch.setattr(github_pr.git_tree, "_remote_names", lambda base: ["origin"])
    monkeypatch.setattr(github_pr.git_tree, "_remote_url", lambda base, remote: "https://github.com/owner/repo.git")
    monkeypatch.setattr(github_pr, "parse_github_remote", lambda url: origin.copy())
    monkeypatch.setattr(github_pr, "_default_branch", lambda base, remote: "main")
    workspace = github_pr._workspace(tmp_path, require_upstream=True)
    assert workspace["base"] == origin | {"remote": "origin", "default_branch": "main"}
    assert workspace["is_fork"] is False


def test_create_mcp_config_accepts_path_database(tmp_path):
    config_path, args = harness.create_mcp_config("claude", Path("C:/tmp/test.db"), "a1", "m1")
    try:
        assert config_path
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
        server = config["mcpServers"]["flowpilot"]
        assert server["command"] == sys.executable
        assert server["args"] == [
            "-m", "harness.mcp_bridge",
            "--db", str(Path("C:/tmp/test.db")),
            "--agent-id", "a1", "--turn-id", "m1",
        ]
        backend_dir = str(Path(harness.__file__).resolve().parent.parent)
        assert server["env"] == {"PYTHONPATH": backend_dir}
        assert "--mcp-config" in args

        db_path = tmp_path / "mcp.sqlite3"
        env = os.environ.copy()
        env.update(server["env"])
        result = subprocess.run(
            [server["command"], *server["args"], "--db", str(db_path)],
            input='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n',
            capture_output=True, text=True, env=env, timeout=15,
        )
        assert result.returncode == 0, result.stderr
        response = json.loads(result.stdout.strip())
        assert response["jsonrpc"] == "2.0" and response["id"] == 1
        assert response["result"]["serverInfo"]["name"] == "flowpilot-harness-mcp"
    finally:
        if config_path:
            Path(config_path).unlink(missing_ok=True)


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


def _client(tmp_path):
    client = TestClient(create_app(tmp_path / "conflict.sqlite3"), base_url="http://127.0.0.1:8131")
    session = client.get("/api/workbench/session", headers={"Origin": "http://127.0.0.1:8131"})
    client.headers.update({"Origin": "http://127.0.0.1:8131", "X-Workbench-Token": session.json()["token"]})
    return client


def _repo(tmp_path):
    root, worktree = tmp_path / "repo", tmp_path / "worktree"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.test")
    (root / "README.md").write_text("seed\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "seed")
    _git(root, "worktree", "add", "-b", "feature/conflict", str(worktree), "main")
    return root, worktree


def _requirement(client, root, worktree, **fields):
    card = client.post("/api/kanban", json={"title": "Requirement title", "detail": "Issue requirement details", "project_repo": str(root)}).json()
    with client.app.state.connect() as conn:
        conn.execute("UPDATE requirement SET status='ready', branch=?,worktree=?,project_repo=?,pr_number=?,pr_url=?,pr_title=?,pr_body=?,pr_base=?,pr_head=?,pr_state=? WHERE id=?",
                     ("feature/conflict", str(worktree), str(root), fields.get("pr_number", 42), fields.get("pr_url", "https://github.test/pr/42"), fields.get("pr_title", "PR 冲突标题"), fields.get("pr_body", "PR 描述中的验收要求"), fields.get("pr_base", "main"), "feature/conflict", fields.get("pr_state", "open"), card["id"]))
        conn.commit()
    return card["id"]


def test_kanban_pr_fields_and_main_agent_acceptance(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    _git(worktree, "checkout", "-b", "feature/x")
    card = client.post("/api/kanban", json={"title": "Requirement title"}).json()
    fields = {"pr_number": 12, "pr_url": "https://github.test/pr/12", "pr_title": "标题", "pr_body": "描述", "pr_base": "main", "pr_head": "feature/x", "pr_state": "open"}
    response = client.patch(f"/api/kanban/{card['id']}", json=fields)
    assert response.status_code == 200
    assert {key: response.json()[key] for key in fields} == fields
    with client.app.state.connect() as conn:
        conn.execute("UPDATE requirement SET status='doing',branch='feature/x',worktree=?,project_repo=?,github_number=73,github_url='https://github.test/issues/73',detail='Issue requirement details',pr_title='',pr_body='' WHERE id=?", (str(worktree), str(root), card["id"]))
        conn.commit()
    agent_id = main_agents.ensure_for_requirement(client.app.state.connect, card["id"])["id"]
    pr = {"number": 88, "html_url": "https://github.test/pr/88", "title": "匹配 PR", "body": "PR 内容", "state": "open", "base": {"ref": "main"}, "head": {"ref": "feature/x"}}
    monkeypatch.setattr(main_agents.github_pr, "list_pulls", lambda *a, **k: {"pulls": [pr]})
    preview = client.get(f"/api/workbench/main-agents/{agent_id}/acceptance-preview").json()
    assert preview["matched"] and preview["source"] == "github_pr"
    assert preview["pr_number"] == 88 and preview["pr_title"] == "匹配 PR"
    monkeypatch.setattr(main_agents.github_pr, "list_pulls", lambda *a, **k: {"pulls": []})
    preview = client.get(f"/api/workbench/main-agents/{agent_id}/acceptance-preview").json()
    assert preview["matched"] is False and preview["source"] == "issue"
    assert preview["pr_number"] is None
    assert "Requirement title" in preview["pr_title"] and "Closes #73" in preview["pr_body"]
    accepted = client.post(f"/api/workbench/main-agents/{agent_id}/accept", json={**{k: preview[k] for k in fields}, "create_pr": False})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["requirement"]["status"] == "ready"
    assert {key: accepted.json()["requirement"][key] for key in fields} == {key: preview[key] for key in fields}
    with client.app.state.connect() as conn:
        event = conn.execute("SELECT metadata FROM wb_main_agent_message WHERE agent_id=? ORDER BY rowid DESC LIMIT 1", (agent_id,)).fetchone()
    assert json.loads(event[0])["event"] == "accepted"


def test_acceptance_creates_real_pr_and_saves_details(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    card = client.post("/api/kanban", json={"title": "Create PR", "project_repo": str(root)}).json()
    with client.app.state.connect() as conn:
        conn.execute("UPDATE requirement SET status='doing',branch='feature/conflict',worktree=?,project_repo=?,github_number=73,github_url='https://github.test/issues/73' WHERE id=?", (str(worktree), str(root), card["id"]))
        conn.commit()
    agent_id = main_agents.ensure_for_requirement(client.app.state.connect, card["id"])["id"]
    monkeypatch.setattr(main_agents.github_pr, "list_pulls", lambda *a, **k: {"pulls": []})
    calls = []
    def create(conn, body):
        calls.append(body)
        return {"pull": {"number": 91, "html_url": "https://github.test/pr/91", "title": body.title,
                "body": body.body, "state": "open", "base": {"ref": body.base}, "head": {"ref": body.head}}
                }
    monkeypatch.setattr(main_agents.github_pr, "create_pull", create)
    response = client.post(f"/api/workbench/main-agents/{agent_id}/accept", json={"pr_title": "Feature", "pr_body": "Closes #73"})
    assert response.status_code == 200, response.text
    req = response.json()["requirement"]
    assert req["pr_number"] == 91 and req["pr_url"] == "https://github.test/pr/91"
    assert calls[0].push and calls[0].head == "feature/conflict"


def test_manual_merge_pr_cleans_worktree_and_completes_requirement(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    req_id = _requirement(client, root, worktree)
    session = client.post(f"/api/workbench/conflict-agents/from-requirement/{req_id}").json()["session"]
    client.put("/api/workbench/conflict-agents/config", json={"auto_cleanup_worktree": True})
    calls = []
    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", lambda conn, number, body: calls.append((number, body.method)) or {"merged": True, "worktree_cleanup": {"deleted": False}, "pull": {"html_url": "https://github.test/pr/42"}})
    response = client.post(f"/api/workbench/conflict-agents/sessions/{session['id']}/merge", json={"method": "squash"})
    assert response.status_code == 200, response.text
    assert calls == [(42, "squash")]
    assert response.json()["session"]["status"] == "merged_cleaned"
    assert response.json()["session"]["worktree_deleted"] == 1 and not worktree.exists()
    assert client.get("/api/kanban").json()[0]["status"] == "done"



def test_manual_merge_replaces_legacy_issue_number_with_real_pr(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    req_id = _requirement(client, root, worktree, pr_number=29, pr_url="")
    session = client.post(f"/api/workbench/conflict-agents/from-requirement/{req_id}").json()["session"]
    monkeypatch.setattr(conflict_agent.github_pr, "list_pulls", lambda *a, **k: {"pulls": []})
    created, merged = [], []

    def create_pull(conn, body):
        created.append(body)
        return {"pull": {"number": 36, "html_url": "https://github.test/pr/36", "title": body.title,
                "body": body.body, "state": "open", "base": {"ref": body.base},
                "head": {"ref": body.head}}
                }

    def merge_pull(conn, number, body):
        merged.append((number, body.method))
        return {"merged": True, "worktree_cleanup": {"deleted": False},
                "pull": {"html_url": "https://github.test/pr/36"}}

    monkeypatch.setattr(conflict_agent.github_pr, "create_pull", create_pull)
    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", merge_pull)
    response = client.post(f"/api/workbench/conflict-agents/sessions/{session['id']}/merge", json={"method": "merge"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(created) == 1 and created[0].head == "feature/conflict" and created[0].push
    assert merged == [(36, "merge")]
    assert data["session"]["pr_number"] == 36 and data["session"]["pr_url"] == "https://github.test/pr/36"
    assert data["session"]["status"] == "completed" and worktree.is_dir()
    assert {key: data[key] for key in ("session", "messages", "events", "merge")} .keys() == {"session", "messages", "events", "merge"}
    requirement = client.get("/api/kanban").json()[0]
    assert requirement["status"] == "done" and requirement["pr_number"] == 36


def test_auto_merge_pr_config_and_runner(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    req_id = _requirement(client, root, worktree)
    saved = client.put("/api/workbench/conflict-agents/config", json={"auto_merge_pr": True, "auto_cleanup_worktree": True})
    assert saved.status_code == 200 and saved.json()["config"]["auto_merge_pr"] == 1
    session = client.post(f"/api/workbench/conflict-agents/from-requirement/{req_id}").json()["session"]
    monkeypatch.setattr(conflict_agent, "_build_env_overrides", lambda *a, **k: {})
    monkeypatch.setattr(conflict_agent, "run_cli_harness", lambda **kwargs: SimpleNamespace(ok=True, text="solved", error="", status="completed"))
    merges = []
    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", lambda conn, number, body: merges.append(number) or {"merged": True, "worktree_cleanup": {"deleted": False}, "pull": {}})
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: kwargs["runner"]()
    response = client.post(f"/api/workbench/conflict-agents/sessions/{session['id']}/run", json={})
    assert response.status_code == 202, response.text
    assert merges == [42]
    state = client.get(f"/api/workbench/conflict-agents/sessions/{session['id']}").json()["session"]
    assert state["status"] == "merged_cleaned" and not worktree.exists()


def test_github_acceptance_status_survives_stale_issue_refresh(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, _ = _repo(tmp_path)
    card = client.post("/api/kanban", json={"title": "GitHub requirement", "project_repo": str(root)}).json()
    with client.app.state.connect() as conn:
        conn.execute("UPDATE requirement SET source='github',github_repo='owner/repo',github_number=73,status='doing' WHERE id=?", (card["id"],))
        conn.commit()

        calls = []
        def fake_update_issue(conn, repo, issue, *, remote):
            calls.append((repo, issue["status"], remote))
            return {"github_updated_at": "2026-12-19T00:00:00Z", "github_url": "https://github.test/issues/73"}
        monkeypatch.setattr(kanban.github_issues, "update_issue", fake_update_issue)
        accepted = kanban.update_requirement_pr(conn, card["id"], status="ready", pr_title="Demo")
        assert accepted["status"] == "ready"
        assert accepted["github_updated_at"] == "2026-12-19T00:00:00Z"
        assert calls and calls[0][1] == "ready"

        def issue(status):
            return {"github_repo": "owner/repo", "github_number": 73, "title": "GitHub requirement",
                    "detail": "", "status": status, "priority": "medium", "assignee": "",
                    "tags": [], "github_url": "https://github.test/issues/73",
                    "github_updated_at": "2026-12-19T00:01:00Z"}
        kanban.save_github_cards(conn, str(root), [issue("doing")])
        assert conn.execute("SELECT status FROM requirement WHERE id=?", (card["id"],)).fetchone()[0] == "ready"
        kanban.save_github_cards(conn, str(root), [issue("done")])
        assert conn.execute("SELECT status FROM requirement WHERE id=?", (card["id"],)).fetchone()[0] == "done"


def test_conflict_config_context_run_and_cleanup(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    req_id = _requirement(client, root, worktree)
    config = {"cli_id": "codex", "provider_mode": "third_party", "provider_id": "custom", "api_base_url": "https://api.example.test", "api_key": "secret-token", "api_key_hint": "token", "model": "model-x", "reasoning_effort": "high", "auto_test": True, "auto_commit_push": True, "auto_cleanup_worktree": True}
    saved = client.put("/api/workbench/conflict-agents/config", json=config)
    assert saved.status_code == 200, saved.text
    readback = client.get("/api/workbench/conflict-agents/config").json()["config"]
    assert all(readback[k] == v for k, v in config.items() if k != "api_key")
    assert "api_key_cipher" not in readback
    with client.app.state.connect() as conn:
        cipher = conn.execute("SELECT api_key_cipher FROM wb_conflict_agent_config WHERE id=1").fetchone()[0]
    assert cipher and b"secret-token" not in bytes(cipher)
    created = client.post(f"/api/workbench/conflict-agents/from-requirement/{req_id}")
    assert created.status_code == 200, created.text
    session = created.json()["session"]
    assert session["pr_title"] == "PR 冲突标题" and session["pr_body"] == "PR 描述中的验收要求"
    assert any(json.loads(m["metadata"]).get("event") == "pr_context_injected" for m in created.json()["messages"])

    captured = {}
    monkeypatch.setattr(conflict_agent, "_build_env_overrides", lambda conn, cli, cfg: captured.update(env_cfg=cfg) or {"TEST_KEY": "yes"})
    def fake_harness(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(ok=True, text="done", error="", status="completed")
    monkeypatch.setattr(conflict_agent, "run_cli_harness", fake_harness)
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: kwargs["runner"]()
    run = client.post(f"/api/workbench/conflict-agents/sessions/{session['id']}/run", json={"instruction": "额外要求", "provider_mode": "third_party", "provider_id": "override", "model": "run-model", "reasoning_effort": "medium"})
    assert run.status_code == 202, run.text
    call = captured
    assert "PR 冲突标题" in call["prompt"] and "PR 描述中的验收要求" in call["prompt"]
    assert "运行项目相关测试" in call["prompt"] and "git commit 并 git push" in call["prompt"]
    assert call["model"] == "run-model" and call["reasoning_effort"] == "medium"
    assert call["env_overrides"] == {"TEST_KEY": "yes"}
    assert call["env_cfg"]["provider_id"] == "override"
    protected = conflict_agent.cleanup_worktree_for_branch(str(root), worktree_path=str(root))
    assert not protected["deleted"] and protected["reason"] == "main_repo_protected"
    monkeypatch.setattr(github_pr, "get_pull", lambda *a, **k: {"pull": {
        "merged": True, "head": {"ref": "feature/conflict"}, "base": {"ref": "main"}}})
    completed = client.post(f"/api/workbench/conflict-agents/sessions/{session['id']}/complete", json={"force": True})
    assert completed.status_code == 200, completed.text
    assert not worktree.exists() and root.is_dir()
    assert completed.json()["session"]["status"] == "merged_cleaned"
    assert completed.json()["session"]["worktree_deleted"] == 1
    assert completed.json()["worktree_cleanup"]["deleted"] is True
    assert client.get("/api/kanban").json()[0]["status"] == "done"


def test_conflict_events_and_stream_json_result(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    req_id = _requirement(client, root, worktree)
    session = client.post(f"/api/workbench/conflict-agents/from-requirement/{req_id}").json()["session"]
    captured = {}
    def fake_harness(**kwargs):
        captured.update(kwargs)
        kwargs["on_event"]({"kind": "progress", "title": "CLI 输出", "detail": '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Bash","input":{"command":"git status"}},{"type":"text","text":"正在检查"}]}}'})
        kwargs["on_event"]({"kind": "progress", "title": "CLI 输出", "detail": '{"type":"result","result":"干净的最终总结"}'})
        return SimpleNamespace(ok=True, text="原始 JSON", error="", status="completed")
    monkeypatch.setattr(conflict_agent, "run_cli_harness", fake_harness)
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: kwargs["runner"]()
    resp = client.post(f"/api/workbench/conflict-agents/sessions/{session['id']}/run", json={"cli_id": "claude"})
    assert resp.status_code == 202, resp.text
    events = client.get(f"/api/workbench/conflict-agents/sessions/{session['id']}").json()["events"]
    assert any(e["kind"] == "tool_call" and "Bash" in e["title"] for e in events)
    assert any(e["kind"] == "text" and e["detail"] == "正在检查" for e in events)
    assert any(e["kind"] == "result" and e["detail"] == "干净的最终总结" for e in events)
    with client.app.state.connect() as conn:
        assert conn.execute("SELECT last_output FROM wb_conflict_session WHERE id=?", (session["id"],)).fetchone()[0] == "干净的最终总结"
    parsed = conflict_agent._parse_claude_stream_line('{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Read","input":{"file":"a"}},{"type":"text","text":"hello"}]}}')
    assert [e[0] for e in parsed] == ["tool_call", "text"]


def test_conflict_cancel_and_stale_session_recovery(tmp_path):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    req_id = _requirement(client, root, worktree)
    session = client.post(f"/api/workbench/conflict-agents/from-requirement/{req_id}").json()["session"]
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: kwargs
    run = client.post(f"/api/workbench/conflict-agents/sessions/{session['id']}/run", json={})
    assert run.status_code == 202
    cancelled = client.post(f"/api/workbench/conflict-agents/sessions/{session['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["session"]["status"] == "cancelled"
    assert cancelled.json()["session"]["last_error"] == "用户已取消执行"

    with client.app.state.connect() as conn:
        conn.execute("UPDATE wb_conflict_session SET status='running' WHERE id=?", (session["id"],))
        conn.commit()
    conflict_agent._ACTIVE_RUNS.pop(session["id"], None)
    fetched = client.get(f"/api/workbench/conflict-agents/sessions/{session['id']}").json()
    assert fetched["session"]["status"] == "failed"
    assert "上次执行已中断" in fetched["session"]["last_error"]


def test_cleanup_refuses_untracked_files_after_merge(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    req_id = _requirement(client, root, worktree)
    client.put("/api/workbench/conflict-agents/config", json={"auto_cleanup_worktree": True})
    session = client.post(f"/api/workbench/conflict-agents/from-requirement/{req_id}").json()["session"]
    (worktree / "notes.txt").write_text("keep")
    monkeypatch.setattr(github_pr, "merge_pull", lambda *a, **k: {"merged": True})
    reply = client.post(f"/api/workbench/conflict-agents/sessions/{session['id']}/merge", json={})
    assert reply.status_code == 200
    assert reply.json()["session"]["pr_state"] == "merged"
    assert not reply.json()["merge"]["worktree_cleanup"]["deleted"]
    assert (worktree / "notes.txt").read_text() == "keep"


def test_conflict_run_rejects_changed_branch_and_local_edits(tmp_path):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    req_id = _requirement(client, root, worktree)
    session = client.post(f"/api/workbench/conflict-agents/from-requirement/{req_id}").json()["session"]
    url = f"/api/workbench/conflict-agents/sessions/{session['id']}/run"
    (worktree / "README.md").write_text("local work")
    assert client.post(url, json={}).status_code == 409
    assert (worktree / "README.md").read_text() == "local work"
    _git(worktree, "switch", "-c", "different")
    _git(worktree, "commit", "-am", "local changes")
    assert client.post(url, json={}).status_code == 409

def test_conflict_models_follow_harness_catalog_and_preserve_saved_ids(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('model_catalog_json = "routes.json"', encoding="utf-8")
    catalog = tmp_path / "routes.json"
    catalog.write_text(json.dumps({"models": [{"slug": "local/one"}]}), encoding="utf-8")
    client = _client(tmp_path)
    root = "/api/workbench"
    assert client.put(root + "/conflict-agents/config", json={"cli_id": "codex", "model": "saved"}).is_success
    assert client.post(root + "/main-agent-rules/cli-presets", json={
        "base_executor_id": "codex", "display_name": "Local preset", "model": "preset",
    }).is_success

    def codex_models():
        response = client.get(root + "/conflict-agents/config")
        assert response.is_success, response.text
        return next(row["models"] for row in response.json()["clis"] if row["id"] == "codex")

    assert codex_models() == ["local/one", "preset", "saved"]
    catalog.write_text(json.dumps({"models": [{"slug": "local/two"}]}), encoding="utf-8")
    candidates = client.get(root + "/main-agent-rules").json()["candidates"]["cli"]
    assert next(row for row in candidates if row["id"] == "codex")["models"] == ["local/two", "preset"]
    assert codex_models() == ["local/two", "preset", "saved"]
