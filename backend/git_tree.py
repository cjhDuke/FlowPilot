"""Git history and guarded branch operations for the local collaboration workspace."""

from __future__ import annotations

import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parent.parent
REF_PATTERN = re.compile(r"^[\w][\w./@^~+:-]*$")
SHA_PATTERN = re.compile(r"^[0-9a-fA-F]{4,64}$")
MAX_PATCH = 200_000
MAX_LIMIT = 300
BRANCH_COLORS = ["#4176e6", "#4f8f6b", "#b07b45", "#8a6fb0", "#4e8fa8", "#a35d6b", "#66833f", "#6d6aa8"]


class BranchNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str = Field(default="", max_length=4096)
    branch: str = Field(min_length=1, max_length=200)
    agent: str = Field(default="", max_length=80)
    status: str = Field(default="", pattern=r"^(|developing|testing|ready|blocked|integrated)$")
    note: str = Field(default="", max_length=1000)
    color: str = Field(default="", pattern=r"^(|#[0-9a-fA-F]{6})$")


class BranchCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str = Field(default="", max_length=4096)
    name: str = Field(min_length=1, max_length=200)
    start: str = Field(default="HEAD", min_length=1, max_length=200)


class BranchDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str = Field(default="", max_length=4096)
    branch: str = Field(min_length=1, max_length=200)
    force: bool = False


class BranchOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str = Field(default="", max_length=4096)
    action: Literal["merge", "rebase"]
    source: str = Field(min_length=1, max_length=200)
    target: str = Field(min_length=1, max_length=200)


class GitError(RuntimeError):
    """A local Git command could not complete."""


def init(conn):
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(git_branch_note)")}
    if columns and "repo" not in columns:
        conn.execute("ALTER TABLE git_branch_note RENAME TO git_branch_note_legacy")
        conn.execute(
            """CREATE TABLE git_branch_note (
                repo TEXT NOT NULL,
                branch TEXT NOT NULL,
                agent TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                color TEXT NOT NULL DEFAULT '',
                updated TEXT NOT NULL,
                PRIMARY KEY(repo, branch)
            )"""
        )
        conn.execute(
            """INSERT INTO git_branch_note(repo,branch,agent,status,note,color,updated)
               SELECT '',branch,agent,status,note,color,updated FROM git_branch_note_legacy"""
        )
        conn.execute("DROP TABLE git_branch_note_legacy")
        return
    conn.execute(
        """CREATE TABLE IF NOT EXISTS git_branch_note (
            repo TEXT NOT NULL,
            branch TEXT NOT NULL,
            agent TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            color TEXT NOT NULL DEFAULT '',
            updated TEXT NOT NULL,
            PRIMARY KEY(repo, branch)
        )"""
    )


def _repo(repo=None):
    value = str(repo or os.environ.get("FLOWPILOT_GIT_REPO") or ROOT).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        value = value[1:-1].strip()
    if not value or "\x00" in value:
        raise GitError("仓库路径不合法。")
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = ROOT / path
    try:
        path = path.resolve()
    except OSError as error:
        raise GitError("无法解析这个文件夹路径。") from error
    if not path.is_dir():
        raise GitError("文件夹不存在，或不是一个目录。")
    return path


def _repo_key(base):
    common = _text(_run(base, ["rev-parse", "--git-common-dir"], check=False)).strip()
    if not common:
        return str(base)
    path = Path(common)
    if not path.is_absolute():
        path = base / path
    try:
        path = path.resolve()
    except OSError:
        return str(base)
    return str(path.parent if path.name == ".git" else path)


def _remote_url(base):
    return _text(_run(base, ["remote", "get-url", "origin"], check=False)).strip()


def _run(base, args, check=True, timeout=20):
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(base), "-c", "core.fsmonitor=false",
             "-c", "core.quotepath=false", *args],
            capture_output=True,
            timeout=timeout,
        )
    except FileNotFoundError as error:
        raise GitError("未找到 Git，请先安装 Git 并加入 PATH。") from error
    except subprocess.TimeoutExpired as error:
        raise GitError("Git 操作超时，请稍后重试。") from error
    if check and result.returncode:
        lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise GitError(lines[-1] if lines else "Git 操作失败。")
    return result


def _text(result):
    return result.stdout.decode("utf-8", "replace")


