from pathlib import Path
import sqlite3
import subprocess
import sys
import types

import pytest
from fastapi import HTTPException

import git_tree
import main_agents
import worktree_env


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                            text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def repository(tmp_path):
    repo = tmp_path / "demo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "FlowPilot Test")
    git(repo, "config", "user.email", "test@example.com")
    (repo / ".gitignore").write_text(".venv/\nnode_modules/\nlocal-only.txt\n", encoding="utf-8")
    (repo / "README.md").write_text("initial\n", encoding="utf-8")
    git(repo, "add", ".gitignore", "README.md")
    git(repo, "commit", "-m", "initial commit")
    (repo / ".venv").mkdir()
    (repo / ".venv" / "pyvenv.cfg").write_text("home = python\n", encoding="utf-8")
    (repo / "node_modules" / "demo").mkdir(parents=True)
    (repo / "node_modules" / "demo" / "index.js").write_text("export {}\n", encoding="utf-8")
    return repo


def test_link_and_unlink_shared_env(repository, tmp_path):
    main = repository
    tree = tmp_path / "manual"
    tree.mkdir()
    (tree / ".venv").mkdir()
    (tree / ".venv" / "own.txt").write_text("own", encoding="utf-8")

    assert worktree_env.link_shared_env(main, tree) == ["node_modules"]
    assert (tree / "node_modules" / "demo" / "index.js").is_file()
    assert (tree / ".venv" / "own.txt").read_text(encoding="utf-8") == "own"
    assert worktree_env.link_shared_env(main, tree) == []

    ignored = b".venv/\nnode_modules/\nbuild/\n"
    assert worktree_env.unexpected_ignored(tree, ignored) == [".venv/", "build/"]

    assert worktree_env.unlink_shared_env(tree) == ["node_modules"]
    assert not (tree / "node_modules").exists()
    assert (main / "node_modules" / "demo" / "index.js").is_file()
    assert (tree / ".venv" / "own.txt").is_file()
    assert worktree_env.unlink_shared_env(tree) == []


def test_create_and_delete_worktree_share_env(repository, tmp_path):
    repo = repository
    target = tmp_path / "topic-worktree"

    created = git_tree.create_worktree(
        str(repo), path=str(target), branch="topic/env", create=True, start="HEAD",
    )

    assert set(created["shared_env"]) == {".venv", "node_modules"}
    assert (target / ".venv" / "pyvenv.cfg").is_file()
    assert (target / "node_modules" / "demo" / "index.js").is_file()
    assert git_tree._status(str(repo), str(target)) == 0

    removed = git_tree.delete_worktree(str(repo), path=str(target))
    assert removed["branch"] == "topic/env"
    assert not target.exists()
    assert (repo / ".venv" / "pyvenv.cfg").is_file()
    assert (repo / "node_modules" / "demo" / "index.js").is_file()


def test_remove_clean_worktree_accepts_shared_env(repository, tmp_path):
    repo = repository
    target = tmp_path / "topic-clean"
    git_tree.create_worktree(
        str(repo), path=str(target), branch="topic/clean", create=True, start="HEAD",
    )
    (target / "__pycache__").mkdir()
    (target / "__pycache__" / "module.cpython-311.pyc").write_bytes(b"bytecode")
    (target / ".pytest_cache").mkdir()
    (target / ".pytest_cache" / "README.md").write_text("cache", encoding="utf-8")
    (target / "stray.pyc").write_bytes(b"bytecode")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE wb_main_agent (id TEXT PRIMARY KEY, worktree_path TEXT, status TEXT);
        CREATE TABLE wb_main_agent_task (agent_id TEXT, status TEXT);
    """)

    main_agents.remove_clean_worktree(conn, str(repo), str(target), "topic/clean")

    assert not target.exists()
    assert (repo / "node_modules" / "demo" / "index.js").is_file()


def test_remove_clean_worktree_still_blocks_other_ignored_files(repository, tmp_path):
    repo = repository
    target = tmp_path / "topic-ignored"
    git_tree.create_worktree(
        str(repo), path=str(target), branch="topic/ignored", create=True, start="HEAD",
    )
    (target / "local-only.txt").write_text("keep me\n", encoding="utf-8")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE wb_main_agent (id TEXT PRIMARY KEY, worktree_path TEXT, status TEXT);
        CREATE TABLE wb_main_agent_task (agent_id TEXT, status TEXT);
    """)

    with pytest.raises(HTTPException) as caught:
        main_agents.remove_clean_worktree(conn, str(repo), str(target), "topic/ignored")

    message = str(caught.value.detail)
    assert "其他忽略文件（1 项）" in message
    assert "- local-only.txt" in message
    assert (target / "local-only.txt").is_file()


