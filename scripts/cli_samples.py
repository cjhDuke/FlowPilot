"""Offline CLI fixtures for scripts/dev.ps1 -CliSamples."""
import json
import os
import subprocess
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _git(repo: Path, *args: str) -> str:
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "FlowPilot Sample",
        "GIT_AUTHOR_EMAIL": "sample@flowpilot.invalid",
        "GIT_COMMITTER_NAME": "FlowPilot Sample",
        "GIT_COMMITTER_EMAIL": "sample@flowpilot.invalid",
    })
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    return result.stdout.strip()


def _seed_main_agent_session(db_path: Path, executor_id: str) -> None:
    import kanban
    import main_agents
    import scheduler
    import sqlite_runtime

    base_dir = db_path.parent
    repo = base_dir / f"{db_path.stem}-repo"
    worktree = base_dir / f"{db_path.stem}-worktree"
    branch = "sample/main-agent-resume"
    if not (repo / ".git").exists():
        repo.mkdir(parents=True, exist_ok=True)
        _git(repo, "init", "-b", "main")
        _git(repo, "config", "user.name", "FlowPilot Sample")
        _git(repo, "config", "user.email", "sample@flowpilot.invalid")
        (repo / "README.md").write_text(
            "# FlowPilot 离线主 Agent 样例\n\n"
            "此仓库由 scripts/dev.ps1 -CliSamples 自动创建，用于验证“重启后继续执行”的状态显示。\n",
            encoding="utf-8",
        )
        _git(repo, "add", "README.md")
        _git(repo, "commit", "-m", "初始化离线主 Agent 样例仓库")
    if not worktree.is_dir():
        try:
            _git(repo, "worktree", "add", "-b", branch, str(worktree), "main")
        except subprocess.CalledProcessError:
            _git(repo, "worktree", "add", str(worktree), branch)
    head = _git(worktree, "rev-parse", "HEAD")
    timestamp = _now()
    error = "服务重启导致任务中断，原进程已退出；点击“继续”可重新执行，状态应显示为执行中。"
    context = {
        "workspace": {
            "repo_root": str(repo),
            "worktree_path": str(worktree),
            "branch": branch,
            "base_commit": head,
            "git_dir": _git(worktree, "rev-parse", "--absolute-git-dir"),
        }
    }
    scheduler.init_scheduler_tables(db_path)
    with closing(
        sqlite_runtime.connect(str(db_path), operation="创建主 Agent 存档样例", row_factory=True)
    ) as conn, conn:
        kanban.init(conn)
        conn.execute(
            """
            INSERT OR REPLACE INTO requirement(
                id, title, detail, status, priority, repo, branch, worktree, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "req-cli-sample-resume",
                "离线样例 · 重启后继续主 Agent",
                "用于验证主 Agent 重启后点击继续时状态从执行失败切换为执行中。",
                "doing",
                "medium",
                str(repo),
                branch,
                str(worktree),
                timestamp,
                timestamp,
            ),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO wb_main_agent(
                id, requirement_id, requirement_title, repository_id, repo_root, branch,
                worktree_path, base_commit, executor_kind, executor_id, executor_name,
                execution_mode, status, run_status, last_error, queue_id, context_json,
                created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "agent-cli-sample-resume",
                "req-cli-sample-resume",
                "离线样例 · 重启后继续主 Agent",
                "main-agent",
                str(repo),
                branch,
                str(worktree),
                head,
                "cli",
                executor_id,
                "离线样例 · 主 Agent 继续",
                "readonly",
                "error",
                "failed",
                error,
                "q-cli-sample-interrupted",
                json.dumps(context, ensure_ascii=False),
                timestamp,
                timestamp,
            ),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO wb_queue(
                id, kind, item_id, repository_id, status, error, created, ended
            ) VALUES('q-cli-sample-interrupted','main_agent','agent-cli-sample-resume',
                     'main-agent','interrupted',?,?,?)
            """,
            (error, timestamp, timestamp),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO wb_main_agent_message(
                id, agent_id, role, content, metadata, created
            ) VALUES('msg-cli-sample-user','agent-cli-sample-resume','user',
                     '请执行离线恢复样例。','{}',?)
            """,
            (timestamp,),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO wb_main_agent_message(
                id, agent_id, role, content, metadata, created
            ) VALUES('msg-cli-sample-error','agent-cli-sample-resume','system',?,
                     '{"event":"run_error"}',?)
            """,
            (f"主 Agent 执行失败：{error}", timestamp),
        )
        conn.commit()


