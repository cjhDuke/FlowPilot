from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
MAIN_DATABASE_RELATIVE = Path("data") / "flowpilot.sqlite3"
WORKTREE_DATABASE_RELATIVE = Path("data") / "worktrees"


class UnsafeDatabaseError(RuntimeError, ValueError):
    """当前 Worktree 试图连接主检出数据库。"""


@dataclass(frozen=True)
class WorktreeContext:
    root: Path
    main_root: Path
    git_dir: Path | None
    common_git_dir: Path | None
    is_linked: bool

    @property
    def main_database(self) -> Path:
        return self.main_root / MAIN_DATABASE_RELATIVE


def normalize_path(path: str | os.PathLike[str]) -> Path:
    if path is None:
        raise ValueError("数据库路径不能为空。")
    raw = os.fspath(path)
    if not str(raw).strip():
        raise ValueError("数据库路径不能为空。")
    return Path(raw).expanduser().resolve(strict=False)


def same_file_path(left: str | os.PathLike[str], right: str | os.PathLike[str]) -> bool:
    left_path = normalize_path(left)
    right_path = normalize_path(right)
    if os.path.normcase(str(left_path)) == os.path.normcase(str(right_path)):
        return True
    try:
        return os.path.samefile(left_path, right_path)
    except OSError:
        return False


def _read_gitdir_file(entry: Path) -> Path | None:
    try:
        content = entry.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(r"^\s*gitdir:\s*(.+?)\s*$", content, flags=re.IGNORECASE | re.MULTILINE)
    if not match:
        return None
    raw_text = match.group(1).strip().strip('"')
    if not raw_text:
        return None
    raw_path = Path(raw_text)
    if not raw_path.is_absolute():
        raw_path = entry.parent / raw_path
    try:
        return raw_path.resolve(strict=False)
    except OSError:
        return Path(os.path.abspath(raw_path))


def _find_dot_git(start: Path) -> tuple[Path, Path] | None:
    current = start
    if not current.exists():
        current = current.parent
    elif current.is_file():
        current = current.parent
    while True:
        entry = current / ".git"
        if entry.exists() or entry.is_symlink():
            return current, entry
        parent = current.parent
        if parent == current:
            return None
        current = parent


def _context_from_dot_git(root: Path, entry: Path) -> WorktreeContext:
    root = root.resolve(strict=False)
    if entry.is_dir():
        git_dir = entry.resolve(strict=False)
        return WorktreeContext(
            root=root,
            main_root=root,
            git_dir=git_dir,
            common_git_dir=git_dir,
            is_linked=False,
        )
    git_dir = _read_gitdir_file(entry)
    if git_dir is None:
        return WorktreeContext(
            root=root,
            main_root=root,
            git_dir=None,
            common_git_dir=None,
            is_linked=False,
        )

    common_dir = git_dir
    linked = False
    commondir_file = git_dir / "commondir"
    if commondir_file.is_file():
        try:
            raw_common = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            raw_common = ""
        if raw_common:
            common_dir = (git_dir / raw_common).resolve(strict=False)
            linked = common_dir.name.lower() == ".git" or git_dir.parent.name.lower() == "worktrees"
    elif git_dir.parent.name.lower() == "worktrees":
        common_dir = git_dir.parent.parent.resolve(strict=False)
        linked = True

    if linked:
        if common_dir.name.lower() == ".git":
            main_root = common_dir.parent
        elif git_dir.parent.name.lower() == "worktrees":
            main_root = git_dir.parent.parent.parent
        else:
            main_root = common_dir.parent
    else:
        common_dir = git_dir
        main_root = root
    return WorktreeContext(
        root=root,
        main_root=main_root.resolve(strict=False),
        git_dir=git_dir,
        common_git_dir=common_dir,
        is_linked=linked,
    )


def _discover_via_git(anchor: Path) -> WorktreeContext | None:
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(anchor),
                "rev-parse",
                "--path-format=absolute",
                "--show-toplevel",
                "--git-dir",
                "--git-common-dir",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 3:
        return None
    root = normalize_path(lines[0])
    git_dir = normalize_path(lines[1])
    common_dir = normalize_path(lines[2])
    linked = os.path.normcase(str(git_dir)) != os.path.normcase(str(common_dir))
    main_root = common_dir.parent if linked and common_dir.name.lower() == ".git" else root
    return WorktreeContext(
        root=root,
        main_root=main_root,
        git_dir=git_dir,
        common_git_dir=common_dir,
        is_linked=linked,
    )


def discover_worktree(start: str | os.PathLike[str] | None = None) -> WorktreeContext:
    anchor = normalize_path(PACKAGE_ROOT if start is None else start)
    found = _find_dot_git(anchor)
    if found is not None:
        return _context_from_dot_git(*found)
    via_git = _discover_via_git(anchor)
    if via_git is not None:
        return via_git
    return WorktreeContext(
        root=anchor,
        main_root=anchor,
        git_dir=None,
        common_git_dir=None,
        is_linked=False,
    )


def worktree_database_path(worktree_root: str | os.PathLike[str]) -> Path:
    root = normalize_path(worktree_root)
    key = os.path.normcase(str(root))
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return root / WORKTREE_DATABASE_RELATIVE / f"{digest}.sqlite3"


def default_database_path(context: WorktreeContext | None = None) -> Path:
    resolved = context if context is not None else discover_worktree()
    if resolved.is_linked:
        return worktree_database_path(resolved.root)
    return resolved.main_root / MAIN_DATABASE_RELATIVE


def validate_database_path(
    database: str | os.PathLike[str],
    *,
    context: WorktreeContext | None = None,
) -> Path:
    target = normalize_path(database)
    resolved = context if context is not None else discover_worktree()
    if resolved.is_linked and same_file_path(target, resolved.main_database):
        raise UnsafeDatabaseError(
            "拒绝连接主 FlowPilot 数据库（Refusing to use main FlowPilot database）："
            "当前位于 linked Git Worktree "
            f"({resolved.root})，目标数据库却是主检出数据库 ({resolved.main_database})。"
            f"请使用独立数据库，例如 {worktree_database_path(resolved.root)}。"
        )
    return target


def resolve_app_database(
    env: Mapping[str, str] | None = None,
    *,
    start: str | os.PathLike[str] | None = None,
    context: WorktreeContext | None = None,
) -> Path:
    environ = os.environ if env is None else env
    resolved = context if context is not None else discover_worktree(start)
    raw = environ.get("FLOWPILOT_DB")
    if raw is not None and str(raw).strip():
        return validate_database_path(str(raw).strip(), context=resolved)
    return validate_database_path(default_database_path(resolved), context=resolved)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="解析并校验 FlowPilot 数据库路径")
    parser.add_argument(
        "--database",
        default=None,
        help="显式数据库路径（优先于 FLOWPILOT_DB）",
    )
    parser.add_argument(
        "--start",
        default=None,
        help="用于识别 Worktree 的目录，默认使用 FlowPilot 源码根目录",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        context = discover_worktree(args.start)
        if args.database is not None and str(args.database).strip():
            database = validate_database_path(str(args.database).strip(), context=context)
            source = "argument"
        else:
            database = resolve_app_database(context=context)
            source = (
                "environment"
                if str(os.environ.get("FLOWPILOT_DB") or "").strip()
                else "default"
            )
    except (ValueError, RuntimeError) as error:
        print(f"FlowPilot database isolation check failed: {error}", file=sys.stderr)
        return 2
    payload = {
        "database": str(database),
        "source": source,
        "linked": context.is_linked,
        "worktree": str(context.root),
        "main_root": str(context.main_root),
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(payload["database"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
