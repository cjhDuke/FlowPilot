"""Seed isolated collaboration samples for scripts/dev.ps1 -CollabSamples."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import cli_agents
import kanban
import main_agents
import sqlite_runtime


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        shell=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"git {' '.join(args)} 失败")
    return result.stdout.strip()


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _insert_task(
    conn,
    *,
    task_id: str,
    agent_id: str,
    turn_message_id: str,
    title: str,
    instruction: str,
    workspace: Path,
    base_commit: str,
    result: str,
    commands: list[dict],
    file_changes: list[dict],
    checks: list[dict],
    executor: dict,
) -> None:
    timestamp = _timestamp()
    metadata = {
        "workspace_path": str(workspace),
        "base_commit": base_commit,
        "workspace_isolated": True,
        "exit_code": 0,
        "commands": commands,
        "file_changes": file_changes,
        "workspace_changed": bool(file_changes),
        "checks": checks,
    }
    conn.execute(
        """
        INSERT INTO wb_main_agent_task(
            id,agent_id,turn_message_id,title,task_type,instruction,scope,
            expected_output,permission,executor_kind,executor_id,executor_name,
            model,reasoning_effort,worktree_path,base_commit,status,result,error,
            metadata,created,started,finished,updated
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'done',?,'',?,?,?,?,?)
        """,
        (
            task_id,
            agent_id,
            turn_message_id,
            title,
            "implementation_general",
            instruction,
            "",
            "执行事实与可核对的工作区差异",
            "code",
            "cli",
            executor["id"],
            executor["name"],
            "",
            "",
            str(workspace),
            base_commit,
            result,
            json.dumps(metadata, ensure_ascii=False),
            timestamp,
            timestamp,
            timestamp,
            timestamp,
        ),
    )
    task = {
        "id": task_id,
        "agent_id": agent_id,
        "turn_message_id": turn_message_id,
        "title": title,
        "task_type": "implementation_general",
        "instruction": instruction,
        "permission": "code",
        "executor_kind": "cli",
        "executor_id": executor["id"],
        "executor_name": executor["name"],
        "worktree_path": str(workspace),
        "base_commit": base_commit,
        "status": "done",
        "result": result,
        "error": "",
        "metadata": metadata,
    }
    main_agents._record_subtask_status(conn, agent_id, task, "done")
    conn.execute(
        """
        INSERT OR IGNORE INTO wb_main_agent_event(
            id,agent_id,turn_message_id,task_id,actor,kind,title,detail,data,created
        ) VALUES(?,?,?,?,?,?,?,?,?,?)
        """,
        (
            f"subtask-result-{task_id}",
            agent_id,
            turn_message_id,
            task_id,
            "sub_agent",
            "text",
            "子任务结果",
            result,
            json.dumps(
                {
                    "event": "subtask_result",
                    "executor_kind": "cli",
                    "executor_id": executor["id"],
                    "facts": metadata,
                },
                ensure_ascii=False,
            ),
            timestamp,
        ),
    )


def seed(database: Path) -> None:
    database = database.resolve()
    if (
        database.parent != ROOT / "data" / "worktrees"
        or not re.fullmatch(r"collab-samples-[0-9a-f]{32}\.sqlite3", database.name)
    ):
        raise ValueError("需要独立的协作样例数据库。")

    database.parent.mkdir(parents=True, exist_ok=True)
    database.touch(exist_ok=False)
    workspace_root = database.with_suffix("")
    repo = workspace_root / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "FlowPilot Sample")
    _git(repo, "config", "user.email", "flowpilot-sample@example.test")
    (repo / "README.md").write_text("# 协作验收样例\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "sample: initial")
    base_commit = _git(repo, "rev-parse", "HEAD")

    parent_a = workspace_root / "parent-a"
    parent_b = workspace_root / "parent-b"
    _git(repo, "worktree", "add", "-q", "-b", "sample/collab-a", str(parent_a), "main")
    _git(repo, "worktree", "add", "-q", "-b", "sample/collab-b", str(parent_b), "main")

    child_no_change = workspace_root / "child-no-change"
    child_a = workspace_root / "child-write-a"
    child_b = workspace_root / "child-write-b"
    for path in (child_no_change, child_a, child_b):
        _git(repo, "worktree", "add", "-q", "--detach", str(path), base_commit)

    (child_a / "docs").mkdir(parents=True)
    (child_a / "docs" / "sample-a.txt").write_text("independent workspace A\n", encoding="utf-8")
    (child_b / "docs").mkdir(parents=True)
    (child_b / "docs" / "sample-b.txt").write_text("independent workspace B\n", encoding="utf-8")

    cli_agents.init_tables(str(database))
    with closing(
        sqlite_runtime.connect(str(database), operation="创建协作验收样例", row_factory=True)
    ) as conn, conn:
        kanban.init(conn)
        main_agents.init_tables(conn)
        kanban.save_board_settings(conn, str(repo), source="local")
        executor = cli_agents.add_custom_agent(
            conn,
            "Collab Sample CLI",
            sys.executable,
            [
                "-I",
                "-B",
                "-X",
                "utf8",
                str(ROOT / "scripts" / "cli_samples.py"),
                "success",
            ],
            input_mode="stdin",
            description="离线合成执行器，仅用于协作工作台开发样例。",
        )
        timestamp = _timestamp()
        conn.execute(
            """
            INSERT OR REPLACE INTO wb_main_agent_rule(
                kind,executor_id,display_name,base_executor_id,model,reasoning_effort,
                enabled,source,billing,strengths,limitations,responsibilities,
                main_mode,updated
            ) VALUES('cli',?,'协作样例离线 CLI','','','',1,'Sample','offline',
                     '离线合成事件','不访问外部模型','["实现","测试"]','code',?)
            """,
            (executor["id"], timestamp),
        )

        def add_main(
            *,
            key: str,
            title: str,
            detail: str,
            parent_worktree: Path,
            branch: str,
        ) -> str:
            requirement_id = f"sample-requirement-{key}"
            agent_id = f"sample-agent-{key}"
            conn.execute(
                """
                INSERT INTO requirement(
                    id,title,detail,status,priority,assignee,tags,project_repo,repo,
                    branch,worktree,position,created,updated
                ) VALUES(?,?,?,'doing','medium','',?,?,?,?,?,1000,?,?)
                """,
                (
                    requirement_id,
                    title,
                    detail,
                    json.dumps(["协作验收", "Synthetic"], ensure_ascii=False),
                    str(repo),
                    str(repo),
                    branch,
                    str(parent_worktree),
                    timestamp,
                    timestamp,
                ),
            )
            context = main_agents._context_packet(
                {
                    "title": title,
                    "detail": detail,
                    "acceptance": "核对执行器返回事实与独立工作区差异。",
                },
                repo,
                parent_worktree,
                branch,
                base_commit,
            )
            conn.execute(
                """
                INSERT INTO wb_main_agent(
                    id,requirement_id,requirement_title,repository_id,repo_root,branch,
                    worktree_path,base_commit,executor_kind,executor_id,executor_name,
                    model,reasoning_effort,execution_mode,status,context_json,
                    context_notes,last_error,queue_id,archived_at,harness_type,
                    external_session_id,external_turn_id,run_status,run_started,
                    run_finished,local_accepted_at,created,updated
                ) VALUES(?,?,?,'',?,?,?,?,'cli',?,?,'','','code','waiting',?,
                         '只记录观察到的执行事实，验证与整合由主 Agent 判断。',
                         '','','','cli_oneshot','','','completed','','','',?,?)
                """,
                (
                    agent_id,
                    requirement_id,
                    title,
                    str(repo),
                    branch,
                    str(parent_worktree),
                    base_commit,
                    executor["id"],
                    executor["name"],
                    json.dumps(context, ensure_ascii=False),
                    timestamp,
                    timestamp,
                ),
            )
            return agent_id

        agent_claim = add_main(
            key="claim",
            title="协作验收 · 仅返回声明但未修改文件",
            detail="核对子任务只返回文本时，界面是否仍展示未观察到文件变化。",
            parent_worktree=parent_a,
            branch="sample/collab-a",
        )
        agent_parallel = add_main(
            key="parallel",
            title="协作验收 · 独立工作区与真实差异",
            detail="核对两个可写子任务是否分别进入独立 Worktree，并展示命令与文件变化。",
            parent_worktree=parent_b,
            branch="sample/collab-b",
        )

        claim_turn = "sample-turn-claim"
        conn.execute(
            """
            INSERT INTO wb_main_agent_message(id,agent_id,role,content,metadata,created)
            VALUES(?,?,?,?,?,?)
            """,
            (
                claim_turn,
                agent_claim,
                "user",
                "整理样例说明，完成后告诉我结果。",
                "{}",
                timestamp,
            ),
        )
        conn.execute(
            """
            INSERT INTO wb_main_agent_message(id,agent_id,role,content,metadata,created)
            VALUES(?,?,?,?,?,?)
            """,
            (
                "sample-reply-claim",
                agent_claim,
                "assistant",
                "子任务执行器已返回声明；是否真的修改并验证，请以执行事实为准。",
                json.dumps({"delegated_task_ids": ["sample-no-change"]}, ensure_ascii=False),
                timestamp,
            ),
        )
        _insert_task(
            conn,
            task_id="sample-no-change",
            agent_id=agent_claim,
            turn_message_id=claim_turn,
            title="只返回声明，不产生文件变化",
            instruction="整理样例说明并确认已完成全部验证，直接返回结论。",
            workspace=child_no_change,
            base_commit=base_commit,
            result="我已修改文件并运行全部测试，验证通过。",
            commands=[],
            file_changes=[],
            checks=[],
            executor=executor,
        )

        parallel_turn = "sample-turn-parallel"
        conn.execute(
            """
            INSERT INTO wb_main_agent_message(id,agent_id,role,content,metadata,created)
            VALUES(?,?,?,?,?,?)
            """,
            (
                parallel_turn,
                agent_parallel,
                "user",
                "分别新增两份说明文档并运行检查，完成后给出可整合的差异。",
                "{}",
                timestamp,
            ),
        )
        conn.execute(
            """
            INSERT INTO wb_main_agent_message(id,agent_id,role,content,metadata,created)
            VALUES(?,?,?,?,?,?)
            """,
            (
                "sample-reply-parallel",
                agent_parallel,
                "assistant",
                "两个子任务已在独立工作区返回，等待主 Agent 核对差异后整合。",
                json.dumps(
                    {
                        "delegated_task_ids": [
                            "sample-write-a",
                            "sample-write-b",
                        ]
                    },
                    ensure_ascii=False,
                ),
                timestamp,
            ),
        )
        _insert_task(
            conn,
            task_id="sample-write-a",
            agent_id=agent_parallel,
            turn_message_id=parallel_turn,
            title="独立工作区 A：新增说明文档",
            instruction="在独立工作区新增 docs/sample-a.txt 并运行 pytest -q。",
            workspace=child_a,
            base_commit=base_commit,
            result="已在独立工作区新增 docs/sample-a.txt。",
            commands=[
                {"command": "pytest -q", "exit_code": 0},
                {"command": "git diff --check", "exit_code": 0},
            ],
            file_changes=[{"path": "docs/sample-a.txt", "status": "A"}],
            checks=[
                {"command": "pytest -q", "exit_code": 0},
                {"command": "git diff --check", "exit_code": 0},
            ],
            executor=executor,
        )
        _insert_task(
            conn,
            task_id="sample-write-b",
            agent_id=agent_parallel,
            turn_message_id=parallel_turn,
            title="独立工作区 B：新增第二份说明",
            instruction="在独立工作区新增 docs/sample-b.txt 并运行 compileall。",
            workspace=child_b,
            base_commit=base_commit,
            result="已在独立工作区新增 docs/sample-b.txt。",
            commands=[{"command": "python -m compileall -q .", "exit_code": 0}],
            file_changes=[{"path": "docs/sample-b.txt", "status": "A"}],
            checks=[{"command": "python -m compileall -q .", "exit_code": 0}],
            executor=executor,
        )


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--seed":
        raise SystemExit("用法: collab_samples.py --seed <isolated-database>")
    seed(Path(sys.argv[2]))
