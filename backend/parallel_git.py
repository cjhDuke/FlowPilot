"""Parallel Git operations and workstream worktree management for S6."""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import change_files
import change_git
import repositories

_GIT_META_LOCK = threading.Lock()


def _fail(message: str):
    raise ValueError(message)


def validate_scope_paths(scope_files: list[str]) -> list[str]:
    """Normalize and validate scope paths list.
    Allows exact file paths (e.g. backend/scheduler.py) or directory prefixes (e.g. backend/tests/).
    Deduplicates and sorts the result. Empty list means unrestricted by scope (still bounded by repo).
    """
    if not scope_files:
        return []
    cleaned = []
    for item in scope_files:
        if not isinstance(item, str) or not item.strip():
            _fail("路径项必须为非空字符串。")
        path_str = item.strip().replace("\\", "/")
        if path_str.startswith("/") or "\x00" in path_str:
            _fail("路径越界或格式无效。")
        parts = [p for p in path_str.split("/") if p]
        if not parts or any(p in ("", ".", "..") for p in parts):
            _fail("路径包含无效部分。")
        for part in parts:
            stem = part.split(".", 1)[0].upper()
            reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
            if (re.search(r'[\x00-\x1f<>:"|?*]', part) or part.rstrip(" .") != part or stem in reserved
                    or part.casefold() in {".git", ".gitattributes", ".gitmodules", "git~1"}):
                _fail(f"路径包含非法字符或保留名称: {part}")
        is_dir = path_str.endswith("/")
        norm_parts = []
        for p in parts:
            norm_parts.append(p)
        joined = "/".join(norm_parts)
        if is_dir:
            joined += "/"
        cleaned.append(joined)
    return sorted(list(set(cleaned)))


def check_changed_files_in_scope(changed_files: list[str], scope_files: list[str]) -> dict:
    """Check if all changed_files are within scope_files.
    If scope_files is empty, returns {"ok": True, "out_of_scope": []}.
    """
    scopes = validate_scope_paths(scope_files)
    if not scopes:
        return {"ok": True, "out_of_scope": []}

    out_of_scope = []
    for f in changed_files:
        f_norm = f.replace("\\", "/")
        matched = False
        for s in scopes:
            if s.endswith("/"):
                if f_norm == s.rstrip("/") or f_norm.startswith(s):
                    matched = True
                    break
            else:
                if f_norm == s:
                    matched = True
                    break
        if not matched:
            out_of_scope.append(f)

    return {"ok": len(out_of_scope) == 0, "out_of_scope": sorted(list(set(out_of_scope)))}


def create_workstream_workspace(repo_root: str, base_commit: str, workspace_uuid: str) -> dict:
    """Create independent detached-HEAD worktree reusing change_git.create."""
    with _GIT_META_LOCK:
        ws_path = change_git.create(repo_root, base_commit, workspace_uuid)
    return {
        "workspace": ws_path,
        "workspace_id": workspace_uuid,
        "base_commit": base_commit
    }


def commit_workstream_changes(repo_root: str, worktree_path: str, base_commit: str, scope_files: list[str], message: str) -> dict:
    """Commit changes in a workstream worktree, validating scope and non-empty changes."""
    root = Path(repo_root).resolve()
    wt = Path(worktree_path).resolve()

    diff_output = repositories._git(wt, "status", "--porcelain", "-uall").decode("utf-8", "replace")
    changed = []
    for line in diff_output.splitlines():
        if not line.strip():
            continue
        raw_path = line[3:].strip()
        if " -> " in raw_path:
            raw_path = raw_path.split(" -> ", 1)[1].strip()
        fpath = raw_path.strip('"').replace("\\", "/")
        if fpath:
            changed.append(fpath)

    if not changed:
        _fail("工作流未产出任何代码变更。")

    scope_check = check_changed_files_in_scope(changed, scope_files)
    if not scope_check["ok"]:
        out_str = ", ".join(scope_check["out_of_scope"])
        _fail(f"改动超出获批文件范围: {out_str}")

    commit_sha = change_files.commit_worktree(str(wt), base_commit)
    diff_summary = change_files.diff(str(root), base_commit, commit_sha)
    
    return {
        "candidate": commit_sha,
        "files": changed,
        "summary": {"diff_count": len(diff_summary)}
    }


