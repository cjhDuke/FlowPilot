"""Seed isolated synthetic data for UI motion and collaboration acceptance."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

SAMPLE_PREFIX = "ui-sample-"
AGENT_IDS = [f"{SAMPLE_PREFIX}agent-{index}" for index in range(1, 5)]
REQUIREMENT_IDS = [f"{SAMPLE_PREFIX}req-{index}" for index in range(1, 6)]
CONFLICT_ID = f"{SAMPLE_PREFIX}conflict-1"


def now_text(offset_minutes: int = 0) -> str:
    moment = datetime.now(timezone.utc) + timedelta(minutes=offset_minutes)
    return moment.isoformat(timespec="seconds")


def run_git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


def ensure_sample_repo(repo: Path, worktree: Path) -> str:
    if not (repo / ".git").is_dir():
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "init", "-q", "-b", "main", str(repo)],
            check=True,
            shell=False,
        )
        run_git(repo, "config", "user.name", "FlowPilot 合成样例")
        run_git(repo, "config", "user.email", "ui-samples@flowpilot.local")

        def commit(files: dict[str, str], message: str) -> None:
            for name, content in files.items():
                target = repo / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            run_git(repo, "add", *files)
            run_git(repo, "commit", "-q", "-m", message)

        commit(
            {"README.md": "# FlowPilot UI 动效验收样例\n\n仅用于验证协作工作台与交互动效。\n"},
            "初始化合成样例仓库",
        )
        commit(
            {"frontend/app.js": "export const sampleApp = 'ui-motion-sample'\n"},
            "添加合成前端入口",
        )
        run_git(repo, "checkout", "-q", "-b", "feat/collab-loading")
        commit(
            {"frontend/panel.js": "export const panel = 'collab-loading'\n"},
            "添加协作工作台加载样例",
        )
        run_git(repo, "checkout", "-q", "main")
        run_git(repo, "checkout", "-q", "-b", "fix/kanban-modal-motion")
        commit(
            {"frontend/kanban.js": "export const modal = 'settled'\n"},
            "添加看板弹窗动效样例",
        )
        run_git(repo, "checkout", "-q", "main")

    if not worktree.exists():
        worktree.parent.mkdir(parents=True, exist_ok=True)
        try:
            run_git(repo, "worktree", "add", "-q", str(worktree), "feat/collab-loading")
        except subprocess.CalledProcessError:
            worktree.mkdir(parents=True, exist_ok=True)

    return run_git(repo, "rev-parse", "HEAD")


def ensure_workspace(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def seed(path: Path) -> None:
    database = path.resolve()
    if database.parent != (ROOT / "data" / "worktrees").resolve():
        raise ValueError("仅允许使用 data/worktrees 下的独立验收数据库。")
    database.parent.mkdir(parents=True, exist_ok=True)
    database.touch(exist_ok=True)

    sample_root = ROOT / "data" / "ui-motion-samples"
    repo = sample_root / "repo"
    worktree = sample_root / "worktrees" / "collab-loading"
    head = ensure_sample_repo(repo, worktree)
    repo_text = str(repo)

    import conflict_agent
    import kanban
    import main_agents
    import sqlite_runtime

    sample_worktrees = {
        AGENT_IDS[0]: ensure_workspace(sample_root / "agents" / "agent-1"),
        AGENT_IDS[1]: ensure_workspace(sample_root / "agents" / "agent-2"),
        AGENT_IDS[2]: ensure_workspace(sample_root / "agents" / "agent-3"),
        AGENT_IDS[3]: ensure_workspace(sample_root / "agents" / "agent-4"),
    }

    with closing(
        sqlite_runtime.connect(
            str(database),
            operation="准备 UI 动效合成验收样例",
            row_factory=True,
        )
    ) as conn, conn:
        kanban.init(conn)
        main_agents.init_tables(conn)
        conflict_agent._init(conn)

        kanban.save_board_settings(conn, repo_text, "local", "upstream", "")
        conn.execute(
            "INSERT OR REPLACE INTO requirement_project"
            "(repo,source,github_remote,github_repo,updated) VALUES(?,?,?,?,?)",
            (repo_text, "local", "upstream", "", now_text()),
        )

        cards = [
            (
                REQUIREMENT_IDS[0],
                "合成样例 · 待领取：验证领取弹窗展开",
                "点击领取后观察弹窗展开全程，应在末尾平稳落位。",
                "backlog",
                "high",
                "",
                json.dumps(["样例", "动效"], ensure_ascii=False),
                "",
                "",
                10,
            ),
            (
                REQUIREMENT_IDS[1],
                "合成样例 · 待领取：验证看板点击流畅",
                "打开需求看板并切换新建弹窗，确认点击反馈轻快。",
                "backlog",
                "medium",
                "",
                json.dumps(["样例", "看板"], ensure_ascii=False),
                "",
                "",
                20,
            ),
            (
                REQUIREMENT_IDS[2],
                "合成样例 · 协作工作台加载与缓存",
                "进入协作工作台应立即看到加载提示，再次进入复用缓存。",
                "doing",
                "high",
                "合成 Agent",
                json.dumps(["样例", "协作"], ensure_ascii=False),
                "feat/collab-loading",
                worktree,
                10,
            ),
            (
                REQUIREMENT_IDS[3],
                "合成样例 · 弹窗末尾无抖动",
                "新建/领取弹窗在展开最后阶段保持单调收敛。",
                "ready",
                "medium",
                "合成 Agent",
                json.dumps(["样例", "动效"], ensure_ascii=False),
                "fix/kanban-modal-motion",
                "",
                20,
            ),
            (
                REQUIREMENT_IDS[4],
                "合成样例 · 导航点击无回弹",
                "切换 Git 树与需求看板时导航反馈即时、无拖影。",
                "done",
                "low",
                "合成 Agent",
                json.dumps(["样例", "导航"], ensure_ascii=False),
                "",
                "",
                30,
            ),
        ]
        for index, card in enumerate(cards):
            (
                item_id,
                title,
                detail,
                status,
                priority,
                assignee,
                tags,
                branch,
                card_worktree,
                position,
            ) = card
            conn.execute(
                """INSERT OR REPLACE INTO requirement(
                    id,title,detail,status,priority,assignee,tags,plan_group,plan_key,
                    stage,depends_on,project_repo,repo,branch,worktree,source,
                    position,created,updated,deleted_at,trash_cleared_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    item_id,
                    title,
                    detail,
                    status,
                    priority,
                    assignee,
                    tags,
                    "",
                    "",
                    1,
                    "[]",
                    repo_text,
                    repo_text,
                    branch,
                    str(card_worktree) if card_worktree else "",
                    "local",
                    position,
                    now_text(-60 + index),
                    now_text(-10 + index),
                    "",
                    "",
                ),
            )

        agents = [
            (AGENT_IDS[0], REQUIREMENT_IDS[2], "合成样例 · 协作工作台布局优化", "running", "running"),
            (AGENT_IDS[1], REQUIREMENT_IDS[3], "合成样例 · 弹窗收敛曲线验证", "waiting", "idle"),
            (AGENT_IDS[2], REQUIREMENT_IDS[4], "合成样例 · 导航反馈轻量化", "done", "idle"),
            (AGENT_IDS[3], REQUIREMENT_IDS[0], "合成样例 · 异步任务恢复", "waiting", "idle"),
        ]
        for index, (agent_id, requirement_id, title, status, run_status) in enumerate(agents):
            context = {
                "requirement": {"id": requirement_id, "title": title},
                "workspace": {
                    "repo_root": repo_text,
                    "worktree_path": sample_worktrees[agent_id],
                },
            }
            conn.execute(
                """INSERT OR REPLACE INTO wb_main_agent(
                    id,requirement_id,requirement_title,repository_id,repo_root,branch,
                    worktree_path,base_commit,executor_kind,executor_id,executor_name,
                    model,reasoning_effort,execution_mode,status,context_json,
                    context_notes,last_error,queue_id,archived_at,harness_type,
                    external_session_id,external_turn_id,run_status,run_started,
                    run_finished,local_accepted_at,created,updated
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    agent_id,
                    requirement_id,
                    title,
                    "",
                    repo_text,
                    "feat/collab-loading" if index % 2 == 0 else "fix/kanban-modal-motion",
                    sample_worktrees[agent_id],
                    head,
                    "cli",
                    "ui-sample-cli",
                    "合成 CLI 执行器",
                    "synthetic-model",
                    "high",
                    "code",
                    status,
                    json.dumps(context, ensure_ascii=False),
                    "这是仅用于界面验收的合成会话，不会调用外部模型。",
                    "合成失败样例：用于验证失败状态的展示。" if status == "failed" else "",
                    "",
                    "",
                    "cli_oneshot",
                    "",
                    "",
                    run_status,
                    now_text(-50 + index) if run_status == "running" else "",
                    "",
                    "",
                    now_text(-55 + index),
                    now_text(-5 + index),
                ),
            )

        task_specs = [
            [
                ("analyze", "梳理协作数据加载链路", "implementation_general", "done"),
                ("list-tasks", "按需返回任务摘要并消除 N+1", "implementation_general", "running"),
                ("verify-loading", "验证加载提示与缓存复用", "testing_acceptance", "queued"),
            ],
            [
                ("inspect-modal", "检查弹窗收尾帧", "frontend_visual", "done"),
                ("settle-frames", "改为单调收敛曲线", "frontend_visual", "running"),
                ("review-motion", "独立复核动效参数", "independent_review", "queued"),
            ],
            [
                ("audit-nav", "盘点导航按压与 hover 过渡", "implementation_general", "done"),
                ("trim-press", "缩短按压回弹并排除 Glisse 控件", "frontend_visual", "done"),
                ("verify-nav", "验证看板与 Git 树切页流畅", "testing_acceptance", "done"),
            ],
            [
                ("recover-queue", "复现排队任务恢复问题", "implementation_general", "failed"),
                ("retry-preview", "重试合成任务恢复验证", "testing_acceptance", "queued"),
            ],
        ]
        for agent_index, agent_id in enumerate(AGENT_IDS):
            conn.execute("DELETE FROM wb_main_agent_task WHERE agent_id=?", (agent_id,))
            for task_index, (suffix, title, task_type, status) in enumerate(task_specs[agent_index]):
                task_id = f"{SAMPLE_PREFIX}task-{agent_index + 1}-{suffix}"
                created = now_text(-40 + agent_index * 5 + task_index)
                conn.execute(
                    """INSERT INTO wb_main_agent_task(
                        id,agent_id,turn_message_id,title,task_type,instruction,
                        scope,expected_output,permission,executor_kind,executor_id,
                        executor_name,model,reasoning_effort,status,result,error,
                        metadata,created,started,finished,updated
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        task_id,
                        agent_id,
                        "",
                        title,
                        task_type,
                        f"合成样例任务：{title}",
                        "仅用于界面验收",
                        "可观察的界面变化",
                        "code",
                        "cli",
                        "ui-sample-cli",
                        "合成 CLI 执行器",
                        "synthetic-model",
                        "high",
                        status,
                        "已完成合成验证，界面显示正常。" if status == "done" else "",
                        "合成失败：用于展示错误状态。" if status == "failed" else "",
                        "{}",
                        created,
                        created if status in ("running", "done", "failed") else "",
                        created if status in ("done", "failed") else "",
                        created,
                    ),
                )

        conn.execute("DELETE FROM wb_conflict_session WHERE id=?", (CONFLICT_ID,))
        conn.execute(
            """INSERT INTO wb_conflict_session(
                id,requirement_id,kanban_requirement_id,source_kind,requirement_title,
                repo_root,worktree_path,branch,base_branch,pr_number,pr_state,
                status,last_output,created,updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                CONFLICT_ID,
                REQUIREMENT_IDS[2],
                REQUIREMENT_IDS[2],
                "requirement",
                "合成样例 · 冲突合并展示",
                repo_text,
                sample_worktrees[AGENT_IDS[0]],
                "feat/collab-loading",
                "main",
                None,
                "",
                "blocked",
                "合成冲突样例：仅用于验证协作工作台的冲突节点。",
                now_text(-30),
                now_text(-3),
            ),
        )

    print(f"UI_MOTION_SAMPLE_DB={database}")
    print(f"UI_MOTION_SAMPLE_REPO={repo_text}")
    print("已写入 5 条合成需求、4 个主 Agent、11 个子任务和 1 个冲突会话。")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--seed":
        seed(Path(sys.argv[2]))
    else:
        raise SystemExit("用法：python scripts/ui_motion_samples.py --seed <独立数据库.sqlite3>")
