import os
import subprocess
from pathlib import Path

import pytest

import runtime_isolation


def _git(path, *args):
    subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _linked_worktree(tmp_path):
    main = tmp_path / "FlowPilot"
    worktree = tmp_path / "fix-isolated-runtime"
    main.mkdir()
    _git(main, "init", "-b", "main")
    _git(main, "config", "user.name", "FlowPilot Test")
    _git(main, "config", "user.email", "test@example.test")
    (main / "README.md").write_text("seed\n", encoding="utf-8")
    _git(main, "add", "README.md")
    _git(main, "commit", "-m", "seed")
    _git(main, "worktree", "add", "-b", "feature/isolation", str(worktree), "main")
    return main, worktree


def test_linked_worktree_defaults_to_its_own_database(tmp_path):
    main, worktree = _linked_worktree(tmp_path)
    context = runtime_isolation.discover_worktree(worktree)

    assert context.is_linked is True
    assert context.root == worktree.resolve()
    assert context.main_root == main.resolve()
    assert context.main_database == (main / "data" / "flowpilot.sqlite3").resolve()

    database = runtime_isolation.resolve_app_database({}, context=context)
    assert database != context.main_database
    assert worktree.resolve() in database.parents
    assert database.parent == (worktree / "data" / "worktrees").resolve()


def test_linked_worktree_rejects_explicit_main_database(tmp_path):
    main, worktree = _linked_worktree(tmp_path)
    context = runtime_isolation.discover_worktree(worktree)
    main_database = main / "data" / "flowpilot.sqlite3"

    for candidate in (
        main_database,
        Path(str(main_database).upper()),
        main_database.parent / "." / main_database.name,
    ):
        with pytest.raises(runtime_isolation.UnsafeDatabaseError):
            runtime_isolation.resolve_app_database(
                {"FLOWPILOT_DB": str(candidate)},
                context=context,
            )

    independent = worktree / "data" / "isolated.sqlite3"
    resolved = runtime_isolation.resolve_app_database(
        {"FLOWPILOT_DB": str(independent)},
        context=context,
    )
    assert resolved == independent.resolve()


def test_main_checkout_keeps_default_project_database(tmp_path):
    main, _ = _linked_worktree(tmp_path)
    context = runtime_isolation.discover_worktree(main)

    assert context.is_linked is False
    assert runtime_isolation.resolve_app_database({}, context=context) == (
        main / "data" / "flowpilot.sqlite3"
    ).resolve()


def test_worktree_database_path_is_stable_and_outside_main_checkout(tmp_path):
    main, worktree = _linked_worktree(tmp_path)
    first = runtime_isolation.worktree_database_path(worktree)
    second = runtime_isolation.worktree_database_path(worktree)

    assert first == second
    assert first.suffix == ".sqlite3"
    assert main.resolve() not in first.parents
    assert worktree.resolve() in first.parents
