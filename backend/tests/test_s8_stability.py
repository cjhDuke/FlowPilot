"""Comprehensive S8 stability and maintenance regression tests."""

from __future__ import annotations

import pathlib
import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient

root_dir = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(root_dir / "backend"))
sys.path.insert(0, str(root_dir / "scripts"))

import codex_adapter
import main
import recovery
import release_check


def _wb_client(db_path: pathlib.Path):
    app = main.create_app(db_path)
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    base_headers = {
        "Host": "127.0.0.1:8000",
        "Origin": "http://127.0.0.1:8000",
        "Sec-Fetch-Site": "same-origin",
    }
    sess = client.get("/api/workbench/session", headers=base_headers)
    assert sess.status_code == 200
    token = sess.json()["token"]
    headers = {**base_headers, "X-Workbench-Token": token}
    return client, headers, token


def test_upgrade_from_s0_sample_and_backup_restore(tmp_path):
    old_db = tmp_path / "old_workbench.sqlite3"
    recovery.create_sample_database(old_db)

    client, headers, _ = _wb_client(old_db)

    # Verify old projects remain readable after S1-S8 schema migration
    resp = client.get("/api/projects")
    assert resp.status_code == 200
    assert len(resp.json()) >= 1

    # Verify /maintenance/health
    h_resp = client.get("/api/workbench/maintenance/health", headers=headers)
    assert h_resp.status_code == 200
    h_data = h_resp.json()
    assert h_data["product_version"] == (root_dir / "VERSION").read_text(encoding="utf-8").strip()
    assert h_data["api_version"] == "0.4"
    assert h_data["database"]["quick_check"] == "ok"

    # Verify /maintenance/backup creates checksummed SQLite backup
    b_resp = client.post("/api/workbench/maintenance/backup", headers=headers)
    assert b_resp.status_code == 200
    b_data = b_resp.json()
    assert len(b_data["sha256"]) == 64
    assert b_data["quick_check"] == "ok"
    assert b_data["foreign_key_errors"] == 0

    # Verify /maintenance/backups lists the created backup
    list_resp = client.get("/api/workbench/maintenance/backups", headers=headers)
    assert list_resp.status_code == 200
    names = [item["name"] for item in list_resp.json()["items"]]
    assert b_data["name"] in names

    # Verify scripts/recovery.py restore to a brand-new target path
    new_target = tmp_path / "restored_workbench.sqlite3"
    restore_info = recovery.restore(pathlib.Path(b_data["path"]), new_target)
    assert restore_info["integrity"] == "ok"
    assert new_target.is_file()


