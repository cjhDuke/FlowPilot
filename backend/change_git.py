"""Safe local Git worktree and candidate delivery primitives for S2."""
from __future__ import annotations

import os
import re
import uuid
from pathlib import Path

import repositories


def _fail(message: str):
    raise ValueError(message)


def _root(path: str) -> Path:
    try:
        root = repositories._root(path)
    except (ValueError, OSError, TypeError):
        _fail("仓库路径无效或无法安全访问。")
    if root != Path(path).absolute() or root.is_symlink():
        _fail("仓库路径不能经过符号链接。")
    _reject_config(root)
    return root


def _reject_config(root: Path) -> None:
    repositories._reject_clean_filters(root)
    # Checkout/merge drivers and submodule URL helpers can execute external code.
    raw = repositories._git(root, "config", "--includes", "--name-only", "--get-regexp",
                            r"^(filter\..*\.smudge|diff\..*\.(command|textconv)|merge\..*\.driver|url\..*\.insteadof|submodule\..*\.(url|update))$",
                            allowed=(0, 1))
    if raw:
        _fail("仓库配置了外部驱动、URL 重写或子模块行为，为避免执行外部程序已拒绝操作。")


def _head(root: Path, value: str | None = None) -> str:
    if value is None:
        return repositories._git(root, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{40,64}", value):
        _fail("基准提交格式无效。")
    got = repositories._git(root, "rev-parse", "--verify", f"{value}^{{commit}}").decode("ascii").strip()
    if got.casefold() != value.casefold():
        _fail("基准提交不存在或格式不匹配。")
    return got


def _safe_tree(root: Path, head: str) -> None:
    raw = repositories._git(root, "ls-tree", "-r", "-z", "--full-tree", head)
    for row in raw.split(b"\0"):
        if not row:
            continue
        meta, _, _name = row.partition(b"\t")
        try:
            mode, kind, _oid = meta.decode("ascii").split()
        except (UnicodeError, ValueError):
            _fail("仓库树结构无效，已拒绝 Git 操作。")
        if mode == "120000" or mode == "160000" or kind == "commit":
            _fail("仓库包含符号链接或子模块，已拒绝 Git 操作。")


def _branch(branch: str) -> str:
    if (not isinstance(branch, str) or not branch or branch.startswith(("-", "refs/"))
            or branch.upper() == "HEAD" or "\0" in branch):
        _fail("目标必须是安全的本地分支短名。")
    try:
        valid = repositories._git(os.getcwd(), "check-ref-format", "--branch", branch, allowed=(0, 1))
    except ValueError:
        # _git's cwd only supplies process context for this validation.
        valid = b""
    if not valid or valid.decode("utf-8", "replace").strip() != branch:
        _fail("目标必须是安全的本地分支短名。")
    return branch


def _ref(root: Path, branch: str) -> str:
    wanted = f"refs/heads/{branch}"
    if repositories._git(root, "symbolic-ref", "--quiet", wanted, allowed=(0, 1)):
        _fail("不允许向符号引用交付。")
    refs = repositories._git(root, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads").decode("utf-8").splitlines()
    for row in refs:
        name, _, oid = row.partition(" ")
        if name.casefold() == wanted.casefold():
            if name != wanted:
                _fail("目标分支与现有分支仅大小写不同，已拒绝操作。")
            return oid
    return ""


def _worktrees(root: Path) -> list[dict[str, str]]:
    raw = repositories._git(root, "worktree", "list", "--porcelain", "-z")
    result = []
    for block in raw.decode("utf-8", "strict").split("\0\0"):
        item = {}
        for field in block.split("\0"):
            if not field:
                continue
            line = field
            key, _, val = line.partition(" ")
            item[key] = val
        if item.get("worktree"):
            result.append(item)
    return result


def _owned(root: Path, path: str, head: str, key: str) -> Path:
    if not isinstance(key, str) or not _valid_uuid(key):
        _fail("任务标识无效。")
    expected_head = _head(root, head)
    try:
        candidate = Path(path)
        if candidate != location(root, key) or candidate.resolve(strict=True) != candidate or candidate.is_symlink():
            _fail("工作区路径无效或经过符号链接。")
        candidate = candidate.resolve(strict=True)
    except (OSError, RuntimeError, TypeError):
        _fail("工作区路径不存在或无法确认。")
    matches = [w for w in _worktrees(root) if Path(w["worktree"]).resolve() == candidate]
    if len(matches) != 1 or matches[0].get("HEAD", "").casefold() != expected_head.casefold() or "branch" in matches[0]:
        _fail("工作区归属或基准无法确认。")
    gitdir = repositories._git(candidate, "rev-parse", "--absolute-git-dir").decode("utf-8", "strict").strip()
    marker = Path(gitdir) / "flowpilot-task"
    try:
        if marker.is_symlink() or marker.read_text(encoding="ascii") != key.lower():
            _fail("工作区任务标记不匹配。")
    except OSError:
        _fail("工作区缺少有效的任务归属标记。")
    return candidate


def _valid_uuid(key: str) -> bool:
    try:
        return str(uuid.UUID(key)) == key.lower()
    except (ValueError, AttributeError, TypeError):
        return False


def inspect(root: str, target: str) -> dict:
    repo = _root(root)
    branch = _branch(target)
    head = _head(repo)
    _safe_tree(repo, head)
    current = repositories._git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", allowed=(0, 1)).decode("utf-8", "replace").strip()
    if not current:
        _fail("请先切换到本地分支再创建修改任务。")
    changes = [line.decode("utf-8", "replace") for line in repositories._git(
        repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none").split(b"\0") if line]
    old = _ref(repo, branch)
    if old and old.casefold() != head.casefold():
        _fail("目标分支已存在且不在当前基准提交上。")
    if any(w.get("branch") == f"refs/heads/{branch}" for w in _worktrees(repo)):
        _fail("目标分支已被工作区占用。")
    return {"head": head, "branch": current or "（分离头指针）", "changes": changes, "target_old": old}


def location(repo: Path, key: str) -> Path:
    if not _valid_uuid(key):
        _fail("任务标识必须是 UUID。")
    return Path.home() / ".codex" / "worktrees" / ("flowpilot-" + key.lower()) / repo.name


def create(root: str, head: str, key: str) -> str:
    repo = _root(root)
    base = _head(repo, head)
    _safe_tree(repo, base)
    path = location(repo, key)
    if path.parent.exists() or path.resolve() != path or path.is_symlink() or path.is_relative_to(repo):
        _fail("任务工作区路径已被占用。")
    path.parent.mkdir(parents=True, exist_ok=False)
    repositories._git(repo, "worktree", "add", "--detach", str(path), base)
    gitdir = repositories._git(path, "rev-parse", "--absolute-git-dir").decode("utf-8", "strict").strip()
    (Path(gitdir) / "flowpilot-task").write_text(key.lower(), encoding="ascii")
    return str(path.resolve())


def verify(root: str, path: str, head: str, key: str) -> None:
    repo = _root(root)
    _owned(repo, path, head, key)


def tip(root: str, target: str) -> str:
    repo = _root(root)
    return _ref(repo, _branch(target))


def deliver(root: str, head: str, branch: str, target: str, target_old: str, candidate: str) -> None:
    repo = _root(root)
    base, candidate_oid = _head(repo, head), _head(repo, candidate)
    source_branch = _branch(branch)
    target = _branch(target)
    current_branch = repositories._git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", allowed=(0, 1)).decode("utf-8", "replace").strip()
    if current_branch != source_branch or _head(repo).casefold() != base.casefold():
        _fail("原仓库当前分支或基准已变化，已停止交付。")
    parents = repositories._git(repo, "show", "-s", "--format=%P", candidate_oid).decode("ascii").strip().split()
    if len(parents) != 1 or parents[0].casefold() != base.casefold():
        _fail("候选提交必须且只能以指定基准为父提交。")
    current = _ref(repo, target)
    if current != target_old or (current and current.casefold() != base.casefold()):
        _fail("目标引用已变化或不再符合批准的基准，已停止交付。")
    if any(w.get("branch") == f"refs/heads/{target}" for w in _worktrees(repo)):
        _fail("目标分支正被工作区占用，已停止交付。")
    repositories._git(repo, "update-ref", "--no-deref", f"refs/heads/{target}", candidate_oid, target_old or "0" * len(candidate_oid))


def _cleanliness(repo: Path, work: Path, expected_tree: str) -> None:
    tree = repositories._git(work, "write-tree").decode("ascii").strip()
    if tree != expected_tree:
        _fail("工作区索引与候选内容不一致，拒绝清理。")
    try:
        repositories._git(work, "diff-files", "--quiet")
    except ValueError:
        _fail("磁盘内容与索引不一致，拒绝清理。")
    extras = repositories._git(work, "ls-files", "--others", "-z", "--exclude-standard")
    ignored = repositories._git(work, "ls-files", "--others", "-z", "--ignored", "--exclude-standard")
    if extras or ignored:
        _fail("工作区含有未跟踪或被忽略的文件，拒绝清理。")
    # Catch ignored files and filesystem links independently of Git status.
    tracked = set(repositories._git(work, "ls-files", "-z").decode("utf-8", "strict").split("\0")) - {""}
    for current, dirs, files in os.walk(work, followlinks=False):
        here = Path(current)
        if here == work and ".git" in files:
            files.remove(".git")
        if here == work and ".git" in dirs:
            dirs.remove(".git")
        for name in list(dirs):
            p = here / name
            rel = p.relative_to(work).as_posix()
            if p.is_symlink() or getattr(p, "is_junction", lambda: False)():
                _fail("工作区含符号链接，拒绝清理。")
            if not any(item.startswith(rel + "/") for item in tracked):
                _fail("工作区含有 Git 未跟踪的额外目录，拒绝清理。")
        for name in files:
            p = here / name
            if p.is_symlink() or p.relative_to(work).as_posix() not in tracked:
                _fail("工作区含有 Git 未跟踪的额外文件，拒绝清理。")


def clean_candidate(root: str, path: str, head: str, key: str, candidate: str) -> None:
    repo = _root(root)
    work = _owned(repo, path, head, key)
    candidate_oid = _head(repo, candidate)
    parent = repositories._git(repo, "show", "-s", "--format=%P", candidate_oid).decode("ascii").strip().split()
    if len(parent) != 1 or parent[0].casefold() != _head(repo, head).casefold():
        _fail("候选提交不符合任务基准，拒绝清理。")
    if repositories._git(work, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip().casefold() != _head(repo, head).casefold():
        _fail("工作区 HEAD 已变化，拒绝清理。")
    expected = repositories._git(repo, "rev-parse", f"{candidate_oid}^{{tree}}").decode("ascii").strip()
    _cleanliness(repo, work, expected)
    repositories._git(work, "update-ref", "--no-deref", "HEAD", candidate_oid, _head(repo, head))
    repositories._git(repo, "worktree", "remove", str(work))
    _remove_empty_parent(work.parent)


def remove(root: str, path: str, head: str, key: str) -> None:
    repo = _root(root)
    work = _owned(repo, path, head, key)
    expected = repositories._git(repo, "rev-parse", f"{_head(repo, head)}^{{tree}}").decode("ascii").strip()
    _cleanliness(repo, work, expected)
    repositories._git(repo, "worktree", "remove", str(work))
    _remove_empty_parent(work.parent)


def _remove_empty_parent(parent: Path) -> None:
    # Remove only the task-specific <uuid>/<repo> container, never shared roots.
    try:
        parent.rmdir()
    except OSError:
        pass
