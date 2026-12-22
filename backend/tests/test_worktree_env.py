import sqlite3
import subprocess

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

    with pytest.raises(HTTPException, match="存在未提交、未跟踪或忽略的文件"):
        main_agents.remove_clean_worktree(conn, str(repo), str(target), "topic/ignored")

    assert (target / "local-only.txt").is_file()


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
