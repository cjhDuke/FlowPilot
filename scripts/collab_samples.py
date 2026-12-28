"""Dev-only synthetic main-agent conversations for scripts/dev.ps1 -CollabSamples."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]

SPECS = (
    {
        "key": "merge",
        "title": "待合并：状态筛选与左侧会话栏",
        "status": "done",
        "requirement_status": "ready",
        "pr_state": "open",
        "tasks": (("筛选复选框", "done"), ("左侧会话入口", "done"), ("返回视图回归", "done")),
    },
    {
        "key": "wait",
        "title": "待办：复核协作工作台筛选交互",
        "status": "waiting",
        "requirement_status": "doing",
        "pr_state": "",
        "tasks": (("核对状态勾选", "done"), ("补充空态提示", "done")),
    },
    {
        "key": "failed",
        "title": "失败：旧布局清理后的回归检查",
        "status": "failed",
        "requirement_status": "doing",
        "pr_state": "",
        "tasks": (("检查旧布局残留", "failed"), ("复核返回视图", "done")),
    },
    {
        "key": "blocked",
        "title": "冲突：协作工作台布局修订",
        "status": "blocked",
        "requirement_status": "doing",
        "pr_state": "",
        "tasks": (("整理旧样式清单", "done"),),
    },
    {
        "key": "done",
        "title": "已完成：协作工作台验收样例",
        "status": "done",
        "requirement_status": "done",
        "pr_state": "merged",
        "tasks": (("合成样例数据", "done"), ("手动验收说明", "done")),
    },
    {
        "key": "idle",
        "title": "空闲：已取消的布局试验",
        "status": "cancelled",
        "requirement_status": "backlog",
        "pr_state": "",
        "tasks": (),
    },
)


def _timestamp(minutes: float = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="milliseconds")


def _seed_samples(conn, executor_id: str, executor_name: str, sample_root: Path) -> None:
    import main_agents

    for index, spec in enumerate(SPECS):
        key = spec["key"]
        agent_id = f"collab-sample-{key}"
        requirement_id = f"collab-requirement-{key}"
        branch = f"sample/collab-{key}"
        worktree = sample_root / f"worktree-{key}"
        worktree.mkdir(parents=True, exist_ok=True)
        created = _timestamp(-index * 3)
        updated = _timestamp(-index)
        context = {
            "requirement": {
                "id": requirement_id,
                "title": spec["title"],
                "status": spec["requirement_status"],
                "pr_state": spec["pr_state"],
            },
            "workspace": {
                "repo_root": str(sample_root),
                "worktree_path": str(worktree),
                "branch": branch,
                "base_commit": "",
                "exists": True,
                "exists_for_path": str(worktree),
                "exists_for_branch": branch,
                "status": "ready",
                "checked_at": updated,
                "write_scope": "仅限合成样例目录；不访问真实项目文件。",
            },
            "coordination": {
                "repo_root": str(sample_root),
                "branch": branch,
                "worktree_path": str(worktree),
            },
        }
        conn.execute(
            """
            INSERT INTO requirement(
                id, title, detail, status, priority, assignee, tags, source,
                repo, branch, worktree, pr_state, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                requirement_id,
                spec["title"],
                "仅用于开发/测试的协作工作台合成验收样例。",
                spec["requirement_status"],
                "medium",
                "本地验收样例",
                "[]",
                "local",
                str(sample_root),
                branch,
                str(worktree),
                spec["pr_state"],
                created,
                updated,
            ),
        )
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repository_id, repo_root,
                branch, worktree_path, base_commit, executor_kind, executor_id,
                executor_name, model, reasoning_effort, execution_mode, status,
                context_json, context_notes, last_error, queue_id, archived_at,
                harness_type, external_session_id, external_turn_id, run_status,
                run_started, run_finished, local_accepted_at, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                agent_id,
                requirement_id,
                spec["title"],
                "collab-sample-repo",
                str(sample_root),
                branch,
                str(worktree),
                "",
                "cli",
                executor_id,
                executor_name,
                "合成验收模型",
                "high",
                "readonly",
                spec["status"],
                json.dumps(context, ensure_ascii=False),
                "",
                "合成失败样例：用于验收失败状态筛选。" if spec["status"] == "failed" else "",
                "",
                "",
                "",
                "",
                "",
                "idle",
                "",
                "",
                "",
                created,
                updated,
            ),
        )
        for role, content in (
            ("user", f"请演示「{spec['title']}」的协作工作台状态。"),
            ("assistant", f"这是合成对话「{spec['title']}」，仅用于验收界面与筛选，不会执行外部操作。"),
        ):
            conn.execute(
                """
                INSERT INTO wb_main_agent_message(id, agent_id, role, content, metadata, created)
                VALUES(?,?,?,?,?,?)
                """,
                (
                    f"{agent_id}-msg-{role}",
                    agent_id,
                    role,
                    content,
                    "{}",
                    updated,
                ),
            )
        for task_index, (task_title, task_status) in enumerate(spec["tasks"], start=1):
            task_id = f"{agent_id}-task-{task_index}"
            finished = _timestamp(-index) if task_status in ("done", "failed") else ""
            conn.execute(
                """
                INSERT INTO wb_main_agent_task(
                    id, agent_id, turn_message_id, title, task_type, instruction,
                    scope, expected_output, permission, executor_kind, executor_id,
                    executor_name, model, reasoning_effort, status, result, error,
                    metadata, created, started, finished, updated
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    task_id,
                    agent_id,
                    f"{agent_id}-msg-user",
                    task_title,
                    "code_research",
                    f"合成子任务：{task_title}",
                    "合成样例范围",
                    "合成子任务结果",
                    "readonly",
                    "cli",
                    executor_id,
                    executor_name,
                    "合成验收模型",
                    "high",
                    task_status,
                    "合成子任务已完成。" if task_status == "done" else "",
                    "合成子任务失败样例。" if task_status == "failed" else "",
                    "{}",
                    created,
                    updated,
                    finished,
                    updated,
                ),
            )


def seed(path: Path) -> None:
    database = path.resolve()
    if database.parent != ROOT / "data" / "worktrees" or not database.name.startswith("collab-samples-"):
        raise ValueError("需要独立的协作工作台试跑数据库。")
    database.parent.mkdir(parents=True, exist_ok=True)
    database.touch(exist_ok=False)
    sample_root = database.with_suffix("")
    sample_root.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(ROOT / "backend"))

    import cli_agents
    import main_agents
    import sqlite_runtime
    from fastapi.testclient import TestClient
    from main import create_app

    cli_agents.init_tables(str(database))
    with TestClient(create_app(database, start_auto_sync=False)):
        with closing(
            sqlite_runtime.connect(database, operation="写入协作工作台开发样例", row_factory=True)
        ) as conn, conn:
            main_agents.init_tables(conn)
            executor = cli_agents.add_custom_agent(
                conn,
                "协作样例 · 离线 CLI",
                sys.executable,
                ["-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "reply"],
                input_mode="stdin",
                description="仅返回合成事件，不访问模型和项目文件。",
            )
            conn.execute(
                """INSERT OR IGNORE INTO wb_main_agent_rule(kind,executor_id,main_mode,updated)
                   VALUES('cli',?,'readonly',?)""",
                (executor["id"], main_agents.now()),
            )
            _seed_samples(conn, executor["id"], "协作样例 · 离线 CLI", sample_root)


if __name__ == "__main__":
    if sys.argv[1] == "--seed":
        seed(Path(sys.argv[2]))
    else:
        sys.stdin.buffer.read()
        print(json.dumps({
            "type": "assistant",
            "message": {"content": "这是协作工作台合成样例的离线回复，不访问模型和项目文件。"},
        }, ensure_ascii=False))
        print(json.dumps({"type": "result", "result": "合成样例已完成。"}, ensure_ascii=False))
