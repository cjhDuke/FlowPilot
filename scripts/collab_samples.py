"""Dev-only synthetic main-agent conversations for scripts/dev.ps1 -CollabSamples."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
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
    import main_agents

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


def _seed_worktree_facts(conn, sample_root: Path, executor: dict) -> None:
    import main_agents
    import kanban

    repo = sample_root / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "FlowPilot Sample")
    _git(repo, "config", "user.email", "flowpilot-sample@example.test")
    (repo / "README.md").write_text("# 协作验收样例\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "sample: initial")
    base_commit = _git(repo, "rev-parse", "HEAD")

    parent_a = sample_root / "parent-a"
    parent_b = sample_root / "parent-b"
    _git(repo, "worktree", "add", "-q", "-b", "sample/collab-a", str(parent_a), "main")
    _git(repo, "worktree", "add", "-q", "-b", "sample/collab-b", str(parent_b), "main")

    child_no_change = sample_root / "child-no-change"
    child_a = sample_root / "child-write-a"
    child_b = sample_root / "child-write-b"
    for path in (child_no_change, child_a, child_b):
        _git(repo, "worktree", "add", "-q", "--detach", str(path), base_commit)

    (child_a / "docs").mkdir(parents=True)
    (child_a / "docs" / "sample-a.txt").write_text("independent workspace A\n", encoding="utf-8")
    (child_b / "docs").mkdir(parents=True)
    (child_b / "docs" / "sample-b.txt").write_text("independent workspace B\n", encoding="utf-8")

    kanban.save_board_settings(conn, str(repo), source="local")
    timestamp = _timestamp()

    def add_main(*, key: str, title: str, detail: str, parent_worktree: Path, branch: str) -> str:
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
        "INSERT INTO wb_main_agent_message(id,agent_id,role,content,metadata,created) VALUES(?,?,?,?,?,?)",
        (claim_turn, agent_claim, "user", "整理样例说明，完成后告诉我结果。", "{}", timestamp),
    )
    conn.execute(
        "INSERT INTO wb_main_agent_message(id,agent_id,role,content,metadata,created) VALUES(?,?,?,?,?,?)",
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
        "INSERT INTO wb_main_agent_message(id,agent_id,role,content,metadata,created) VALUES(?,?,?,?,?,?)",
        (parallel_turn, agent_parallel, "user", "分别新增两份说明文档并运行检查，完成后给出可整合的差异。", "{}", timestamp),
    )
    conn.execute(
        "INSERT INTO wb_main_agent_message(id,agent_id,role,content,metadata,created) VALUES(?,?,?,?,?,?)",
        (
            "sample-reply-parallel",
            agent_parallel,
            "assistant",
            "两个子任务已在独立工作区返回，等待主 Agent 核对差异后整合。",
            json.dumps({"delegated_task_ids": ["sample-write-a", "sample-write-b"]}, ensure_ascii=False),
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
            _seed_worktree_facts(conn, sample_root, executor)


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
