"""Identify the exact reviewable S2 candidate before any S3 check is authorized."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

from fastapi import HTTPException

import changes
import checks
import repositories


def backup_before_upgrade(conn, database):
    tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('wb_repo','wb_check_run')")}
    if tables != {"wb_repo"}:
        return
    # Never replace an earlier backup, including after a manual restore.
    with tempfile.NamedTemporaryFile(dir=database.parent, prefix=database.stem + ".pre-s3-",
                                     suffix=".sqlite3", delete=False) as output:
        backup = Path(output.name)
    try:
        with closing(sqlite3.connect(backup)) as target:
            conn.backup(target)
            if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("S3 升级前数据库备份校验失败。")
    except Exception:
        backup.unlink(missing_ok=True)
        raise


def _content_digest(task):
    # Git status can trust cached size/mtime or assume-unchanged. Read bytes as well.
    workspace = Path(task["workspace"])
    tree = repositories._tree(workspace, task["candidate"])
    digest = hashlib.sha256()
    for name, (mode, kind, oid, size) in sorted(tree.items()):
        path = workspace / name
        if (kind != "blob" or mode not in ("100644", "100755")
                or path.resolve(strict=True) != path or not path.is_file()
                or path.stat().st_size != size):
            raise ValueError("工作区文件与候选不符，请重新生成候选。")
        blob = hashlib.new("sha1" if len(oid) == 40 else "sha256")
        blob.update(f"blob {size}\0".encode())
        content = hashlib.sha256()
        with path.open("rb") as source:
            while block := source.read(1024 * 1024):
                content.update(block)
                blob.update(block)
        if blob.hexdigest() != oid:
            raise ValueError("工作区字节与候选不符，请检查换行转换或重新生成候选。")
        digest.update(mode.encode() + b"\0" + name.encode() + b"\0" + content.digest())
    return digest.hexdigest(), len(tree)


def snapshot(conn, task):
    if task["status"] != "produced" or not task["candidate"] or not task["workspace"]:
        raise HTTPException(409, "只有待审候选可以生成检查快照。")
    repo = task["repository_id"]
    if changes.root_for(conn, repo) != task["root"] or changes.digest(task) != task["digest"]:
        raise HTTPException(409, "任务内容或仓库绑定已变化。")
    try:
        changes.inspect_again(task)
        changes.verify_candidate(task)
        content, count = _content_digest(task)
    except (ValueError, OSError, RuntimeError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "无法完整读取工作区，请重新核对。"
        raise HTTPException(409, reason) from None
    config = checks.load(conn, repo)
    identity = dict(task=task["id"], repository_id=repo, head=task["head"],
                    candidate=task["candidate"], target=task["target"], target_old=task["target_old"],
                    task_digest=task["digest"], content=content, files=count, revision=config["revision"])
    encoded = json.dumps([identity, config["items"]], sort_keys=True, separators=(",", ":"))
    return {**identity, "snapshot": hashlib.sha256(encoded.encode()).hexdigest()}


def register(router, connect):
    @router.get("/changes/{key}/checks/snapshot")
    def current_snapshot(key: str):
        with connect() as conn:
            return snapshot(conn, changes.load(conn, key))
