"""End-to-end tests for module-scoped masked log export."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys

from fastapi.testclient import TestClient


ROOT_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT_DIR / "backend"))

import log_export
import main


BASE_URL = "http://127.0.0.1:8131"
LOGS_BASE = "/api/workbench/maintenance/logs"
SOURCE_TABLES = (
    "wb_main_agent_event",
    "wb_main_agent_task",
    "wb_conflict_event",
    "wb_conflict_session",
    "wb_change_event",
    "wb_check_run",
    "git_operation_log",
    "git_agent_session",
    "wb_parallel_event",
    "wb_handoff_event",
    "wb_workflow_run_event",
    "wb_workflow_run",
)


def _client(tmp_path: Path):
    database = tmp_path / "flowpilot.sqlite3"
    client = TestClient(main.create_app(database), base_url=BASE_URL)
    headers = {
        "Origin": BASE_URL,
        "Sec-Fetch-Site": "same-origin",
    }
    session = client.get("/api/workbench/session", headers=headers)
    assert session.status_code == 200
    headers["X-Workbench-Token"] = session.json()["token"]
    return client, headers, database


def _seed_full_logs(database: Path) -> dict[str, str]:
    secrets = {
        "sk": "sk-testsecret1234567890",
        "ghp": "ghp_abcdef1234567890123456",
        "ghs": "ghs_abcdef1234567890123456",
        "private_key": (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEAprivatekeymaterial\n"
            "-----END RSA PRIVATE KEY-----"
        ),
        "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhbGljZSJ9.c2lnbmF0dXJlMTIzNDU2",
        "nested": "nested-secret-value-9911",
        "user": "AliceSecret",
        "excluded_instruction": "EXCLUDED_INSTRUCTION_BODY",
        "excluded_result": "EXCLUDED_RESULT_BODY",
        "excluded_pr_body": "EXCLUDED_PR_BODY",
        "excluded_output": "EXCLUDED_LAST_OUTPUT",
        "excluded_snapshot": "EXCLUDED_GIT_SNAPSHOT",
        "excluded_workflow_goal": "EXCLUDED_WORKFLOW_GOAL",
    }
    user_path = rf"C:\Users\{secrets['user']}\repo\project"

    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO wb_main_agent_event
               (id, agent_id, kind, title, detail, data, created)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                "mae-1",
                "agent-1",
                "progress",
                f"token {secrets['sk']}",
                user_path,
                json.dumps({
                    "nested": {
                        "api_token": secrets["nested"],
                        "jwt": secrets["jwt"],
                    },
                    "stdout": f"command failed with {secrets['sk']}",
                }),
                "2026-01-01T00:00:01Z",
            ),
        )
        conn.execute(
            """INSERT INTO wb_main_agent_task
               (id, agent_id, title, task_type, instruction, scope, executor_kind,
                executor_id, executor_name, model, reasoning_effort, status,
                result, error, created, started, finished, updated)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "mat-1",
                "agent-1",
                f"task {secrets['ghp']}",
                "implementation",
                secrets["excluded_instruction"],
                "EXCLUDED_SCOPE_BODY",
                "cli",
                "exec-1",
                "Executor",
                "model-1",
                "high",
                "failed",
                secrets["excluded_result"],
                secrets["private_key"],
                "2026-01-01T00:00:02Z",
                "2026-01-01T00:00:02Z",
                "2026-01-01T00:00:03Z",
                "2026-01-01T00:00:03Z",
            ),
        )
        conn.execute(
            """INSERT INTO wb_conflict_session
               (id, requirement_id, pr_number, status, last_error, pr_body,
                last_output, context_summary, created, updated)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "cs-1",
                "req-1",
                42,
                "failed",
                f"failed {secrets['ghs']}",
                secrets["excluded_pr_body"],
                secrets["excluded_output"],
                secrets["excluded_result"],
                "2026-01-01T00:00:04Z",
                "2026-01-01T00:00:04Z",
            ),
        )
        conn.execute(
            """INSERT INTO wb_conflict_event
               (id, session_id, kind, detail, data, created)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                "ce-1",
                "cs-1",
                "error",
                user_path,
                json.dumps({"client_secret": secrets["nested"]}),
                "2026-01-01T00:00:04Z",
            ),
        )
        conn.execute(
            """INSERT INTO wb_change_event
               (seq, task, created, status, digest, request_id, action, detail)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                1,
                "task-1",
                "2026-01-01T00:00:05Z",
                "failed",
                "digest",
                "request-1",
                "verify",
                user_path,
            ),
        )
        conn.execute(
            """INSERT INTO wb_check_run
               (id, task, repo, request_id, fingerprint, status, data)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                "check-1",
                "task-1",
                user_path,
                "check-request-1",
                "fingerprint",
                "failed",
                json.dumps({
                    "created": "2026-01-01T00:00:06Z",
                    "command": "pytest",
                    "output": f"token {secrets['ghs']}",
                    "nested": {"secret": secrets["nested"]},
                }),
            ),
        )
        conn.execute(
            """INSERT INTO git_operation_log
               (repo, action, status, branch, target, before_sha, after_sha,
                snapshot, message, created)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                user_path,
                "merge",
                "failed",
                "main",
                "origin",
                "aaa",
                "bbb",
                secrets["excluded_snapshot"],
                user_path,
                "2026-01-01T00:00:07Z",
            ),
        )
        conn.execute(
            """INSERT INTO git_agent_session
               (session, repo, path, target, phase, status, harness, executor, note,
                summary, changed_files, tests, error, validation, created, updated)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "gas-1",
                user_path,
                user_path,
                "main",
                "conflict",
                "failed",
                "external",
                "codex",
                secrets["excluded_result"],
                user_path,
                json.dumps([user_path]),
                json.dumps(["pytest"]),
                json.dumps({"detail": {"access_token": secrets["nested"]}}),
                json.dumps({"nested": {"access_token": secrets["nested"]}}),
                "2026-01-01T00:00:08Z",
                "2026-01-01T00:00:08Z",
            ),
        )
        conn.execute(
            """INSERT INTO wb_parallel_event
               (plan_id, workstream_id, created, event_type, actor, summary, detail)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                "plan-1",
                "stream-1",
                "2026-01-01T00:00:09Z",
                "failed",
                "system",
                "parallel failure",
                user_path,
            ),
        )
        conn.execute(
            """INSERT INTO wb_handoff_event
               (review_id, change_id, created, event_type, detail)
               VALUES (?, ?, ?, ?, ?)""",
            (
                "review-1",
                "change-1",
                "2026-01-01T00:00:09Z",
                "handoff",
                user_path,
            ),
        )
        conn.execute(
            """INSERT INTO wb_workflow_run
               (id, repository_id, template_key, template_version, template_digest,
                goal, acceptance, status, approval_digest, resolved_policy_json,
                inputs, dag, data, created, updated)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "run-1",
                "repo-1",
                "small-fix",
                1,
                "template-digest",
                secrets["excluded_workflow_goal"],
                "EXCLUDED_WORKFLOW_ACCEPTANCE",
                "failed",
                "approval-digest",
                "[]",
                "EXCLUDED_WORKFLOW_INPUTS",
                "EXCLUDED_WORKFLOW_DAG",
                "EXCLUDED_WORKFLOW_DATA",
                "2026-01-01T00:00:10Z",
                "2026-01-01T00:00:10Z",
            ),
        )
        conn.execute(
            """INSERT INTO wb_workflow_run_event
               (run_id, created, event_type, summary, detail, data)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                "run-1",
                "2026-01-01T00:00:10Z",
                "failed",
                user_path,
                f"token {secrets['sk']}",
                json.dumps({"nested": {"refresh_token": secrets["nested"]}}),
            ),
        )
        conn.commit()
    return secrets


def _payload_module(payload: dict, module_id: str) -> dict:
    module = next(item for item in payload["modules"] if item["id"] == module_id)
    module["sources_by_table"] = {
        source["table"]: source["records"] for source in module["sources"]
    }
    return module


def test_modules_catalog_and_selected_export(tmp_path):
    client, headers, database = _client(tmp_path)
    _seed_full_logs(database)

    catalog_response = client.get(f"{LOGS_BASE}/modules", headers=headers)
    assert catalog_response.status_code == 200
    catalog = catalog_response.json()
    assert [item["id"] for item in catalog["modules"]] == [
        "main_agent",
        "conflict",
        "changes",
        "git",
        "parallel",
        "workflow",
    ]
    assert catalog["limits"] == {
        "entries_per_source": 100,
        "max_bytes": 8 * 1024 * 1024,
    }
    by_id = {item["id"]: item for item in catalog["modules"]}
    assert all(item["count"] == 2 for item in catalog["modules"])
    assert by_id["main_agent"]["latest"] == "2026-01-01T00:00:03Z"
    assert by_id["changes"]["latest"] == "2026-01-01T00:00:06Z"
    assert all(
        set(item) == {"id", "label", "description", "count", "latest"}
        for item in catalog["modules"]
    )

    preview_response = client.post(
        f"{LOGS_BASE}/preview",
        headers=headers,
        json={"modules": ["main_agent", "changes"]},
    )
    assert preview_response.status_code == 200
    preview = preview_response.json()
    assert "payload" not in preview
    assert [item["id"] for item in preview["modules"]] == ["main_agent", "changes"]
    assert preview["modules"][0]["included_count"] == 2
    assert preview["modules"][1]["included_count"] == 2
    assert preview["size_bytes"] == len(preview["json_text"].encode("utf-8"))

    payload = json.loads(preview["json_text"])
    assert [item["id"] for item in payload["modules"]] == ["main_agent", "changes"]
    assert set(payload) == {"format", "generated_at", "limits", "truncated", "modules"}
    main_agent = _payload_module(payload, "main_agent")
    assert set(main_agent["sources_by_table"]) == {
        "wb_main_agent_event",
        "wb_main_agent_task",
    }
    changes = _payload_module(payload, "changes")
    assert set(changes["sources_by_table"]) == {"wb_change_event", "wb_check_run"}


def test_preview_rejects_empty_and_unknown_modules(tmp_path):
    client, headers, _ = _client(tmp_path)
    invalid_bodies = (
        {},
        {"modules": []},
        {"modules": ["unknown"]},
        {"modules": ["git", "not-a-module"]},
        {"modules": [123]},
    )
    for endpoint in ("preview", "export"):
        for body in invalid_bodies:
            response = client.post(
                f"{LOGS_BASE}/{endpoint}",
                headers=headers,
                json=body,
            )
            assert response.status_code == 422, (endpoint, body, response.text)


def test_log_export_redaction_whitelists_and_safe_json(tmp_path):
    client, headers, database = _client(tmp_path)
    secrets = _seed_full_logs(database)

    response = client.post(
        f"{LOGS_BASE}/preview",
        headers=headers,
        json={"modules": [module.id for module in log_export.MODULES]},
    )
    assert response.status_code == 200
    result = response.json()
    response_text = response.text

    forbidden_values = [
        secrets["sk"],
        secrets["ghp"],
        secrets["ghs"],
        secrets["jwt"],
        secrets["nested"],
        secrets["user"],
        secrets["excluded_instruction"],
        secrets["excluded_result"],
        secrets["excluded_pr_body"],
        secrets["excluded_output"],
        secrets["excluded_snapshot"],
        secrets["excluded_workflow_goal"],
        "BEGIN RSA PRIVATE KEY",
        "EXCLUDED_SCOPE_BODY",
        "EXCLUDED_WORKFLOW_ACCEPTANCE",
        "EXCLUDED_WORKFLOW_INPUTS",
        "EXCLUDED_WORKFLOW_DAG",
        "EXCLUDED_WORKFLOW_DATA",
    ]
    for value in forbidden_values:
        assert value not in response_text

    json_text = result["json_text"]
    payload = json.loads(json_text)
    assert result["redacted_count"] > 0
    assert "[REDACTED_PRIVATE_KEY]" in json_text
    assert "[REDACTED_SECRET]" in json_text
    assert "<USER>" in json_text

    main_agent = _payload_module(payload, "main_agent")
    main_event = main_agent["sources_by_table"]["wb_main_agent_event"][0]
    assert main_event["detail"] == r"C:\Users\<USER>\repo\project"
    assert main_event["data"]["nested"]["api_token"] == "[REDACTED_SECRET]"
    assert main_event["data"]["nested"]["jwt"] == "[REDACTED_SECRET]"
    assert main_event["data"]["stdout"] == "command failed with [REDACTED_SECRET]"
    main_task = main_agent["sources_by_table"]["wb_main_agent_task"][0]
    assert set(main_task) == {
        "id", "agent_id", "title", "task_type", "executor_kind", "executor_id",
        "executor_name", "model", "reasoning_effort", "status", "error",
        "created", "started", "finished", "updated",
    }
    assert set(main_task).isdisjoint({"instruction", "result", "scope"})
    assert main_task["title"] == "task [REDACTED_SECRET]"
    assert main_task["error"] == "[REDACTED_PRIVATE_KEY]"

    conflict = _payload_module(payload, "conflict")
    conflict_event = conflict["sources_by_table"]["wb_conflict_event"][0]
    assert conflict_event["data"]["client_secret"] == "[REDACTED_SECRET]"
    conflict_session = conflict["sources_by_table"]["wb_conflict_session"][0]
    assert set(conflict_session) == {
        "id", "pr_number", "status", "last_error", "created", "updated",
    }
    assert conflict_session["last_error"] == "failed [REDACTED_SECRET]"

    changes = _payload_module(payload, "changes")
    check_run = changes["sources_by_table"]["wb_check_run"][0]
    assert isinstance(check_run["data"], dict)
    assert check_run["data"]["created"] == "2026-01-01T00:00:06Z"
    assert check_run["data"]["command"] == "pytest"
    assert check_run["data"]["output"] == "token [REDACTED_SECRET]"
    assert check_run["data"]["nested"]["secret"] == "[REDACTED_SECRET]"

    git = _payload_module(payload, "git")
    git_operation = git["sources_by_table"]["git_operation_log"][0]
    assert "snapshot" not in git_operation
    assert git_operation["message"] == r"C:\Users\<USER>\repo\project"
    git_session = git["sources_by_table"]["git_agent_session"][0]
    assert set(git_session).isdisjoint({"agent", "note"})
    assert isinstance(git_session["changed_files"], list)
    assert isinstance(git_session["tests"], list)
    assert isinstance(git_session["validation"], dict)
    assert git_session["changed_files"] == [r"C:\Users\<USER>\repo\project"]
    git_error = json.loads(git_session["error"])
    assert git_error["detail"]["access_token"] == "[REDACTED_SECRET]"
    assert git_session["validation"]["nested"]["access_token"] == "[REDACTED_SECRET]"

    workflow = _payload_module(payload, "workflow")
    workflow_run = workflow["sources_by_table"]["wb_workflow_run"][0]
    assert set(workflow_run) == {
        "id", "repository_id", "template_key", "template_version",
        "status", "created", "updated",
    }
    workflow_event = workflow["sources_by_table"]["wb_workflow_run_event"][0]
    assert workflow_event["data"]["nested"]["refresh_token"] == "[REDACTED_SECRET]"


def test_export_attachment_and_readonly_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWPILOT_MAINTENANCE_WRITE", "0")
    client, headers, database = _client(tmp_path)
    _seed_full_logs(database)
    body = {"modules": ["git", "parallel"]}

    preview = client.post(f"{LOGS_BASE}/preview", headers=headers, json=body)
    export = client.post(f"{LOGS_BASE}/export", headers=headers, json=body)
    assert preview.status_code == 200
    assert export.status_code == 200
    assert export.headers["content-type"].split(";", 1)[0] == "application/json"
    assert re.fullmatch(
        r'attachment; filename="flowpilot-masked-logs-\d{8}T\d{6}Z\.json"',
        export.headers["content-disposition"],
    )

    exported_payload = json.loads(export.content)
    preview_payload = json.loads(preview.json()["json_text"])
    assert exported_payload["modules"] == preview_payload["modules"]
    assert [item["id"] for item in exported_payload["modules"]] == ["git", "parallel"]
    assert exported_payload["format"] == "flowpilot-masked-logs-v1"


def test_missing_legacy_tables_return_empty_modules(tmp_path):
    client, headers, database = _client(tmp_path)
    with sqlite3.connect(database) as conn:
        for table in SOURCE_TABLES:
            conn.execute(f'DROP TABLE IF EXISTS "{table}"')
        conn.commit()

    catalog = client.get(f"{LOGS_BASE}/modules", headers=headers)
    assert catalog.status_code == 200
    assert all(item["count"] == 0 and item["latest"] is None for item in catalog.json()["modules"])

    response = client.post(
        f"{LOGS_BASE}/preview",
        headers=headers,
        json={"modules": ["main_agent", "git", "workflow"]},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["truncated"] is False
    assert all(item["included_count"] == 0 for item in result["modules"])
    payload = json.loads(result["json_text"])
    for module in payload["modules"]:
        assert all(source["records"] == [] for source in module["sources"])


def test_legacy_partial_columns_use_intersection(tmp_path):
    client, headers, database = _client(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("DROP TABLE wb_main_agent_task")
        conn.execute("CREATE TABLE wb_main_agent_task(id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO wb_main_agent_task(id) VALUES (?)", ("partial-task",))
        conn.execute("DROP TABLE wb_main_agent_event")
        conn.commit()

    response = client.post(
        f"{LOGS_BASE}/preview",
        headers=headers,
        json={"modules": ["main_agent"]},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["modules"][0]["total_count"] == 1
    assert result["modules"][0]["included_count"] == 1
    payload = json.loads(result["json_text"])
    assert payload["modules"][0]["sources"] == [
        {"table": "wb_main_agent_event", "records": []},
        {"table": "wb_main_agent_task", "records": [{"id": "partial-task"}]},
    ]


def test_recent_limit_and_byte_budget_trim_oldest_records(tmp_path, monkeypatch):
    client, headers, database = _client(tmp_path)
    epoch = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with sqlite3.connect(database) as conn:
        for index in range(1, 104):
            created = (epoch + timedelta(seconds=index)).isoformat().replace("+00:00", "Z")
            conn.execute(
                """INSERT INTO wb_parallel_event
                   (plan_id, workstream_id, created, event_type, actor, summary, detail)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    "plan-limit",
                    "stream-limit",
                    created,
                    "progress",
                    "system",
                    f"row {index}",
                    f"row-{index}-" + ("x" * 700),
                ),
            )
        conn.commit()

    response = client.post(
        f"{LOGS_BASE}/preview",
        headers=headers,
        json={"modules": ["parallel"]},
    )
    assert response.status_code == 200
    result = response.json()
    module_meta = result["modules"][0]
    assert module_meta["total_count"] == 103
    assert module_meta["included_count"] == 100
    assert module_meta["truncated"] is True
    payload = json.loads(result["json_text"])
    records = payload["modules"][0]["sources"][0]["records"]
    assert len(records) == 100
    assert sorted(record["seq"] for record in records) == list(range(4, 104))
    assert records[0]["seq"] == 103

    monkeypatch.setattr(log_export, "MAX_BYTES", 5000)
    budget_response = client.post(
        f"{LOGS_BASE}/preview",
        headers=headers,
        json={"modules": ["parallel"]},
    )
    assert budget_response.status_code == 200
    budget_result = budget_response.json()
    budget_payload = json.loads(budget_result["json_text"])
    included_count = budget_result["modules"][0]["included_count"]
    assert 0 < included_count < 100
    assert budget_result["size_bytes"] <= 5000
    assert budget_result["size_bytes"] == len(budget_result["json_text"].encode("utf-8"))
    assert budget_result["truncated"] is True
    assert budget_payload["limits"]["max_bytes"] == 5000
    budget_records = budget_payload["modules"][0]["sources"][0]["records"]
    assert sorted(record["seq"] for record in budget_records) == list(
        range(104 - included_count, 104)
    )