def _github_web(url):
    value = url.strip()
    if value.endswith(".git"):
        value = value[:-4]
    if value.startswith("git@github.com:"):
        value = "https://github.com/" + value[len("git@github.com:"):]
    if value.startswith("https://github.com/") or value.startswith("http://github.com/"):
        return value.replace("http://github.com/", "https://github.com/", 1)
    return ""


def _refs(base):
    fmt = "%(refname)\t%(objectname)\t%(objecttype)\t%(*objectname)"
    output = _text(_run(base, ["for-each-ref", f"--format={fmt}",
                               "refs/heads", "refs/remotes", "refs/tags"]))
    refs = []
    for line in output.splitlines():
        if not line.strip():
            continue
        refname, sha, kind, peeled = (line.split("\t") + ["", "", "", ""])[:4]
        if refname.endswith("/HEAD"):
            continue
        if refname.startswith("refs/heads/"):
            name, group = refname[len("refs/heads/"):], "branch"
        elif refname.startswith("refs/remotes/"):
            name, group = refname[len("refs/remotes/"):], "remote"
        elif refname.startswith("refs/tags/"):
            name, group = refname[len("refs/tags/"):], "tag"
        else:
            continue
        commit = peeled if kind == "tag" and peeled else sha
        refs.append({"name": name, "group": group, "sha": commit, "short": commit[:7]})
    order = {"branch": 0, "remote": 1, "tag": 2}
    return sorted(refs, key=lambda item: (order[item["group"]], item["name"].casefold()))


def _head(base):
    sha = _text(_run(base, ["rev-parse", "--verify", "HEAD"], check=False)).strip()
    branch = _text(_run(base, ["symbolic-ref", "--short", "-q", "HEAD"], check=False)).strip()
    return {"sha": sha, "short": sha[:7], "branch": branch, "detached": not branch}


def overview(repo=None):
    base = _repo(repo)
    top = Path(_text(_run(base, ["rev-parse", "--show-toplevel"])).strip())
    refs = _refs(top)
    head = _head(top)
    dirty = len([line for line in _text(_run(top, ["status", "--porcelain=v1"])).splitlines() if line])
    ahead = behind = 0
    upstream = _text(_run(top, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"],
                          check=False)).strip()
    if upstream:
        counts = _text(_run(top, ["rev-list", "--left-right", "--count",
                                  f"HEAD...{upstream}"], check=False)).split()
        if len(counts) == 2 and all(value.isdigit() for value in counts):
            ahead, behind = map(int, counts)
    remote = _remote_url(top)
    return {
        "name": top.name,
        "path": str(top),
        "key": _repo_key(top),
        "head": head,
        "refs": refs,
        "worktrees": _worktrees(top),
        "dirty": dirty,
        "ahead": ahead,
        "behind": behind,
        "remote": _github_web(remote),
        "upstream": upstream,
    }


def _decorations(value):
    refs = []
    for token in (value or "").split(", "):
        token = token.strip()
        if not token or (token.startswith("refs/remotes/") and token.endswith("/HEAD")):
            continue
        if token.startswith("HEAD -> "):
            refs.append({"name": "HEAD", "group": "head"})
            token = token[len("HEAD -> "):]
        if token == "HEAD":
            refs.append({"name": "HEAD", "group": "head"})
        elif token.startswith("refs/heads/"):
            refs.append({"name": token[11:], "group": "branch"})
        elif token.startswith("refs/remotes/"):
            refs.append({"name": token[13:], "group": "remote"})
        elif token.startswith("tag: refs/tags/"):
            refs.append({"name": token[15:], "group": "tag"})
        elif token.startswith("tag: "):
            refs.append({"name": token[len("tag: "):], "group": "tag"})
        elif "/" in token:
            refs.append({"name": token, "group": "remote"})
        else:
            refs.append({"name": token, "group": "branch"})
    return refs


def _parse_commits(output):
    commits = []
    for record in output.split("\x1e"):
        record = record.strip("\r\n")
        if not record:
            continue
        fields = record.split("\x1f")
        if len(fields) < 8:
            continue
        sha, short, parents, author, email, created, subject, decorations = fields[:8]
        commits.append({
            "sha": sha,
            "short": short,
            "parents": [parent for parent in parents.split() if parent],
            "author": author,
            "email": email,
            "created": created,
            "subject": subject,
            "refs": _decorations(decorations),
        })
    return commits