def test_remove_clean_worktree_lists_blockers_by_category_and_keeps_caches(
    repository, tmp_path,
):
    repo = repository
    (repo / ".git" / "info" / "exclude").write_text(
        "ignored-*\n", encoding="utf-8",
    )
    target = tmp_path / "topic-many"
    git_tree.create_worktree(
        str(repo), path=str(target), branch="topic/many",
        create=True, start="HEAD",
    )
    (target / "README.md").write_text("changed\n", encoding="utf-8")
    for index in range(10):
        (target / f"untracked-{index:02d}.txt").write_text(
            "keep\n", encoding="utf-8",
        )
    for index in range(9):
        (target / f"ignored-{index:02d}.txt").write_text(
            "keep\n", encoding="utf-8",
        )
    (target / "__pycache__").mkdir()
    (target / "__pycache__" / "module.pyc").write_bytes(b"bytecode")
    (target / ".pytest_cache").mkdir()
    (target / ".pytest_cache" / "meta.json").write_text("{}", encoding="utf-8")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE wb_main_agent (id TEXT PRIMARY KEY, worktree_path TEXT, status TEXT);
        CREATE TABLE wb_main_agent_task (agent_id TEXT, status TEXT);
    """)

    with pytest.raises(HTTPException) as caught:
        main_agents.remove_clean_worktree(
            conn, str(repo), str(target), "topic/many",
        )

    message = str(caught.value.detail)
    assert "未提交改动（1 项）" in message
    assert "- README.md" in message
    assert "未跟踪文件（10 项）" in message
    assert "- untracked-00.txt" in message
    assert "- untracked-07.txt" in message
    assert "其余 2 项未列出" in message
    assert "其他忽略文件（9 项）" in message
    assert "- ignored-00.txt" in message
    assert "其余 1 项未列出" in message
    assert (target / "__pycache__" / "module.pyc").is_file()
    assert (target / ".pytest_cache" / "meta.json").is_file()
    assert (repo / "node_modules" / "demo" / "index.js").is_file()


def test_remove_clean_worktree_stops_when_cache_cleanup_fails(
    repository, tmp_path, monkeypatch,
):
    repo = repository
    target = tmp_path / "topic-cache-error"
    git_tree.create_worktree(
        str(repo), path=str(target), branch="topic/cache-error",
        create=True, start="HEAD",
    )
    (target / "__pycache__").mkdir()
    (target / "__pycache__" / "module.pyc").write_bytes(b"bytecode")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE wb_main_agent (id TEXT PRIMARY KEY, worktree_path TEXT, status TEXT);
        CREATE TABLE wb_main_agent_task (agent_id TEXT, status TEXT);
    """)

    def fail_cleanup(_target):
        raise worktree_env.PythonCacheCleanupError(
            "__pycache__/module.pyc", "文件被占用",
        )

    monkeypatch.setattr(worktree_env, "remove_python_caches", fail_cleanup)
    with pytest.raises(HTTPException) as caught:
        main_agents.remove_clean_worktree(
            conn, str(repo), str(target), "topic/cache-error",
        )

    message = str(caught.value.detail)
    assert "已停止移除工作树" in message
    assert "__pycache__/module.pyc" in message
    assert "文件被占用" in message
    assert target.is_dir()
    assert (target / "node_modules").is_dir()
    assert (repo / "node_modules" / "demo" / "index.js").is_file()


