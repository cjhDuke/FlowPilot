"""Share the main checkout's ignored test environments with linked worktrees."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess

SHARED_DIRS = (".venv", "node_modules")


def _is_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction()) if callable(is_junction) else False
    except OSError:
        return False


def _create_link(source: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(source), str(target))
    else:
        os.symlink(source, target, target_is_directory=True)


def link_shared_env(main_repo, worktree) -> list[str]:
    """Link missing shared environments from the main checkout into a worktree."""
    main = Path(main_repo).resolve()
    tree = Path(worktree).resolve()
    if tree == main or not tree.is_dir():
        return []
    linked = []
    for name in SHARED_DIRS:
        source, target = main / name, tree / name
        if not source.is_dir() or target.exists() or _is_link(target):
            continue
        try:
            _create_link(source, target)
        except OSError:
            continue
        linked.append(name)
    return linked


def unlink_shared_env(worktree) -> list[str]:
    """Remove shared environment links without touching the linked directories."""
    tree = Path(worktree)
    removed = []
    if not tree.is_dir():
        return removed
    for name in SHARED_DIRS:
        target = tree / name
        if not _is_link(target):
            continue
        try:
            if os.name == "nt":
                os.rmdir(target)
            else:
                os.unlink(target)
        except OSError:
            continue
        removed.append(name)
    return removed


def unexpected_ignored(worktree, raw: bytes) -> list[str]:
    """Filter shared environment links out of ignored-file listings."""
    tree = Path(worktree)
    shared = {name for name in SHARED_DIRS if _is_link(tree / name)}
    entries = raw.decode("utf-8", "replace").splitlines()
    return [
        entry for entry in entries
        if entry.strip() and entry.strip().rstrip("/").replace("\\", "/") not in shared
    ]


def link_worktrees(main_repo) -> dict[str, list[str]]:
    """Link shared environments into every existing worktree of a repository."""
    main = Path(main_repo).resolve()
    result = subprocess.run(
        ["git", "-C", str(main), "worktree", "list", "--porcelain"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "无法读取工作树列表。")
    linked = {}
    for line in result.stdout.splitlines():
        if not line.startswith("worktree "):
            continue
        path = Path(line[len("worktree "):])
        if not path.is_dir() or path.resolve() == main:
            continue
        names = link_shared_env(main, path)
        if names:
            linked[str(path)] = names
    return linked