def test_opt_in_sample_seed_populates_all_modules_once(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWPILOT_LOG_SAMPLES", "1")
    client, headers, database = _client(tmp_path)

    catalog = client.get(f"{LOGS_BASE}/modules", headers=headers)
    assert catalog.status_code == 200
    assert all(item["count"] == 2 for item in catalog.json()["modules"])

    preview = client.post(
        f"{LOGS_BASE}/preview",
        headers=headers,
        json={"modules": [item["id"] for item in catalog.json()["modules"]]},
    )
    assert preview.status_code == 200
    result = preview.json()
    json_text = result["json_text"]
    assert result["redacted_count"] > 0
    assert "sk-demo-1234567890abcdef" not in json_text
    assert "ghp_demo1234567890abcdef" not in json_text
    assert "DemoUser" not in json_text
    assert "BEGIN PRIVATE KEY" not in json_text
    assert "[REDACTED_SECRET]" in json_text
    assert "[REDACTED_PRIVATE_KEY]" in json_text
    assert "<USER>" in json_text

    second_client, second_headers, _ = _client(tmp_path)
    refreshed = second_client.get(f"{LOGS_BASE}/modules", headers=second_headers)
    assert refreshed.status_code == 200
    assert all(item["count"] == 2 for item in refreshed.json()["modules"])
