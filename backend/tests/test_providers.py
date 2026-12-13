import asyncio
import json

import httpx
import pytest

import providers

_REAL_ASYNC_CLIENT = httpx.AsyncClient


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


class ChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


def install_stream(monkeypatch, chunks, content_type="text/event-stream", status=200):
    seen = {}
    stream = ChunkStream(chunks)
    async def handler(request):
        seen["request"] = request
        return httpx.Response(status, headers={"content-type": content_type}, stream=stream, request=request)
    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return _REAL_ASYNC_CLIENT(*args, **kwargs)
    monkeypatch.setattr(providers.httpx, "AsyncClient", client_factory)
    return seen, stream


def collect(generator):
    async def run():
        return [part async for part in generator]
    return asyncio.run(run())


def test_openai_stream_chunks_and_request_safety(monkeypatch):
    chunks = [b'data: {"choices":[{"delta":{"content":"he"},"finish_reason":null}]}\n\n',
              b'data: {"choices":[{"delta":{"reasoning_content":"secret"},"finish_reason":null}]}\n\n',
              b'data: {"choices":[{"delta":{"content":"llo"},"finish_reason":null}]}\n\n', b'data: [DONE]\n\n']
    seen, _ = install_stream(monkeypatch, [chunks[0][:17], chunks[0][17:], *chunks[1:]])
    assert collect(providers.stream_text(conn(), "secret", [{"role": "user", "content": "hi"}], 12,
                                         stream=False)) == ["he", "llo"]
    request = seen["request"]
    body = json.loads(request.content)
    assert body["stream"] is True and body["max_completion_tokens"] == 12
    assert request.headers["authorization"] == "Bearer secret"


def test_deepseek_and_messages_stream_protocol(monkeypatch):
    chunks = [b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n']
    seen, _ = install_stream(monkeypatch, chunks)
    assert collect(providers.stream_text(conn(base_url="https://api.deepseek.com/v1"), "secret", [], 5)) == ["ok"]
    assert json.loads(seen["request"].content)["thinking"] == {"type": "disabled"}

    body = (b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi"}}\n\n'
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"hidden"}}\n\n'
            b'event: message_stop\ndata: {"type":"message_stop"}\n\n')
    seen, _ = install_stream(monkeypatch, [body[:23], body[23:]])
    c = conn("anthropic", "https://api.anthropic.com/v1", "m")
    assert collect(providers.stream_text(c, "secret", [{"role": "system", "content": "rules"}], 8)) == ["Hi"]
    request_body = json.loads(seen["request"].content)
    assert request_body["stream"] and request_body["system"] == "rules"
    assert "response_format" not in request_body
    assert request_body["messages"] == []


def test_stream_json_fallback_truncation_http_error_and_size(monkeypatch):
    seen, _ = install_stream(monkeypatch, [b'{"choices":[{"message":{"content":"ok"}}]}'], "application/json")
    assert collect(providers.stream_text(conn(), "secret", [], 5)) == ["ok"]
    assert json.loads(seen["request"].content)["stream"] is True

    install_stream(monkeypatch, [b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'])
    with pytest.raises(providers.ProviderError, match="意外结束"):
        collect(providers.stream_text(conn(), "secret", [], 5))

    install_stream(monkeypatch, [b"unauthorized"], status=401)
    with pytest.raises(httpx.HTTPStatusError):
        collect(providers.stream_text(conn(), "secret", [], 5))

    monkeypatch.setattr(providers, "MAX_RESPONSE_BYTES", 4)
    install_stream(monkeypatch, [b"12345"], "application/json")
    with pytest.raises(providers.ProviderError, match="过大"):
        collect(providers.stream_text(conn(), "secret", [], 5))


def test_aliyun_compatible_mode_and_null_content_decode(monkeypatch):
    seen = {}
    def post(url, **kwargs):
        seen["url"] = url
        seen["json"] = kwargs.get("json")
        if "enable_thinking" in kwargs.get("json", {}):
            return response({"error": {"message": "invalid enable_thinking"}}, status=400)
        return response({"model": "m1", "choices": [{"message": {"content": "aliyun-ok"}}]})
    monkeypatch.setattr(providers.httpx, "post", post)
    c = conn(base_url="https://maas.qianwenaiapi.com/compatible-mode/v1")
    res = providers.complete(c, "secret", [{"role": "user", "content": "hi"}], 100)
    assert res["choices"][0]["message"]["content"] == "aliyun-ok"
    assert seen["json"].get("enable_thinking") is None

    # Test decode completion with content: null and finish_reason: length
    content_bytes = json.dumps({"choices": [{"message": {"role": "assistant", "content": None}, "finish_reason": "length"}]}).encode("utf-8")
    decoded = providers._decode_completion(content_bytes, anthropic=False, json_mode=False)
    assert decoded["choices"][0]["message"]["content"] == ""
    assert decoded["choices"][0]["finish_reason"] == "length"
