import json
import os
from pathlib import Path

import pytest

import conflict_preview


@pytest.fixture(autouse=True)
def _empty_preview_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(
        conflict_preview.tempfile,
        "gettempdir",
        lambda: str(tmp_path),
    )
    conflict_preview._PREVIEWS.clear()
    yield
    conflict_preview._PREVIEWS.clear()


class FakeProcess:
    def __init__(self, pid, returncode=None):
        self.pid = pid
        self.returncode = returncode

    def poll(self):
        return self.returncode

    def communicate(self, timeout=None):
        return None, None

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        self.returncode = 1

    def kill(self):
        self.returncode = 1


def _factory(monkeypatch):
    calls = []
    processes = []

    def popen(argv, **kwargs):
        build = len(argv) >= 3 and argv[1:3] == ["run", "build"]
        process = FakeProcess(100 + len(processes), 0 if build else None)
        processes.append(process)
        calls.append((argv, kwargs, process))
        return process

    monkeypatch.setattr(conflict_preview.subprocess, "Popen", popen)
    monkeypatch.setattr(conflict_preview, "_available_port", lambda: 43127)
    monkeypatch.setattr(conflict_preview, "_wait_ready", lambda *args: None)
    return calls, processes


def _flowpilot(root: Path):
    (root / "backend").mkdir()
    (root / "scripts").mkdir()
    (root / "frontend" / "dist").mkdir(parents=True)
    (root / "backend" / "main.py").write_text("app = None\n", encoding="utf-8")
    (root / "scripts" / "dev.ps1").write_text("# launcher\n", encoding="utf-8")
    (root / "frontend" / "dist" / "app.js").write_text("built\n", encoding="utf-8")
    (root / "frontend" / "app.js").write_text("source\n", encoding="utf-8")
    (root / "package.json").write_text(
        json.dumps({"scripts": {"dev": "vite"}}), encoding="utf-8"
    )
    now = 1_800_000_000
    os.utime(root / "frontend" / "app.js", (now, now))
    os.utime(root / "frontend" / "dist" / "app.js", (now + 10, now + 10))
    os.utime(root / "package.json", (now, now))


def test_flowpilot_uses_loopback_and_isolated_database(tmp_path, monkeypatch):
    root = tmp_path / "candidate"
    root.mkdir()
    _flowpilot(root)
    calls, _ = _factory(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-leak")

    result = conflict_preview.launch({"sid": "s-1", "worktree_path": root})

    assert result["url"] == "http://127.0.0.1:43127/"
    argv, kwargs, _ = calls[0]
    assert argv[-6:] == [
        "--app-dir",
        "backend",
        "--host",
        "127.0.0.1",
        "--port",
        "43127",
    ]
    assert "OPENAI_API_KEY" not in kwargs["env"]
    assert kwargs["env"]["FLOWPILOT_GITHUB_AUTO_SYNC"] == "0"
    database = Path(kwargs["env"]["FLOWPILOT_DB"])
    assert database.suffix == ".sqlite3"
    assert root not in database.parents
    assert kwargs["cwd"] == root
    assert kwargs["shell"] is False


def test_flowpilot_builds_stale_frontend_before_launch(tmp_path, monkeypatch):
    root = tmp_path / "candidate"
    root.mkdir()
    _flowpilot(root)
    now = 1_800_000_000
    os.utime(root / "frontend" / "app.js", (now + 20, now + 20))
    calls, _ = _factory(monkeypatch)
    monkeypatch.setattr(conflict_preview, "_resolve_npm", lambda: "npm")

    conflict_preview.launch({"sid": "s-build", "worktree_path": root})

    assert [call[0][1:3] for call in calls[:2]] == [
        ["run", "build"],
        ["-m", "uvicorn"],
    ]
    assert calls[0][1]["cwd"] == root


def test_build_failure_does_not_register_server(tmp_path, monkeypatch):
    root = tmp_path / "candidate"
    root.mkdir()
    _flowpilot(root)
    now = 1_800_000_000
    os.utime(root / "frontend" / "app.js", (now + 20, now + 20))
    calls, processes = _factory(monkeypatch)
    monkeypatch.setattr(conflict_preview, "_resolve_npm", lambda: "npm")

    def failed_popen(argv, **kwargs):
        process = FakeProcess(200, 2)
        calls.append((argv, kwargs, process))
        processes.append(process)
        return process

    monkeypatch.setattr(conflict_preview.subprocess, "Popen", failed_popen)

    with pytest.raises(RuntimeError, match="构建失败"):
        conflict_preview.launch({"sid": "s-fail", "worktree_path": root})
    assert len(calls) == 1


def test_fresh_frontend_is_not_rebuilt(tmp_path, monkeypatch):
    root = tmp_path / "candidate"
    root.mkdir()
    _flowpilot(root)
    calls, _ = _factory(monkeypatch)
    monkeypatch.setattr(
        conflict_preview,
        "_resolve_npm",
        lambda: (_ for _ in ()).throw(AssertionError("不应构建")),
    )

    conflict_preview.launch({"sid": "s-fresh", "worktree_path": root})
    assert len(calls) == 1


def test_generic_vite_script_gets_loopback_arguments(tmp_path, monkeypatch):
    root = tmp_path / "web"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps({"scripts": {"dev": "vite --mode test"}}), encoding="utf-8"
    )
    calls, _ = _factory(monkeypatch)
    monkeypatch.setattr(conflict_preview, "_resolve_npm", lambda: "npm")
    monkeypatch.setenv("GITHUB_TOKEN", "must-not-leak")

    conflict_preview.launch(
        {
            "sid": "web-1",
            "worktree_path": root,
            "command": "process.exit(1)",
        }
    )

    argv, kwargs, _ = calls[0]
    assert argv == [
        "npm",
        "run",
        "dev",
        "--",
        "--host",
        "127.0.0.1",
        "--port",
        "43127",
    ]
    assert kwargs["env"]["HOST"] == "127.0.0.1"
    assert kwargs["env"]["PORT"] == "43127"
    assert kwargs["env"]["BROWSER"] == "none"
    assert "GITHUB_TOKEN" not in kwargs["env"]
    assert kwargs["shell"] is False