def commits(repo=None, ref="", query="", limit=80, skip=0):
    base = _repo(repo)
    limit = max(1, min(int(limit), MAX_LIMIT))
    skip = max(0, int(skip))
    if not _head(base)["sha"]:
        return {"commits": [], "has_more": False, "ref": ref or "all", "query": query.strip()}
    args = ["log", "--topo-order", "--decorate=full"]
    target = (ref or "").strip()
    if target:
        if not REF_PATTERN.fullmatch(target):
            raise GitError("分支或提交引用不合法。")
        if _run(base, ["rev-parse", "--verify", f"{target}^{{commit}}"], check=False).returncode:
            raise GitError("找不到这个分支、标签或提交。")
        args.append(target)
    else:
        args.extend(["--exclude=refs/stash", "--all"])
    search = (query or "").strip()
    if not search:
        args.append(f"--skip={skip}")
    fetch = 1000 if search else limit + 1
    args.append(f"--max-count={fetch}")
    args.append("--pretty=format:%H%x1f%h%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%s%x1f%D%x1e")
    items = _parse_commits(_text(_run(base, args)))
    if search:
        needle = search.casefold()
        items = [
            item for item in items
            if needle in item["subject"].casefold()
            or needle in item["author"].casefold()
            or needle in item["sha"].casefold()
            or needle in " ".join(ref["name"] for ref in item["refs"]).casefold()
        ]
        items = items[skip:]
    has_more = len(items) > limit
    return {
        "commits": items[:limit],
        "has_more": has_more,
        "ref": target or "all",
        "query": search,
    }


def _parse_numstat(output):
    files = []
    additions = deletions = 0
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added, removed, path = parts[0], parts[1], "\t".join(parts[2:])
        binary = added == "-" or removed == "-"
        adds = 0 if binary else int(added)
        dels = 0 if binary else int(removed)
        additions += adds
        deletions += dels
        files.append({"path": path, "additions": adds, "deletions": dels, "binary": binary})
    return files, additions, deletions


