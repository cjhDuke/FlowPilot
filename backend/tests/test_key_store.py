import sqlite3

import pytest

import key_store
from providers import Connection


def connection(protocol="openai", base_url="https://api.example.com/v1"):
    return Connection(protocol=protocol, base_url=base_url, model="example-model")


def database(path):
    conn = sqlite3.connect(path)
    key_store.init(conn)
    return conn


@pytest.fixture(autouse=True)
def require_windows_dpapi():
    if __import__("os").name != "nt":
        pytest.skip("Windows DPAPI integration test")


def test_encrypted_key_survives_database_reopen(tmp_path):
    path = tmp_path / "keys.sqlite"
    secret = "test-key-do-not-store-plaintext"
    conn = database(path)
    token = key_store.save(conn, "profile-a", connection(), secret)
    conn.commit()
    ciphertext = conn.execute("SELECT ciphertext FROM api_keys").fetchone()[0]
    assert secret.encode() not in ciphertext
    conn.close()

    reopened = sqlite3.connect(path)
    assert key_store.resolve(reopened, token, connection()) == secret
    assert key_store.list_keys(reopened) == {
        "profile-a": {"token": token, "base_url": "https://api.example.com/v1", "protocol": "openai"}
    }
    reopened.close()


@pytest.mark.parametrize("wrong", [
    connection("anthropic", "https://api.example.com/v1"),
    connection("openai", "https://other.example.com/v1"),
])
def test_resolve_rejects_protocol_or_address_mismatch(tmp_path, wrong):
    conn = database(tmp_path / "keys.sqlite")
    token = key_store.save(conn, "profile-a", connection(), "secret")
    with pytest.raises(key_store.KeyStoreError):
        key_store.resolve(conn, token, wrong)


def test_replacing_key_invalidates_old_token(tmp_path):
    conn = database(tmp_path / "keys.sqlite")
    old = key_store.save(conn, "profile-a", connection(), "old-secret")
    new = key_store.save(conn, "profile-a", connection(), "new-secret")
    assert new.startswith("fpkey_") and len(new) == len("fpkey_") + 64
    assert new != old
    with pytest.raises(key_store.KeyStoreError):
        key_store.resolve(conn, old, connection())
    assert key_store.resolve(conn, new, connection()) == "new-secret"


def test_delete_and_prune_removed_or_changed_profiles(tmp_path):
    conn = database(tmp_path / "keys.sqlite")
    key_store.save(conn, "removed", connection(), "secret-1")
    key_store.save(conn, "changed", connection(), "secret-2")
    key_store.save(conn, "kept", connection(), "secret-3")

    class Profile:
        def __init__(self, profile_id, conn):
            self.id = profile_id
            self.protocol = conn.protocol
            self.base_url = conn.base_url

    key_store.prune(conn, [
        Profile("changed", connection(base_url="https://new.example.com/v1")),
        Profile("kept", connection()),
    ])
    assert set(key_store.list_keys(conn)) == {"kept"}
    key_store.delete(conn, "kept")
    assert key_store.list_keys(conn) == {}
