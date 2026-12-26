import threading
from time import monotonic, sleep

from fastapi.testclient import TestClient

import main_agents
import scheduler as scheduler_module
from test_main_agents import (
    BASE,
    WORKBENCH,
    insert_claimed_requirement,
    repo_with_worktree,
    service,
)


def insert_session(client, agent_id, repo_root, worktree_path, branch):
    with client.app.state.connect() as conn:
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repo_root, branch, worktree_path,
                base_commit, executor_kind, executor_id, execution_mode, status,
                context_json, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                agent_id,
                "req-" + agent_id,
                "发送并发测试",
                str(repo_root),
                branch,
                str(worktree_path),
                "base",
                "cli",
                "codex",
                "code",
                "waiting",
                "{}",
                "2026-12-24T00:00:00+00:00",
                "2026-12-24T00:00:00+00:00",
            ),
        )
        conn.commit()


def wait_for_terminal(client, path):
    deadline = monotonic() + 8
    detail = None
    while monotonic() < deadline:
        detail = client.get(path).json()
        if detail["status"] in ("error", "waiting"):
            return detail
        sleep(0.02)
    raise AssertionError(detail)


def allow_selection(monkeypatch, executor="codex"):
    monkeypatch.setattr(
        main_agents,
        "_validate_selection",
        lambda *args, **kwargs: ("cli", executor, "", "low", "code", ""),
    )


def test_send_accepts_before_git_validation_and_keeps_failed_message(tmp_path, monkeypatch):
    monkeypatch.setattr(main_agents.desktop_notify, "notify_main_agent_finished", lambda *args, **kwargs: None)
    allow_selection(monkeypatch)
    client, _ = service(tmp_path)
    root, worktree, _ = repo_with_worktree(tmp_path)
    insert_session(client, "git-invalid", root, worktree, "wrong-branch")
    path = f"{WORKBENCH}/main-agents/git-invalid"
    content = "校验失败后仍应保留的消息"

    response = client.post(path + "/messages", json={"content": content})

    assert response.status_code == 202, response.text
    assert response.json()["message_id"]
    detail = wait_for_terminal(client, path)
    assert detail["status"] == "error"
    assert any(item["role"] == "user" and item["content"] == content for item in detail["messages"])
    errors = [
        item["content"]
        for item in detail["messages"]
        if item["role"] == "system" and item.get("metadata", {}).get("event") == "run_error"
    ]
    assert errors
    assert "工作区校验失败" in errors[-1]
    assert "Worktree 当前分支" in errors[-1]


def test_blocked_session_enqueue_does_not_block_another_session(tmp_path, monkeypatch):
    monkeypatch.setattr(main_agents.desktop_notify, "notify_main_agent_finished", lambda *args, **kwargs: None)
    allow_selection(monkeypatch)
    client, _ = service(tmp_path)
    missing_one = tmp_path / "missing-one"
    missing_two = tmp_path / "missing-two"
    insert_session(client, "first-session", missing_one, missing_one, "main")
    insert_session(client, "second-session", missing_two, missing_two, "main")

    started = threading.Event()
    release = threading.Event()
    enqueue_queue_id = {}
    original_enqueue = scheduler_module.WorkbenchScheduler.enqueue

    def blocking_enqueue(self, *args, **kwargs):
        if kwargs.get("item_id") == "first-session":
            enqueue_queue_id["value"] = kwargs.get("queue_id")
            with client.app.state.connect() as conn:
                stored = conn.execute(
                    "SELECT queue_id FROM wb_main_agent WHERE id='first-session'"
                ).fetchone()["queue_id"]
            assert stored == kwargs.get("queue_id")
            assert stored
            started.set()
            if not release.wait(2):
                raise AssertionError("测试未释放第一会话的入队操作")
        return original_enqueue(self, *args, **kwargs)

    monkeypatch.setattr(scheduler_module.WorkbenchScheduler, "enqueue", blocking_enqueue)
    second_client = TestClient(client.app, base_url=BASE)
    second_client.headers.update(
        {
            "Origin": BASE,
            "X-Workbench-Token": client.headers["X-Workbench-Token"],
        }
    )
    first_result = {}

    def send_first():
        first_result["response"] = client.post(
            f"{WORKBENCH}/main-agents/first-session/messages",
            json={"content": "第一会话消息"},
        )

    worker = threading.Thread(target=send_first)
    worker.start()
    assert started.wait(5)
    try:
        with client.app.state.connect() as conn:
            saved = conn.execute(
                "SELECT COUNT(*) FROM wb_main_agent_followup WHERE agent_id='first-session'"
            ).fetchone()[0]
            queued = conn.execute(
                "SELECT status, queue_id FROM wb_main_agent WHERE id='first-session'"
            ).fetchone()
        assert saved == 1
        assert queued["status"] == "queued"
        assert queued["queue_id"] == enqueue_queue_id["value"]

        started_at = monotonic()
        second_response = second_client.post(
            f"{WORKBENCH}/main-agents/second-session/messages",
            json={"content": "第二会话消息"},
        )
        elapsed = monotonic() - started_at

        assert second_response.status_code == 202, second_response.text
        assert elapsed < 1
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive()
    assert first_result["response"].status_code == 202, first_result["response"].text

    assert wait_for_terminal(client, f"{WORKBENCH}/main-agents/first-session")["status"] == "error"
    assert wait_for_terminal(client, f"{WORKBENCH}/main-agents/second-session")["status"] == "error"


