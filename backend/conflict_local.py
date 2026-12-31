"""Local Worktree merge candidates and their verification boundaries."""
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

import git_tree
import conflict_test_triage as triage
from conflict_test_policy import _git


KIND = "local_worktree"
COLUMNS = dict.fromkeys((
    "local_source", "local_source_path", "local_head", "local_target_path",
    "local_base", "local_candidate",
), "TEXT NOT NULL DEFAULT ''")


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
    return branch and not branch.startswith(("conflict/", "flowpilot/integration-"))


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
        if path.exists() or path.is_symlink() or path.parent != root.parent:
            raise git_tree.GitError("候选路径已被占用或已变化，请重新创建合并。")
        _git(root, "worktree", "add", "-b", session["branch"], str(path), base)
        db.execute("UPDATE wb_conflict_session SET local_base=? WHERE id=?", (base, session["id"]))
        db.commit()
        session["local_base"] = base


class LocalLease:
    def __init__(self, session):
        self.sid = session["id"]
        self.version = session["repo_lock_version"] + 1

    @contextmanager
    def holding(self, db, phase):
        changed = db.execute(
            """UPDATE wb_conflict_session SET repo_lock_version=?,repo_lock_held=1,repo_lock_phase=?
               WHERE id=? AND repo_lock_version=? AND turn_claimed=1 AND status='queued'""",
            (self.version, phase, self.sid, self.version - 1),
        )
        db.commit()
        if not changed.rowcount:
            raise RuntimeError("本机合并执行轮次已变化。")
        try:
            yield
        finally:
            db.execute(
                """UPDATE wb_conflict_session SET repo_lock_held=0,repo_lock_phase='',repo_lock_cli_path=''
                   WHERE id=? AND repo_lock_version=?""", (self.sid, self.version),
            )
            db.commit()

    def check(self, db):
        row = db.execute(
            """SELECT * FROM wb_conflict_session WHERE id=? AND repo_lock_version=?
               AND repo_lock_held=1 AND turn_claimed=1 AND status='running'""",
            (self.sid, self.version),
        ).fetchone()
        if not row:
            raise RuntimeError("本机合并已停止或执行轮次已变化。")
        return dict(row)


def save_candidate(db, session, report, tree):
    path = Path(session["worktree_path"])
    with git_tree._repo_lock(session["repo_root"]):
        endpoints(session)
        if (report["base"] != session["local_base"] or tree != report["tree"]
                or _git(path, "rev-parse", "HEAD").strip() != report["head"]
                or _git(path, "symbolic-ref", "HEAD").strip() != f"refs/heads/{session['branch']}"):
            raise RuntimeError("候选工作树已变化，请重新验证。")
        if not session["local_candidate"] and _git(path, "rev-parse", "MERGE_HEAD").strip() != session["local_head"]:
            raise RuntimeError("合并来源已变化。")
        triage.commit(session, tree, auto_push=False)
        candidate = _git(path, "rev-parse", "HEAD").strip()
        for tip in (session["local_base"], session["local_head"]):
            if not git_tree._is_ancestor(path, tip, candidate):
                raise RuntimeError("候选提交缺少已验证的分支历史。")
        report.update(committed=candidate, head=candidate, local_head=session["local_head"])
        db.execute("UPDATE wb_conflict_session SET local_candidate=? WHERE id=?", (candidate, session["id"]))
        triage.save(db, session["id"], report)


def validate(session, report, expected):
    candidate = session["local_candidate"]
    path = Path(session["worktree_path"])
    if (not candidate or expected != candidate or report.get("committed") != candidate
            or report.get("head") != candidate or report.get("base") != session["local_base"]
            or report.get("local_head") != session["local_head"]
            or _git(path, "rev-parse", "HEAD^{tree}").strip() != report.get("tree")):
        raise HTTPException(409, "候选版本或验证记录已变化，请刷新后重新验证。")
    return endpoints(session)[0]


def accept(session, report, expected):
    target = validate(session, report, expected)
    if target:
        _git(target, "merge", "--ff-only", "--no-overwrite-ignore", expected)
        actual = _git(target, "rev-parse", "HEAD").strip()
    else:
        root = Path(session["repo_root"])
        if not git_tree._is_ancestor(root, session["local_base"], expected):
            raise HTTPException(409, "候选无法快进到目标。")
        _git(root, "update-ref", "-m", "FlowPilot local merge", "refs/heads/main", expected, session["local_base"])
        actual = git_tree._local_branch_tip(root, "main")
    if actual != expected:
        raise HTTPException(409, "目标提交与候选不一致，请检查本机 Git 状态。")
    return {"merged": True, "target": session["base_branch"], "commit": expected}
