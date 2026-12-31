import json
from pathlib import Path

import httpx
import pytest

import aliyun_smoke as smoke
import providers
from agents import AnalysisReport


ROOT = Path(__file__).resolve().parents[2]
HEAD = "338000024dd90b2a766e49d0210e0f747a276188"
SELECTED = {
    "backend/main.py": (40, 509, 513),
    "frontend/workbench/app.jsx": (142, 150),
}


def selected_files():
    return {
        path: "".join(f"{path} source line {n}\n" for n in range(1, bounds[-1] + 2))
        for path, bounds in SELECTED.items()
    }


def test_build_request_uses_only_fixed_numbered_source_lines(monkeypatch):
    # The isolated verification export has no Git history. Check the request
    # to the snapshot adapter separately from the exact lines in the prompt.
    calls = []

    def snapshot(root, head, paths):
        calls.append((root, head, paths))
        return selected_files()

    monkeypatch.setattr(smoke.repositories, "snapshot", snapshot)
    body, files = smoke.build_request()
    expected = selected_files()

    assert calls == [(str(ROOT), HEAD, list(SELECTED))]
    assert files == expected
    assert list(files) == list(SELECTED)
    assert set(body) >= {"messages", "max_tokens", "stream"}
    assert body["max_tokens"] == 1600
    assert body["stream"] is False
    assert [message["role"] for message in body["messages"]] == ["system", "user"]
    prompt = body["messages"][1]["content"]
    for path, bounds in SELECTED.items():
        lines = files[path].splitlines()
        indexes = ([bounds[0], *range(bounds[1], bounds[2] + 1)]
                   if len(bounds) == 3 else range(bounds[0], bounds[1] + 1))
        snippet = path + "\n" + "\n".join(f"{number}: {lines[number - 1]}" for number in indexes)
        assert snippet in prompt
    assert sum(1 for line in prompt.splitlines() if line.partition(":")[0].isdigit()) == 15
    assert all(content not in prompt for content in files.values())
    assert not any(str(ROOT) in message["content"] for message in body["messages"])
    assert "tool" not in json.dumps(body, ensure_ascii=False).lower()


def report_raw(references):
    return json.dumps({
        "summary": "核对完成",
        "references": references,
        "plan": ["检查流程"],
        "checks": ["核对界面状态"],
        "unknowns": [],
    }, ensure_ascii=False)


def test_check_report_uses_analysis_report_and_covers_both_files():
    files = selected_files()
    raw = report_raw([
        {"path": "backend/main.py", "line": 40, "reason": "数据库结构"},
        {"path": "frontend/workbench/app.jsx", "line": 150, "reason": "界面初始化"},
    ])

    result = smoke.check_report(raw, files)

    assert result == AnalysisReport.checked(raw, files)
    assert {ref["path"] for ref in result["references"]} == set(files)


@pytest.mark.parametrize("references", [
    [{"path": "backend/main.py", "line": 40, "reason": "仅一份"}],
    [
        {"path": "backend/main.py", "line": 41, "reason": "未选中行"},
        {"path": "frontend/workbench/app.jsx", "line": 150, "reason": "界面"},
    ],
    [
        {"path": "backend/main.py", "line": 509, "reason": "流程"},
        {"path": "backend/main.py", "line": 510, "reason": "重复文件"},
        {"path": "frontend/workbench/app.jsx", "line": 151, "reason": "未选中行"},
    ],
])
def test_check_report_rejects_missing_or_out_of_selection_references(references):
    with pytest.raises(ValueError):
        smoke.check_report(report_raw(references), selected_files())


def test_post_once_posts_once_with_provider_url_and_no_redirect(monkeypatch):
    body = {"messages": [], "max_tokens": 1600, "stream": False}
    calls = []
    monkeypatch.setattr(providers, "_request_url", lambda *args, **kwargs: "https://mock.invalid/chat")

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        request = httpx.Request("POST", url)
        return httpx.Response(200, json={"ok": True}, request=request)

    monkeypatch.setattr(httpx, "post", fake_post)

    assert smoke.post_once(body, "test-key") == {"ok": True}
    assert len(calls) == 1
    assert calls[0][0] == "https://mock.invalid/chat"
    assert calls[0][1].get("follow_redirects") is False


def test_post_once_does_not_retry_bad_request(monkeypatch):
    calls = []
    monkeypatch.setattr(providers, "_request_url", lambda *args, **kwargs: "https://mock.invalid/chat")

    def fake_post(url, **kwargs):
        calls.append(url)
        request = httpx.Request("POST", url)
        return httpx.Response(400, json={"error": "bad request"}, request=request)

    monkeypatch.setattr(httpx, "post", fake_post)

    with pytest.raises(httpx.HTTPStatusError):
        smoke.post_once({"messages": []}, "test-key")
    assert len(calls) == 1
