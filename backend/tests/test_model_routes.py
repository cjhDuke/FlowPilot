import json
import sys
from uuid import uuid4

import httpx
import pytest

import providers
from fastapi.testclient import TestClient
from main import create_app
from test_milestone import service, upload


AUTH = {"Authorization": "Bearer ephemeral-test-key"}
CONFIG = {"protocol": "anthropic", "base_url": "https://gateway.example.com/v1", "model": "test-model", "reasoning_effort": None}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI")
def test_saved_key_survives_restart_is_bound_and_can_be_cleared(service, monkeypatch):
    client, _, db = service
    profile = dict(CONFIG, id="gateway", name="Gateway", models=[], custom=True)
    settings = {"activeId": "gateway", "profiles": [profile]}
    path = "/api/settings/models"
    assert client.put(path, json=settings, headers=AUTH).status_code == 204
    assert b"ephemeral-test-key" not in db.read_bytes()
    seen = []
    monkeypatch.setattr(providers, "list_models", lambda cfg, key: seen.append(key) or ["test-model"])
    with TestClient(create_app(db)) as second:
        keys = second.get("/api/settings/keys")
        assert "ephemeral-test-key" not in keys.text
        headers = {"Authorization": "Bearer " + keys.json()["gateway"]["token"]}
        def probe(cfg):
            return second.post("/api/providers/models", json={"connection": cfg}, headers=headers)
        assert probe(dict(CONFIG, base_url="https://other.example.com")).status_code == 401
        assert probe(CONFIG).status_code == 200
        assert second.put(path + "?clear_key=true", json=settings).status_code == 204
        assert probe(CONFIG).status_code == 401
    assert seen == ["ephemeral-test-key"]


def test_model_settings_survive_restart_without_credentials(service):
    client, _, db = service
    path = "/api/settings/models"
    assert client.get(path).json() is None
    profile = dict(CONFIG, id="gateway", name="Gateway", models=["test-model"],
                   availableModels=["test-model"], custom=True)
    payload = {"activeId": "gateway", "profiles": [profile]}
    assert client.put(path, json=payload).status_code == 204
    unsafe = dict(payload, profiles=[dict(profile, key="ephemeral-test-key")])
    assert client.put(path, json=unsafe).status_code == 422
    with TestClient(create_app(db)) as restarted:
        assert restarted.get(path).json() == payload
    assert b"ephemeral-test-key" not in db.read_bytes()


def test_model_settings_allow_no_enabled_models_and_keep_candidates(service):
    client, _, db = service
    path = "/api/settings/models"
    profile = dict(CONFIG, id="gateway", name="Gateway", model="", models=[],
                   availableModels=["model-a", "model-b"], custom=True)
    payload = {"activeId": "gateway", "profiles": [profile]}
    assert client.put(path, json=payload).status_code == 204
    with TestClient(create_app(db)) as restarted:
        body = restarted.get(path).json()
        assert body == payload
        assert body["profiles"][0]["models"] == []
        assert body["profiles"][0]["availableModels"] == ["model-a", "model-b"]


def test_provider_tools_use_selected_connection_without_project_data(service, monkeypatch):
    client, _, _ = service
    calls = []

    def probe(connection, key, messages, max_tokens):
        calls.append((connection.model_dump(), key, messages))
        return {"choices": [{"message": {"content": "OK"}}]}

    monkeypatch.setattr(providers, "list_models", lambda cfg, key: ["test-model"])
    monkeypatch.setattr(providers, "complete", probe)
    body = {"connection": CONFIG}
    assert client.post("/api/providers/models", json=body).status_code == 401
    assert client.post("/api/providers/models", headers=AUTH, json=body).json() == {"models": ["test-model"]}
    assert not calls
    assert client.post("/api/providers/test", headers=AUTH, json=body).json() == {"ok": True, "model": "test-model"}
    assert calls == [(CONFIG, "ephemeral-test-key", [{"role": "user", "content": "Reply with OK."}])]
    empty = {"connection": dict(CONFIG, model="")}
    assert client.post("/api/providers/test", headers=AUTH, json=empty).status_code == 422


@pytest.mark.parametrize("protocol", ["anthropic", "openai"])
def test_guided_plan_and_workers_use_session_without_storing_key(service, monkeypatch, protocol):
    client, _, db = service
    uri = "/api/projects/guided/" + str(uuid4())
    created = client.put(uri, json={"name": "需求分析"}).json()
    assert client.put(uri, json={"name": "重试"}).json() == created
    project = "/api/projects/" + created["id"]
    file = upload(client, project, "需求样例.txt")
    config = dict(CONFIG, protocol=protocol)
    flow = client.get(project+"/collaboration", params={"file_id": file, "online": True}).json()
    calls = []

    def complete(connection, key, messages, max_tokens, **options):
        calls.append((connection.model_dump(), key))
        user = messages[-1]["content"]
        if len(calls) == 1:
            assert "R1" not in user
            data = {"status": "draft", "workflow": flow}
        elif len(calls) == 2:
            data = {"items": [{"source": next(line for line in user.splitlines() if line.startswith("R1")),
                               "task": "核对库存"}]}
        else:
            source = json.loads(user)[0]["source"]
            data = {"items": [{"id": 1, "source": source, "observation": "可用数量", "action": "复核库存"}]}
        return {"choices": [{"message": {"content": json.dumps(data)}}]}

    monkeypatch.setattr(providers, "complete", complete)
    plan = client.post(project+"/plan", headers=AUTH, json={"task": "评审", "connection": config}).json()
    assert plan["status"] == "draft" and len(calls) == 1
    assert not client.get(project+"/runs").json()
    body = {"workflow": plan["workflow"], "connection": config, "confirmed": True}
    assert client.post(project+"/runs", headers=AUTH, json=body).status_code == 409
    assert len(calls) == 1
    result = client.post(project+"/runs", headers=AUTH, json=dict(body, allow_external=True)).json()
    assert result["status"] == "SUCCESS"
    assert calls == [(config, "ephemeral-test-key")] * 4
    assert b"ephemeral-test-key" not in db.read_bytes()
    assert "ephemeral-test-key" not in json.dumps(result)


def test_provider_error_does_not_leak_upstream_data(service, monkeypatch):
    client, _, _ = service

    def denied(*args):
        request = httpx.Request("GET", "https://unexpected.example.com")
        httpx.Response(401, request=request, text="ephemeral-test-key").raise_for_status()

    monkeypatch.setattr(providers, "list_models", denied)
    reply = client.post("/api/providers/models", headers=AUTH, json={"connection": CONFIG})
    assert reply.status_code == 502 and "401" in reply.text
    assert "unexpected" not in reply.text and "ephemeral-test-key" not in reply.text
