"""隔离合成库上的 S1 旧库升级、关闭回退与恢复兼容性证据。"""
import json
import sqlite3

from fastapi.testclient import TestClient

import recovery
from main import create_app


def table_names(path):
    with sqlite3.connect(path) as conn:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}


def test_s1_upgrade_disable_preserves_legacy_history_and_restores_backup(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy-documents.sqlite3"
    backup = tmp_path / "before-s1.sqlite3"
    restored = tmp_path / "restored-legacy.sqlite3"
    run_id = "synthetic-run-001"
    flow = {"version": 1, "nodes": [{"id": "report", "tool": "report",
                                     "params": {"title": "合成旧报告"}}], "edges": []}
    snapshot = json.dumps(flow, ensure_ascii=False)
    monkeypatch.setenv("FLOWPILOT_WORKBENCH", "0")

    # 先由旧文档模式创建库，再写入可逐字段核对的历史记录，并模拟旧版列结构。
    with TestClient(create_app(legacy)) as client:
        created = client.post("/api/projects", json={"name": "S1 合成旧项目"})
        assert created.status_code == 201
        project_id = created.json()["id"]
        with client.app.state.connect() as conn:
            conn.execute("UPDATE project SET flow=? WHERE id=?", (snapshot, project_id))
            conn.execute("INSERT INTO run(id,project,created,snapshot,status) VALUES(?,?,?,?,?)",
                         (run_id, project_id, "2026-12-14T08:00:00", snapshot, "SUCCESS"))
            conn.execute("INSERT INTO step(run,node,status,inputs,output,error,ms) VALUES(?,?,?,?,?,?,?)",
                         (run_id, "report", "SUCCESS", "[]", "合成报告正文", None, 12.5))

    with sqlite3.connect(legacy) as conn:
        conn.execute("ALTER TABLE run DROP COLUMN elapsed_ms")
        conn.execute("ALTER TABLE step DROP COLUMN started_ms")
    assert "wb_repo" not in table_names(legacy)

    backup_result = recovery.backup(legacy, backup)
    assert backup_result["integrity"] == "ok"
    assert recovery.verify(backup)["sha256"] == backup_result["sha256"]

    # 开启 S1：只在合成副本上执行启动迁移。
    monkeypatch.setenv("FLOWPILOT_WORKBENCH", "1")
    with TestClient(create_app(legacy)) as client:
        tables = table_names(legacy)
        assert {"wb_repo", "wb_task", "wb_confirmation", "wb_attempt", "wb_event"} <= tables
        with client.app.state.connect() as conn:
            conn.execute("INSERT INTO wb_repo(id,root) VALUES(?,?)", ("marker", str(tmp_path)))
            assert {row[1] for row in conn.execute("PRAGMA table_info(run)")} >= {
                "elapsed_ms"}
            assert {row[1] for row in conn.execute("PRAGMA table_info(step)")} >= {
                "started_ms"}

    # 关闭 S1 后历史 API 仍返回原值，且新增表仍保留。
    monkeypatch.setenv("FLOWPILOT_WORKBENCH", "0")
    with TestClient(create_app(legacy)) as client:
        assert client.get("/api/workbench/session").status_code == 404
        # 项目详情由旧 API 的项目列表与工作流接口共同核对。
        assert {"id": project_id, "name": "S1 合成旧项目"} in client.get("/api/projects").json()
        assert client.get(f"/api/projects/{project_id}/workflow").json() == flow
        assert client.get(f"/api/projects/{project_id}/runs").json() == [{
            "id": run_id, "created": "2026-12-14T08:00:00", "status": "SUCCESS"}]
        history = client.get(f"/api/runs/{run_id}")
        assert history.status_code == 200
        run = history.json()
        assert (run["id"], run["project"], run["created"], run["snapshot"], run["status"]) == (
            run_id, project_id, "2026-12-14T08:00:00", flow, "SUCCESS")
        assert run["steps"] == [{"run": run_id, "node": "report", "status": "SUCCESS",
                                 "inputs": [], "output": "合成报告正文", "error": None,
                                 "ms": 12.5, "started_ms": None}]
        assert {"wb_repo", "wb_task", "wb_confirmation", "wb_attempt", "wb_event"} <= table_names(legacy)

    # 再次启用可正常启动；从 S1 前备份恢复到不同的新路径也能正常读取旧历史。
    monkeypatch.setenv("FLOWPILOT_WORKBENCH", "1")
    with TestClient(create_app(legacy)) as client:
        with client.app.state.connect() as conn:
            assert conn.execute("SELECT root FROM wb_repo WHERE id='marker'").fetchone()[0] == str(tmp_path)
        assert client.get(f"/api/runs/{run_id}").json() == run
    recovery.restore(backup, restored)
    assert restored != legacy and restored.is_file()
    monkeypatch.setenv("FLOWPILOT_WORKBENCH", "0")
    with TestClient(create_app(restored)) as client:
        assert {"id": project_id, "name": "S1 合成旧项目"} in client.get("/api/projects").json()
        restored_run = client.get(f"/api/runs/{run_id}").json()
        assert restored_run == run
    assert "wb_repo" not in table_names(restored)
