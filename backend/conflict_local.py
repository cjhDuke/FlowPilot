"""Local Worktree merge candidates and their manual acceptance boundary."""
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

import git_tree
import conflict_report
import sqlite_runtime

_git = git_tree.output


KIND = "local_worktree"
COLUMNS = dict.fromkeys((
    "local_source", "local_source_path", "local_head", "local_target_path",
    "local_base", "local_candidate",
), "TEXT NOT NULL DEFAULT ''")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LocalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str = Field(min_length=1, max_length=4096)
    source: str = Field(min_length=1, max_length=200)
    target: str = Field(min_length=1, max_length=200)
    source_sha: str = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    confirm: Literal[True]


def is_local(session):
    return session.get("source_kind") == KIND


def root_for(repo):
    if not repo.strip():
        raise HTTPException(422, "请先选择项目。")
    path = git_tree._repo(repo)
    root = Path(git_tree._repo_key(path))
    git_tree._worktree_at(root, str(path))
    return root


def eligible(branch):
    return branch and not branch.startswith((
        "conflict/", "flowpilot/integration-", "flowpilot/conflict-batch-",
    ))


def choices(repo):
    root = root_for(repo)
    options = []
    for item in git_tree._worktrees(root):
        if not eligible(item["branch"]) or item["bare"] or "prunable" in item:
            continue
        reason = ""
        if item["locked"]:
            reason = "工作树已锁定"
        elif item["dirty"] is None:
            reason = "工作树不可用"
        elif item["dirty"]:
            reason = f"有 {item['dirty']} 项未提交改动"
        elif operation := git_tree._operation_blocker(item["path"]):
            reason = f"{operation} 尚未结束"
        options.append({**{key: item[key] for key in ("branch", "path", "head")}, "reason": reason})
    if not git_tree._worktree_for(root, "main"):
        main = git_tree._local_branch_tip(root, "main")
        if main:
            options.insert(0, {"branch": "main", "path": "", "head": main, "reason": "", "target_only": True})
    return {"repo": str(root), "worktrees": options}


def endpoint(root, branch, role, expected_path="", expected_sha=""):
    if not eligible(branch):
        raise git_tree.GitError("请选择普通本地开发分支。")
    item = git_tree._prepare_worktree(root, branch, role)
    path = Path(item["path"]).resolve()
    if ((expected_path and path != Path(expected_path))
            or Path(git_tree._repo_key(path)) != root
            or _git(path, "symbolic-ref", "HEAD").strip() != f"refs/heads/{branch}"
            or (expected_sha and expected_sha != item["head"])):
        raise git_tree.GitError(f"{role}工作树或提交已变化，请刷新后重新创建合并。")
    return path, item["head"]


def target_endpoint(root, branch, expected_path=None, expected_sha=""):
    if branch == "main" and not git_tree._worktree_for(root, branch):
        _, tip = git_tree._branch_tip(root, branch)
        if expected_path or (expected_sha and tip != expected_sha):
            raise git_tree.GitError("目标分支或工作树已变化，请重新创建合并。")
        return "", tip
    if expected_path == "":
        raise git_tree.GitError("目标分支已在其他工作树检出，请重新创建合并。")
    return endpoint(root, branch, "目标", expected_path, expected_sha)


