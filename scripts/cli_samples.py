"""Offline CLI fixtures for scripts/dev.ps1 -CliSamples."""
import json
from pathlib import Path
import sys


def seed(path: Path):
    root = Path(__file__).resolve().parents[1]
    if path.resolve().parent != root / "data" / "worktrees" or not path.name.startswith("cli-samples-"):
        raise ValueError("需要独立的试跑数据库。")
    path.touch(exist_ok=False)
    sys.path.insert(0, str(root / "backend"))
    import cli_agents
    import main_agents
    import sqlite_runtime
    from contextlib import closing

    cli_agents.init_tables(str(path))
    with closing(sqlite_runtime.connect(str(path), operation="创建 CLI 试跑样例", row_factory=True)) as conn, conn:
        main_agents.init_tables(conn)
        for case, title in (("success", "离线样例 · 正常回复"), ("partial", "离线样例 · 中途失败")):
            item = cli_agents.add_custom_agent(
                conn, title, sys.executable, ["-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), case],
                input_mode="stdin", description="仅返回合成的 CLI 事件，不访问模型和项目文件。",
            )
            conn.execute(
                """INSERT INTO wb_main_agent_rule(kind,executor_id,main_mode,updated)
                   VALUES('cli',?,'readonly',?)""", (item["id"], main_agents.now()),
            )


if __name__ == "__main__":
    if sys.argv[1] == "--seed":
        seed(Path(sys.argv[2]))
    else:
        sys.stdin.buffer.read()
        print(json.dumps({"type": "assistant", "message": {"content": "已开始离线检查"}}))
        if sys.argv[1] == "partial":
            print(json.dumps({"type": "result", "subtype": "error_max_turns", "errors": ["样例执行中断"]}))
        else:
            print(json.dumps({"type": "result", "result": "OK"}))
