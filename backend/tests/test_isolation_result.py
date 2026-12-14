import json

import pytest

from isolation_result import parse_evidence


NONCE = "0123456789abcdef0123456789abcdef"
CHECKS = {
    "input_read": True,
    "input_readonly": True,
    "outside_hidden": True,
    "network_off": True,
    "no_privileges": True,
    "no_interop": True,
}


def evidence(**overrides):
    value = {
        "version": 1,
        "nonce": NONCE,
        "checks": dict(CHECKS),
        "cli": {"version": "0.177.3", "tools": ["python", "git_status"], "context": "clean"},
    }
    value.update(overrides)
    return value


def encode(value):
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def test_parses_valid_simulated_evidence_and_returns_original_data():
    raw = encode(evidence())
    result = parse_evidence(raw, NONCE)
    assert result == json.loads(raw)
    assert result["checks"] == CHECKS


@pytest.mark.parametrize("cli_version", [None, "0.177.3"])
@pytest.mark.parametrize("context", ["unknown", "extra", "clean"])
def test_accepts_documented_optional_cli_values(cli_version, context):
    value = evidence(cli={"version": cli_version, "tools": [], "context": context})
    assert parse_evidence(encode(value), NONCE)["cli"] == value["cli"]


@pytest.mark.parametrize("raw,nonce", [
    (b"[]", NONCE),
    (b"{} trailing", NONCE),
    (b"\xef\xbb\xbf{}", NONCE),
    (b"\xff", NONCE),
    (b"{}", "A" * 32),
    (b"{}", NONCE),
    (b"{" + b" " * 8192 + b"}", NONCE),
    (b'{"version":1,"version":1}', NONCE),
    (b'{"version":NaN}', NONCE),
])
def test_rejects_invalid_json_envelope(raw, nonce):
    with pytest.raises(ValueError, match="^隔离验证结果格式无效$"):
        parse_evidence(raw, nonce)


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(extra=1),
    lambda d: d.update(version=True),
    lambda d: d.update(version=2),
    lambda d: d.update(nonce="f" * 32),
    lambda d: d["checks"].pop("network_off"),
    lambda d: d["checks"].update(network_off=1),
    lambda d: d["checks"].update(no_interop=False),
    lambda d: d["checks"].update(extra=True),
    lambda d: d["cli"].update(extra=True),
    lambda d: d["cli"].update(version=1),
    lambda d: d["cli"].update(version="v0.177.3"),
    lambda d: d["cli"].update(tools=["python", "python"]),
    lambda d: d["cli"].update(tools=["../python"]),
    lambda d: d["cli"].update(tools=["x"] * 65),
    lambda d: d["cli"].update(context="trusted"),
])
def test_rejects_schema_violations_without_reflecting_input(mutate):
    value = evidence()
    mutate(value)
    with pytest.raises(ValueError, match="^隔离验证结果格式无效$") as error:
        parse_evidence(encode(value), NONCE)
    assert "python" not in str(error.value)
