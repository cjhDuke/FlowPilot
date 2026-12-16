import threading
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import main
from main import create_app


@pytest.fixture
def service(tmp_path):
    database = tmp_path / "runs.sqlite3"
    with TestClient(create_app(database)) as client:
        project = client.post("/api/projects", json={"name": "后台运行"}).json()["id"]
        yield client, database, f"/api/projects/{project}/runs"


def payload(run_id=None):
    body = {
        "confirmed": True,
        "background": True,
        "workflow": {"nodes": [{"id": "read", "tool": "read", "params": {"file_id": "unused"}}], "edges": []},
    }
    if run_id:
        body["run_id"] = run_id
    return body


def test_background_returns_after_persist_and_other_client_reads_progress(service, monkeypatch):
    client, database, path = service
    entered, release = threading.Event(), threading.Event()

    def blocked(node, inputs, read_file, api_key, memory=None):
        entered.set()
        assert release.wait(5)
        return "完成内容", False

    monkeypatch.setattr(main, "evaluate", blocked)
    response = client.post(path, json=payload())
    assert response.status_code == 202
    run_id = response.json()["id"]
    assert response.json() == {"id": run_id, "status": "RUNNING"}
    assert entered.wait(2)

    with TestClient(create_app(database)) as other:
        progress = other.get(f"/api/runs/{run_id}/progress").json()
        assert progress["status"] == "RUNNING"
        assert progress["steps"][0]["status"] == "RUNNING"
        duplicate = other.post(path, json=payload(run_id))
        assert duplicate.status_code == 409
    release.set()

    for _ in range(100):
        result = client.get(f"/api/runs/{run_id}").json()
        if result["status"] != "RUNNING":
            break
        threading.Event().wait(0.02)
    assert result["status"] == "SUCCESS"
    assert result["steps"][0]["output"] == "完成内容"


def test_background_failed_step_finishes_run(service, monkeypatch):
    client, _, path = service

    def fail(node, inputs, read_file, api_key, memory=None):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(main, "evaluate", fail)
    response = client.post(path, json=payload(str(uuid4())))
    assert response.status_code == 202
    run_id = response.json()["id"]
    for _ in range(100):
        detail = client.get(f"/api/runs/{run_id}").json()
        if detail["status"] != "RUNNING":
            break
        threading.Event().wait(0.02)
    assert detail["status"] == "FAILED"
    assert detail["steps"][0]["status"] == "FAILED"
    assert "synthetic failure" in detail["steps"][0]["error"]


def test_background_requires_confirmation(service):
    client, _, path = service
    body = payload()
    body["confirmed"] = False
    response = client.post(path, json=body)
    assert response.status_code == 409
    assert client.get(path).status_code == 200
    assert client.get(path).json() == []


def test_historical_empty_model_result_has_readable_error(service, monkeypatch):
    client, _, path = service

    def old_failure(*args):
        return "FAILED", None, "ValidationError: Invalid JSON [type=json_invalid, input_value='']", 1

    monkeypatch.setattr(main, "evaluate_step", old_failure)
    result = client.post(path, json={**payload(), "background": False}).json()
    url = "/api/runs/" + result["id"]
    for step in (result["steps"][0], client.get(url + "/progress").json()["steps"][0],
                 client.get(url + "/step?node=read").json()):
        assert "模型返回空内容" in step["error"]
        assert "input_value" not in step["error"]