def test_unavailable_executor_fails_during_execution_and_keeps_message(tmp_path, monkeypatch):
    monkeypatch.setattr(main_agents.desktop_notify, "notify_main_agent_finished", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        main_agents,
        "executor_catalog",
        lambda *args, **kwargs: {
            "api": [],
            "cli": [{
                "kind": "cli",
                "id": "codex",
                "name": "Codex",
                "available": False,
                "as_main": True,
                "reason": "执行器当前不可用",
            }],
        },
    )
    client, _ = service(tmp_path)
    root, worktree, _ = repo_with_worktree(tmp_path)
    insert_session(client, "disabled-executor", root, worktree, "main")
    with client.app.state.connect() as conn:
        conn.execute(
            """
            INSERT INTO wb_main_agent_rule(
                kind, executor_id, display_name, enabled, main_mode, updated
            ) VALUES('cli', 'codex', 'Codex', 1, 'code', '')
            """
        )
        conn.commit()
    path = f"{WORKBENCH}/main-agents/disabled-executor"
    content = "执行器不可用时仍保留的消息"

    response = client.post(path + "/messages", json={"content": content})

    assert response.status_code == 202, response.text
    detail = wait_for_terminal(client, path)
    assert detail["status"] == "error"
    assert any(
        item["role"] == "user" and item["content"] == content
        for item in detail["messages"]
    )
    errors = [
        item["content"]
        for item in detail["messages"]
        if item["role"] == "system"
        and item.get("metadata", {}).get("event") == "run_error"
    ]
    assert errors
    assert "执行器校验失败" in errors[-1]
    assert "执行器当前不可用" in errors[-1]


def test_unconfigured_executor_fails_during_execution_and_keeps_message(tmp_path, monkeypatch):
    monkeypatch.setattr(main_agents.desktop_notify, "notify_main_agent_finished", lambda *args, **kwargs: None)
    client, _ = service(tmp_path)
    root, worktree, _ = repo_with_worktree(tmp_path)
    insert_session(client, "missing-rule", root, worktree, "main")
    path = f"{WORKBENCH}/main-agents/missing-rule"
    content = "执行器规则缺失时仍应保留的消息"

    response = client.post(path + "/messages", json={"content": content})

    assert response.status_code == 202, response.text
    detail = wait_for_terminal(client, path)
    assert detail["status"] == "error"
    assert any(
        item["role"] == "user" and item["content"] == content
        for item in detail["messages"]
    )
    errors = [
        item["content"]
        for item in detail["messages"]
        if item["role"] == "system"
        and item.get("metadata", {}).get("event") == "run_error"
    ]
    assert errors
    assert "执行器校验失败" in errors[-1]


def configure_codex_agent(client, monkeypatch, root, worktree, branch):
    requirement_id = insert_claimed_requirement(client, root, worktree, branch)
    agent = client.post(
        f"{WORKBENCH}/main-agents/from-requirement/{requirement_id}",
    ).json()
    selected = client.put(
        f"{WORKBENCH}/main-agents/{agent['id']}/executor",
        json={"kind": "cli", "executor_id": "codex"},
    )
    assert selected.status_code == 200, selected.text
    monkeypatch.setattr(
        main_agents.codex_main_agent,
        "run_turn",
        lambda **kwargs: {
            "reply": "已按补充要求继续改动。",
            "external_session_id": "resume-session",
            "external_turn_id": "resume-turn",
        },
    )
    return requirement_id, agent["id"], f"{WORKBENCH}/main-agents/{agent['id']}"


