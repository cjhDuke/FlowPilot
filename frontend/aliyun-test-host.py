"""Local browser regression only. No saved credentials or network requests."""
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))
import host
import aliyun_adapter
import httpx
import key_store
import providers
from main import create_app

db = Path(os.environ["FLOWPILOT_DB"])
if db.exists() or not db.parent.name.startswith(".preview-test-"):
    raise SystemExit("Requires a new isolated test database")

profile = dict(id="mock", name="aliyun", model="fixture-model", protocol="openai", base_url=aliyun_adapter.DESTINATION,
               models=["fixture-model"], custom=True)
with create_app(db).state.connect() as conn:
    conn.execute("INSERT INTO model_settings VALUES(1,?)", (json.dumps(dict(profiles=[profile], activeId="mock")),))
    conn.execute("INSERT INTO api_keys VALUES(?,?,?,?,?)",
                 ("mock", "mock-ref", "openai", profile["base_url"], b"fixture"))


def fake_post(url, **kwargs):
    assert url == "https://mock.invalid/chat/completions"
    body = kwargs["json"]
    assert body["model"] == "fixture-model" and "tools" not in body
    report = dict(summary="模拟分析通过", plan=["按项目隔离"], checks=["重启后检查"], unknowns=[],
                  references=[dict(path="backend/main.py", line=513, reason="查询"),
                              dict(path="frontend/workbench/app.jsx", line=143, reason="示例")])
    if os.environ.get("FLOWPILOT_CHANGES") == "1" and "replacement" in body["messages"][0]["content"]:
        assert body["messages"][1]["content"].endswith("history.js\n1: export const visible = rows => rows")
        report = {"replacement": "export const visible = (rows, status) =>\n  rows.filter(row => !status || row.status === status)"}
    choice = dict(finish_reason="stop", message=dict(content=json.dumps(report)))
    return httpx.Response(200, request=httpx.Request("POST", url), json=dict(
        model="fixture-model", choices=[choice], usage=dict(prompt_tokens=100, completion_tokens=20, total_tokens=120)))


providers._request_url = lambda *args: "https://mock.invalid/chat/completions"
key_store.resolve = lambda *args: "mock-key"
httpx.post = fake_post
host.main()
