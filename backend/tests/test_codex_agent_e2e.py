import json
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import change_agent
import codex_adapter
from main import create_app

BASE = "http://127.0.0.1:8765"


def _git(root: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return res.stdout.strip()


def _init_repo(root: Path) -> None:
    root.mkdir(parents=True)
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.com")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
    (root / "src" / "b.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "init")


@pytest.mark.parametrize("exit_code", [0, 1])
def test_s1_codex_agent_autonomous_without_selecting_files(tmp_path, monkeypatch, exit_code):
    repo = tmp_path / "repo"
    _init_repo(repo)
    # Dirty working tree must remain untouched.
    (repo / "src" / "a.py").write_text("DIRTY_LOCAL_EDIT\n", encoding="utf-8")

    monkeypatch.setattr(codex_adapter, "probe", lambda: dict(
        installed=True, version="codex-cli 0.177.3", launch="可启动",
        auth="已登录 ChatGPT", transport="app-server", isolation="独立只读工作树 Agent",
        ready=True, completed="未核验", checked_at="2026-12-14T00:00:00Z", reason="",
    ))

    real_run = subprocess.run
    calls = []

    def fake_cli(cmd, **kwargs):
        if cmd[0] != "fixture-codex":
            return real_run(cmd, **kwargs)
        calls.append((Path(cmd[cmd.index("-C") + 1]), kwargs["input"].decode()))
        report = json.dumps({
            "summary": "自主探索发现 src/a.py 和 src/b.py",
            "references": [
                {"path": "src/a.py", "line": 1, "reason": "入口函数"},
                {"path": "src/b.py", "line": 1, "reason": "常量定义"},
            ],
            "plan": ["扩展 greet 函数"],
            "checks": ["运行单元测试"],
            "unknowns": [],
        }, ensure_ascii=False)

        Path(cmd[cmd.index("-o") + 1]).write_text(report, encoding="utf-8")
        return subprocess.CompletedProcess(cmd, exit_code, b"", b"private stderr")

    monkeypatch.setattr(codex_adapter, "executable", lambda: "fixture-codex")
    monkeypatch.setattr(subprocess, "run", fake_cli)

    app = create_app(tmp_path / "s1.db")
    with TestClient(app, base_url=BASE) as http:
        token = http.get("/api/workbench/session").json()["token"]
        headers = {"Origin": BASE, "X-Workbench-Token": token}
        bound = http.post("/api/workbench/repositories", headers=headers, json={"path": str(repo)}).json()

        # No files selected!
        preview = http.post("/api/workbench/tasks/preview", headers=headers, json={
            "repository_id": bound["id"],
            "goal": "分析项目结构",
            "tool": "codex",
        })
        assert preview.status_code == 200, preview.text
        pdata = preview.json()
        assert "自主探索" in pdata["prompt"]

        launch = http.post(f"/api/workbench/tasks/{pdata['id']}/attempts", headers=headers, json={
            "request_id": str(uuid4()),
            "confirmation": pdata["confirmation"],
            "confirmed": True,
            "allow_external": True,
        })
        assert launch.status_code == 202, launch.text

        for _ in range(200):
            detail = http.get(f"/api/workbench/tasks/{pdata['id']}", headers=headers).json()
            if detail["status"] != "running":
                break
            time.sleep(0.05)

        assert len(calls) == 1
        worktree, prompt = calls[0]
        assert worktree != repo and not worktree.exists()
        assert "用户未指定具体文件" in prompt
        assert (repo / "src" / "a.py").read_text(encoding="utf-8") == "DIRTY_LOCAL_EDIT\n"
        if exit_code:
            assert detail["status"] == "failed", detail
            assert not detail["attempts"][0].get("report")
            assert "private stderr" not in str(detail)
            return
        assert detail["status"] == "completed", detail
        refs = detail["attempts"][0]["report"]["references"]
        assert {r["path"] for r in refs} == {"src/a.py", "src/b.py"}


def test_s2_codex_agent_isolated_multifile_edit_and_deliver(tmp_path, monkeypatch):
    repo = tmp_path / "repo2"
    _init_repo(repo)
    # Keep dirty edit in user's working tree to ensure isolation.
    (repo / "src" / "a.py").write_text("USER_UNCOMMITTED_WORK\n", encoding="utf-8")

    monkeypatch.setattr(codex_adapter, "probe", lambda: dict(
        installed=True, version="codex-cli 0.177.3", launch="可启动",
        auth="已登录 ChatGPT", transport="app-server", isolation="独立只读工作树 Agent",
        ready=True, completed="未核验", checked_at="2026-12-14T00:00:00Z", reason="",
    ))

    def fake_execute_codex(workspace, task, timeout=300):
        wt = Path(workspace)
        (wt / "src" / "a.py").write_text("def greet():\n    return 'hi world'\n", encoding="utf-8")
        (wt / "src" / "b.py").write_text("VALUE = 42\n", encoding="utf-8")
        (wt / "src" / "c.py").write_text("NEW_FILE = True\n", encoding="utf-8")
        return "已修改 src/a.py、src/b.py 并新增 src/c.py。"

    monkeypatch.setattr(change_agent, "execute_codex", fake_execute_codex)

    app = create_app(tmp_path / "s2.db")
    with TestClient(app, base_url=BASE) as http:
        token = http.get("/api/workbench/session").json()["token"]
        headers = {"Origin": BASE, "X-Workbench-Token": token}
        bound = http.post("/api/workbench/repositories", headers=headers, json={"path": str(repo)}).json()

        # Preview without selection or ops!
        preview = http.post("/api/workbench/changes/preview", headers=headers, json={
            "repository_id": bound["id"],
            "goal": "更新问候语并新增 c.py",
            "executor": "codex",
            "target": "flowpilot/test-agent",
        })
        assert preview.status_code == 200, preview.text
        task = preview.json()
        assert task["executor"] == "codex"

        run = http.post(f"/api/workbench/changes/{task['id']}/attempts", headers=headers, json={
            "request_id": str(uuid4()),
            "digest": task["digest"],
            "confirmed": True,
            "allow_external": True,
        })
        assert run.status_code == 200, run.text

        for _ in range(200):
            detail = http.get(f"/api/workbench/changes/{task['id']}", headers=headers).json()
            if detail["status"] != "running":
                break
            time.sleep(0.05)

        assert detail["status"] == "produced", detail
        assert "src/a.py" in detail["summary"]

        diff = http.get(f"/api/workbench/changes/{task['id']}/diff", headers=headers).json()
        changed_paths = {f["path"]: f["kind"] for f in diff["files"]}
        assert changed_paths == {"src/a.py": "modify", "src/b.py": "modify", "src/c.py": "add"}

        from test_changes_api import manual_approval
        approval = manual_approval(http, detail, headers)
        accepted = http.post(f"/api/workbench/changes/{task['id']}/accept", headers=headers, json={
            "request_id": str(uuid4()),
            "digest": detail["digest"],
            "approval": approval,
            "confirmed": True,
            "allow_external": True,
        })
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["status"] == "accepted"
        assert _git(repo, "rev-parse", "refs/heads/flowpilot/test-agent") == detail["candidate"]
        # User's uncommitted work in main worktree is untouched!
        assert (repo / "src" / "a.py").read_text(encoding="utf-8") == "USER_UNCOMMITTED_WORK\n"