def seed(path: Path):
    root = Path(__file__).resolve().parents[1]
    path = path.resolve()
    if path.parent != root / "data" / "worktrees" or not path.name.startswith("cli-samples-"):
        raise ValueError("需要独立的试跑数据库。")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=False)
    sys.path.insert(0, str(root / "backend"))
    import cli_agents
    import main_agents
    import scheduler
    import sqlite_runtime

    cli_agents.init_tables(str(path))
    scheduler.init_scheduler_tables(path)
    with closing(sqlite_runtime.connect(str(path), operation="创建 CLI 试跑样例", row_factory=True)) as conn, conn:
        main_agents.init_tables(conn)
        samples = {}
        for case, title in (
            ("success", "离线样例 · 正常回复"),
            ("partial", "离线样例 · 中途失败"),
            ("diagnostic", "离线样例 · 告警与可恢复错误"),
            ("main", "离线样例 · 主 Agent 继续"),
        ):
            samples[case] = cli_agents.add_custom_agent(
                conn, title, sys.executable, ["-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), case],
                input_mode="stdin", description="仅返回合成的 CLI 事件，不访问模型和项目文件。",
            )
            conn.execute(
                """INSERT INTO wb_main_agent_rule(kind,executor_id,main_mode,updated)
                   VALUES('cli',?,'readonly',?)""", (samples[case]["id"], main_agents.now()),
            )
            if case == "main":
                conn.commit()
                _seed_main_agent_session(path, samples[case]["id"])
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
        sample_root = path.with_suffix("")
        now = main_agents.now()

        def init_sample_repo(target: Path):
            target.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["git", "init", "-q", "-b", "main", str(target)],
                check=True,
                shell=False,
            )
            subprocess.run(
                [
                    "git", "-C", str(target),
                    "-c", "user.name=FlowPilot Sample",
                    "-c", "user.email=sample@flowpilot.local",
                    "commit", "--allow-empty", "-qm", "sample baseline",
                ],
                check=True,
                shell=False,
            )

        def add_main_agent(
            key, title, *, status, run_status, queue_status,
            last_error="", with_diagnostics=False,
        ):
            agent_id = "sample-" + key
            queue_id = "sample-queue-" + key
            worktree = sample_root / key
            init_sample_repo(worktree)
            executor = samples["diagnostic"]
            conn.execute(
                """INSERT INTO wb_main_agent(
                       id, requirement_id, requirement_title, repository_id, repo_root, branch,
                       worktree_path, base_commit, executor_kind, executor_id, executor_name,
                       harness_type, status, context_json, last_error, queue_id, run_status,
                       created, updated
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    agent_id, "sample-req-" + key, title, "sample-repo-" + key,
                    str(worktree), "main", str(worktree), "sample", "cli",
                    executor["id"], executor["name"], "cli", status,
                    json.dumps({"sample": True}, ensure_ascii=False), last_error,
                    queue_id, run_status, now, now,
                ),
            )
            conn.execute(
                """INSERT INTO wb_queue(
                       id, kind, item_id, attempt_id, repository_id, exclusive_write,
                       status, wait_reason, lease, cancel_reliable, created, started,
                       ended, summary, error
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    queue_id, "main_agent", agent_id, "sample-attempt", "sample-repo-" + key,
                    1 if queue_status != "completed" else 0, queue_status, "", "", 1,
                    now, now if queue_status != "queued" else "",
                    now if queue_status in ("completed", "interrupted") else "",
                    title, last_error,
                ),
            )
            if with_diagnostics:
                conn.execute(
                    """INSERT INTO wb_main_agent_message(
                           id, agent_id, role, content, metadata, created
                       ) VALUES(?,?,?,?,?,?)""",
                    (
                        "sample-msg-user-" + key, agent_id, "user",
                        "请展示配置警告和可恢复工具错误的离线样例。", "{}", now,
                    ),
                )
                conn.execute(
                    """INSERT INTO wb_main_agent_message(
                           id, agent_id, role, content, metadata, created
                       ) VALUES(?,?,?,?,?,?)""",
                    (
                        "sample-msg-assistant-" + key, agent_id, "assistant",
                        "离线样例 · 诊断后正常完成",
                        json.dumps({"executor_kind": "cli", "exit_code": 0}, ensure_ascii=False), now,
                    ),
                )
                for event_id, kind, event_title, detail, data in (
                    (
                        "sample-event-warning-" + key, "progress", "Codex 配置警告",
                        "Codex is ignoring 1 unrecognized configuration setting. "
                        "`computer_use.windows.always_allowed_app_ids` is ignored.",
                        {
                            "diagnostic": True, "fatal": False, "severity": "warning",
                            "config_warning": True,
                        },
                    ),
                    (
                        "sample-event-tool-" + key, "progress", "可恢复工具错误",
                        "unsupported call: update_plan",
                        {
                            "diagnostic": True, "fatal": False, "severity": "recoverable",
                            "recoverable": True, "tool": "update_plan",
                        },
                    ),
                    (
                        "sample-event-text-" + key, "text", "模型消息",
                        "离线样例 · 诊断后正常完成", {"item_type": "assistant_message"},
                    ),
                ):
                    conn.execute(
                        """INSERT INTO wb_main_agent_event(
                               id, agent_id, turn_message_id, task_id, actor, kind,
                               title, detail, data, created
                           ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (
                            event_id, agent_id, "sample-msg-user-" + key, "", "main_agent", kind,
                            event_title, detail, json.dumps(data, ensure_ascii=False), now,
                        ),
                    )
            if queue_status in ("interrupted", "uncertain"):
                message = (
                    "服务重启导致执行中断；子任务保留，可取消后重新发送。"
                    if queue_status == "interrupted"
                    else "旧执行进程状态待确认；写锁与子任务保持原状。"
                )
                conn.execute(
                    """INSERT INTO wb_main_agent_message(
                           id, agent_id, role, content, metadata, created
                       ) VALUES(?,?,?,?,?,?)""",
                    (
                        "sample-msg-status-" + key, agent_id, "system", message,
                        json.dumps({"event": "sample_" + queue_status}, ensure_ascii=False), now,
                    ),
                )
                conn.execute(
                    """INSERT INTO wb_main_agent_task(
                           id, agent_id, turn_message_id, title, task_type, instruction,
                           scope, expected_output, permission, executor_kind, executor_id,
                           executor_name, model, reasoning_effort, status, result, error,
                           metadata, created, started, finished, updated
                       ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        "sample-task-" + key, agent_id, "", "离线样例 · 保留中的子任务",
                        "code_research", "核对服务重启后的保留状态。", "只读", "确认子任务未被级联取消",
                        "readonly", "cli", samples["diagnostic"]["id"],
                        samples["diagnostic"]["name"], "", "", "running", "", "", "{}",
                        now, now, "", now,
                    ),
                )

        add_main_agent(
            "diagnostic", "离线样例 · 告警与可恢复错误",
            status="waiting", run_status="completed", queue_status="completed",
            with_diagnostics=True,
        )
        add_main_agent(
            "interrupted", "离线样例 · 重启执行中断",
            status="running", run_status="blocked", queue_status="interrupted",
            last_error="服务重启导致任务中断，原进程已退出；子任务保留，等待人工处理。",
        )
        add_main_agent(
            "uncertain", "离线样例 · 重启状态待确认",
            status="running", run_status="uncertain", queue_status="uncertain",
            last_error="服务重启时无法确认原进程是否退出，状态未知；写锁与子任务保持原状。",
        )


