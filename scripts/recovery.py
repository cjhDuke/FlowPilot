"""Safe, local SQLite backup, verification and restore utilities for FlowPilot."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

TABLES = ("project", "asset", "run", "step", "conversation", "model_settings", "api_keys")


class RecoveryError(ValueError):
    pass


def _readonly(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise RecoveryError(f"数据库不存在：{path}")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.execute("PRAGMA query_only=ON")
    return conn


def _validate(conn: sqlite3.Connection) -> dict:
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RecoveryError("SQLite 完整性校验失败，已拒绝使用该文件。")
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = set(TABLES) - tables
        if missing:
            raise RecoveryError("不是兼容的 FlowPilot 数据库，缺少必要表。")
        violations = conn.execute("PRAGMA foreign_key_check").fetchone()
        if violations:
            raise RecoveryError("数据库关联校验失败，已拒绝使用该文件。")
        counts = {name: conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in TABLES}
        return {"integrity": "ok", "tables": counts}
    except sqlite3.DatabaseError as exc:
        raise RecoveryError("SQLite 文件损坏或无法读取，已拒绝使用该文件。") from exc


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _publish_exclusive(temporary: str, destination: Path) -> None:
    """Atomically publish a complete same-directory file without replacing a target."""
    os.link(temporary, destination)


def backup(source: str | Path, destination: str | Path) -> dict:
    return _copy_database(source, destination, "备份")


def _copy_database(source, destination, operation):
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise RecoveryError(f"{operation}目标必须与源数据库不同。")
    if destination.exists():
        raise RecoveryError(f"拒绝覆盖已存在的{operation}目标。")
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".flowpilot-backup-", suffix=".sqlite3", dir=destination.parent)
    os.close(fd)
    try:
        with closing(_readonly(source)) as src, closing(sqlite3.connect(temporary)) as dst:
            with dst:
                _validate(src)
                src.backup(dst)
        with closing(_readonly(Path(temporary))) as check:
            summary = _validate(check)
        _publish_exclusive(temporary, destination)
        return {**summary, "sha256": _digest(destination), "path": str(destination)}
    finally:
        Path(temporary).unlink(missing_ok=True)


def verify(source: str | Path) -> dict:
    source = Path(source)
    with closing(_readonly(source)) as conn:
        summary = _validate(conn)
    return {**summary, "sha256": _digest(source), "path": str(source)}


def restore(source: str | Path, destination: str | Path) -> dict:
    return _copy_database(source, destination, "恢复")


def create_sample_database(path: str | Path, dpapi_available: bool = False) -> dict:
    """Create a synthetic desktop-acceptance database at a new path."""
    from fastapi.testclient import TestClient
    from main import create_app

    path = Path(path)
    if path.exists():
        raise RecoveryError("样本库目标已存在；请指定一个新路径。")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TestClient(create_app(path)) as client:
        project = client.post("/api/projects", json={"name": "S0 合成恢复验收项目"})
        project.raise_for_status()
        project_id = project.json()["id"]
        flow = {"version": 1, "nodes": [
            {"id": "source", "tool": "read", "params": {"file_id": "synthetic-asset"}},
            {"id": "report", "tool": "report", "params": {"title": "合成恢复报告"}},
        ], "edges": [{"source": "source", "target": "report"}]}
        uploaded = client.post(f"/api/projects/{project_id}/files?name=synthetic.md", content=b"# Synthetic\nNo real user data.")
        uploaded.raise_for_status()
        flow["nodes"][0]["params"]["file_id"] = uploaded.json()["id"]
        client.put(f"/api/projects/{project_id}/workflow", json=flow).raise_for_status()
        # Execute the local workflow through the supported API to create a real report.
        executed = client.post(f"/api/projects/{project_id}/runs", json={"confirmed": True, "workflow": flow})
        executed.raise_for_status()
        if executed.json()["status"] != "SUCCESS":
            raise RecoveryError("样本报告未生成。")
        run_id = executed.json()["id"]
        # Keep the conversation schema and stored wire shape compatible with frontend history.
        with client.app.state.connect() as conn:
            conn.execute("INSERT INTO conversation(id,title,updated,project_id,turns) VALUES(?,?,?,?,?)",
                         ("synthetic-conversation", "失败后可继续的合成对话", 1, project_id,
                          json.dumps([{"prompt":"合成问题","answer":"","error":"合成失败上下文",
                                       "complete":False,"scope":"project","asset_id":uploaded.json()["id"]}],
                                     ensure_ascii=False)))
            conn.execute("INSERT INTO model_settings(id,profiles) VALUES(1,?)", (
                '{"profiles":[{"protocol":"openai","base_url":"https://synthetic.invalid/v1","model":"demo","id":"synthetic","name":"合成配置","models":["demo"],"custom":true}],"activeId":"synthetic"}',))
            if dpapi_available:
                import key_store
                from providers import Connection
                key_store.save(conn, "synthetic", Connection(protocol="openai", base_url="https://synthetic.invalid/v1", model="demo"), "synthetic-only-not-a-real-key")
    return {"path": str(path), "synthetic_only": True, "dpapi_available": bool(dpapi_available),
            "project_id": project_id, "run_id": run_id}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="FlowPilot SQLite 安全备份、校验与恢复")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("backup", "verify", "restore"):
        command = sub.add_parser(name)
        command.add_argument("source", type=Path, help="SQLite 数据库或备份文件")
        if name != "verify":
            command.add_argument("destination", type=Path)
    args = parser.parse_args(argv)
    try:
        result = backup(args.source, args.destination) if args.command == "backup" else verify(args.source) if args.command == "verify" else restore(args.source, args.destination)
    except (RecoveryError, OSError, sqlite3.Error) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