def commit_detail(repo=None, sha=""):
    base = _repo(repo)
    if not SHA_PATTERN.fullmatch(sha or ""):
        raise GitError("提交编号不合法。")
    verified = _text(_run(base, ["rev-parse", "--verify", f"{sha}^{{commit}}"], check=False)).strip()
    if not verified:
        raise GitError("找不到这个提交。")
    output = _text(_run(base, [
        "show", "-s",
        "--format=%H%x1f%h%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%cn%x1f%ce%x1f%cI%x1f%s%x1f%b",
        verified,
    ]))
    fields = output.split("\x1f")
    if len(fields) < 11:
        raise GitError("无法读取提交信息。")
    (full, short, parents, author, email, created, committer, committer_email,
     committed, subject, body) = fields[:11]
    parent_list = [parent for parent in parents.split() if parent]
    decorated = _text(_run(base, ["log", "-1", "--decorate=full", "--format=%D", verified], check=False))
    if parent_list:
        numstat = _text(_run(base, ["diff", "--no-ext-diff", "--no-textconv", "--numstat", "-M", parent_list[0], verified], check=False))
        patch = _text(_run(base, ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--unified=3", parent_list[0], verified], check=False))
    else:
        numstat = _text(_run(base, ["diff-tree", "--no-commit-id", "--numstat", "-r", "-M", "--root", verified],
                             check=False))
        patch = _text(_run(base, ["show", "--no-ext-diff", "--no-textconv", "--no-color", "--format=", "--patch", verified], check=False))
    files, additions, deletions = _parse_numstat(numstat)
    truncated = len(patch) > MAX_PATCH
    if truncated:
        patch = patch[:MAX_PATCH] + "\n\n… 差异过长，已截断。"
    remote = _github_web(_remote_url(base))
    return {
        "sha": full,
        "short": short,
        "parents": parent_list,
        "author": author,
        "email": email,
        "created": created,
        "committer": committer,
        "committer_email": committer_email,
        "committed": committed,
        "subject": subject,
        "body": body.strip(),
        "refs": _decorations(decorated),
        "files": files,
        "additions": additions,
        "deletions": deletions,
        "patch": patch,
        "truncated": truncated,
        "github_url": f"{remote}/commit/{full}" if remote else "",
    }


def _notes(conn, key):
    rows = conn.execute("SELECT branch,agent,status,note,color FROM git_branch_note WHERE repo=?",
                        (key,)).fetchall()
    return {row["branch"]: dict(row) for row in rows}


def _worktrees(base):
    output = _text(_run(base, ["worktree", "list", "--porcelain"], check=False))
    items, current = [], {}
    for line in output.splitlines() + [""]:
        if not line.strip():
            if current:
                items.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value
    for index, item in enumerate(items):
        branch = item.get("branch", "")
        item["branch"] = branch[len("refs/heads/"):] if branch.startswith("refs/heads/") else ""
        item["label"] = f"WT{index}" if index else "主工作树"
        raw_path = item.pop("worktree", "")
        item["path"] = str(Path(raw_path)) if raw_path else ""
        item["bare"] = "bare" in item
        item["detached"] = "detached" in item
        item["locked"] = "locked" in item
        item["head"] = item.pop("HEAD", "")
        item["short"] = item["head"][:7]
    paths = [item["path"] for item in items if item["path"] and not item["bare"]]
    if paths:
        with ThreadPoolExecutor(max_workers=min(8, len(paths))) as pool:
            counts = list(pool.map(lambda path: _status(base, path), paths))
        dirty = iter(counts)
        for item in items:
            item["dirty"] = next(dirty) if item["path"] and not item["bare"] else 0
    else:
        for item in items:
            item["dirty"] = 0
    return items


def _status(base, path):
    if not path or not Path(path).is_dir():
        return None
    result = _run(Path(path), ["status", "--porcelain=v1"], check=False)
    return len([line for line in _text(result).splitlines() if line]) if result.returncode == 0 else None


def _branch_name(base, name):
    value = (name or "").strip()
    if (not value or len(value) > 200 or value.startswith("-")
            or not REF_PATTERN.fullmatch(value)):
        raise GitError("分支名不合法。")
    checked = _run(base, ["check-ref-format", "--branch", value], check=False)
    if checked.returncode:
        raise GitError("分支名不符合 Git 规范。")
    return value


def _branch_tip(base, name):
    value = _branch_name(base, name)
    tip = _text(_run(base, ["rev-parse", "--verify", f"refs/heads/{value}^{{commit}}"],
                     check=False)).strip()
    if not tip:
        raise GitError("找不到这个本地分支。")
    return value, tip


def _commit_ref(base, ref):
    value = (ref or "").strip()
    if (not value or len(value) > 200 or value.startswith("-")
            or not REF_PATTERN.fullmatch(value)):
        raise GitError("起始提交引用不合法。")
    commit = _text(_run(base, ["rev-parse", "--verify", f"{value}^{{commit}}"],
                        check=False)).strip()
    if not commit:
        raise GitError("找不到这个起始提交。")
    return commit


def _worktree_for(base, branch):
    for worktree in _worktrees(base):
        if worktree.get("branch") == branch and not worktree.get("bare"):
            return worktree
    return None


def _operation_blocker(path):
    labels = {
        "MERGE_HEAD": "合并",
        "rebase-merge": "Rebase",
        "rebase-apply": "Rebase/Apply",
        "CHERRY_PICK_HEAD": "Cherry-pick",
    }
    for marker, label in labels.items():
        raw = _text(_run(path, ["rev-parse", "--git-path", marker], check=False)).strip()
        if not raw:
            continue
        marker_path = Path(raw)
        if not marker_path.is_absolute():
            marker_path = Path(path) / marker_path
        if marker_path.exists():
            return label
    return ""


def _prepare_worktree(base, branch, role):
    tip_branch, _ = _branch_tip(base, branch)
    worktree = _worktree_for(base, tip_branch)
    if not worktree:
        raise GitError(f"{role}分支 {tip_branch} 没有已检出的工作树，请先在工作树中打开它。")
    if worktree.get("locked"):
        raise GitError(f"{role}工作树被锁定，不能执行操作。")
    count = _status(base, worktree["path"])
    if count is None:
        raise GitError(f"{role}工作树不可用：{worktree['path']}")
    if count:
        raise GitError(f"{role}工作树有 {count} 个未提交改动，请先提交或暂存。")
    blocker = _operation_blocker(worktree["path"])
    if blocker:
        raise GitError(f"{role}工作树正处在未完成的 {blocker} 状态，请先继续或回退该操作。")
    return worktree


def _operation_result(action, source, target, worktree, output):
    head = _head(Path(worktree))
    subject = _text(_run(Path(worktree), [
        "log", "-1", "--format=%s", head["sha"],
    ], check=False)).strip()
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return {
        "action": action,
        "source": source,
        "target": target,
        "worktree": worktree,
        "sha": head["sha"],
        "short": head["short"],
        "subject": subject,
        "message": "；".join(lines[-3:]),
    }


def create_branch(repo=None, name="", start="HEAD"):
    base = _repo(repo)
    branch = _branch_name(base, name)
    commit = _commit_ref(base, start)
    if _run(base, ["show-ref", "--verify", f"refs/heads/{branch}"], check=False).returncode == 0:
        raise GitError("这个本地分支已经存在。")
    _run(base, ["branch", branch, commit])
    return {"branch": branch, "sha": commit, "short": commit[:7]}


def delete_branch(conn, repo=None, branch="", force=False):
    base = _repo(repo)
    name, _ = _branch_tip(base, branch)
    if name in {"main", "master"}:
        raise GitError("不能删除集成主线分支。")
    worktree = _worktree_for(base, name)
    if worktree:
        raise GitError(f"分支正在 {worktree['label']} 中检出，请先切换或移除该工作树。")
    if not force and _run(base, ["merge-base", "--is-ancestor", name, "HEAD"],
                          check=False).returncode:
        raise GitError("分支尚未合并到当前 HEAD。确认不再需要后可勾选强制删除。")
    result = _run(base, ["branch", "-D" if force else "-d", name], check=False)
    if result.returncode:
        message = _text(result).strip()
        detail = result.stderr.decode("utf-8", "replace").strip()
        reason = detail.splitlines()[-1] if detail else message.splitlines()[-1] if message else ""
        if not force and "not fully merged" in detail:
            raise GitError("分支尚未完全合并。确认不再需要后可勾选强制删除。")
        raise GitError(reason or "删除分支失败。")
    key = _repo_key(base)
    conn.execute("DELETE FROM git_branch_note WHERE repo=? AND branch=?", (key, name))
    return {"branch": name}


def merge_branch(repo=None, source="", target=""):
    base = _repo(repo)
    source_name, _ = _branch_tip(base, source)
    target_name, _ = _branch_tip(base, target)
    if source_name == target_name:
        raise GitError("不能把分支合并到它自己。")
    worktree = _prepare_worktree(base, target_name, "目标")
    result = _run(Path(worktree["path"]), ["merge", "--no-edit", source_name],
                  check=False, timeout=120)
    if result.returncode:
        output = "\n".join([
            result.stdout.decode("utf-8", "replace"),
            result.stderr.decode("utf-8", "replace"),
        ]).strip()
        detail = next((line.strip() for line in reversed(output.splitlines()) if line.strip()), "")
        raise GitError(
            f"合并未完成，可能产生了冲突。请到 {worktree['path']} 解决后继续；"
            + (f" Git：{detail}" if detail else "")
        )
    output = "\n".join([
        result.stdout.decode("utf-8", "replace"),
        result.stderr.decode("utf-8", "replace"),
    ])
    return _operation_result("merge", source_name, target_name, worktree["path"], output)


def rebase_branch(repo=None, source="", target=""):
    base = _repo(repo)
    source_name, _ = _branch_tip(base, source)
    target_name, _ = _branch_tip(base, target)
    if source_name == target_name:
        raise GitError("不能把分支变基到它自己。")
    worktree = _prepare_worktree(base, source_name, "源")
    result = _run(Path(worktree["path"]), ["rebase", target_name],
                  check=False, timeout=180)
    if result.returncode:
        output = "\n".join([
            result.stdout.decode("utf-8", "replace"),
            result.stderr.decode("utf-8", "replace"),
        ]).strip()
        detail = next((line.strip() for line in reversed(output.splitlines()) if line.strip()), "")
        raise GitError(
            f"Rebase 未完成，可能产生了冲突。请到 {worktree['path']} 解决后继续；"
            + (f" Git：{detail}" if detail else "")
        )
    output = "\n".join([
        result.stdout.decode("utf-8", "replace"),
        result.stderr.decode("utf-8", "replace"),
    ])
    return _operation_result("rebase", source_name, target_name, worktree["path"], output)


def _branch_commits(base, main, branch):
    output = _text(_run(base, [
        "log", "--max-count=6",
        "--pretty=format:%H%x1f%h%x1f%P%x1f%an%x1f%aI%x1f%s%x1e",
        f"{main}..{branch}",
    ], check=False))
    rows = []
    for record in output.split("\x1e"):
        fields = record.strip("\r\n").split("\x1f")
        if len(fields) >= 6:
            rows.append({
                "sha": fields[0], "short": fields[1],
                "parents": [parent for parent in fields[2].split() if parent],
                "author": fields[3], "created": fields[4], "subject": fields[5],
            })
    return list(reversed(rows))


def graph(repo=None, skip=0, limit=300):
    """Include detached worktree heads and remote tips in the same topological walk."""
    base = _repo(repo)
    limit = max(1, min(int(limit), MAX_LIMIT))
    args = [
        "log", "--topo-order", "--exclude=refs/stash", "--all",
        f"--max-count={limit + 1}", f"--skip={max(0, skip)}",
        "--pretty=format:%H%x1f%h%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%s%x1f%x1e",
        "--",
    ]
    items = _parse_commits(_text(_run(base, args)))
    return {"commits": items[:limit], "truncated": len(items) > limit}


def topology(conn, repo=None):
    base = _repo(repo)
    info = overview(base)
    branches = info["refs"]
    local = [item for item in branches if item["group"] == "branch"]
    remote = [item for item in branches if item["group"] == "remote"]
    names = [item["name"] for item in local]
    remote_names = [item["name"] for item in remote]
    if "main" in names:
        main = "main"
    elif "master" in names:
        main = "master"
    elif "origin/main" in remote_names:
        main = "origin/main"
    elif "origin/master" in remote_names:
        main = "origin/master"
    elif info["head"]["branch"] in names:
        main = info["head"]["branch"]
    elif names:
        main = names[0]
    else:
        main = info["head"]["branch"] or "HEAD"
    mainline = []
    main_sha = next((ref["sha"] for ref in local + remote if ref["name"] == main), info["head"]["sha"])
    merged_remote_refs = [
        ref["name"] for ref in remote
        if ref["name"].split("/", 1)[-1] != main
        and _run(base, ["merge-base", "--is-ancestor", ref["sha"], main_sha],
                 check=False).returncode == 0
    ]
    output = _text(_run(base, [
        "log", "--first-parent", "--max-count=10",
        "--pretty=format:%H%x1f%h%x1f%P%x1f%an%x1f%aI%x1f%s%x1e", main,
    ], check=False))
    for record in output.split("\x1e"):
        fields = record.strip("\r\n").split("\x1f")
        if len(fields) >= 6:
            mainline.append({
                "sha": fields[0], "short": fields[1],
                "parents": [parent for parent in fields[2].split() if parent],
                "author": fields[3], "created": fields[4], "subject": fields[5],
            })
    mainline.reverse()
    worktrees = info["worktrees"]
    repo_key = info["key"]
    notes = _notes(conn, repo_key)

    def build_lane(entry):
        index, item = entry
        name = item["name"]
        tip = item["sha"]
        fork = _text(_run(base, ["merge-base", main_sha, tip], check=False)).strip()
        counts = _text(_run(base, ["rev-list", "--left-right", "--count", f"{main_sha}...{tip}"],
                             check=False)).split()
        behind, ahead = (map(int, counts) if len(counts) == 2 and all(v.isdigit() for v in counts)
                         else (0, 0))
        merged = _run(base, ["merge-base", "--is-ancestor", tip, main_sha], check=False).returncode == 0
        worktree = next((wt for wt in worktrees if wt.get("branch") == name), None)
        upstream = _text(_run(base, ["rev-parse", "--abbrev-ref", "--symbolic-full-name",
                                     f"{name}@{{upstream}}"], check=False)).strip()
        up_ahead = up_behind = 0
        if upstream:
            up_counts = _text(_run(base, ["rev-list", "--left-right", "--count",
                                          f"{name}...{upstream}"], check=False)).split()
            if len(up_counts) == 2 and all(value.isdigit() for value in up_counts):
                up_ahead, up_behind = map(int, up_counts)
        pointers = [
            ref for ref in branches
            if ref["sha"] == tip
            and not (ref["group"] == "branch" and ref["name"] == name)
        ]
        note = notes.get(name, {})
        status = note.get("status") or ("integrated" if merged else "developing")
        return {
            "branch": name,
            "sha": tip,
            "short": tip[:7],
            "fork": fork,
            "fork_short": fork[:7],
            "ahead": ahead,
            "behind": behind,
            "merged": merged,
            "status": status,
            "agent": note.get("agent", ""),
            "note": note.get("note", ""),
            "color": note.get("color") or BRANCH_COLORS[index % len(BRANCH_COLORS)],
            "worktree": worktree["path"] if worktree else "",
            "worktree_label": worktree["label"] if worktree else "",
            "dirty": worktree["dirty"] if worktree else 0,
            "upstream": upstream,
            "up_ahead": up_ahead,
            "up_behind": up_behind,
            "pointers": pointers,
            "commits": _branch_commits(base, main_sha, tip),
        }

    entries = [(index, item) for index, item in enumerate(local) if item["name"] != main]
    if entries:
        with ThreadPoolExecutor(max_workers=min(8, len(entries))) as pool:
            lanes = list(pool.map(build_lane, entries))
    else:
        lanes = []
    lanes.sort(key=lambda lane: (lane["merged"], -lane["ahead"], lane["branch"].casefold()))
    return {
        "name": info["name"],
        "path": info["path"],
        "key": repo_key,
        "main": main,
        "main_sha": main_sha,
        "primary": next((build_lane((0, item)) for item in local if item["name"] == main), None),
        "graph": graph(base),
        "merged_remote_refs": merged_remote_refs,
        "mainline": mainline,
        "lanes": lanes,
        "worktrees": worktrees,
        "refs": branches,
        "head": info["head"],
        "upstream": info["upstream"],
        "ahead": info["ahead"],
        "behind": info["behind"],
        "dirty": info["dirty"],
        "remote": info["remote"],
    }


def save_note(conn, body):
    base = _repo(body.repo)
    top = Path(_text(_run(base, ["rev-parse", "--show-toplevel"])).strip())
    key = _repo_key(top)
    exists = _run(base, ["show-ref", "--verify", f"refs/heads/{body.branch}"], check=False)
    if exists.returncode:
        raise GitError("找不到这个本地分支。")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.execute(
        """INSERT INTO git_branch_note(repo,branch,agent,status,note,color,updated)
           VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(repo,branch) DO UPDATE SET agent=excluded.agent,status=excluded.status,
             note=excluded.note,color=excluded.color,updated=excluded.updated""",
        (key, body.branch, body.agent.strip(), body.status, body.note.strip(), body.color, now),
    )
    return {"branch": body.branch}


def _guard(call):
    try:
        return call()
    except GitError as error:
        message = str(error)
        status = 503 if "未找到 Git" in message or "超时" in message else 422
        raise HTTPException(status, message) from error


def register(app, connect):
    router = APIRouter(prefix="/api/git")

    @router.get("/overview")
    def api_overview(repo: str = Query("", max_length=4096)):
        return _guard(lambda: overview(repo=repo))

    @router.get("/commits")
    def api_commits(ref: str = "", query: str = "", repo: str = Query("", max_length=4096),
                    limit: int = Query(80, ge=1, le=MAX_LIMIT),
                    skip: int = Query(0, ge=0, le=10_000)):
        return _guard(lambda: commits(repo=repo, ref=ref, query=query, limit=limit, skip=skip))

    @router.get("/commits/{sha}")
    def api_commit(sha: str, repo: str = Query("", max_length=4096)):
        return _guard(lambda: commit_detail(repo=repo, sha=sha))

    @router.get("/topology")
    def api_topology(repo: str = Query("", max_length=4096)):
        def load():
            with connect() as conn:
                return topology(conn, repo=repo)
        return _guard(load)

    @router.get("/graph")
    def api_graph(repo: str = Query("", max_length=4096),
                  skip: int = Query(0, ge=0),
                  limit: int = Query(300, ge=1, le=MAX_LIMIT)):
        return _guard(lambda: graph(repo=repo, skip=skip, limit=limit))

    @router.put("/topology/notes", status_code=204)
    def api_note(body: BranchNote):
        def save():
            with connect() as conn:
                save_note(conn, body)
        _guard(save)

    @router.post("/branches", status_code=201)
    def api_create_branch(body: BranchCreate):
        return _guard(lambda: create_branch(repo=body.repo, name=body.name, start=body.start))

    @router.post("/branches/delete")
    def api_delete_branch(body: BranchDelete):
        def remove():
            with connect() as conn:
                return delete_branch(conn, repo=body.repo, branch=body.branch, force=body.force)
        return _guard(remove)

    @router.post("/operations")
    def api_operation(body: BranchOperation):
        if body.action == "merge":
            return _guard(lambda: merge_branch(repo=body.repo, source=body.source, target=body.target))
        return _guard(lambda: rebase_branch(repo=body.repo, source=body.source, target=body.target))

    app.include_router(router)