def create(db, body, now):
    root = root_for(body.repo)
    if body.source == body.target:
        raise HTTPException(422, "源和目标分支不能相同。")
    with git_tree._repo_lock(str(root)):
        source, head = endpoint(root, body.source, "源", expected_sha=body.source_sha)
        target, base = target_endpoint(root, body.target)
        if db.execute(
                """SELECT 1 FROM wb_conflict_session WHERE repo_root=? AND local_source=? AND base_branch=?
                   AND source_kind=? AND (turn_claimed=1 OR status IN ('queued','running','awaiting_acceptance'))""",
                (str(root), body.source, body.target, KIND)).fetchone():
            raise HTTPException(409, "这个本机合并已在队列中。")
        if git_tree._is_ancestor(root, head, base):
            raise HTTPException(409, "目标已包含源分支的全部提交。")
        sid = str(uuid4())
        branch = f"conflict/local-{sid}"
        path = git_tree._default_worktree_path(root, branch)
        db.execute(
            """INSERT INTO wb_conflict_session(
               id,requirement_id,source_kind,requirement_title,repo_root,branch,worktree_path,
               base_branch,local_source,local_source_path,local_head,local_target_path,pr_state,created,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sid, f"local:{sid}", KIND, f"{body.source} → {body.target}", str(root),
             branch, str(path), body.target, body.source, str(source), head, str(target), "", now, now),
        )
        db.commit()
        return sid


def endpoints(session):
    root = Path(session["repo_root"])
    endpoint(root, session["local_source"], "源", session["local_source_path"], session["local_head"])
    return target_endpoint(root, session["base_branch"], session["local_target_path"], session["local_base"])


def prepare_candidate(db, session):
    root = Path(session["repo_root"])
    path = Path(session["worktree_path"])
    with git_tree._repo_lock(str(root)):
        _, base = endpoints(session)
        if session["local_base"]:
            if not path.is_dir():
                raise git_tree.GitError("候选工作树已移除，请重新创建合并。")
            return
        if git_tree._is_ancestor(root, session["local_head"], base):
            raise git_tree.GitError("目标已包含源分支的全部提交。")
        if path.parent != root.parent:
            raise git_tree.GitError("候选路径已被占用或已变化，请重新创建合并。")
        if path.exists() or path.is_symlink():
            try:
                registered, item = git_tree._worktree_at(
                    root, str(path), include_status=False,
                )
            except git_tree.GitError as exc:
                raise git_tree.GitError("候选路径已被占用或已变化，请重新创建合并。") from exc
            if (registered != path.resolve()
                    or item.get("branch") != session["branch"]
                    or _git(path, "symbolic-ref", "HEAD").strip() != f"refs/heads/{session['branch']}"
                    or _git(path, "rev-parse", "HEAD").strip() != base):
                raise git_tree.GitError("候选路径已被占用或已变化，请重新创建合并。")
        else:
            branch_tip = git_tree._local_branch_tip(root, session["branch"])
            if branch_tip:
                if branch_tip != base:
                    raise git_tree.GitError("候选分支已存在且提交已变化，请重新创建合并。")
                _git(root, "worktree", "add", str(path), session["branch"])
            else:
                _git(root, "worktree", "add", "-b", session["branch"], str(path), base)
        db.execute("UPDATE wb_conflict_session SET local_base=? WHERE id=?", (base, session["id"]))
        db.commit()
        session["local_base"] = base


def save_candidate(db, session, report, conclusion=""):
    path = Path(session["worktree_path"])
    with git_tree._repo_lock(session["repo_root"]):
        endpoints(session)
        branch = f"refs/heads/{session['branch']}"
        if _git(path, "symbolic-ref", "HEAD").strip() != branch:
            raise RuntimeError("Agent 切换了候选分支或进入分离 HEAD，无法交付。")
        operation = git_tree._operation_blocker(path)
        status = git_tree._run(path, ["status", "--porcelain", "-z"], check=False)
        if operation or status.returncode or status.stdout:
            detail = operation + "尚未结束" if operation else "仍有未提交文件"
            raise RuntimeError(f"Agent 交付时候选工作树不干净：{detail}。")
        candidate = _git(path, "rev-parse", "HEAD").strip()
        previous = session.get("local_candidate") or ""
        if previous and not git_tree._is_ancestor(path, previous, candidate):
            raise RuntimeError("Agent 改写了已经交付的候选历史，拒绝覆盖。")
        if not previous and candidate == session["local_base"]:
            raise RuntimeError("Agent 没有交付候选提交；请完成合并并提交后再交付。")
        for tip in (session["local_base"], session["local_head"]):
            if not git_tree._is_ancestor(path, tip, candidate):
                raise RuntimeError(
                    "候选提交没有同时保留目标基线和本机源分支历史；"
                    "请使用普通 merge commit 合并固定的本机源提交。"
                )
        revs = git_tree._text(git_tree._run(
            path, ["rev-list", "--parents", f"{session['local_base']}..{candidate}"],
        ))
        has_source_merge = any(
            session["local_head"] in line.split()[1:]
            and len(line.split()) >= 3
            for line in revs.splitlines()
        )
        if not has_source_merge:
            raise RuntimeError(
                "候选提交缺少以本机源提交为父的普通 merge commit；"
                "请使用 git merge --no-ff refs/flowpilot/local-source。"
            )
        tree = _git(path, "rev-parse", "HEAD^{tree}").strip()
        report.update(
            status="agent_review",
            resolved=True,
            base=session["local_base"],
            local_base=session["local_base"],
            local_head=session["local_head"],
            committed=candidate,
            head=candidate,
            tree=tree,
            conflicts=[],
            summary=(
                "Agent 已交付新候选提交，等待人工验收。"
                if candidate != previous else
                "Agent 已复核当前候选，等待人工验收。"
            ),
            agent_conclusion=str(conclusion or "")[:8000],
        )
        version = int(session.get("repo_lock_version") or 0)
        with sqlite_runtime.short_transaction(
            db, "登记本机候选交付", immediate=True,
        ):
            current = db.execute(
                """SELECT * FROM wb_conflict_session
                   WHERE id=? AND repo_lock_version=? AND repo_lock_held=1
                     AND turn_claimed=1 AND status='running'""",
                (session["id"], version),
            ).fetchone()
            if not current:
                raise RuntimeError("本机合并已停止或执行轮次已变化，拒绝登记候选。")
            db.execute(
                """UPDATE wb_conflict_session
                   SET local_candidate=?,status='awaiting_acceptance',
                       last_error='',last_output=?,resume_on_restart=0,updated=?
                   WHERE id=? AND repo_lock_version=? AND repo_lock_held=1
                     AND turn_claimed=1 AND status='running'""",
                (
                    candidate, str(conclusion or ""), _now(),
                    session["id"], version,
                ),
            )
            conflict_report.write(db, session["id"], report)
        session["local_candidate"] = candidate
        return candidate


def _validate_candidate(session, report, expected):
    root = Path(session["repo_root"])
    candidate = session["local_candidate"]
    path = Path(session["worktree_path"])
    operation = git_tree._operation_blocker(path)
    status = git_tree._run(path, ["status", "--porcelain", "-z"], check=False)
    if (report.get("status") != "agent_review"
            or not candidate or expected != candidate or report.get("committed") != candidate
            or report.get("head") != candidate or report.get("base") != session["local_base"]
            or report.get("local_head") != session["local_head"]
            or operation or status.returncode or status.stdout
            or _git(path, "rev-parse", "HEAD").strip() != candidate
            or _git(path, "rev-parse", "HEAD^{tree}").strip() != report.get("tree")):
        raise HTTPException(409, "候选版本或交付记录已变化，请刷新后重新交付。")
    endpoint(
        root, session["local_source"], "源",
        session["local_source_path"], session["local_head"],
    )
    return root


def _target_for_accept(session, expected):
    root = Path(session["repo_root"])
    branch = session["base_branch"]
    base = session["local_base"]
    expected_path = session["local_target_path"]
    if branch == "main" and not git_tree._worktree_for(root, branch):
        if expected_path:
            raise git_tree.GitError("目标分支或工作树已变化，请重新创建合并。")
        _, actual = git_tree._branch_tip(root, branch)
        if actual not in (base, expected):
            raise git_tree.GitError("目标分支在候选交付后已变化，拒绝覆盖。")
        return "", actual
    if expected_path == "":
        raise git_tree.GitError("目标分支已在其他工作树检出，请重新创建合并。")
    item = git_tree._prepare_worktree(root, branch, "目标")
    path = Path(item["path"]).resolve()
    if (path != Path(expected_path)
            or Path(git_tree._repo_key(path)) != root
            or _git(path, "symbolic-ref", "HEAD").strip() != f"refs/heads/{branch}"):
        raise git_tree.GitError("目标工作树或提交已变化，请刷新后重新创建合并。")
    actual = _git(path, "rev-parse", "HEAD").strip()
    if actual not in (base, expected):
        raise git_tree.GitError("目标分支在候选交付后已变化，拒绝覆盖。")
    return path, actual


def validate(session, report, expected):
    _validate_candidate(session, report, expected)
    return target_endpoint(
        Path(session["repo_root"]), session["base_branch"],
        session["local_target_path"], session["local_base"],
    )[0]


def accept(session, report, expected):
    root = Path(session["repo_root"])
    with git_tree._repo_lock(git_tree._repo_key(root)):
        _validate_candidate(session, report, expected)
        target, actual = _target_for_accept(session, expected)
        if actual != expected:
            _validate_candidate(session, report, expected)
            checked_target, checked_actual = _target_for_accept(session, expected)
            if checked_target != target or checked_actual != actual:
                raise HTTPException(409, "目标分支在校验期间发生变化，拒绝覆盖。")
        already_applied = actual == expected
        if not already_applied:
            if actual != session["local_base"]:
                raise HTTPException(409, "目标分支已变化，拒绝覆盖。")
            if not git_tree._is_ancestor(root, session["local_base"], expected):
                raise HTTPException(409, "候选无法快进到目标。")
            if target:
                _git(target, "merge", "--ff-only", "--no-overwrite-ignore", expected)
                actual = _git(target, "rev-parse", "HEAD").strip()
            else:
                _git(root, "update-ref", "-m", "FlowPilot local merge", "refs/heads/main",
                     expected, session["local_base"])
                actual = git_tree._local_branch_tip(root, "main")
        if actual != expected:
            raise HTTPException(409, "目标提交与候选不一致，请检查本机 Git 状态。")
        return {
            "merged": True,
            "already_applied": already_applied,
            "target": session["base_branch"],
            "commit": expected,
        }