if __name__ == "__main__":
    if sys.argv[1] == "--seed":
        seed(Path(sys.argv[2]))
    else:
        sys.stdin.buffer.read()
        case = sys.argv[1]
        if case == "main":
            print(json.dumps({
                "type": "assistant",
                "message": {"content": "离线样例：已收到继续指令，正在执行合成检查…"},
            }, ensure_ascii=False), flush=True)
            time.sleep(6)
            print(json.dumps({
                "type": "result",
                "result": "离线样例：继续执行完成。",
            }, ensure_ascii=False), flush=True)
            sys.exit(0)
        elif case == "diagnostic":
            print(
                "Codex is ignoring 1 unrecognized configuration setting. "
                "`computer_use.windows.always_allowed_app_ids` is ignored.",
                file=sys.stderr,
            )
            print(json.dumps({
                "type": "tool_result",
                "call_id": "sample-update-plan",
                "tool": "update_plan",
                "is_error": True,
                "content": "unsupported call: update_plan",
            }))
            print(json.dumps({"type": "result", "result": "离线样例 · 诊断后正常完成"}))
        elif case == "partial":
            print(json.dumps({"type": "assistant", "message": {"content": "已开始离线检查"}}))
            print(json.dumps({"type": "result", "subtype": "error_max_turns", "errors": ["样例执行中断"]}))
        else:
            print(json.dumps({"type": "assistant", "message": {"content": "已开始离线检查"}}))
            print(json.dumps({"type": "result", "result": "OK"}))