def integrate_candidates(repo_root: str, base_commit: str, integration_uuid: str, candidates: list[dict]) -> dict:
    """Integrate multiple candidate commits into an integration worktree."""
    root = Path(repo_root).resolve()
    
    with _GIT_META_LOCK:
        int_path = change_git.create(str(root), base_commit, integration_uuid)
    int_path_obj = Path(int_path)

    merged_ids = []
    merged_so_far = []

    try:
        for idx, cand in enumerate(candidates):
            ws_id = cand["workstream_id"]
            ws_name = cand["name"]
            c_sha = cand["candidate"]
            
            try:
                repositories._git(int_path_obj, "-c", "user.name=FlowPilot", "-c", "user.email=flowpilot@local", "merge", "--no-commit", "--no-ff", c_sha)
            except Exception:
                conflict_bytes = repositories._git(int_path_obj, "diff", "--name-only", "--diff-filter=U", allowed=(0, 1))
                conflict_str = conflict_bytes.decode("utf-8", "replace") if isinstance(conflict_bytes, bytes) else str(conflict_bytes)
                conflict_files = [line.strip().replace("\\", "/") for line in conflict_str.splitlines() if line.strip()]
                
                repositories._git(int_path_obj, "merge", "--abort", allowed=(0, 1))
                cleanup_workspace(str(root), int_path, base_commit, integration_uuid)

                conflicts_detail = []
                for cf in conflict_files:
                    conflicts_detail.append({
                        "file": cf,
                        "workstream_id": ws_id,
                        "workstream_name": ws_name,
                        "merged_so_far": list(merged_so_far)
                    })

                return {
                    "status": "conflict",
                    "candidate": "",
                    "workspace": "",
                    "workspace_id": integration_uuid,
                    "conflicts": conflicts_detail,
                    "merged_workstream_ids": list(merged_ids),
                    "error": f"集成冲突发生在工作流 {ws_name} ({ws_id}) 与已有合并之间。"
                }

            status_out = repositories._git(int_path_obj, "status", "--porcelain").decode("utf-8", "replace").strip()
            if status_out:
                msg = f"FlowPilot S6 Integration: merge workstream {ws_name} ({ws_id})"
                repositories._git(int_path_obj, "-c", "user.name=FlowPilot", "-c", "user.email=flowpilot@local", "commit", "-m", msg)
            
            merged_ids.append(ws_id)
            merged_so_far.append({"workstream_id": ws_id, "name": ws_name, "candidate": c_sha})

        # Squash merged tree back onto base_commit with staged index so it matches S2/S3/S5 wb_change contract 100%.
        repositories._git(int_path_obj, "reset", "--soft", base_commit)
        final_commit = change_files.commit_worktree(str(int_path_obj), base_commit)
        diff_files_bytes = repositories._git(int_path_obj, "diff", "--name-only", base_commit, final_commit)
        diff_files_str = diff_files_bytes.decode("utf-8", "replace") if isinstance(diff_files_bytes, bytes) else str(diff_files_bytes)
        files_list = [line.strip().replace("\\", "/") for line in diff_files_str.splitlines() if line.strip()]

        return {
            "status": "succeeded",
            "candidate": final_commit,
            "workspace": int_path,
            "workspace_id": integration_uuid,
            "conflicts": [],
            "merged_workstream_ids": merged_ids,
            "files": files_list,
            "error": ""
        }

    except Exception as ex:
        try:
            cleanup_workspace(str(root), int_path, base_commit, integration_uuid)
        except Exception:
            pass
        raise ex


def cleanup_workspace(repo_root: str, worktree_path: str, base_commit: str, workspace_uuid: str) -> bool:
    """Safely remove worktree via change_git.remove (handles advanced HEAD after commits)."""
    if not worktree_path or not Path(worktree_path).exists():
        return True
    head_to_check = base_commit
    try:
        current_head = repositories._git(Path(worktree_path), "rev-parse", "--verify", "HEAD^{commit}").decode("ascii", "strict").strip()
        if current_head:
            head_to_check = current_head
    except Exception:
        pass
    with _GIT_META_LOCK:
        try:
            change_git.remove(repo_root, worktree_path, head_to_check, workspace_uuid)
            return True
        except Exception:
            try:
                change_git.remove(repo_root, worktree_path, base_commit, workspace_uuid)
                return True
            except Exception:
                return False