def test_generic_start_script_uses_host_environment(tmp_path, monkeypatch):
    root = tmp_path / "web"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps({"scripts": {"start": "node server.js"}}), encoding="utf-8"
    )
    calls, _ = _factory(monkeypatch)
    monkeypatch.setattr(conflict_preview, "_resolve_npm", lambda: "npm")

    conflict_preview.launch({"sid": "web-start", "worktree_path": root})

    argv, kwargs, _ = calls[0]
    assert argv == ["npm", "start"]
    assert kwargs["env"]["HOST"] == "127.0.0.1"
    assert kwargs["env"]["PORT"] == "43127"


def test_launch_avoids_duplicate_process_and_stop_releases_it(tmp_path, monkeypatch):
    root = tmp_path / "web"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps({"scripts": {"dev": "vite"}}), encoding="utf-8"
    )
    calls, processes = _factory(monkeypatch)
    monkeypatch.setattr(conflict_preview, "_resolve_npm", lambda: "npm")
    terminated = []
    monkeypatch.setattr(
        conflict_preview,
        "_terminate_tree",
        lambda process: (terminated.append(process), setattr(process, "returncode", 0)),
    )

    first = conflict_preview.launch({"sid": "same", "worktree_path": root})
    second = conflict_preview.launch({"sid": "same", "worktree_path": root})

    assert first["url"] == second["url"]
    assert second["message"] == "候选版本已在运行。"
    assert len(calls) == 1
    assert conflict_preview.stop("same") == {"message": "候选版本已停止。"}
    assert terminated == [processes[0]]
    assert conflict_preview.stop("same") == {"message": "没有运行中的候选版本。"}


def test_exited_process_is_replaced_on_next_launch(tmp_path, monkeypatch):
    root = tmp_path / "web"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps({"scripts": {"dev": "vite"}}), encoding="utf-8"
    )
    calls, processes = _factory(monkeypatch)
    monkeypatch.setattr(conflict_preview, "_resolve_npm", lambda: "npm")

    conflict_preview.launch({"sid": "retry", "worktree_path": root})
    processes[0].returncode = 1
    conflict_preview.launch({"sid": "retry", "worktree_path": root})

    assert len(calls) == 2
    assert calls[0][2] is not calls[1][2]


def test_invalid_project_and_session_raise_runtime_error(tmp_path):
    root = tmp_path / "plain"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps({"scripts": {"test": "echo no"}}), encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="dev 或 start"):
        conflict_preview.launch({"sid": "plain", "worktree_path": root})
    with pytest.raises(RuntimeError, match="缺少候选会话字段"):
        conflict_preview.launch({"sid": "plain"})
    with pytest.raises(RuntimeError, match="缺少有效 sid"):
        conflict_preview.launch({"worktree_path": root})


def test_missing_worktree_raises_runtime_error(tmp_path):
    with pytest.raises(RuntimeError, match="不存在"):
        conflict_preview.launch(
            {"sid": "missing", "worktree_path": tmp_path / "missing"}
        )


def test_immediate_exit_raises_without_registering(tmp_path, monkeypatch):
    root = tmp_path / "web"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps({"scripts": {"dev": "vite"}}), encoding="utf-8"
    )
    calls = []

    def popen(argv, **kwargs):
        process = FakeProcess(301, 7)
        calls.append(process)
        return process

    monkeypatch.setattr(conflict_preview.subprocess, "Popen", popen)
    monkeypatch.setattr(conflict_preview, "_available_port", lambda: 43127)
    monkeypatch.setattr(conflict_preview, "_resolve_npm", lambda: "npm")

    with pytest.raises(RuntimeError, match="立即退出"):
        conflict_preview.launch({"sid": "exit", "worktree_path": root})
    assert len(calls) == 1


def test_stop_uses_tree_termination_and_checks_result(monkeypatch):
    process = FakeProcess(400)
    conflict_preview._PREVIEWS["sid"] = conflict_preview._Preview(
        process=process, url="http://127.0.0.1:1/"
    )

    def terminate(item):
        item.returncode = 0

    monkeypatch.setattr(conflict_preview, "_terminate_tree", terminate)
    assert conflict_preview.stop("sid")["message"] == "候选版本已停止。"
    assert conflict_preview._PREVIEWS == {}
