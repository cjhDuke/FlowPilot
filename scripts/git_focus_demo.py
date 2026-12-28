"""Prepare an isolated synthetic repository for Git focus-filter acceptance."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from main import create_app  # noqa: E402
from runtime_isolation import (  # noqa: E402
    default_database_path,
    discover_worktree,
    validate_database_path,
)


REPO_PATH = ROOT / "data" / "worktrees" / "git-focus-demo-repo"
BRANCHES = (
    ("feature/alpha", "alpha.txt", "Add alpha feature"),
    ("feature/beta", "beta.txt", "Add beta feature"),
    ("codex/demo-api", "api.txt", "Add codex demo API"),
    ("codex/demo-ui", "ui.txt", "Add codex demo UI"),
    ("topic/release-prep", "release.txt", "Prepare release topic"),
)
REMOTE_REFS = {
    "refs/remotes/origin/main": "refs/heads/main",
    "refs/remotes/origin/feature/alpha": "refs/heads/feature/alpha",
    "refs/remotes/origin/feature/beta": "refs/heads/feature/beta",
    "refs/remotes/origin/codex/demo-api": "refs/heads/codex/demo-api",
    "refs/remotes/origin/merged/archive": "refs/heads/codex/archive-old",
}


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"git {' '.join(args)} failed")
    return result.stdout.strip()


def ref_exists(repo: Path, ref: str) -> bool:
    result = subprocess.run(
        ["git", "-C", str(repo), "show-ref", "--verify", "--quiet", ref],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def prepare_repository() -> Path:
    repo = REPO_PATH.resolve()
    worktrees = (ROOT / "data" / "worktrees").resolve()
    if worktrees not in repo.parents:
        raise RuntimeError("验收样例仓库必须位于 Worktree 的 data/worktrees 下")
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "FlowPilot Demo")
    git(repo, "config", "user.email", "demo@example.invalid")
    if not ref_exists(repo, "refs/heads/main"):
        (repo / "README.md").write_text(
            "# Git focus filter demo\n\nSynthetic acceptance fixture.\n",
            encoding="utf-8",
        )
        git(repo, "add", "README.md")
        git(repo, "commit", "-q", "-m", "Initialize focus demo")
    if git(repo, "rev-list", "--count", "main") == "1":
        (repo / "main.txt").write_text("main\n", encoding="utf-8")
        git(repo, "add", "main.txt")
        git(repo, "commit", "-q", "-m", "Advance demo main")

    root_sha = git(repo, "rev-list", "--max-parents=0", "main").splitlines()[0]
    if not ref_exists(repo, "refs/heads/codex/archive-old"):
        git(repo, "branch", "codex/archive-old", root_sha)
    for branch, filename, message in BRANCHES:
        if ref_exists(repo, f"refs/heads/{branch}"):
            continue
        git(repo, "switch", "-q", "-c", branch, "main")
        (repo / filename).write_text(f"{branch}\n", encoding="utf-8")
        git(repo, "add", filename)
        git(repo, "commit", "-q", "-m", message)
        git(repo, "switch", "-q", "main")

    if not git(repo, "remote").splitlines():
        git(repo, "remote", "add", "origin", "https://example.invalid/git-focus-demo.git")
    for remote_ref, local_ref in REMOTE_REFS.items():
        sha = git(repo, "rev-parse", local_ref)
        git(repo, "update-ref", remote_ref, sha)
    return repo


def seed_project(repo: Path, database: Path) -> None:
    with TestClient(create_app(database, start_auto_sync=False)) as client:
        settings = client.get("/api/kanban/settings").raise_for_status().json()
        existing = str(settings.get("repo") or "").strip()
        if existing:
            current = Path(existing).resolve()
            if current != repo:
                raise RuntimeError(
                    "当前隔离数据库已有其他项目，未改写。"
                    "请先备份或使用新的 Worktree 隔离数据库。"
                )
        client.put("/api/kanban/settings", json={
            "repo": str(repo),
            "source": "local",
        }).raise_for_status()


def main() -> None:
    context = discover_worktree(ROOT)
    if not context.is_linked:
        raise RuntimeError("验收样例仅允许写入 linked Worktree 的隔离数据库")
    database = validate_database_path(default_database_path(context), context=context)
    repo = prepare_repository()
    seed_project(repo, database)
    print("Git 分支筛选验收样例已准备")
    print(f"数据库：{database}")
    print(f"合成仓库：{repo}")
    print("启动后进入「Git 树」→ 右上「视图设置」，筛选 codex 后试用全选/取消全选。")


if __name__ == "__main__":
    main()
