"""Isolated integration workspace and evidence for one conflict-handling batch."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re

import git_tree


class BatchIntegrationError(RuntimeError):
    """A batch integration precondition or final verification failed."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _safe_component(value, fallback):
    text = re.sub(r"[^0-9A-Za-z._-]+", "-", str(value or "")).strip("-._")
    text = re.sub(r"-{2,}", "-", text)
    return text or fallback


def _repo_key(repo_root):
    base = git_tree._repo(repo_root)
    return base, Path(git_tree._repo_key(base))


def _repo_name(repo_key):
    return _safe_component(repo_key.name, "repo")[:60]


def _repo_digest(repo_key):
    normalized = os.path.normcase(os.path.normpath(str(repo_key)))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]


def _batch_id(batch_id):
    return _safe_component(batch_id, "batch")[:16]


def integration_branch(batch_id, base_branch="main"):
    base = _safe_component(base_branch, "target")[:80]
    return f"flowpilot/conflict-batch-{_batch_id(batch_id)}-{base}"


def integration_worktree(repo_root, batch_id):
    _, repo_key = _repo_key(repo_root)
    parent = (
        Path.home()
        / ".codex"
        / "worktrees"
        / "flowpilot-batches"
        / f"{_repo_name(repo_key)}-{_repo_digest(repo_key)}"
    )
    return parent / _batch_id(batch_id)


def _rev(path, value, label):
    result = git_tree._run(
        path, ["rev-parse", "--verify", f"{value}^{{commit}}"], check=False,
    )
    sha = git_tree._text(result).strip()
    if result.returncode or not sha:
        raise BatchIntegrationError(f"无法解析{label}：{value}")
    return sha


def _tree(path, value, label):
    result = git_tree._run(
        path, ["rev-parse", "--verify", f"{value}^{{tree}}"], check=False,
    )
    tree = git_tree._text(result).strip()
    if result.returncode or not tree:
        raise BatchIntegrationError(f"无法解析{label}的目录树。")
    return tree


def _remote_name(repo_path, remote):
    name = str(remote or "").strip()
    if not name or name not in git_tree._remote_names(repo_path):
        raise BatchIntegrationError(f"仓库未配置远端 {name or '(空)'}。")
    return name


def _status(path):
    return git_tree._text(
        git_tree._run(path, ["status", "--porcelain"])
    ).strip()


def _fetch_target(path, remote, base_branch, batch_id):
    ref = f"refs/flowpilot/batch/{_batch_id(batch_id)}/target"
    result = git_tree._run(
        path,
        [
            "fetch", "--no-tags", "--no-write-fetch-head",
            remote, f"+refs/heads/{base_branch}:{ref}",
        ],
        check=False,
        timeout=180,
    )
    if result.returncode:
        raise BatchIntegrationError(
            f"拉取目标分支 {remote}/{base_branch} 失败："
            f"{git_tree._failure_text(result)}"
        )
    return ref, _rev(path, ref, "目标分支")


def _fetch_pull(path, remote, batch_id, item):
    number = int(item.get("pr_number") or 0)
    if number <= 0:
        raise BatchIntegrationError("批次项缺少 PR 编号。")
    ref = f"refs/flowpilot/batch/{_batch_id(batch_id)}/pr/{number}"
    refspec = f"+refs/pull/{number}/head:{ref}"
    result = git_tree._run(
        path,
        ["fetch", "--no-tags", "--no-write-fetch-head", remote, refspec],
        check=False,
        timeout=180,
    )
    if result.returncode:
        raise BatchIntegrationError(
            f"拉取 PR #{number} 失败：{git_tree._failure_text(result)}"
        )
    return ref, _rev(path, ref, f"PR #{number} 头提交")


def _registered(path, branch):
    try:
        target, worktree = git_tree._worktree_at(
            git_tree._repo(path), str(path),
        )
    except git_tree.GitError as exc:
        raise BatchIntegrationError(f"批次集成工作树无效：{exc}") from exc
    if worktree.get("bare") or worktree.get("locked"):
        raise BatchIntegrationError("批次集成工作树必须是非裸、未锁定目录。")
    if worktree.get("branch") != branch:
        raise BatchIntegrationError(
            f"批次集成工作树当前分支为 {worktree.get('branch') or '分离 HEAD'}，"
            f"预期为 {branch}。"
        )
    return target, worktree


