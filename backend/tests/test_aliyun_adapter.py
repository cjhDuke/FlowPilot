import json
import sqlite3

import httpx
import pytest

import aliyun_adapter as adapter


MODEL = "deepseek-v4.1-flash-1017"
PROFILE_ID = "saved-aliyun"
TOKEN = "fpkey_fixture_reference"


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE model_settings(id INTEGER PRIMARY KEY, profiles TEXT NOT NULL)")
    conn.execute("CREATE TABLE api_keys(id TEXT PRIMARY KEY, token TEXT, protocol TEXT, base_url TEXT, ciphertext BLOB)")
    profile = {"id": PROFILE_ID, "name": "aliyun", "protocol": "openai",
               "base_url": adapter.DESTINATION, "model": MODEL, "models": [MODEL], "custom": False}
    conn.execute("INSERT INTO model_settings VALUES(1,?)", (json.dumps({"profiles": [profile], "activeId": PROFILE_ID}),))
    conn.execute("INSERT INTO api_keys VALUES(?,?,?,?,?)",
                 (PROFILE_ID, TOKEN, "openai", adapter.DESTINATION, b"opaque-ciphertext"))
    yield conn
    conn.close()


def body():
    return {"model": MODEL, "messages": [{"role": "system", "content": "请仅返回 JSON 对象。"},
            {"role": "user", "content": "分析输入。"}], "max_tokens": 1600, "stream": False,
            "enable_thinking": False, "response_format": {"type": "json_object"}}


def test_probe_matches_real_saved_profile_shape_and_never_exposes_token(db):
    result = adapter.probe(db)
    assert result == {"ready": True, "model": MODEL, "destination": adapter.DESTINATION,
                     "reason": "已就绪。", "fingerprint": result["fingerprint"]}
    assert len(result["fingerprint"]) == 64
    assert TOKEN not in json.dumps(result)


def test_probe_rejects_key_bound_to_different_profile_endpoint(db):
    db.execute("UPDATE api_keys SET base_url=? WHERE id=?", ("https://other.example/v1", PROFILE_ID))
    result = adapter.probe(db)
    assert not result["ready"] and result["fingerprint"] == ""


def test_execute_resolves_only_after_validation_and_posts_once_with_dns_checked_url(db, monkeypatch):
    calls = []
    monkeypatch.setattr(adapter.key_store, "resolve", lambda conn, token, connection: "secret-test-key")
    monkeypatch.setattr(adapter.providers, "_request_url", lambda connection, endpoint: calls.append(("dns", endpoint)) or
                        "https://mock.invalid/chat/completions")
    def post(url, **kwargs):
        calls.append(("post", url, kwargs))
        req = httpx.Request("POST", url)
        return httpx.Response(200, json={"model": MODEL, "choices": [{"message": {"content": '{"ok":true}'},
            "finish_reason": "stop"}], "usage": {"prompt_tokens": 3, "completion_tokens": 4,
            "total_tokens": 7, "secret": 99}}, request=req)
    monkeypatch.setattr(adapter.httpx, "post", post)
    fp = adapter.probe(db)["fingerprint"]
    raw, usage = adapter.execute(db, fp, body())
    assert raw == '{"ok":true}' and usage == {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}
    assert [entry[0] for entry in calls] == ["dns", "post"]
    kwargs = calls[1][2]
    assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
    assert kwargs["headers"]["Authorization"] == "Bearer secret-test-key"


@pytest.mark.parametrize("change", [
    lambda b: b.update(max_tokens=1601),
    lambda b: b.update(stream=True),
    lambda b: b["messages"].append({"role": "assistant", "content": "x"}),
    lambda b: b["messages"][1].update(content=[{"type": "text", "text": "x"}]),
    lambda b: b.update(extra="value"),
])
def test_invalid_body_is_rejected_before_key_resolution_or_network(db, monkeypatch, change):
    value = body()
    change(value)
    monkeypatch.setattr(adapter.key_store, "resolve", lambda *a: pytest.fail("must reject before resolve"))
    monkeypatch.setattr(adapter.httpx, "post", lambda *a, **k: pytest.fail("must not send"))
    with pytest.raises(adapter.AliyunError):
        adapter.execute(db, adapter.probe(db)["fingerprint"], value)


def test_changed_profile_or_key_reference_invalidates_fingerprint(db, monkeypatch):
    old = adapter.probe(db)["fingerprint"]
    db.execute("UPDATE api_keys SET token='fpkey_replaced' WHERE id=?", (PROFILE_ID,))
    monkeypatch.setattr(adapter.httpx, "post", lambda *a, **k: pytest.fail("must not send"))
    with pytest.raises(adapter.AliyunError):
        adapter.execute(db, old, body())


@pytest.mark.parametrize("reply", [
    {"model": "other", "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]},
    {"model": MODEL, "choices": [{"message": {"content": "{}", "tool_calls": [{}]}, "finish_reason": "stop"}]},
    {"model": MODEL, "choices": [{"message": {"content": "{}"}, "finish_reason": "length"}]},
    {"model": MODEL, "choices": [{"message": {"content": "[]"}, "finish_reason": "stop"}]},
])
def test_unsafe_or_truncated_response_is_rejected(db, monkeypatch, reply):
    monkeypatch.setattr(adapter.key_store, "resolve", lambda *a: "secret")
    monkeypatch.setattr(adapter.providers, "_request_url", lambda *a: "https://mock.invalid/chat")
    monkeypatch.setattr(adapter.httpx, "post", lambda url, **kw: httpx.Response(
        200, json=reply, request=httpx.Request("POST", url)))
    with pytest.raises(adapter.AliyunError):
        adapter.execute(db, adapter.probe(db)["fingerprint"], body())


def test_http_exception_is_sanitized_and_not_retried(db, monkeypatch):
    calls = []
    monkeypatch.setattr(adapter.key_store, "resolve", lambda *a: "private-key")
    monkeypatch.setattr(adapter.providers, "_request_url", lambda *a: "https://mock.invalid/chat")
    def post(url, **kw):
        calls.append(1)
        raise httpx.ConnectError("private-key and internal host", request=httpx.Request("POST", url))
    monkeypatch.setattr(adapter.httpx, "post", post)
    with pytest.raises(adapter.AliyunError) as exc:
        adapter.execute(db, adapter.probe(db)["fingerprint"], body())
    assert str(exc.value) == "阿里云单次请求失败或响应无效；未重试。"
    assert len(calls) == 1
