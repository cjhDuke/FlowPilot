import json
import os
import socket
from getpass import getpass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import uvicorn
from playwright.sync_api import expect, sync_playwright

from main import create_app


def verify(page, url):
    dialogs = []
    def dismiss(dialog):
        dialogs.append(dialog.type)
        dialog.dismiss()
    page.on("dialog", dismiss)
    api = page.request
    project = api.post(url + "/api/projects", data={"name":"第四周隔离测试"}).json()["id"]
    path = f"{url}/api/projects/{project}"
    api.post(path + "/files", params={"name":"需求样例.txt"}, data=b"R1: list available books.")
    page.goto(url)
    page.get_by_label('本次 DeepSeek API Key').fill(os.environ['DEEPSEEK_API_KEY'])
    page.get_by_label("任务描述").fill("读取需求样例.txt，原文不变，生成标题为需求记录的 Markdown 报告。")
    with page.expect_response(lambda response: response.url.endswith("/plan"), timeout=50000) as planned:
        page.get_by_role("button", name="生成草稿").click()
    reply = planned.value.json()
    assert planned.value.ok and reply["status"] == "draft", reply
    draft = reply["workflow"]
    page.get_by_role("button", name="载入草稿到画布").click()
    expect(page.locator(".react-flow__node")).to_have_count(len(draft["nodes"]))
    report = next(node for node in draft["nodes"] if node["tool"] == "report")
    page.locator(".react-flow__node").filter(has=page.get_by_text(report["id"],exact=True)).click()
    page.get_by_label("报告标题").fill("确认后的标题")
    page.get_by_role("button", name="检查并准备执行").click()
    page.get_by_role("button", name="取消执行").click()
    assert api.get(path + "/runs").json() == [] and not api.get(path + "/workflow").json()["nodes"]
    page.get_by_role("button", name="检查并准备执行").click()
    with page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith("/runs")) as executed:
        page.get_by_role("button", name="确认并执行").click()
    run = executed.value.json()
    assert run["status"] == "SUCCESS" and len(api.get(path + "/runs").json()) == 1 and not dialogs
    assert next(step["output"] for step in run["steps"] if step["node"] == report["id"]).startswith("# 确认后的标题")
    print("原始草稿：", json.dumps(draft, ensure_ascii=False))
    print("通过：真实规划、可编辑草稿、取消后零运行、确认后一次成功，无对话框。")


if __name__ == "__main__":
    if not os.environ.get("DEEPSEEK_API_KEY"):
        os.environ["DEEPSEEK_API_KEY"] = getpass("本次测试密钥（不回显，不保存）：")
    with TemporaryDirectory() as temp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(create_app(Path(temp) / "test.db"), log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        try:
            with sync_playwright() as player, player.chromium.launch(channel="msedge", headless=True) as browser:
                verify(browser.new_page(), f"http://127.0.0.1:{sock.getsockname()[1]}")
        finally:
            server.should_exit = True
            thread.join(10)