def test_remove_python_caches_reports_failed_path(
    repository, tmp_path, monkeypatch,
):
    repo = repository
    target = tmp_path / "topic-cache-path"
    git_tree.create_worktree(
        str(repo), path=str(target), branch="topic/cache-path",
        create=True, start="HEAD",
    )
    (target / "__pycache__").mkdir()
    (target / "__pycache__" / "module.pyc").write_bytes(b"bytecode")

    def fail_on_cache(_path):
        raise PermissionError("拒绝访问")

    monkeypatch.setattr(worktree_env, "_remove_path_safely", fail_on_cache)
    with pytest.raises(worktree_env.PythonCacheCleanupError) as caught:
        worktree_env.remove_python_caches(target)

    assert caught.value.path == "__pycache__"
    assert "拒绝访问" in caught.value.reason
    assert target.is_dir()


def test_repair_windows_access_grants_via_codex_sandbox(tmp_path, monkeypatch):
    worktree = tmp_path / "wt"
    cache = worktree / ".pytest_cache"
    cache.mkdir(parents=True)
    monkeypatch.setattr(worktree_env, "_WINDOWS", True)
    monkeypatch.setenv("USERNAME", "desktop")
    monkeypatch.setenv("USERDOMAIN", "PC")
    monkeypatch.setitem(
        sys.modules,
        "codex_adapter",
        types.SimpleNamespace(executable=lambda: r"C:\codex\codex.exe"),
    )
    captured = {}

    def fake_run(args, **kwargs):
        captured["args"] = args
        captured["cwd"] = kwargs.get("cwd")
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(worktree_env, "_collect_denied_paths", lambda target, limit=32: [Path(target)])
    monkeypatch.setattr(worktree_env.subprocess, "run", fake_run)

    assert worktree_env.repair_windows_access(cache, worktree) is True
    assert "sandbox" in captured["args"]
    assert captured["cwd"] == str(worktree)
    assert "icacls" in captured["args"][-1]
    assert "PC\\desktop" in captured["args"][-1]


def test_removal_confirmation_repairs_denied_path_and_rehashes(tmp_path, monkeypatch):
    tree = tmp_path / "wt"
    cache = tree / ".pytest_cache"
    cache.mkdir(parents=True)
    (cache / "README.md").write_text("cache", encoding="utf-8")
    issues = {
        "uncommitted": [],
        "untracked": [],
        "ignored": [".pytest_cache/"],
    }
    original_hash = worktree_env._hash_removal_path
    attempts = {"count": 0}

    def flaky_hash(hasher, root, relative, **kwargs):
        if relative.rstrip("/") == ".pytest_cache":
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise PermissionError(
                    13,
                    "拒绝访问",
                    str(Path(root) / relative.rstrip("/")),
                )
        return original_hash(hasher, root, relative, **kwargs)

    repaired = []

    def fake_repair(path, worktree=None):
        repaired.append((Path(path).resolve(), Path(worktree).resolve()))
        return True

    monkeypatch.setattr(worktree_env, "_hash_removal_path", flaky_hash)
    monkeypatch.setattr(worktree_env, "repair_windows_access", fake_repair)

    confirmation = worktree_env.removal_confirmation(tree, issues)

    assert attempts["count"] == 2
    assert repaired == [(cache.resolve(), tree.resolve())]
    assert confirmation["scope"] == {
        "untracked": [],
        "ignored": [".pytest_cache/"],
    }
    assert confirmation["count"] == 1
    assert tree.is_dir()

    monkeypatch.setattr(worktree_env, "_hash_removal_path", original_hash)
    baseline = worktree_env.removal_confirmation(tree, issues)
    assert confirmation["token"] == baseline["token"]
    assert confirmation["message"] == baseline["message"]