def test_chinese_and_space_path_repository(tmp_path):
    repo_dir = tmp_path / "测试 项目 2026"
    repo_dir.mkdir(parents=True, exist_ok=True)

    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_dir, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True, capture_output=True, text=True)
    (repo_dir / "README.md").write_text("# 中文路径测试\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=repo_dir, check=True, capture_output=True, text=True)

    db_path = tmp_path / "wb.sqlite3"
    client, headers, _ = _wb_client(db_path)

    r_resp = client.post("/api/workbench/repositories", headers=headers, json={"path": str(repo_dir)})
    assert r_resp.status_code == 200, r_resp.text
    repo_id = r_resp.json()["id"]

    p_resp = client.post(
        "/api/workbench/tasks/preview",
        headers=headers,
        json={
            "repository_id": repo_id,
            "goal": "验证含中文与空格路径的仓库分析预览",
            "acceptance": "能够识别 README.md 且无编码报错",
            "files": ["README.md"],
            "tool": "codex",
        },
    )
    assert p_resp.status_code == 200, p_resp.text
    assert "README.md" in p_resp.json()["prompt"]


def test_tool_path_failure_and_malformed_output(tmp_path, monkeypatch):
    monkeypatch.setattr(
        codex_adapter,
        "probe",
        lambda: {"ready": False, "launch": "未找到", "reason": "模拟工具路径变更失效：请重新配置 Codex 路径。"},
    )
    db_path = tmp_path / "wb.sqlite3"
    client, headers, _ = _wb_client(db_path)

    resp = client.get("/api/workbench/maintenance/health", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["tools"]["codex"]["available"] is False
    assert "模拟工具路径变更失效" in data["tools"]["codex"]["hint"]


def test_low_disk_space_protection(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWPILOT_TEST_FREE_MB", "100")
    db_path = tmp_path / "wb.sqlite3"
    client, headers, _ = _wb_client(db_path)

    resp = client.get("/api/workbench/maintenance/health", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["disk"]["low_space"] is True

    b_resp = client.post("/api/workbench/maintenance/backup", headers=headers)
    assert b_resp.status_code == 507
    assert "磁盘剩余空间不足" in b_resp.text


def test_workspace_cleanup_safety_boundaries(tmp_path):
    db_path = tmp_path / "wb.sqlite3"
    client, headers, _ = _wb_client(db_path)

    ws_active = tmp_path / "ws_active"
    ws_active.mkdir()
    ws_review = tmp_path / "ws_review"
    ws_review.mkdir()
    ws_clean = tmp_path / "ws_clean"
    ws_clean.mkdir()
    (ws_clean / "temp.txt").write_text("archived", encoding="utf-8")
    protected_repo = tmp_path / "protected_repo"
    protected_repo.mkdir()
    (protected_repo / "important.txt").write_text("do not delete", encoding="utf-8")

    with sqlite3.connect(db_path) as conn:
        conn.execute("INSERT OR REPLACE INTO wb_repo(id, root) VALUES (?, ?)", ("repo-1", str(protected_repo)))
        conn.execute(
            "INSERT OR REPLACE INTO wb_change(id, repository_id, status, data) VALUES (?, ?, ?, ?)",
            ("c-active", "repo-1", "running", '{"workspace": ' + repr(str(ws_active)).replace("'", '"').replace("\\", "\\\\") + "}"),
        )
        conn.execute(
            "INSERT OR REPLACE INTO wb_change(id, repository_id, status, data) VALUES (?, ?, ?, ?)",
            ("c-review", "repo-1", "produced", '{"workspace": ' + repr(str(ws_review)).replace("'", '"').replace("\\", "\\\\") + "}"),
        )
        conn.execute(
            """INSERT OR REPLACE INTO wb_workstream(
                id, plan_id, repository_id, ws_key, name, goal, scope_files, interface_notes,
                depends_on, mode, executor, status, worktree_path, workspace_id, base_commit,
                candidate_commit, attempt, rework_count, included, exclude_reason, error, updated, data
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "ws-clean", "p1", "repo-1", "w1", "n", "g", "[]", "", "[]", "parallel", "offline",
                "completed", str(ws_clean), "w1", "h", "c", 1, 0, 1, "", "", "", "{}",
            ),
        )
        conn.execute(
            """INSERT OR REPLACE INTO wb_workstream(
                id, plan_id, repository_id, ws_key, name, goal, scope_files, interface_notes,
                depends_on, mode, executor, status, worktree_path, workspace_id, base_commit,
                candidate_commit, attempt, rework_count, included, exclude_reason, error, updated, data
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "ws-repo", "p1", "repo-1", "w2", "n", "g", "[]", "", "[]", "parallel", "offline",
                "completed", str(protected_repo), "w2", "h", "c", 1, 0, 1, "", "", "", "{}",
            ),
        )
        conn.commit()

    ws_list = client.get("/api/workbench/maintenance/workspaces", headers=headers)
    assert ws_list.status_code == 200
    item_map = {item["id"]: item for item in ws_list.json()["items"]}

    assert item_map["wb_workstream:ws-clean"]["cleanable"] is True
    assert item_map["wb_change:c-active"]["cleanable"] is False
    assert item_map["wb_change:c-review"]["cleanable"] is False
    assert item_map["wb_workstream:ws-repo"]["cleanup_status"] == "protected"
    assert item_map["wb_workstream:ws-repo"]["cleanable"] is False

    # Active, pending_review, protected repo, and unregistered IDs must all be rejected with 409
    for bad_id in ["wb_change:c-active", "wb_change:c-review", "wb_workstream:ws-repo", "unregistered:999"]:
        bad_resp = client.post(
            "/api/workbench/maintenance/workspaces/cleanup",
            headers=headers,
            json={"workspace_ids": [bad_id], "confirmed": True},
        )
        assert bad_resp.status_code == 409

    assert ws_active.is_dir()
    assert ws_review.is_dir()
    assert (protected_repo / "important.txt").is_file()

    # Cleaning a valid archived workspace succeeds
    good_resp = client.post(
        "/api/workbench/maintenance/workspaces/cleanup",
        headers=headers,
        json={"workspace_ids": ["wb_workstream:ws-clean"], "confirmed": True},
    )
    assert good_resp.status_code == 200
    assert "wb_workstream:ws-clean" in good_resp.json()["cleaned"]
    assert not ws_clean.is_dir()
    assert (protected_repo / "important.txt").is_file()


def test_diagnostics_redaction_zero_secret_leak(tmp_path):
    db_path = tmp_path / "wb.sqlite3"
    client, headers, token = _wb_client(db_path)

    secret_key = "sk-testsecret1234567890"
    gh_token = "ghp_abcdef1234567890123456"
    private_key = "-----BEGIN RSA PRIVATE KEY-----\nMIIEoAIBAAKCAQEA0...\n-----END RSA PRIVATE KEY-----"
    win_user_path = r"C:\Users\AliceSecret\repo\project"

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO wb_task(id, repository_id, root, goal, acceptance, files, head, digest, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("task-1", "repo-1", win_user_path, f"goal with {secret_key}", f"github {gh_token} and {private_key}", "[]", "head1", "digest1", "completed"),
        )
        conn.commit()

    prev_resp = client.post("/api/workbench/maintenance/diagnostics/preview", headers=headers, json={})
    assert prev_resp.status_code == 200
    data = prev_resp.json()
    assert data["redacted_count"] >= 4
    json_text = data["json_text"]

    assert secret_key not in json_text
    assert gh_token not in json_text
    assert "BEGIN RSA PRIVATE KEY" not in json_text
    assert "AliceSecret" not in json_text
    assert token not in json_text
    assert "[REDACTED_SECRET]" in json_text
    assert "[REDACTED_PRIVATE_KEY]" in json_text
    assert "product_version" in json_text

    exp_resp = client.post("/api/workbench/maintenance/diagnostics/export", headers=headers, json={})
    assert exp_resp.status_code == 200
    assert "attachment; filename=" in exp_resp.headers["content-disposition"]
    assert secret_key not in exp_resp.text
    assert token not in exp_resp.text


def test_maintenance_readonly_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWPILOT_MAINTENANCE_WRITE", "0")
    db_path = tmp_path / "wb.sqlite3"
    client, headers, _ = _wb_client(db_path)

    assert client.get("/api/workbench/maintenance/health", headers=headers).status_code == 200
    assert client.get("/api/workbench/maintenance/data-flow", headers=headers).status_code == 200
    assert client.post("/api/workbench/maintenance/diagnostics/preview", headers=headers, json={}).status_code == 200

    assert client.post("/api/workbench/maintenance/backup", headers=headers).status_code == 403
    assert client.post(
        "/api/workbench/maintenance/workspaces/cleanup",
        headers=headers,
        json={"workspace_ids": ["x"], "confirmed": True},
    ).status_code == 403


def test_release_check_script(tmp_path):
    (tmp_path / "VERSION").write_text("1.2.0\n", encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text("# 更新日志\n\n## [1.2.0]\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# FlowPilot\n", encoding="utf-8")
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "DATA-FLOW-AND-PERMISSIONS.md").write_text("doc", encoding="utf-8")
    (docs_dir / "MIGRATION-AND-RELEASE.md").write_text("doc", encoding="utf-8")
    (docs_dir / "FlowPilot-长期开发总计划.md").write_text("doc", encoding="utf-8")
    backend_dir = tmp_path / "backend"
    backend_dir.mkdir()
    (backend_dir / "main.py").write_text('app = FastAPI(version="0.4")', encoding="utf-8")

    res = release_check.run_checks(tmp_path)
    assert res["overall_passed"] is True

    # Missing required doc should fail
    (docs_dir / "MIGRATION-AND-RELEASE.md").unlink()
    res_fail = release_check.run_checks(tmp_path)
    assert res_fail["overall_passed"] is False
