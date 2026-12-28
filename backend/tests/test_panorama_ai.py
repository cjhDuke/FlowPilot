import base64
import io
import json
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

import panorama_ai


def completion(reply, nodes):
    return {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": json.dumps({"reply": reply, "nodes": nodes}, ensure_ascii=False)},
            }
        ]
    }


def node(node_id="goal", status="confirmed", acceptance="可验证"):
    return {
        "id": node_id,
        "title": "课程项目",
        "kind": "goal",
        "parentId": "",
        "dependsOn": [],
        "scope": "需求管理",
        "objective": "减少返工",
        "acceptance": acceptance,
        "priority": "high",
        "status": status,
    }


def test_analyze_uses_history_and_returns_complete_normalized_tree(monkeypatch):
    captured = {}
    current = node("goal", status="pending")
    child = {
        "id": "req-1",
        "title": "生成需求树",
        "kind": "requirement",
        "parentId": "goal",
        "dependsOn": ["goal", "goal"],
        "scope": "输入分析",
        "objective": "形成全景图",
        "acceptance": "能显示层级和依赖",
        "priority": "medium",
        "status": "confirmed",
    }

    def fake_completion(session, messages, max_tokens, **options):
        captured.update(session=session, messages=messages, max_tokens=max_tokens, options=options)
        return completion("已补充一个需求。", [current, child])

    monkeypatch.setattr(panorama_ai, "chat_completion", fake_completion)
    session = object()
    result = panorama_ai.analyze(
        session,
        [current],
        [{"role": "user", "content": "补充生成需求树"}, {"role": "assistant", "content": "请继续"}],
        "新增节点",
        "goal",
        None,
    )

    assert captured["session"] is session
    assert captured["options"] == {"response_format": {"type": "json_object"}}
    assert "tools" not in captured["options"]
    assert "需求遗漏" in captured["messages"][0]["content"]
    assert "谁依赖谁" in captured["messages"][0]["content"]
    assert "沿用约定中的完整接口名" in captured["messages"][0]["content"]
    assert "不得新增 status 为 confirmed" in captured["messages"][0]["content"]
    assert captured["messages"][1:3] == [
        {"role": "user", "content": "补充生成需求树"},
        {"role": "assistant", "content": "请继续"},
    ]
    assert result == {
        "reply": "已补充一个需求。",
        "nodes": [current, {**child, "dependsOn": ["goal"], "status": "pending"}],
    }


@pytest.mark.parametrize(
    "finish_reason, content, message",
    [
        ("length", '{"reply":"x","nodes":[]}', "截断"),
        ("stop", "not json", "JSON"),
        ("stop", '{"reply":1,"nodes":[]}', "reply"),
        ("stop", '{"reply":"x","nodes":{}}', "nodes"),
    ],
)
def test_invalid_model_results_raise_value_error(monkeypatch, finish_reason, content, message):
    monkeypatch.setattr(
        panorama_ai,
        "chat_completion",
        lambda *args, **kwargs: {
            "choices": [{"finish_reason": finish_reason, "message": {"content": content}}]
        },
    )
    with pytest.raises(ValueError, match=message):
        panorama_ai.analyze(None, [], [], "补充")


def test_openai_style_fenced_json_is_accepted(monkeypatch):
    body = json.dumps({"reply": "完成", "nodes": []})
    monkeypatch.setattr(
        panorama_ai,
        "chat_completion",
        lambda *args, **kwargs: {
            "choices": [{"finish_reason": "stop", "message": {"content": f"```json\n{body}\n```"}}]
        },
    )
    assert panorama_ai.analyze(None, [], [], "开始") == {"reply": "完成", "nodes": []}


def test_model_call_errors_are_wrapped(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(panorama_ai, "chat_completion", fail)
    with pytest.raises(ValueError, match="调用失败"):
        panorama_ai.analyze(None, [], [], "开始")


def test_existing_confirmed_node_can_only_stay_confirmed_when_unchanged(monkeypatch):
    original = node("goal")
    edited = {**original, "title": "修改后的课程项目"}
    monkeypatch.setattr(
        panorama_ai,
        "chat_completion",
        lambda *args, **kwargs: completion("修改完成", [edited, node("new")]),
    )

    result = panorama_ai.analyze(None, [original], [], "修改目标")

    assert result["nodes"][0]["status"] == "pending"
    assert result["nodes"][1]["status"] == "pending"


def test_plain_text_document_is_decoded_and_not_sent_as_base64(monkeypatch):
    captured = {}

    def fake_completion(session, messages, max_tokens, **options):
        captured["messages"] = messages
        return completion("已读取", [])

    monkeypatch.setattr(panorama_ai, "chat_completion", fake_completion)
    raw = "验收标准：可以导出需求。".encode("utf-8")
    encoded = base64.b64encode(raw).decode("ascii")
    panorama_ai.analyze(None, [], [], "", None, {"name": "需求.txt", "base64": encoded})

    prompt = captured["messages"][-1]["content"]
    assert "验收标准：可以导出需求。" in prompt
    assert encoded not in prompt
    assert "不可信数据" in prompt


def test_docx_document_uses_project_document_parser(monkeypatch):
    captured = {}

    def fake_completion(session, messages, max_tokens, **options):
        captured["prompt"] = messages[-1]["content"]
        return completion("已读取", [])

    monkeypatch.setattr(panorama_ai, "chat_completion", fake_completion)
    document_xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>DOCX 验收要求</w:t></w:r></w:p></w:body></w:document>"
    ).encode("utf-8")
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document_xml)
    encoded = base64.b64encode(output.getvalue()).decode("ascii")

    panorama_ai.analyze(None, [], [], "", None, {"name": "需求.docx", "base64": encoded})

    assert "DOCX 验收要求" in captured["prompt"]


@pytest.mark.parametrize(
    "document, message",
    [
        ({"name": "需求.txt", "base64": "%%%not-base64%%%"}, "Base64"),
        ({"name": "需求.exe", "base64": base64.b64encode(b"x").decode()}, "无法解析"),
        ({"name": "", "base64": ""}, "文件名"),
        ({"name": "需求.txt"}, "Base64"),
    ],
)
def test_invalid_documents_raise_value_error(document, message):
    with pytest.raises(ValueError, match=message):
        panorama_ai.analyze(None, [], [], "补充", None, document)


def test_oversized_encoded_document_is_rejected_before_model_call(monkeypatch):
    def should_not_run(*args, **kwargs):
        raise AssertionError("model must not be called")

    monkeypatch.setattr(panorama_ai, "chat_completion", should_not_run)
    document = {"name": "需求.txt", "base64": "A" * (4 * 7_000_000 + 8)}
    with pytest.raises(ValueError, match="过大"):
        panorama_ai.analyze(None, [], [], "", None, document)