def test_removal_confirmation_reports_actionable_error_when_repair_fails(
    tmp_path, monkeypatch,
):
    tree = tmp_path / "wt"
    cache = tree / ".pytest_cache"
    cache.mkdir(parents=True)
    (cache / "README.md").write_text("cache", encoding="utf-8")
    issues = {
        "uncommitted": [],
        "untracked": [],
        "ignored": [".pytest_cache/"],
    }

    def always_denied(_hasher, root, relative, **_kwargs):
        raise PermissionError(13, "拒绝访问", str(Path(root) / relative.rstrip("/")))

    repaired = []

    def failed_repair(path, worktree=None):
        repaired.append((Path(path).resolve(), Path(worktree).resolve()))
        return False

    monkeypatch.setattr(worktree_env, "_hash_removal_path", always_denied)
    monkeypatch.setattr(worktree_env, "repair_windows_access", failed_repair)

    with pytest.raises(worktree_env.WorktreeRemovalError) as caught:
        worktree_env.removal_confirmation(tree, issues)

    message = str(caught.value)
    assert ".pytest_cache" in message
    assert "Codex 沙箱" in message
    assert "未删除任何内容" in message
    assert "重试" in message
    assert repaired == [(cache.resolve(), tree.resolve())]
    assert cache.is_dir()


def test_remove_python_caches_retries_after_acl_repair(repository, tmp_path, monkeypatch):
    repo = repository
    target = tmp_path / "topic-cache-acl"
    git_tree.create_worktree(
        str(repo), path=str(target), branch="topic/cache-acl",
        create=True, start="HEAD",
    )
    (target / ".pytest_cache").mkdir()
    (target / ".pytest_cache" / "README.md").write_text("cache", encoding="utf-8")

    real_remove = worktree_env._remove_path_safely
    attempts = {"count": 0}
    cache_path = target / ".pytest_cache"

    def flaky_remove(path):
        if Path(path) == cache_path:
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise PermissionError("拒绝访问")
        real_remove(path)

    repaired = {"count": 0}

    def fake_repair(path, worktree=None):
        repaired["count"] += 1
        return True

    monkeypatch.setattr(worktree_env, "_remove_path_safely", flaky_remove)
    monkeypatch.setattr(worktree_env, "repair_windows_access", fake_repair)

    removed = worktree_env.remove_python_caches(target)

    assert ".pytest_cache" in removed
    assert repaired["count"] == 1
    assert attempts["count"] == 2
    assert not (target / ".pytest_cache").exists()


def test_git_tree_delete_cleans_caches_and_blocks_other_content(
    repository, tmp_path,
):
    repo = repository
    clean = tmp_path / "topic-tree-clean"
    git_tree.create_worktree(
        str(repo), path=str(clean), branch="topic/tree-clean",
        create=True, start="HEAD",
    )
    (clean / "__pycache__").mkdir()
    (clean / "__pycache__" / "module.pyc").write_bytes(b"bytecode")
    git_tree.delete_worktree(str(repo), path=str(clean))
    assert not clean.exists()

    blocked = tmp_path / "topic-tree-blocked"
    git_tree.create_worktree(
        str(repo), path=str(blocked), branch="topic/tree-blocked",
        create=True, start="HEAD",
    )
    (blocked / "local-only.txt").write_text("keep\n", encoding="utf-8")
    with pytest.raises(git_tree.GitError) as caught:
        git_tree.delete_worktree(str(repo), path=str(blocked))

    message = str(caught.value)
    assert "其他忽略文件（1 项）" in message
    assert "- local-only.txt" in message
    assert blocked.is_dir()


def test_link_worktrees_backfills_existing_worktrees(repository, tmp_path):
    repo = repository
    first = tmp_path / "first"
    second = tmp_path / "second"
    git(repo, "worktree", "add", "-b", "topic/first", str(first), "HEAD")
    git(repo, "worktree", "add", "-b", "topic/second", str(second), "HEAD")

    linked = worktree_env.link_worktrees(repo)

    assert set(linked) == {str(first), str(second)}
    assert all(set(names) == {".venv", "node_modules"} for names in linked.values())
    assert (first / "node_modules" / "demo" / "index.js").is_file()
    assert worktree_env.link_worktrees(repo) == {}
