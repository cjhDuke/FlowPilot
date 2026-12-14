from request_audit import audit_request


def test_plain_string_input_matches_without_tools():
    assert audit_request({"input": "hello"}, "hello") == {
        "tools": [], "matched": True, "extra": False, "reason": "请求内容匹配"
    }


def test_responses_input_text_and_tool_names_are_recursively_deduplicated():
    payload = {
        "input": [{"role": "user", "content": [{"type": "input_text", "text": "hello"}]}],
        "tools": [
            {"type": "function", "name": "lookup"},
            {"namespace": "group", "tools": [{"function": {"name": "lookup"}}, {"name": "custom"}]},
        ],
    }
    result = audit_request(payload, "hello")
    assert result["tools"] == ["lookup", "custom"]
    assert result["matched"] is True
    assert result["extra"] is False


def test_additional_instructions_and_non_user_items_are_extra():
    payload = {
        "instructions": "private directive",
        "input": [
            {"role": "assistant", "content": "previous context"},
            {"role": "user", "content": "hello"},
        ],
    }
    result = audit_request(payload, "hello")
    assert result["matched"] is False
    assert result["extra"] is True


def test_malformed_and_non_text_shapes_are_rejected():
    for payload in (
        {"input": 12},
        {"input": [{"content": "hello"}]},
        {"input": [{"role": "user", "content": [{"type": "image", "url": "secret"}]}]},
        {"input": [{"role": "user", "content": "hello", "unexpected": True}]},
    ):
        result = audit_request(payload, "hello")
        assert result["matched"] is False
        assert result["extra"] is True
        assert result["reason"]


def test_unknown_tool_name_and_reason_do_not_disclose_input_details():
    secret = "SUPER-SECRET-PARAMETER"
    result = audit_request({"input": secret, "tools": [{"type": "function"}]}, "expected")
    assert result["tools"] == ["unknown"]
    assert result["matched"] is False
    assert secret not in result["reason"]
    assert secret not in repr(result)


def test_scans_tools_on_non_user_items_and_ignores_namespace_container_names():
    payload = {
        "input": [
            {
                "type": "additional_tools",
                "role": "developer",
                "tools": [
                    {
                        "type": "namespace",
                        "name": "functions",
                        "tools": [{"name": "exec"}, {"name": "spawn_agent"}],
                    }
                ],
            },
            {
                "type": "message",
                "role": "user",
                "id": "msg_1",
                "content": [{"type": "input_text", "text": "hello"}],
            },
        ]
    }
    result = audit_request(payload, "hello")
    assert result["tools"] == ["exec", "spawn_agent"]
    assert result["matched"] is False
    assert result["extra"] is True


def test_tool_names_must_be_plain_identifiers_of_at_most_64_characters():
    result = audit_request(
        {"input": "hello", "tools": [{"name": "a" * 65}, {"name": "bad-name"}]},
        "hello",
    )
    assert result["tools"] == ["unknown"]
