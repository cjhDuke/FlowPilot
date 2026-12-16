import sqlite3
import sys

import pytest
from fastapi.testclient import TestClient

import key_store
import recovery
from main import create_app


def test_backup_restore_serves_legacy_objects_and_readonly_source(tmp_path):
    source, backup, restored = (tmp_path / n for n in ("source.db", "backup.db", "restored.db"))
    sample = recovery.create_sample_database(source)
    project, run_id = sample["project_id"], sample["run_id"]
    original = source.read_bytes()
    report = recovery.backup(source, backup)
    assert report["integrity"] == "ok"
    assert report["tables"]["project"] == report["tables"]["asset"] == 1
    assert source.read_bytes() == original
    assert recovery.verify(backup)["sha256"] == report["sha256"]
    recovery.restore(backup, restored)
    with TestClient(create_app(restored)) as client:
        path = f"/api/projects/{project}"
        assert client.get(path + "/workflow").json()["nodes"][0]["tool"] == "read"
        assert client.get(path + "/files").json()[0]["name"] == "synthetic.md"
        assert "No real user data" in client.get(f"/api/runs/{run_id}/reports/report").text
        chat = client.get("/api/conversations/synthetic-conversation").json()
        assert chat["turns"][0]["error"] == "合成失败上下文"
        assert set(chat) == {"id", "title", "updated", "project_id", "turns", "summary", "summary_count"}
        assert {"id", "title", "updated", "project_id"} == set(client.get("/api/conversations").json()[0])
        assert client.get("/api/settings/models").json()["activeId"] == "synthetic"


def test_refuses_overwrite_corruption_and_non_database(tmp_path):
    valid = tmp_path / "valid.db"
    recovery.create_sample_database(valid)
    target = tmp_path / "target.db"
    target.write_bytes(b"keep")
    with pytest.raises(recovery.RecoveryError, match="覆盖"):
        recovery.restore(valid, target)
    assert target.read_bytes() == b"keep"
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not sqlite")
    target.unlink()
    with pytest.raises(recovery.RecoveryError):
        recovery.restore(bad, target)
    assert not target.exists()
    assert recovery.main(["verify", str(bad)]) == 2


def test_cli_corruption_is_concise_and_failed_atomic_publish_cleans_temp(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "broken.db"
    bad.write_bytes(b"broken sqlite")
    assert recovery.main(["verify", str(bad)]) == 2
    error = capsys.readouterr().err
    assert "错误：" in error and "Traceback" not in error

    source = tmp_path / "source.db"
    recovery.create_sample_database(source)
    target = tmp_path / "snapshot.db"
    monkeypatch.setattr(recovery, "_publish_exclusive", lambda *_: (_ for _ in ()).throw(OSError("publish failed")))
    with pytest.raises(OSError):
        recovery.backup(source, target)
    assert not target.exists()
    assert not list(tmp_path.glob(".flowpilot-backup-*.sqlite3"))


def test_dpapi_credential_available_and_unavailable_after_restore(tmp_path, monkeypatch):
    source, snapshot, restored = (tmp_path / n for n in ("key.db", "key-backup.db", "key-restored.db"))
    recovery.create_sample_database(source)
    from providers import Connection
    connection = Connection(protocol="openai", base_url="https://synthetic.invalid/v1", model="demo")
    if sys.platform != "win32":
        monkeypatch.setattr(key_store, "_protect", lambda data, entropy: b"cipher:" + data)
        monkeypatch.setattr(key_store, "_unprotect", lambda data, entropy: data.removeprefix(b"cipher:"))
    with sqlite3.connect(source) as conn:
        key_store.save(conn, "p", connection, "synthetic-only-key")
    recovery.backup(source, snapshot)
    recovery.restore(snapshot, restored)
    monkeypatch.setattr("providers.list_models", lambda cfg, key: ["demo"])
    with sqlite3.connect(restored) as conn:
        token = key_store.list_keys(conn)["p"]["token"]
        assert key_store.resolve(conn, token, connection) == "synthetic-only-key"
    with TestClient(create_app(restored)) as client:
        response = client.post("/api/providers/models", json={"connection": connection.model_dump()},
                               headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200 and response.json() == {"models": ["demo"]}
    monkeypatch.setattr(key_store, "_unprotect", lambda data, entropy: (_ for _ in ()).throw(key_store.KeyStoreError("DPAPI unavailable")))
    with sqlite3.connect(restored) as conn:
        assert key_store.list_keys(conn)["p"]
        with pytest.raises(key_store.KeyStoreError):
            key_store.resolve(conn, key_store.list_keys(conn)["p"]["token"], connection)
    with TestClient(create_app(restored)) as client:
        response = client.post("/api/providers/models", json={"connection": connection.model_dump()},
                               headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401 and "本机密钥不可用" in response.text


def test_sample_database_is_synthetic_and_requires_new_path(tmp_path):
    path = tmp_path / "desktop-sample.db"
    result = recovery.create_sample_database(path)
    assert result["synthetic_only"] and recovery.verify(path)["integrity"] == "ok"
    with TestClient(create_app(path)) as client:
        assert client.get("/api/projects").json()
        assert client.get("/api/conversations/synthetic-conversation").json()["turns"][0]["complete"] is False
    with pytest.raises(recovery.RecoveryError, match="已存在"):
        recovery.create_sample_database(path)
