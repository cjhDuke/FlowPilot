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
        stamp = main_agents.now()
        conn.execute(
            """INSERT OR REPLACE INTO wb_main_agent_rule(
                   kind,executor_id,display_name,base_executor_id,main_mode,updated
               ) VALUES('cli','dsh','DeepSeek Harness · dsh','','code',?)""",
            (stamp,),
        )
        conn.execute(
            """INSERT OR REPLACE INTO wb_main_agent_rule(
                   kind,executor_id,display_name,base_executor_id,main_mode,updated
               ) VALUES('cli','flowpilot-deepseek@review','旧百炼预设','flowpilot-deepseek','code',?)""",
            (stamp,),
        )
        conn.execute(
            """INSERT OR REPLACE INTO wb_main_agent_rule(
                   kind,executor_id,display_name,base_executor_id,main_mode,updated
               ) VALUES('cli','flowpilot-deepseek','DeepSeek CLI · 百炼','','code',?)""",
            (stamp,),
        )
        conn.execute(
            """UPDATE wb_main_agent_route
               SET preferred_kind='cli',preferred_id='flowpilot-deepseek',
                   preferred_model='deepseek-v4.1-flash',
                   preferred_reasoning_effort='max',fallbacks=?,updated=?
               WHERE task_type='code_research'""",
            (
                json.dumps([
                    {"kind": "cli", "executor_id": "dsh"},
                    {"kind": "cli", "executor_id": "flowpilot-deepseek@review"},
                ], ensure_ascii=False),
                stamp,
            ),
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS wb_deepseek_setup(
                id INTEGER PRIMARY KEY CHECK(id=1),
                default_mode TEXT NOT NULL,as_main INTEGER NOT NULL,
                as_child INTEGER NOT NULL,auto_route INTEGER NOT NULL
            )"""
        )
        conn.execute("INSERT OR REPLACE INTO wb_deepseek_setup VALUES(1,'readonly',1,1,1)")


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
