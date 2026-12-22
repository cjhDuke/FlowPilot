import main_agents


def test_parallel_child_budget_and_command_denial(tmp_path):
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    from harness.child_policy import reserve

    cap, commands = main_agents._subtask_limits("每个方向最多 3 次只读工具，不执行命令")
    assert (cap, commands) == (3, False)
    db = tmp_path / "policy.sqlite3"
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        main_agents.init_tables(conn)
        conn.execute("""
            INSERT INTO wb_main_agent_task(id,agent_id,title,task_type,instruction,
                executor_kind,executor_id,status,created,updated)
            VALUES('t','a','test','code_research','test','cli','claude','running','','')
        """)
        conn.commit()

    def run(name):
        with closing(sqlite3.connect(db)) as conn:
            return reserve(conn, "t", {"tool_name": name}, cap, commands)

    assert "禁止" in run("Bash")
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run, ["Read", "Glob", "Grep", "Read"]))
    assert results.count("") == 3
    assert sum("达到 3 次" in r for r in results) == 1


def test_short_report_keeps_each_finding_and_original():
    text = "- **前端** " + "甲" * 80 + "\n- **后端** " + "乙" * 80 + "\n风险：需复核"
    meta = {}
    brief = main_agents._brief_reply(text, "最终不超过 120 字", meta)
    assert len(brief) <= 120 and all(word in brief for word in ["前端", "后端", "需复核"])
    assert meta["full_reply"] == text