def _base_metadata_ref(info, remote, base_branch):
    """Pick a displayable base ref for git_tree worktree bookkeeping."""
    wanted = str(base_branch or "").strip()
    if not wanted:
        return ""
    local_names = {
        item["name"] for item in info.get("refs", []) if item["group"] == "branch"
    }
    if wanted in local_names:
        return wanted
    remote_names = {
        item["name"] for item in info.get("refs", []) if item["group"] == "remote"
    }
    qualified = f"{remote}/{wanted}"
    if qualified in remote_names:
        return qualified
    return ""


def ensure_worktree(conn, batch, agent_session, workspace):
    """Create or resume the single isolated integration worktree for a batch."""
    root, repo_key = _repo_key(batch["repo_root"])
    base_branch = str(agent_session.get("base_branch") or "main").strip() or "main"
    remote = _remote_name(
        root, agent_session.get("base_remote") or workspace.get("upstream_remote") or "upstream",
    )
    branch = str(batch.get("integration_branch") or "").strip() or integration_branch(
        batch["id"], base_branch,
    )
    path = Path(
        str(batch.get("integration_worktree_path") or "").strip()
        or integration_worktree(root, batch["id"])
    )

    if path.is_dir():
        target, _worktree = _registered(path, branch)
        if _repo_key(target)[1] != repo_key or target.resolve() == root.resolve():
            raise BatchIntegrationError("集成工作树不属于当前仓库或与用户工作区重合。")
        if agent_session.get("branch") and agent_session["branch"] != branch:
            raise BatchIntegrationError("集成分支与当前会话绑定不符。")
    else:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise BatchIntegrationError(f"无法创建批次工作树父目录：{path.parent}") from exc
        existing = git_tree._run(
            root, ["show-ref", "--verify", f"refs/heads/{branch}"], check=False,
        )
        if existing.returncode == 0:
            start = _rev(root, f"refs/heads/{branch}", "批次集成分支")
            mode = "existing"
            create_flag = False
            base_ref = ""
        else:
            _, start = _fetch_target(root, remote, base_branch, batch["id"])
            mode = "branch"
            create_flag = True
        base_meta = _base_metadata_ref(
            git_tree.overview(root), remote, base_branch,
        )
        created = git_tree.create_worktree(
            repo=str(root),
            path=str(path),
            branch=branch,
            create=create_flag,
            start=start,
            mode=mode,
            base=base_meta,
            conn=conn,
        )
        target = Path(created["path"])
        _registered(target, branch)

    target_ref, target_sha = _fetch_target(target, remote, base_branch, batch["id"])
    refs = refresh_pull_refs(target, remote, batch["id"], batch.get("items") or [])
    head = _rev(target, "HEAD", "批次集成 HEAD")
    tree = _tree(target, head, "批次集成 HEAD")
    conn.execute(
        """UPDATE wb_conflict_batch
           SET repo_root=?,integration_branch=?,integration_worktree_path=?,
               integration_base=?,integration_head=?,integration_tree=?,updated=?
           WHERE id=?""",
        (
            str(root), branch, str(target), target_sha, head, tree, _now(),
            batch["id"],
        ),
    )
    return {
        "repo_root": str(root),
        "repo_key": str(repo_key),
        "remote": remote,
        "base_branch": base_branch,
        "branch": branch,
        "worktree_path": str(target),
        "target_ref": target_ref,
        "target_sha": target_sha,
        "head": head,
        "tree": tree,
        "dirty": bool(_status(target)),
        "pull_refs": refs,
    }


def refresh_pull_refs(path, remote, batch_id, items):
    """Fetch current PR heads without changing the integration branch."""
    refs = {}
    for item in items:
        if int(item.get("pr_number") or 0) <= 0:
            continue
        ref, tip = _fetch_pull(path, remote, batch_id, item)
        refs[int(item["pr_number"])] = {
            "ref": ref,
            "sha": tip,
            "recorded_sha": str(item.get("pr_head_sha") or ""),
            "changed": bool(item.get("pr_head_sha") and tip != item["pr_head_sha"]),
        }
    return refs


def _merge_records(path, base, head):
    result = git_tree._run(
        path,
        [
            "log", "--first-parent", "--merges", "--reverse", "--format=%H%x00%P%x00%s",
            f"{base}..{head}",
        ],
        check=False,
        timeout=120,
    )
    if result.returncode:
        return []
    records = []
    for index, line in enumerate(git_tree._text(result).splitlines(), 1):
        parts = line.split("\x00")
        if len(parts) < 3:
            continue
        commit, parents, subject = parts[0], parts[1].split(), "\x00".join(parts[2:])
        records.append({
            "commit": commit,
            "parents": parents,
            "subject": subject,
            "order": index,
        })
    return records