def test_continue_after_pr_returns_requirement_to_doing_and_allows_commit_pr(tmp_path, monkeypatch):
    monkeypatch.setattr(main_agents.desktop_notify, "notify_main_agent_finished", lambda *args, **kwargs: None)
    allow_selection(monkeypatch)
    client, _ = service(tmp_path)
    root, worktree, branch = repo_with_worktree(tmp_path)
    requirement_id, _, path = configure_codex_agent(client, monkeypatch, root, worktree, branch)
    pr_fields = {
        "pr_number": 12,
        "pr_url": "https://github.test/pull/12",
        "pr_title": "首次 PR",
        "pr_body": "首次 PR 说明",
        "pr_base": "main",
        "pr_head": branch,
        "pr_state": "open",
    }

    submitted = client.post(path + "/accept", json={**pr_fields, "create_pr": False})
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["requirement"]["status"] == "ready"
    assert submitted.json()["agent"]["status"] == "done"
    assert submitted.json()["agent"]["local_accepted_at"]

    sent = client.post(path + "/messages", json={"content": "PR 之后继续改一点"})
    assert sent.status_code == 202, sent.text

    with client.app.state.connect() as conn:
        requirement = dict(conn.execute(
            "SELECT status, pr_number, pr_url, pr_state FROM requirement WHERE id=?",
            (requirement_id,),
        ).fetchone())
    assert requirement["status"] == "doing"
    assert requirement["pr_number"] == 12
    assert requirement["pr_url"] == pr_fields["pr_url"]
    assert requirement["pr_state"] == "open"

    detail = wait_for_terminal(client, path)
    assert detail["status"] == "waiting"
    assert detail["requirement_status"] == "doing"
    assert detail["local_accepted_at"] == ""
    assert detail["can_cleanup"] is False

    (worktree / "resume.txt").write_text("PR 之后继续开发\n", encoding="utf-8")
    committed = client.post(path + "/commit", json={"title": "fix: PR 之后继续开发"})
    assert committed.status_code == 200, committed.text
    assert committed.json()["agent"]["local_accepted_at"]

    accepted = client.post(
        path + "/accept",
        json={**pr_fields, "pr_body": "继续开发后的 PR 说明", "create_pr": False},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["requirement"]["status"] == "ready"
    assert accepted.json()["agent"]["status"] == "done"


def test_continue_after_merged_pr_clears_closed_pr_link_and_syncs_issue(tmp_path, monkeypatch):
    monkeypatch.setattr(main_agents.desktop_notify, "notify_main_agent_finished", lambda *args, **kwargs: None)
    allow_selection(monkeypatch)
    client, _ = service(tmp_path)
    root, worktree, branch = repo_with_worktree(tmp_path)
    requirement_id, agent_id, path = configure_codex_agent(client, monkeypatch, root, worktree, branch)
    with client.app.state.connect() as conn:
        conn.execute(
            """UPDATE requirement
               SET status='done', source='github', github_number=73,
                   github_repo='acme/demo', github_url='https://github.test/issues/73',
                   pr_number=21, pr_url='https://github.test/pull/21',
                   pr_title='已合并 PR', pr_body='旧 PR 说明', pr_base='main',
                   pr_head=?, pr_state='merged'
               WHERE id=?""",
            (branch, requirement_id),
        )
        conn.execute(
            """UPDATE wb_main_agent
               SET status='done', local_accepted_at='2026-12-26T00:00:00+00:00'
               WHERE id=?""",
            (agent_id,),
        )
        conn.commit()

    synced = []

    def fake_update_issue(conn, repo, card, *, remote, **kwargs):
        synced.append({"repo": repo, "status": card["status"]})
        return {
            "github_url": "https://github.test/issues/73?synced=1",
            "github_updated_at": "2026-12-26T01:00:00+00:00",
        }

    monkeypatch.setattr(main_agents.github_issues, "update_issue", fake_update_issue)
    sent = client.post(path + "/messages", json={"content": "在已合并 PR 基础上继续改"})
    assert sent.status_code == 202, sent.text

    detail = wait_for_terminal(client, path)
    assert detail["status"] == "waiting"
    assert detail["requirement_status"] == "doing"
    assert detail["local_accepted_at"] == ""

    with client.app.state.connect() as conn:
        requirement = dict(conn.execute(
            """SELECT status, pr_number, pr_url, pr_title, pr_body, pr_base, pr_head,
                      pr_state, github_url, github_updated_at
               FROM requirement WHERE id=?""",
            (requirement_id,),
        ).fetchone())
    assert requirement["status"] == "doing"
    assert requirement["pr_number"] is None
    assert requirement["pr_url"] == ""
    assert requirement["pr_title"] == ""
    assert requirement["pr_body"] == ""
    assert requirement["pr_state"] == ""
    assert requirement["github_url"] == "https://github.test/issues/73?synced=1"
    assert requirement["github_updated_at"] == "2026-12-26T01:00:00+00:00"
    assert synced == [{"repo": str(root), "status": "doing"}]
