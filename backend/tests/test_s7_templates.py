"""End-to-end tests for S7 reusable workflow templates, policies, and scheduling."""
from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

import main
import policy_resolver
import workflow_templates


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return result.stdout.strip()


def _make_repo(path: Path, language: str) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "s7@example.com")
    _git(path, "config", "user.name", "FlowPilot S7 Test")
    if language == "js":
        (path / "package.json").write_text(
            json.dumps({"name": "s7-js", "version": "1.0.0", "scripts": {"test": "node test.js"}}),
            encoding="utf-8",
        )
        (path / "index.js").write_text("export const answer = 42;\n", encoding="utf-8")
        (path / "test.js").write_text("console.log('js ok');\n", encoding="utf-8")
    else:
        (path / "app.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
        (path / "test_app.py").write_text(
            "from app import answer\n\ndef test_answer():\n    assert answer() == 42\n",
            encoding="utf-8",
        )
    _git(path, "add", ".")
    _git(path, "commit", "-m", f"initial {language} project")
    return path


def _wb_client(tmp_path: Path, monkeypatch, db_path: Path | None = None):
    monkeypatch.setenv("FLOWPILOT_TEMPLATES", "1")
    db = db_path or (tmp_path / "flowpilot.sqlite3")
    app = main.create_app(db)
    client = TestClient(app, base_url="http://127.0.0.1:8111")
    session = client.get(
        "/api/workbench/session",
        headers={"origin": "http://127.0.0.1:8111", "sec-fetch-site": "same-origin"},
    )
    assert session.status_code == 200
    headers = {
        "x-workbench-token": session.json()["token"],
        "origin": "http://127.0.0.1:8111",
        "sec-fetch-site": "same-origin",
    }
    return client, headers, db


def _bind_repo(client, headers, repo: Path) -> str:
    response = client.post(
        "/api/workbench/repositories",
        headers=headers,
        json={"path": str(repo)},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _offline_probe(**overrides):
    probe = {
        "codex": {"ready": True, "reason": "测试模拟可用"},
        "claude": {"ready": True, "reason": "测试模拟可用"},
        "aliyun": {"ready": True, "reason": "测试模拟可用"},
        "offline": {"ready": True, "reason": "本地离线执行器可用"},
    }
    for key, value in overrides.items():
        probe[key].update(value)
    return probe


def _preview(
    client,
    headers,
    repository_id: str,
    goal: str,
    *,
    template_key: str = "",
    run_override: dict | None = None,
    workstream_hints: list | None = None,
    probe_override: dict | None = None,
):
    return client.post(
        "/api/workbench/workflows/preview",
        headers=headers,
        json={
            "repository_id": repository_id,
            "template_key": template_key,
            "goal": goal,
            "acceptance": "验证全部通过",
            "inputs": {},
            "run_override": run_override or {},
            "workstream_hints": workstream_hints or [],
            "probe_override": probe_override or _offline_probe(),
        },
    )


def _start(client, headers, run: dict):
    return client.post(
        f"/api/workbench/workflows/{run['id']}/start",
        headers=headers,
        json={
            "confirmed": True,
            "approval_digest": run["approval_digest"],
            "allow_external": False,
        },
    )


def test_s7_policy_resolver_layers_probe_and_offline_fallback():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        all_ready = {
            "codex": {"ready": True},
            "claude": {"ready": True},
            "aliyun": {"ready": True},
            "offline": {"ready": True},
        }
        probes = policy_resolver.probe_executors(conn, all_ready)
        assert probes["offline"]["model"] == "offline-deterministic"
        assert probes["offline"]["quota"] == "local"
        assert probes["offline"]["model_verification"] == "verified"
        assert probes["codex"]["external"] is True
        assert probes["codex"]["quota"] == "unknown"
        assert probes["codex"]["model_verification"] == "unverified"
        assert probes["aliyun"]["cost_tier"] == 1
        assert probes["aliyun"]["model_verification"] == "verified"

        resolved = policy_resolver.resolve_policy(
            {
                "role_bindings": {"developer": "codex"},
                "write_scope": {"mode": "isolated"},
            },
            {
                "role_bindings": {"reviewer": "aliyun"},
                "max_rework_rounds": 3,
            },
            {
                "role_bindings": {"developer": "offline"},
                "project_params": {"test_command": "python -m pytest -q"},
            },
            {"max_concurrency": 3},
            conn,
            template_category="small-fix",
            probe_override=all_ready,
            required_roles=["developer"],
        )
        effective = resolved["effective"]
        sources = resolved["sources"]
        assert effective["role_bindings"]["developer"] == "offline"
        assert effective["role_bindings"]["reviewer"] == "aliyun"
        assert effective["project_params"]["test_command"] == "python -m pytest -q"
        assert effective["max_concurrency"] == 3
        assert effective["max_rework_rounds"] == 3
        assert effective["write_scope"]["mode"] == "isolated"
        assert effective["write_scope"]["forbidden_paths"] == [".git", ".env"]
        assert sources["role_bindings"]["developer"] == "repo_override"
        assert sources["role_bindings"]["reviewer"] == "template_ver"
        assert sources["project_params"]["test_command"] == "repo_override"
        assert sources["write_scope"]["mode"] == "template_default"
        assert sources["max_concurrency"] == "run_override"
        assert sources["max_rework_rounds"] == "template_ver"
        assert resolved["constraints_check"]["blocked"] is False

        fallback = policy_resolver.resolve_policy(
            {
                "role_bindings": {"developer": "codex"},
                "fallback_mode": "offline",
            },
            {},
            {},
            {},
            conn,
            template_category="small-fix",
            probe_override={**all_ready, "codex": {"ready": False}},
            required_roles=["developer"],
        )
        assert fallback["effective"]["role_bindings"]["developer"] == "offline"
        assert fallback["constraints_check"]["blocked"] is False
        assert fallback["constraints_check"]["fallback_applied"] == [{
            "role": "developer",
            "from": "codex",
            "to": "offline",
            "reason": "tool_unavailable",
        }]
    finally:
        conn.close()


def test_s7_builtin_templates_sanitize_export_import(tmp_path: Path, monkeypatch):
    client, headers, _db = _wb_client(tmp_path, monkeypatch)

    listed = client.get("/api/workbench/templates", headers=headers)
    assert listed.status_code == 200
    body = listed.json()
    assert body["enabled"] is True
    assert {item["template_key"] for item in body["templates"]} == {
        "small-fix", "cross-module-feature", "diff-review", "release-prep",
    }

    base_template = {
        "template_key": "custom-check",
        "name": "自定义检查流",
        "description": "可跨项目共享的检查模板",
        "category": "custom",
        "default_policy": {"role_bindings": {"verifier": "offline"}},
        "required_roles": ["verifier"],
        "dag": {
            "nodes": [
                {"key": "inspect", "name": "检查", "role": "verifier", "depends_on": []},
                {"key": "report", "name": "报告", "role": "verifier", "depends_on": ["inspect"]},
            ]
        },
    }

    bad_windows = json.loads(json.dumps(base_template))
    bad_windows["template_key"] = "bad-windows"
    bad_windows["default_policy"]["project_params"] = {"note": r"C:\Users\secret\secret"}
    response = client.post("/api/workbench/templates", headers=headers, json=bad_windows)
    assert response.status_code == 400

    bad_secret = json.loads(json.dumps(base_template))
    bad_secret["template_key"] = "bad-secret"
    bad_secret["description"] = "token sk-1234567890abcdef"
    response = client.post("/api/workbench/templates", headers=headers, json=bad_secret)
    assert response.status_code == 400

    bad_session = json.loads(json.dumps(base_template))
    bad_session["template_key"] = "bad-session"
    bad_session["metadata"] = {"session_id": "hard-coded-session"}
    response = client.post("/api/workbench/templates", headers=headers, json=bad_session)
    assert response.status_code == 400

    created = client.post("/api/workbench/templates", headers=headers, json=base_template)
    assert created.status_code == 200, created.text
    assert created.json()["template"]["latest_version"] == 1

    exported = client.get("/api/workbench/templates/custom-check/export", headers=headers)
    assert exported.status_code == 200
    package = exported.json()
    dumped = json.dumps(package, ensure_ascii=False)
    assert "C:\\" not in dumped
    assert "sk-" not in dumped
    for local_field in ("id", "template_id", "repository_id", "created", "updated"):
        assert local_field not in package
        assert local_field not in package["template"]

    imported_package = json.loads(json.dumps(package))
    imported_package["template_key"] = "shared-check-copy"
    imported_package["name"] = "共享检查副本"
    imported_package["template"]["template_key"] = "shared-check-copy"
    imported_package["template"]["name"] = "共享检查副本"
    imported = client.post(
        "/api/workbench/templates/import",
        headers=headers,
        json=imported_package,
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["created"] is True
    assert imported.json()["version"] == 1

    appended = client.post(
        "/api/workbench/templates/import",
        headers=headers,
        json=imported_package,
    )
    assert appended.status_code == 200, appended.text
    assert appended.json()["created"] is False
    assert appended.json()["version"] == 2
    detail = client.get("/api/workbench/templates/shared-check-copy", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["template"]["latest_version"] == 2
    assert len(detail.json()["versions"]) == 2


def test_s7_two_projects_reuse_templates_without_policy_leak(tmp_path: Path, monkeypatch):
    js_repo = _make_repo(tmp_path / "repo_js", "js")
    py_repo = _make_repo(tmp_path / "repo_python", "python")
    (js_repo / "notes.txt").write_text("untracked", encoding="utf-8")
    js_head_before = _git(js_repo, "rev-parse", "HEAD")
    py_head_before = _git(py_repo, "rev-parse", "HEAD")

    client, headers, _db = _wb_client(tmp_path, monkeypatch)
    js_id = _bind_repo(client, headers, js_repo)
    py_id = _bind_repo(client, headers, py_repo)

    js_policy = client.put(
        f"/api/workbench/repositories/{js_id}/policy",
        headers=headers,
        json={
            "policy_override": {
                "allowed_executors": ["offline"],
                "role_bindings": {"developer": "offline"},
                "fallback_mode": "pause",
            },
            "project_params": {"test_command": "node test.js", "build_command": "npm pack --dry-run"},
        },
    )
    assert js_policy.status_code == 200, js_policy.text
    py_policy = client.put(
        f"/api/workbench/repositories/{py_id}/policy",
        headers=headers,
        json={
            "policy_override": {
                "allowed_executors": ["offline", "aliyun"],
                "role_bindings": {"developer": "aliyun"},
                "allow_external": True,
                "fallback_mode": "pause",
            },
            "project_params": {"test_command": "python -m pytest -q", "build_command": "python -m build"},
        },
    )
    assert py_policy.status_code == 200, py_policy.text

    js_preview = _preview(client, headers, js_id, "修复 JS 展示问题", template_key="small-fix")
    py_preview = _preview(client, headers, py_id, "修复 Python 接口问题", template_key="small-fix")
    assert js_preview.status_code == py_preview.status_code == 200
    js_run = js_preview.json()["run"]
    py_run = py_preview.json()["run"]
    assert js_run["status"] == py_run["status"] == "draft"

    assert js_run["resolved_policy"]["project_params"]["test_command"] == "node test.js"
    assert py_run["resolved_policy"]["project_params"]["test_command"] == "python -m pytest -q"
    assert js_run["resolved_policy"]["role_bindings"]["developer"] == "offline"
    assert py_run["resolved_policy"]["role_bindings"]["developer"] == "aliyun"
    assert js_run["sources"]["project_params"]["test_command"] == "repo_override"
    assert py_run["sources"]["project_params"]["test_command"] == "repo_override"
    assert js_run["sources"]["role_bindings"]["developer"] == "repo_override"
    assert py_run["sources"]["role_bindings"]["developer"] == "repo_override"
    assert js_run["sources"]["write_scope"]["mode"] == "template_default"
    assert js_run["sources"]["max_rework_rounds"] == "template_default"

    js_start = _start(client, headers, js_run)
    py_start = _start(client, headers, py_run)
    assert js_start.status_code == py_start.status_code == 200
    assert js_start.json()["run"]["status"] == "completed"
    assert py_start.json()["run"]["status"] == "completed"
    assert js_start.json()["run"]["data"]["deliverables"]["test_command"] == "node test.js"
    assert py_start.json()["run"]["data"]["deliverables"]["test_command"] == "python -m pytest -q"

    js_release = _preview(client, headers, js_id, "准备发版", template_key="release-prep")
    py_release = _preview(client, headers, py_id, "准备发版", template_key="release-prep")
    assert js_release.status_code == py_release.status_code == 200
    js_release_run = js_release.json()["run"]
    py_release_run = py_release.json()["run"]
    assert js_release_run["resolved_policy"]["project_params"]["test_command"] == "node test.js"
    assert py_release_run["resolved_policy"]["project_params"]["test_command"] == "python -m pytest -q"
    assert js_release_run["resolved_policy"]["write_scope"]["mode"] == "readonly"
    assert js_release_run["resolved_policy"]["auto_push"] is False

    js_release_start = _start(client, headers, js_release_run)
    py_release_start = _start(client, headers, py_release_run)
    assert js_release_start.status_code == py_release_start.status_code == 200
    js_deliverables = js_release_start.json()["run"]["data"]["deliverables"]
    py_deliverables = py_release_start.json()["run"]["data"]["deliverables"]
    assert js_deliverables["push_performed"] is False
    assert py_deliverables["push_performed"] is False
    assert "node test.js" in js_deliverables["release_notes_draft"]
    assert "python -m pytest -q" in py_deliverables["release_notes_draft"]
    assert _git(js_repo, "rev-parse", "HEAD") == js_head_before
    assert _git(py_repo, "rev-parse", "HEAD") == py_head_before
    assert (js_repo / "notes.txt").read_text(encoding="utf-8") == "untracked"


def test_s7_template_revision_does_not_change_history_or_retry_policy(tmp_path: Path, monkeypatch):
    repo = _make_repo(tmp_path / "repo_version", "python")
    client, headers, _db = _wb_client(tmp_path, monkeypatch)
    repo_id = _bind_repo(client, headers, repo)
    put_policy = client.put(
        f"/api/workbench/repositories/{repo_id}/policy",
        headers=headers,
        json={
            "policy_override": {
                "allowed_executors": ["offline"],
                "role_bindings": {"developer": "offline"},
            },
            "project_params": {"test_command": "python -m pytest -q"},
        },
    )
    assert put_policy.status_code == 200

    preview_v1 = _preview(client, headers, repo_id, "修复一个局部问题", template_key="small-fix")
    assert preview_v1.status_code == 200, preview_v1.text
    run_v1 = preview_v1.json()["run"]
    assert run_v1["template_version"] == 1
    assert run_v1["resolved_policy"]["allow_external"] is False
    assert run_v1["resolved_policy"]["max_concurrency"] == 1
    started_v1 = _start(client, headers, run_v1)
    assert started_v1.status_code == 200
    assert started_v1.json()["run"]["status"] == "completed"

    updated = client.put(
        "/api/workbench/templates/small-fix",
        headers=headers,
        json={
            "default_policy": {
                "allow_external": True,
                "max_concurrency": 2,
                "max_rework_rounds": 3,
            }
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2
    detail = client.get("/api/workbench/templates/small-fix", headers=headers).json()
    assert [item["version"] for item in detail["versions"]] == [2, 1]
    v1_record = next(item for item in detail["versions"] if item["version"] == 1)
    v2_record = next(item for item in detail["versions"] if item["version"] == 2)
    assert v1_record["default_policy"]["allow_external"] is False
    assert v2_record["default_policy"]["allow_external"] is True

    old_detail = client.get(f"/api/workbench/workflows/{run_v1['id']}", headers=headers)
    assert old_detail.status_code == 200
    old_run = old_detail.json()["run"]
    assert old_run["template_version"] == 1
    assert old_run["resolved_policy"]["allow_external"] is False
    assert old_run["resolved_policy"]["max_concurrency"] == 1
    assert old_run["latest_template_version"] == 2
    assert old_run["template_outdated"] is True

    retried = client.post(f"/api/workbench/workflows/{run_v1['id']}/retry", headers=headers)
    assert retried.status_code == 200, retried.text
    retry_body = retried.json()
    retry_run = retry_body["run"]
    assert retry_run["template_version"] == 1
    assert retry_run["resolved_policy"]["allow_external"] is False
    assert retry_run["resolved_policy"]["max_concurrency"] == 1
    assert retry_run["resolved_policy_json"] == old_run["resolved_policy_json"]
    assert retry_run["data"]["retried_from"] == run_v1["id"]
    retry_event = next(
        item for item in retry_body["events"] if item["event_type"] == "retry_created"
    )
    assert retry_event["data"]["reused_frozen_policy"] is True
    assert retry_event["data"]["template_version"] == 1
    assert retry_run["latest_template_version"] == 2

    started_retry = _start(client, headers, retry_run)
    assert started_retry.status_code == 200, started_retry.text
    assert started_retry.json()["run"]["status"] == "completed"

    preview_v2 = _preview(client, headers, repo_id, "再修复一个局部问题", template_key="small-fix")
    assert preview_v2.status_code == 200
    assert preview_v2.json()["run"]["template_version"] == 2
    assert preview_v2.json()["run"]["resolved_policy"]["allow_external"] is True
    assert preview_v2.json()["run"]["resolved_policy"]["max_concurrency"] == 2


def test_s7_hard_constraints_pause_and_block_start(tmp_path: Path, monkeypatch):
    repo = _make_repo(tmp_path / "repo_constraints", "python")
    client, headers, _db = _wb_client(tmp_path, monkeypatch)
    repo_id = _bind_repo(client, headers, repo)

    def set_policy(override: dict):
        response = client.put(
            f"/api/workbench/repositories/{repo_id}/policy",
            headers=headers,
            json={"policy_override": override},
        )
        assert response.status_code == 200, response.text

    # 1) Required executor unavailable with fallback_mode="pause".
    set_policy({
        "allowed_executors": ["offline"],
        "role_bindings": {"developer": "offline"},
        "fallback_mode": "pause",
        "forbid_upgrade": True,
        "require_verified_model": False,
        "allow_external": False,
    })
    unavailable = _preview(
        client, headers, repo_id, "工具不可用测试", template_key="small-fix",
        probe_override=_offline_probe(offline={"ready": False}),
    )
    assert unavailable.status_code == 200
    unavailable_run = unavailable.json()["run"]
    assert unavailable_run["status"] == "paused_policy"
    assert unavailable_run["constraints_check"]["blocked"] is True
    assert any(
        item["code"] == "tool_unavailable"
        for item in unavailable_run["constraints_check"]["violations"]
    )
    blocked_start = _start(client, headers, unavailable_run)
    assert blocked_start.status_code == 409

    # 2) Lighter tool unavailable; only a more expensive tool exists and upgrade is forbidden.
    set_policy({
        "allowed_executors": ["offline", "aliyun"],
        "role_bindings": {"developer": "offline"},
        "fallback_mode": "lighter_allowed",
        "forbid_upgrade": True,
        "allow_external": True,
        "require_verified_model": False,
    })
    upgrade = _preview(
        client, headers, repo_id, "禁止升级测试", template_key="small-fix",
        probe_override=_offline_probe(offline={"ready": False}, aliyun={"ready": True}),
    )
    assert upgrade.status_code == 200
    upgrade_run = upgrade.json()["run"]
    assert upgrade_run["status"] == "paused_policy"
    assert any(
        item["code"] == "upgrade_forbidden"
        for item in upgrade_run["constraints_check"]["violations"]
    )
    assert upgrade_run["resolved_policy"]["role_bindings"]["developer"] == "offline"
    assert _start(client, headers, upgrade_run).status_code == 409

    # 3) Verified model is required, but codex reports unverified final routing.
    set_policy({
        "allowed_executors": ["codex", "aliyun", "offline"],
        "role_bindings": {"developer": "codex"},
        "fallback_mode": "pause",
        "forbid_upgrade": True,
        "require_verified_model": True,
        "allow_external": True,
    })
    unverified = _preview(
        client, headers, repo_id, "模型核验测试", template_key="small-fix",
        probe_override=_offline_probe(codex={"ready": True}),
    )
    assert unverified.status_code == 200
    unverified_run = unverified.json()["run"]
    assert unverified_run["status"] == "paused_policy"
    assert any(
        item["code"] == "model_unverified"
        for item in unverified_run["constraints_check"]["violations"]
    )
    assert unverified_run["tool_probes"]["codex"]["quota"] == "unknown"
    assert _start(client, headers, unverified_run).status_code == 409

    # 4) Unknown external quota is always surfaced, never silently presented as exact.
    set_policy({
        "allowed_executors": ["aliyun", "offline"],
        "role_bindings": {"developer": "aliyun"},
        "fallback_mode": "pause",
        "forbid_upgrade": True,
        "require_verified_model": False,
        "allow_external": True,
    })
    unknown_quota = _preview(
        client, headers, repo_id, "额度透明测试", template_key="small-fix",
        probe_override=_offline_probe(aliyun={"ready": True}),
    )
    assert unknown_quota.status_code == 200
    quota_run = unknown_quota.json()["run"]
    assert quota_run["status"] == "draft"
    assert quota_run["tool_probes"]["aliyun"]["quota"] == "unknown"
    notes = quota_run["constraints_check"]["transparency_notes"]
    assert any("外部工具未公开实际额度，显示为未知" in note for note in notes)


def test_s7_dispatch_switch_backup_and_parallel_bridge(tmp_path: Path, monkeypatch):
    repo = _make_repo(tmp_path / "repo_dispatch", "python")
    head_before = _git(repo, "rev-parse", "HEAD")
    client, headers, db = _wb_client(tmp_path, monkeypatch)
    repo_id = _bind_repo(client, headers, repo)
    policy = client.put(
        f"/api/workbench/repositories/{repo_id}/policy",
        headers=headers,
        json={
            "policy_override": {
                "allowed_executors": ["offline"],
                "role_bindings": {
                    "planner": "offline",
                    "developer": "offline",
                },
                "max_concurrency": 2,
            },
            "project_params": {"test_command": "python -m pytest -q"},
        },
    )
    assert policy.status_code == 200

    small = _preview(client, headers, repo_id, "修复一个局部 bug")
    assert small.status_code == 200, small.text
    small_body = small.json()
    assert small_body["dispatch"]["dispatch_mode"] == "single"
    assert small_body["dispatch"]["agent_count"] == 1
    assert small_body["run"]["dispatch_rationale"]

    auto_review = _preview(client, headers, repo_id, "请审查当前差异")
    assert auto_review.status_code == 200
    assert auto_review.json()["run"]["template_key"] == "diff-review"
    auto_release = _preview(client, headers, repo_id, "准备发布新版本")
    assert auto_release.status_code == 200
    assert auto_release.json()["run"]["template_key"] == "release-prep"
    auto_cross = _preview(client, headers, repo_id, "跨模块并行实现接口")
    assert auto_cross.status_code == 200
    assert auto_cross.json()["run"]["template_key"] == "cross-module-feature"

    cross = _preview(
        client,
        headers,
        repo_id,
        "跨模块并行实现前后端接口",
        template_key="cross-module-feature",
        workstream_hints=["backend/api.py", "frontend/view.js"],
    )
    assert cross.status_code == 200, cross.text
    cross_body = cross.json()
    assert cross_body["dispatch"]["dispatch_mode"] == "parallel"
    assert cross_body["dispatch"]["agent_count"] == 2
    assert "并行工作流" in cross_body["dispatch"]["dispatch_rationale"]
    cross_run = cross_body["run"]
    started_cross = _start(client, headers, cross_run)
    assert started_cross.status_code == 200, started_cross.text
    cross_started = started_cross.json()
    assert cross_started["run"]["status"] == "completed"
    assert cross_started["run"]["linked_kind"] == "parallel_plan"
    plan_id = cross_started["run"]["linked_id"]
    assert plan_id
    node_statuses = {
        node["key"]: node["status"] for node in cross_started["runtime_graph"]["nodes"]
    }
    assert all(status == "completed" for status in node_statuses.values())

    with sqlite3.connect(db) as conn:
        plan_row = conn.execute(
            "SELECT id, status FROM wb_parallel_plan WHERE id=?",
            (plan_id,),
        ).fetchone()
        assert plan_row is not None
        workstream_count = conn.execute(
            "SELECT count(*) FROM wb_workstream WHERE plan_id=?",
            (plan_id,),
        ).fetchone()[0]
        assert workstream_count == 2
    assert _git(repo, "rev-parse", "HEAD") == head_before

    # Downgrade switch: read-only endpoints stay available while every mutation is disabled.
    monkeypatch.setenv("FLOWPILOT_TEMPLATES", "0")
    templates_off = client.get("/api/workbench/templates", headers=headers)
    assert templates_off.status_code == 200
    assert templates_off.json()["enabled"] is False
    workflows_off = client.get("/api/workbench/workflows", headers=headers)
    assert workflows_off.status_code == 200
    assert workflows_off.json()["enabled"] is False
    assert client.get(
        "/api/workbench/templates/small-fix/export", headers=headers
    ).status_code == 200
    assert client.post(
        "/api/workbench/templates",
        headers=headers,
        json={
            "template_key": "disabled-template",
            "name": "不应创建",
            "dag": {"nodes": [{"key": "one", "depends_on": []}]},
        },
    ).status_code == 403
    assert client.put(
        f"/api/workbench/repositories/{repo_id}/policy",
        headers=headers,
        json={"project_params": {"test_command": "should not save"}},
    ).status_code == 403
    assert _preview(
        client, headers, repo_id, "降级开关测试", template_key="small-fix"
    ).status_code == 403
    assert _start(client, headers, small_body["run"]).status_code == 403
    assert client.post(
        f"/api/workbench/workflows/{small_body['run']['id']}/retry",
        headers=headers,
    ).status_code == 403

    # Old S6 database upgrade creates a .pre-s7 backup before adding S7 tables.
    old_db = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(old_db) as conn:
        conn.execute("CREATE TABLE wb_repo(id TEXT PRIMARY KEY, root TEXT UNIQUE)")
        conn.execute("INSERT INTO wb_repo(id, root) VALUES('legacy-repo', '/tmp/legacy')")
        conn.commit()
    workflow_templates.init_tables(str(old_db))
    backups = sorted(tmp_path.glob("legacy.pre-s7-*.sqlite3"))
    assert backups, "升级老库时必须生成 .pre-s7-*.sqlite3 备份"
    with sqlite3.connect(backups[-1]) as backup_conn:
        backup_tables = {
            row[0] for row in backup_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "wb_repo" in backup_tables
        assert "wb_workflow_template" not in backup_tables
        assert backup_conn.execute("SELECT count(*) FROM wb_repo").fetchone()[0] == 1
    with sqlite3.connect(old_db) as upgraded_conn:
        upgraded_tables = {
            row[0] for row in upgraded_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "wb_workflow_template" in upgraded_tables
        assert "wb_workflow_run" in upgraded_tables
        count = upgraded_conn.execute(
            "SELECT count(*) FROM wb_workflow_template WHERE builtin=1"
        ).fetchone()[0]
        assert count == 4