def _conflict_files(path, left, right):
    result = git_tree._run(
        path,
        ["merge-tree", "--write-tree", "--messages", left, right],
        check=False,
        timeout=120,
    )
    if not result.returncode:
        return []
    output = git_tree._text(result)
    files = set()
    for line in output.splitlines():
        if line.startswith("CONFLICT "):
            match = re.search(r":\s+(?:Merge conflict in\s+)?(.+?)(?:\s+deleted in|$)", line)
            if match:
                value = match.group(1).strip()
                if value and " " not in value:
                    files.add(value)
        elif "\t" in line and not re.match(r"^[0-9a-f]{40}\b", line):
            files.add(line.split("\t", 1)[1].strip())
    return sorted(files)


def inspect_merges(path, base, items):
    """Bind each active PR to its own merge commit and report missing work."""
    head = _rev(path, "HEAD", "批次集成 HEAD")
    tree = _tree(path, head, "批次集成 HEAD")
    merges = _merge_records(path, base, head)
    results = []
    claimed = set()
    for item in items:
        number = int(item.get("pr_number") or 0)
        pr_head = str(item.get("pr_head_sha") or "").strip()
        entry = {
            "session_id": item.get("id") or "",
            "pr_number": number,
            "pr_head": pr_head,
            "status": "pending",
            "merge_commit": "",
            "merge_order": 0,
            "merge_parents": [],
            "merge_subject": "",
            "changed_files": [],
            "conflict_files": [],
            "conflict_resolved": False,
            "tree": tree,
            "error": "",
        }
        if not pr_head:
            entry.update(status="failed", error="缺少 PR 头提交。")
            results.append(entry)
            continue
        if git_tree._is_ancestor(path, pr_head, base):
            entry.update(status="already_merged", merge_commit=pr_head)
            results.append(entry)
            continue
        matches = [
            record for record in merges
            if record["parents"][1:] == [pr_head] and record["commit"] not in claimed
        ]
        if matches:
            merge = matches[-1]
            claimed.add(merge["commit"])
            parent1 = merge["parents"][0] if merge["parents"] else base
            changed = sorted(set(git_tree._text(git_tree._run(
                path,
                ["diff", "--no-renames", "--name-only", "-z", parent1, merge["commit"]],
                check=False,
                timeout=120,
            )).split("\0")) - {""})
            conflicts = _conflict_files(path, parent1, pr_head)
            entry.update(
                status="merged",
                merge_commit=merge["commit"],
                merge_order=merge["order"],
                merge_parents=list(merge["parents"]),
                merge_subject=merge["subject"],
                changed_files=changed,
                conflict_files=conflicts,
                conflict_resolved=bool(conflicts),
            )
        elif git_tree._is_ancestor(path, pr_head, head):
            entry.update(
                status="failed",
                error="PR 已包含在集成分支中，但没有独立的 merge commit；"
                      "请使用普通 merge 保留可追溯提交。",
            )
        else:
            entry.update(status="unmerged", error="PR 头提交尚未进入集成分支。")
        results.append(entry)
    return {
        "head": head,
        "tree": tree,
        "clean": not bool(_status(path)),
        "merges": results,
        "all_merged": bool(results) and git_tree._is_ancestor(path, base, head) and all(
            entry["status"] in ("merged", "already_merged") for entry in results
        ),
    }


def matches_snapshot(work):
    path = Path(work["worktree_path"])
    _registered(path, work["branch"])
    return (not _status(path) and not git_tree._operation_blocker(path)
            and _rev(path, "HEAD", "集成提交") == work["head"]
            and _tree(path, "HEAD", "集成目录树") == work["tree"])


def remote_head(path, remote, base_branch):
    result = git_tree._run(
        path,
        ["ls-remote", "--refs", remote, f"refs/heads/{base_branch}"],
        check=False,
        timeout=60,
        env={"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"},
    )
    if result.returncode:
        raise BatchIntegrationError(
            f"无法读取远端目标分支：{git_tree._failure_text(result)}"
        )
    for line in git_tree._text(result).splitlines():
        oid, ref = line.split("\t", 1) if "\t" in line else ("", "")
        if ref == f"refs/heads/{base_branch}" and oid:
            return oid
    raise BatchIntegrationError(f"远端缺少目标分支 {base_branch}。")


