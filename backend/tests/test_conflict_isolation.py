import os
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

import conflict_agent
import conflict_cli_workspace


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


@pytest.fixture
def workspace(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "conflict/pr-1")
    _git(repo, "config", "user.email", "flowpilot@example.test")
    _git(repo, "config", "user.name", "FlowPilot Test")
    (repo / ".gitignore").write_text(".venv/\nnode_modules/\n*.log\n", encoding="utf-8")
    (repo / "app.txt").write_text("base\n", encoding="utf-8")
    (repo / "shared").mkdir()
    (repo / "shared" / "helper.py").write_text("value = 1\n", encoding="utf-8")
    (repo / "frontend").mkdir()
    (repo / "frontend" / "ui-smoke.cjs").write_text("old()\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "app.txt", "shared/helper.py", "frontend/ui-smoke.cjs")
    _git(repo, "commit", "-m", "base")
    (repo / ".venv").mkdir()
    (repo / ".venv" / "pyvenv.cfg").write_text("home = test\n", encoding="utf-8")

    db = sqlite3.connect(tmp_path / "conflict.sqlite3")
    db.row_factory = sqlite3.Row
    conflict_agent._init(db)
    db.execute(
        "INSERT INTO wb_conflict_session("
        "id,requirement_id,repo_root,worktree_path,branch,created,updated"
        ") VALUES(?,?,?,?,?,?,?)",
        (
            "sid", "req-1", str(repo), str(repo), "conflict/pr-1",
            "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z",
        ),
    )
    db.commit()
    session = dict(db.execute(
        "SELECT * FROM wb_conflict_session WHERE id='sid'",
    ).fetchone())
    lease = SimpleNamespace(sid="sid", version=1, check=lambda _: None)
    report = {"head": conflict_cli_workspace._git(repo, "rev-parse", "HEAD").strip()}
    try:
        yield repo, conflict_cli_workspace.isolated(db, lease, session, report)
    finally:
        db.close()


def test_agent_clone_reuses_dependencies_without_copying_the_target(workspace):
    repo, isolated = workspace
    with isolated as (clone, _):
        assert (clone / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8") == "home = test\n"
        clone_path = clone

    assert not clone_path.exists()
    assert (repo / ".venv" / "pyvenv.cfg").exists()


def test_cross_directory_correction_only_restores_agent_edits(workspace, monkeypatch):
    repo, isolated = workspace
    (repo / "app.txt").write_text("merged\n", encoding="utf-8")
    _git(repo, "add", "app.txt")
    calls = []
    run = conflict_cli_workspace.git_tree._run

    def record(root, args, **kwargs):
        calls.append(args)
        return run(root, args, **kwargs)

    with isolated as (clone, apply):
        helper = clone / "shared" / "helper.py"
        helper.write_text("<<<<<<< unfinished\n", encoding="utf-8")
        with pytest.raises(conflict_cli_workspace.CorrectableEdit, match="冲突标记"):
            apply()
        assert (repo / "shared" / "helper.py").read_text() == "value = 1\n"
        helper.write_text("value = 2\n", encoding="utf-8")
        (clone / "draft.txt").write_text("draft", encoding="utf-8")
        (clone / "build.log").write_text("local", encoding="utf-8")
        monkeypatch.setattr(conflict_cli_workspace.git_tree, "_run", record)
        apply()
    assert (repo / "app.txt").read_text() == "merged\n"
    assert (repo / "shared" / "helper.py").read_text() == "value = 2\n"
    assert not (repo / "draft.txt").exists() and not (repo / "build.log").exists()
    restore, = [args for args in calls if "restore" in args]
    assert restore[restore.index("--") + 1:] == ["shared/helper.py"]
    assert not any("--others" in args or "--diff-filter=U" in args for args in calls)


def test_staged_draft_and_concurrent_user_edit_are_rejected(workspace):
    repo, isolated = workspace
    with isolated as (clone, apply):
        (clone / "app.txt").write_text("agent\n", encoding="utf-8")
        (repo / "app.txt").write_text("user\n", encoding="utf-8")
        with pytest.raises(RuntimeError, match="工作树发生变化"):
            apply()
        (clone / "draft.txt").write_text("draft", encoding="utf-8")
        _git(clone, "add", "draft.txt")
        with pytest.raises(RuntimeError, match="暂存区"):
            apply()
    assert (repo / "app.txt").read_text() == "user\n"
    assert not (repo / "draft.txt").exists()


def test_real_unmerged_index_keeps_stages_until_resolution(workspace):
    repo, isolated = workspace
    # Populate Git's three stages directly, without a second branch or a remote.
    def blob(text):
        return subprocess.check_output(
            ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
            input=text.encode(),
        ).decode().strip()

    stages = [blob(text) for text in ("common\n", "base\n", "other\n")]
    entries = [f"0 {'0' * 40}\tapp.txt\n"]
    entries.extend(f"100644 {oid} {i}\tapp.txt\n" for i, oid in enumerate(stages, 1))
    subprocess.run(["git", "-C", str(repo), "update-index", "--index-info"],
                   input="".join(entries).encode(), check=True)
    (repo / "app.txt").write_text("<<<<<<< ours\nbase\n=======\nother\n>>>>>>> theirs\n")
    with isolated as (clone, apply):
        assert conflict_cli_workspace._git(clone, "show", ":3:app.txt").strip() == "other"
        with pytest.raises(conflict_cli_workspace.CorrectableEdit, match="未标记为已解决"):
            apply()
        (clone / "app.txt").write_text("base\nother\n")
        (clone / "shared" / "helper.py").write_text("value = 3\n")
        apply()
    assert not conflict_cli_workspace._git(repo, "ls-files", "-u")
    assert (repo / "app.txt").read_text() == "base\nother\n"
    assert (repo / "shared" / "helper.py").read_text() == "value = 3\n"


@pytest.mark.skipif(os.name != "nt", reason="Windows exclusive file sharing")
def test_windows_locked_smoke_file_recovers_without_restaging_merged_files(workspace, monkeypatch):
    import ctypes
    from ctypes import wintypes

    repo, isolated = workspace
    for i in range(24):
        (repo / "shared" / f"merged{i}.js").write_text("merged()\n")
    _git(repo, "add", "shared")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    calls = []
    run = conflict_cli_workspace.git_tree._run

    def record(path, args, **kwargs):
        result = run(path, args, **kwargs)
        if "add" in args or "restore" in args:
            assert args[args.index("--") + 1:] == ["frontend/ui-smoke.cjs"]
            calls.append((args[1], result.returncode, result.stderr))
        return result

    with isolated as (clone, apply):
        smoke = clone / "frontend" / "ui-smoke.cjs"
        smoke.write_text("current()\n")
        handle = create(str(smoke), 0x80000000, 0, None, 3, 128, None)
        assert handle != wintypes.HANDLE(-1).value

        def release(*_):
            nonlocal handle
            if handle is not None:
                kernel.CloseHandle(handle)
                handle = None

        monkeypatch.setattr(conflict_cli_workspace, "sleep", release)
        monkeypatch.setattr(conflict_cli_workspace.git_tree, "_run", record)
        try:
            apply()
        finally:
            release()
    assert [item[:2] for item in calls] == [("add", 128), ("add", 0), ("restore", 0)]
    assert b"ui-smoke.cjs" in calls[0][2]
    assert (repo / "frontend" / "ui-smoke.cjs").read_text() == "current()\n"
    assert len(conflict_cli_workspace._paths(repo, "diff", "--cached", "--name-only", "-z")) == 25


@pytest.mark.parametrize("reason, attempts", [
    ("Permission denied", 4), ("No space left on device", 1),
])
def test_staging_failure_preserves_cause_and_limits_retries(monkeypatch, tmp_path, reason, attempts):
    calls, guards = [], []
    stderr = (f'error: open("frontend/ui-smoke.cjs"): {reason} token=hidden-value\n'
              "error: unable to index file 'frontend/ui-smoke.cjs'\nfatal: updating files failed")

    def fail(path, args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=128, stderr=stderr.encode())

    monkeypatch.setattr(conflict_cli_workspace.git_tree, "_run", fail)
    monkeypatch.setattr(conflict_cli_workspace, "sleep", lambda _: None)
    with pytest.raises(RuntimeError) as error:
        conflict_cli_workspace._stage_edits(
            tmp_path, {"frontend/ui-smoke.cjs"}, {}, lambda: guards.append(True))
    message = str(error.value)
    assert len(calls) == attempts and len(guards) == attempts - 1
    assert all("add" in args for args in calls)
    assert "git add" in message and "frontend/ui-smoke.cjs" in message and reason in message
    assert "hidden-value" not in message
