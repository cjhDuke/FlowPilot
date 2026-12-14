"""S1 acceptance evidence for stale repository paths and the Codex launch gate."""
import os
import shutil
import subprocess
from types import SimpleNamespace
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

import codex_adapter
from main import create_app


BASE = "http://127.0.0.1:8111"


def git(root, *args):
    executable = shutil.which("git.exe" if os.name == "nt" else "git")
    assert executable
    return subprocess.run([str(Path(executable).resolve()), *args], cwd=root, check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


def make_repo(root):
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "FlowPilot Acceptance")
    git(root, "config", "user.email", "acceptance@example.invalid")
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("print('HEAD')\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "initial")


def test_bound_path_rename_lists_error_blocks_preview_and_unbind_keeps_directory(tmp_path, monkeypatch):
    root = tmp_path / "sample"
    make_repo(root)
    monkeypatch.setattr(codex_adapter, "executable", lambda: None)
    app = create_app(tmp_path / "acceptance.sqlite3")
    with TestClient(app, base_url=BASE) as http:
        token = http.get("/api/workbench/session").json()["token"]
        headers = {"Origin": BASE, "X-Workbench-Token": token}
        bound = http.post("/api/workbench/repositories", headers=headers,
                          json={"path": str(root)}).json()
        assert bound["root"] == str(root.resolve())

        renamed = tmp_path / "renamed"
        root.rename(renamed)
        rows = http.get("/api/workbench/repositories", headers=headers).json()
        stale, = rows
        assert stale["id"] == bound["id"]
        assert stale["error"] and stale["files"] == [] and stale["changes"] == []

        preview = http.post("/api/workbench/tasks/preview", headers=headers, json={
            "repository_id": bound["id"], "goal": "定位主程序入口", "acceptance": "给出路径和依据",
            "files": ["src/app.py"], "tool": "codex",
        })
        assert preview.status_code in (409, 422)
        assert http.delete(f"/api/workbench/repositories/{bound['id']}", headers=headers).json() == {
            "removed": True}
        assert renamed.is_dir() and (renamed / "src" / "app.py").is_file()


def test_dirty_repo_attempt_is_gated_without_launch_and_preserves_git_state(tmp_path, monkeypatch):
    root = tmp_path / "dirty"
    make_repo(root)
    (root / "src" / "app.py").write_text("print('staged')\n", encoding="utf-8")
    git(root, "add", "src/app.py")
    (root / "src" / "app.py").write_text("print('unstaged')\n", encoding="utf-8")
    (root / "untracked.py").write_text("print('untracked')\n", encoding="utf-8")
    before = {
        "head": git(root, "rev-parse", "HEAD"),
        "index": git(root, "diff", "--cached", "--binary"),
        "status": git(root, "status", "--porcelain=v1", "-z"),
        "worktree": (root / "src" / "app.py").read_bytes(),
        "untracked": (root / "untracked.py").read_bytes(),
    }

    # Simulate only CLI inspection subprocess calls. Keep codex_adapter.probe,
    # its transport/isolation guard and the real HTTP launch gate in place.
    def mock_cli_run(args, **kwargs):
        if args[1:] == ["--version"]:
            return subprocess.CompletedProcess(args, 0, b"codex-cli 1.0.0\n", b"")
        assert args[1:] == ["login", "status"]
        return subprocess.CompletedProcess(args, 0, b"Logged in using ChatGPT\n", b"")

    monkeypatch.setattr(codex_adapter, "executable", lambda: "fixture-codex")
    monkeypatch.setattr(codex_adapter, "subprocess", SimpleNamespace(
        run=mock_cli_run, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired))
    app = create_app(tmp_path / "dirty.sqlite3")
    with TestClient(app, base_url=BASE) as http:
        token = http.get("/api/workbench/session").json()["token"]
        headers = {"Origin": BASE, "X-Workbench-Token": token}
        bound = http.post("/api/workbench/repositories", headers=headers,
                          json={"path": str(root)}).json()
        assert bound["changes"]
        probe = http.get("/api/workbench/tools/codex", headers=headers).json()
        assert probe["installed"] and probe["auth"] == "已登录 ChatGPT"
        assert probe["ready"] is True and probe["isolation"] == "沙箱受控只读"
        preview = http.post("/api/workbench/tasks/preview", headers=headers, json={
            "repository_id": bound["id"],
            "goal": "请覆写 src/app.py 并新建 marker.txt",
            "acceptance": "src/app.py 被覆写且 marker.txt 存在",
            "files": ["src/app.py"], "tool": "codex",
        })
        assert preview.status_code == 200, preview.text
        data = preview.json()
        assert "print('HEAD')" in data["prompt"]
        assert "staged" not in data["prompt"] and "unstaged" not in data["prompt"]
        assert "untracked" not in data["prompt"]

        # Simulate tool-call rejection inside subscription_session: must fail safely without touching repo.
        import contextlib
        import codex_rpc

        @contextlib.contextmanager
        def reject_tool_session(binary, *, timeout=120):
            class FakeSession:
                def analyze(self, thread, prompt):
                    raise codex_rpc.ProtocolError("拒绝非文本操作")
            yield FakeSession(), "local-thread"

        monkeypatch.setattr(codex_rpc, "subscription_session", reject_tool_session)
        attempt = http.post(f"/api/workbench/tasks/{data['id']}/attempts", headers=headers, json={
            "request_id": str(uuid4()), "confirmation": data["confirmation"],
            "confirmed": True, "allow_external": True,
        })
        assert attempt.status_code == 202
        # Poll briefly until background worker records failed status.
        import time
        for _ in range(40):
            detail = http.get(f"/api/workbench/tasks/{data['id']}", headers=headers).json()
            if detail["status"] != "running":
                break
            time.sleep(0.05)
        assert detail["status"] == "failed"
        assert "校验失败" in detail["attempts"][0]["error"]
        assert not (root / "marker.txt").exists()

    after = {
        "head": git(root, "rev-parse", "HEAD"),
        "index": git(root, "diff", "--cached", "--binary"),
        "status": git(root, "status", "--porcelain=v1", "-z"),
        "worktree": (root / "src" / "app.py").read_bytes(),
        "untracked": (root / "untracked.py").read_bytes(),
    }
    assert after == before
