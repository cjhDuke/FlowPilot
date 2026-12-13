"""Use the desktop HTTP stack with an offline, interruptible model for UI checks."""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
import host
import providers


async def stream(connection, key, messages, max_tokens):
    task = messages[-1]["content"]
    if task == "你好":
        yield "你好！"
        await asyncio.sleep(0.8)
        yield "想聊点什么？也可以添加一份文档，我可以帮你整理提纲或评审需求。"
    elif task == "继续生成":
        yield "正在整理文档的处理方式。"
        await asyncio.sleep(15)
        yield "此消息应该被取消。"
    elif task == "展开说明":
        for index in range(40):
            yield f"第 {index + 1} 步，检查文档中的标题与编号。\n"
            await asyncio.sleep(0.01)
    elif task.startswith("{"):
        source = json.loads(task)["files"][0]["id"]
        yield "我会先读取这份文档，按章节整理要点，再生成一份可下载的提纲。"
        yield "\n<flowpilot-"
        yield "plan>" + json.dumps({"status": "draft", "workflow": {"version": 1, "nodes": [
            {"id": "source", "tool": "read", "params": {"file_id": source}},
            {"id": "notes", "tool": "summarize", "params": {}},
            {"id": "result", "tool": "report", "params": {"title": "提纲"}}],
            "edges": [{"source": "source", "target": "notes"}, {"source": "notes", "target": "result"}]}})
    else:
        yield "可以。请先添加文件，再告诉我你想保留哪些内容。"


if __name__ == "__main__":
    providers.stream_text = stream
    host.main()
