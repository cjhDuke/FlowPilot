import json
import httpx
import pytest

import providers


def conn(protocol="openai", base_url="https://api.openai.com/v1", model="m1"):
    return providers.Connection(protocol=protocol, base_url=base_url, model=model)


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    monkeypatch.setattr(providers.socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("8.8.8.8", 0))])


def response(data, status=200):
    return httpx.Response(status, json=data, request=httpx.Request("POST", "https://mock.test"))


def test_openai_models_uses_bearer_custom_base_and_no_redirect(monkeypatch):
    seen = {}
    def get(url, **kwargs):
        seen.update(url=url, **kwargs)
        return response({"data": [{"id": "one"}, {"id": "two"}]})
    monkeypatch.setattr(providers.httpx, "get", get)
    assert providers.list_models(conn(base_url="https://mock.test/custom/v1"), "secret") == ["one", "two"]
    assert seen["url"] == "https://mock.test/custom/v1/models"
    assert seen["headers"]["Authorization"] == "Bearer secret"
    assert seen["follow_redirects"] is False


@pytest.mark.parametrize("host,expected", [("api.deepseek.com", "max_tokens"), ("api.openai.com", "max_completion_tokens")])
def test_openai_completion_protocol_and_deepseek_thinking(monkeypatch, host, expected):
    seen = {}
    def post(url, **kwargs):
        seen.update(url=url, **kwargs)
        return response({"model": "m1", "choices": [{"message": {"content": "ok"}}]})
    monkeypatch.setattr(providers.httpx, "post", post)
    c = conn(base_url=f"https://{host}/v1")
    assert providers.complete(c, "secret", [{"role": "user", "content": "hi"}], 91)["choices"][0]["message"]["content"] == "ok"
    assert seen["json"][expected] == 91
    assert ("thinking" in seen["json"]) is (host == "api.deepseek.com")


def test_anthropic_messages_system_and_json_fence(monkeypatch):
    seen = {}
    def post(url, **kwargs):
        seen.update(url=url, **kwargs)
        return response({"model": "claude-x", "content": [{"type": "text", "text": "```json\n{\"ok\":true}\n```"}]})
    monkeypatch.setattr(providers.httpx, "post", post)
    c = conn("anthropic", "https://api.anthropic.com/v1", "claude-x")
    result = providers.complete(c, "secret", [{"role": "system", "content": "rules"}, {"role": "user", "content": "go"}], 64,
                                response_format={"type": "json_object"})
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "secret"
    assert "anthropic-version" in seen["headers"]
    assert seen["json"]["system"].startswith("rules")
    assert "response_format" not in seen["json"]
    assert result["choices"][0]["message"]["content"] == '{"ok":true}'
    json.loads(result["choices"][0]["message"]["content"])


@pytest.mark.parametrize("url", [
    "http://api.openai.com/v1", "https://user:pass@api.openai.com/v1",
    "https://api.openai.com/v1?x=1", "https://api.openai.com/v1#frag",
    "https://localhost/v1", "https://127.0.0.1/v1", "https://10.0.0.1/v1",
    "https://bad_domain.example/v1",
])
def test_rejects_unsafe_or_malformed_urls(url):
    with pytest.raises((providers.ProviderError, ValueError)):
        conn(base_url=url)


def test_rejects_private_dns_before_request(monkeypatch):
    monkeypatch.setattr(providers.socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("127.0.0.1", 0))])
    monkeypatch.setattr(providers.httpx, "get", lambda *a, **k: pytest.fail("request should not run"))
    with pytest.raises(providers.ProviderError):
        providers.list_models(conn(base_url="https://mock.test/v1"), "secret")


def test_provider_formats_are_safe_and_http_errors_passthrough(monkeypatch):
    monkeypatch.setattr(providers.httpx, "get", lambda *a, **k: response({"unexpected": "SECRET"}))
    with pytest.raises(providers.ProviderError) as error:
        providers.list_models(conn(), "secret")
    assert "SECRET" not in str(error.value) and "secret" not in str(error.value)
    status = httpx.Response(401, request=httpx.Request("GET", "https://mock.test"))
    monkeypatch.setattr(providers.httpx, "get", lambda *a, **k: status)
    with pytest.raises(httpx.HTTPStatusError):
        providers.list_models(conn(), "secret")
    failure = httpx.ConnectError("network detail with secret", request=httpx.Request("GET", "https://mock.test"))
    monkeypatch.setattr(providers.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(failure))
    with pytest.raises(httpx.RequestError) as caught:
        providers.list_models(conn(), "secret")
    assert caught.value is failure


def test_empty_model_refused():
    with pytest.raises(providers.ProviderError):
        providers.complete(conn(model=""), "secret", [], 5)