def verify_remote_baseline(path, remote, base_branch, expected_base, expected_pull_refs):
    """Read the entire approved input set in one advertisement, failing closed."""
    target = f"refs/heads/{base_branch}"
    pulls = {f"refs/pull/{int(n)}/head": n for n in expected_pull_refs}
    result = git_tree._run(
        path, ["ls-remote", "--refs", remote, target, *pulls],
        check=False, timeout=60,
        env={"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"},
    )
    if result.returncode:
        raise BatchIntegrationError("读取远端引用失败：" + git_tree._failure_text(result))
    refs = {ref: oid for oid, ref in (
        line.split("\t", 1) for line in git_tree._text(result).splitlines() if "\t" in line
    )}
    current = refs.get(target, "")
    changed = []
    if not current or current != expected_base:
        changed.append({"kind": "target", "expected": expected_base, "actual": current})
    for ref, number in pulls.items():
        expected = expected_pull_refs[number]["sha"]
        actual = refs.get(ref, "")
        if not actual or actual != expected:
            changed.append({"kind": "pull_request", "pr_number": number,
                            "expected": expected, "actual": actual})
    return {"ok": not changed, "target": current, "changed": changed}


def publish_target(path, remote, base_branch, expected_base, expected_head):
    """Push the verified integration head to the target branch without force.

    A baseline check is only a hint; the push itself carries an exact
    ``--force-with-lease`` guard so a concurrent target update cannot be
    overwritten between the check and the push.
    """
    current = remote_head(path, remote, base_branch)
    if current.lower() == str(expected_head or "").lower():
        return {
            "ok": True,
            "recovered": True,
            "remote_before": current,
            "remote_after": current,
            "message": "远端目标分支已包含本次已验证提交。",
        }
    if current.lower() != str(expected_base or "").lower():
        raise BatchIntegrationError(
            "目标分支已变化，已停止发布；请重新处理最新目标基线并验证。"
        )
    if not git_tree._is_ancestor(path, expected_base, expected_head):
        raise BatchIntegrationError("集成提交缺少已验证目标基线，拒绝发布。")
    urls = git_tree._text(git_tree._run(path, ["remote", "get-url", "--push", "--all", remote])).splitlines()
    fetch_url = git_tree._text(git_tree._run(path, ["remote", "get-url", remote])).strip()
    if urls != [fetch_url]:
        raise BatchIntegrationError("推送地址与已验证的唯一目标地址不一致。")
    result = git_tree._run(
        path,
        [
            "push", "--no-follow-tags", "--recurse-submodules=no",
            f"--force-with-lease=refs/heads/{base_branch}:{expected_base}",
            remote, f"{expected_head}:refs/heads/{base_branch}",
        ],
        check=False,
        timeout=180,
        env={"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"},
    )
    after = remote_head(path, remote, base_branch)
    if result.returncode and after.lower() != str(expected_head or "").lower():
        if after.lower() != str(expected_base or "").lower():
            # The target moved between the baseline check and the guarded push.
            # Stop without retrying so a human can re-verify against the new base.
            raise BatchIntegrationError(
                "目标分支基线在检查后发生变化，拒绝发布并停止；未改写远端历史。"
            )
        # A response can be lost after the remote accepted the push.
        raise BatchIntegrationError(
            f"推送目标分支失败：{git_tree._failure_text(result)}"
        )
    if after.lower() == str(expected_head or "").lower():
        return {
            "ok": True,
            "recovered": False,
            "remote_before": current,
            "remote_after": after,
            "message": "已验证整合提交已统一更新到远端目标分支。",
        }
    raise BatchIntegrationError("推送后目标分支已变化，已停止并保留发布记录。")


def pull_is_in_commit(path, pr_head, commit):
    return bool(pr_head) and git_tree._is_ancestor(path, pr_head, commit)


def public_workspace(batch, agent_session):
    public = {
        "batch_id": batch.get("id") or "",
        "repo_root": batch.get("repo_root") or "",
        "base_branch": agent_session.get("base_branch") or "main",
        "remote": agent_session.get("base_remote") or "upstream",
        "branch": batch.get("integration_branch") or "",
        "worktree_path": batch.get("integration_worktree_path") or "",
        "target_baseline": batch.get("integration_base") or "",
        "head_sha": batch.get("integration_head") or "",
        "tree": batch.get("integration_tree") or "",
        "verified_base": batch.get("verified_base") or "",
        "verified_head": batch.get("verified_head") or "",
        "verified_tree": batch.get("verified_tree") or "",
        "verification_status": batch.get("verification_status") or "pending",
        "publish_status": batch.get("publish_state") or "pending",
        "published_head": batch.get("published_head") or "",
    }
    return public
