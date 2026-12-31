import json
import sqlite3
import subprocess
from uuid import uuid4

import pytest

import conflict_agent
import main_agents
from test_conflict_resolution import _client


API = "/api/workbench/conflict-agents"
NOW = "2026-01-01T00:00:00+00:00"


def _git(path, *args):
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return result.stdout.strip()


def _git_state(root, source_worktree, candidate_worktree):
    return {
        "refs": _git(root, "show-ref"),
        "worktrees": _git(root, "worktree", "list", "--porcelain"),
        "target_head": _git(root, "rev-parse", "refs/heads/main"),
        "source_head": _git(source_worktree, "rev-parse", "HEAD"),
        "candidate_head": _git(candidate_worktree, "rev-parse", "HEAD"),
        "source_file": (source_worktree / "source.txt").read_text(encoding="utf-8"),
        "candidate_file": (candidate_worktree / "resolved.txt").read_text(encoding="utf-8"),
    }


def _seed_owned_batch(tmp_path, *, batch_status="terminated"):
    client = _client(tmp_path)
    root = tmp_path / "repo"
    source_worktree = tmp_path / "source-worktree"
    candidate_worktree = tmp_path / "candidate-worktree"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.test")
    (root / "README.md").write_text("target\n", encoding="utf-8")
    _git(root, "add", "README.md")
    _git(root, "commit", "-m", "target base")

    source_branch = "feature/local-source"
    _git(root, "worktree", "add", "-b", source_branch, str(source_worktree), "main")
    (source_worktree / "source.txt").write_text("source commit\n", encoding="utf-8")
    _git(source_worktree, "add", "source.txt")
    _git(source_worktree, "commit", "-m", "source work")
    source_sha = _git(source_worktree, "rev-parse", "HEAD")

    batch_id = str(uuid4())
    owner_id = str(uuid4())
    member_ids = [str(uuid4()), str(uuid4())]
    candidate_branch = f"conflict/batch-{batch_id[:8]}"
    _git(root, "worktree", "add", "-b", candidate_branch, str(candidate_worktree), "main")
    (candidate_worktree / "resolved.txt").write_text("agent result\n", encoding="utf-8")
    _git(candidate_worktree, "add", "resolved.txt")
    _git(candidate_worktree, "commit", "-m", "agent candidate")
    candidate_sha = _git(candidate_worktree, "rev-parse", "HEAD")
    candidate_tree = _git(candidate_worktree, "rev-parse", "HEAD^{tree}")
    target_sha = _git(root, "rev-parse", "refs/heads/main")

    completed = batch_status == "completed"
    publish_state = "published" if completed else "pending"
    owner_status = "merged" if completed else "cancelled"
    member_states = ("merged", "merged") if completed else ("queued", "ready")
    pr_state = "merged" if completed else "open"
    task_id = str(uuid4())
    parent_id = f"{main_agents.CONFLICT_PARENT_PREFIX}{owner_id}"

    with client.app.state.connect() as conn:
        conflict_agent._init(conn)
        main_agents.init_tables(conn)
        conn.execute(
            """INSERT INTO wb_conflict_batch(
                   id,repo_root,instruction,status,current_session_id,last_error,
                   watch_new_prs,created,updated,agent_session_id,
                   integration_branch,integration_worktree_path,integration_base,
                   integration_head,integration_tree,verification_status,publish_state
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                batch_id, str(root), "合并整批候选", batch_status, member_ids[0], "",
                0, NOW, NOW, owner_id, candidate_branch, str(candidate_worktree),
                target_sha, candidate_sha, candidate_tree,
                "agent_review" if completed else "pending", publish_state,
            ),
        )
        conn.execute(
            """INSERT INTO wb_conflict_session(
                   id,requirement_id,source_kind,batch_id,batch_order,requirement_title,
                   repo_root,worktree_path,branch,base_branch,status,pr_state,created,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                owner_id, f"batch:{batch_id}", "batch", "", 0, "整批合并 Agent",
                str(root), str(candidate_worktree), candidate_branch, "main",
                owner_status, pr_state, NOW, NOW,
            ),
        )
        for number, (member_id, member_status) in enumerate(zip(member_ids, member_states), 1):
            conn.execute(
                """INSERT INTO wb_conflict_session(
                       id,requirement_id,source_kind,batch_id,batch_order,requirement_title,
                       repo_root,worktree_path,branch,base_branch,pr_number,pr_title,
                       pr_head_sha,pr_state,status,created,updated
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    member_id, f"github:test/repo#{number}", "github_pr", batch_id,
                    number, f"PR #{number}", str(root), "", "", "main", number,
                    f"PR #{number}", candidate_sha, pr_state, member_status, NOW, NOW,
                ),
            )
        for sid in [owner_id, *member_ids]:
            conn.execute(
                "INSERT INTO wb_conflict_message"
                "(id,session_id,role,content,metadata,created) VALUES(?,?,?,?,?,?)",
                (str(uuid4()), sid, "system", "message", "{}", NOW),
            )
            conn.execute(
                "INSERT INTO wb_conflict_pending_message"
                "(id,session_id,content,metadata,created) VALUES(?,?,?,?,?)",
                (str(uuid4()), sid, "pending", "{}", NOW),
            )
            conn.execute(
                "INSERT INTO wb_conflict_event"
                "(id,session_id,kind,title,detail,data,created) VALUES(?,?,?,?,?,?,?)",
                (str(uuid4()), sid, "progress", "event", "detail", "{}", NOW),
            )
            conn.execute(
                "INSERT INTO wb_conflict_triage(session_id,report) VALUES(?,?)",
                (sid, json.dumps({"status": "agent_review"})),
            )
        conn.execute(
            "INSERT INTO wb_conflict_batch_removed"
            "(batch_id,pr_number,session_id,removed_at) VALUES(?,?,?,?)",
            (batch_id, 99, "", NOW),
        )
        conn.execute(
            """INSERT INTO wb_main_agent_task(
                   id,agent_id,title,task_type,instruction,executor_kind,
                   executor_id,status,created,finished,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                task_id, parent_id, "已结束子任务", "review", "只读审查",
                "cli", "codex", "done", NOW, NOW, NOW,
            ),
        )
        conn.execute(
            """INSERT INTO wb_main_agent_event(
                   id,agent_id,task_id,actor,kind,title,detail,created
               ) VALUES(?,?,?,?,?,?,?,?)""",
            (str(uuid4()), parent_id, task_id, "sub_agent", "progress",
             "子任务", "done", NOW),
        )
        conn.execute(
            """INSERT INTO wb_main_agent_message(
                   id,agent_id,role,content,metadata,created
               ) VALUES(?,?,?,?,?,?)""",
            (str(uuid4()), parent_id, "assistant", "done", "{}", NOW),
        )
        conn.commit()

    return {
        "client": client,
        "root": root,
        "source_worktree": source_worktree,
        "candidate_worktree": candidate_worktree,
        "source_branch": source_branch,
        "candidate_branch": candidate_branch,
        "source_sha": source_sha,
        "candidate_sha": candidate_sha,
        "target_sha": target_sha,
        "batch_id": batch_id,
        "owner_id": owner_id,
        "member_ids": member_ids,
        "all_ids": [owner_id, *member_ids],
        "task_id": task_id,
        "parent_id": parent_id,
    }


def _seed_legacy_member_batch(tmp_path, *, batch_status="terminated"):
    """Convert the current fixture into a pre-owner member batch."""
    fixture = _seed_owned_batch(tmp_path, batch_status=batch_status)
    client = fixture["client"]
    removed_owner = fixture["owner_id"]
    current_member = fixture["member_ids"][0]
    parent_id = f"{main_agents.CONFLICT_PARENT_PREFIX}{current_member}"
    with client.app.state.connect() as conn:
        for table in (
            "wb_conflict_message", "wb_conflict_pending_message",
            "wb_conflict_event", "wb_conflict_triage",
        ):
            conn.execute(f"DELETE FROM {table} WHERE session_id=?", (removed_owner,))
        conn.execute("DELETE FROM wb_conflict_session WHERE id=?", (removed_owner,))
        conn.execute(
            "UPDATE wb_conflict_batch "
            "SET agent_session_id='',current_session_id=? WHERE id=?",
            (current_member, fixture["batch_id"]),
        )
        conn.execute(
            "UPDATE wb_main_agent_task SET agent_id=? WHERE id=?",
            (parent_id, fixture["task_id"]),
        )
        conn.execute(
            "UPDATE wb_main_agent_event SET agent_id=? WHERE task_id=?",
            (parent_id, fixture["task_id"]),
        )
        conn.execute(
            "UPDATE wb_main_agent_message SET agent_id=? WHERE agent_id=?",
            (parent_id, fixture["parent_id"]),
        )
        conn.execute(
            """INSERT INTO wb_queue(
                   id,kind,item_id,repository_id,exclusive_write,status,
                   created,ended
               ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                f"queue-conflict-{fixture['member_ids'][0]}",
                "conflict_agent",
                fixture["member_ids"][0],
                str(fixture["root"]),
                1,
                "cancelled",
                NOW,
                NOW,
            ),
        )
        conn.execute(
            """INSERT INTO wb_queue(
                   id,kind,item_id,repository_id,exclusive_write,status,
                   created,ended
               ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                f"queue-task-{fixture['task_id']}",
                "main_agent_subtask",
                fixture["task_id"],
                str(fixture["root"]),
                0,
                "completed",
                NOW,
                NOW,
            ),
        )
        conn.commit()
    fixture.update({
        "removed_owner": removed_owner,
        "current_member": current_member,
        "legacy_owner": current_member,
        "parent_id": parent_id,
        "all_ids": list(fixture["member_ids"]),
    })
    return fixture


def _assert_batch_records_exist(client, fixture, *, sessions=None):
    sessions = set(fixture["all_ids"] if sessions is None else sessions)
    with client.app.state.connect() as conn:
        assert conn.execute(
            "SELECT 1 FROM wb_conflict_batch WHERE id=?", (fixture["batch_id"],),
        ).fetchone()
        remaining_sessions = {
            row[0] for row in conn.execute(
                "SELECT id FROM wb_conflict_session WHERE batch_id=? OR id=?",
                (fixture["batch_id"], fixture["owner_id"]),
            ).fetchall()
        }
        assert sessions <= remaining_sessions
        for sid in sessions:
            for table in (
                "wb_conflict_message", "wb_conflict_pending_message",
                "wb_conflict_event", "wb_conflict_triage",
            ):
                assert conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE session_id=?", (sid,),
                ).fetchone()[0] > 0
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_main_agent_task WHERE id=? AND agent_id=?",
            (fixture["task_id"], fixture["parent_id"]),
        ).fetchone()[0] == 1


@pytest.mark.parametrize("batch_status", ["terminated", "cancelled"])
def test_owned_batch_archive_and_restore_apply_to_owner_and_all_members(
    tmp_path, batch_status,
):
    fixture = _seed_owned_batch(tmp_path, batch_status=batch_status)
    client = fixture["client"]
    owner_id, first_member, second_member = fixture["all_ids"]

    archived = client.post(f"{API}/sessions/{owner_id}/archive")
    assert archived.status_code == 200, archived.text
    payload = archived.json()
    assert payload["session"]["id"] == owner_id
    assert payload["session"]["archived"] == 1
    assert set(payload["session_ids"]) == set(fixture["all_ids"])
    assert {item["archived"] for item in payload["sessions"]} == {1}
    with client.app.state.connect() as conn:
        rows = conn.execute(
            "SELECT archived,archived_at FROM wb_conflict_session "
            "WHERE id=? OR batch_id=?",
            (owner_id, fixture["batch_id"]),
        ).fetchall()
        assert len(rows) == 3
        assert {row["archived"] for row in rows} == {1}
        assert len({row["archived_at"] for row in rows}) == 1
        assert all(row["archived_at"] for row in rows)
    assert client.get(f"{API}/sessions").json()["sessions"] == []
    included = {
        item["id"] for item in client.get(
            f"{API}/sessions", params={"include_archived": 1},
        ).json()["sessions"]
    }
    assert set(fixture["member_ids"]) <= included

    restored = client.post(f"{API}/sessions/{first_member}/restore")
    assert restored.status_code == 200, restored.text
    payload = restored.json()
    assert payload["session"]["id"] == first_member
    assert payload["session"]["archived"] == 0
    assert {item["archived"] for item in payload["sessions"]} == {0}
    with client.app.state.connect() as conn:
        rows = conn.execute(
            "SELECT archived,archived_at FROM wb_conflict_session "
            "WHERE id=? OR batch_id=?",
            (owner_id, fixture["batch_id"]),
        ).fetchall()
        assert {row["archived"] for row in rows} == {0}
        assert {row["archived_at"] for row in rows} == {""}
    visible = {item["id"] for item in client.get(f"{API}/sessions").json()["sessions"]}
    assert set(fixture["member_ids"]) <= visible

    rearchived = client.post(f"{API}/sessions/{second_member}/archive")
    assert rearchived.status_code == 200, rearchived.text
    assert client.get(f"{API}/sessions").json()["sessions"] == []
    restored_again = client.post(f"{API}/sessions/{owner_id}/restore")
    assert restored_again.status_code == 200, restored_again.text
    assert {
        item["id"] for item in client.get(f"{API}/sessions").json()["sessions"]
    } >= set(fixture["member_ids"])


@pytest.mark.parametrize(
    "batch_status,entry",
    (
        ("terminated", "owner"),
        ("completed", "member"),
        ("cancelled", "owner"),
    ),
)
def test_owned_batch_delete_cleans_every_record_and_preserves_git(
    tmp_path, batch_status, entry,
):
    fixture = _seed_owned_batch(tmp_path, batch_status=batch_status)
    client = fixture["client"]
    before_git = _git_state(
        fixture["root"], fixture["source_worktree"], fixture["candidate_worktree"],
    )
    entry_id = (
        fixture["owner_id"] if entry == "owner" else fixture["member_ids"][1]
    )

    response = client.delete(f"{API}/sessions/{entry_id}")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["deleted"] is True
    assert payload["batch_id"] == fixture["batch_id"]
    assert payload["session_id"] == entry_id
    assert set(payload["session_ids"]) == set(fixture["all_ids"])
    assert payload["counts"]["wb_conflict_session"] == 3
    assert payload["counts"]["wb_conflict_batch"] == 1
    assert payload["counts"]["wb_main_agent_task"] == 1
    assert payload["worktree_cleanup"]["deleted"] is False
    assert payload["worktree_cleanup"]["reason"] == "batch_worktrees_preserved"
    assert "保留" in payload["worktree_cleanup"]["message"]

    with client.app.state.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_batch WHERE id=?",
            (fixture["batch_id"],),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_session "
            "WHERE batch_id=? OR id IN (?,?,?)",
            (fixture["batch_id"], *fixture["all_ids"]),
        ).fetchone()[0] == 0
        for table in (
            "wb_conflict_message", "wb_conflict_pending_message",
            "wb_conflict_event", "wb_conflict_triage",
        ):
            placeholders = ",".join("?" for _ in fixture["all_ids"])
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE session_id IN ({placeholders})",
                fixture["all_ids"],
            ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_batch_removed WHERE batch_id=?",
            (fixture["batch_id"],),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_main_agent_task WHERE id=?",
            (fixture["task_id"],),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_main_agent_event "
            "WHERE agent_id=? OR task_id=?",
            (fixture["parent_id"], fixture["task_id"]),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_main_agent_message WHERE agent_id=?",
            (fixture["parent_id"],),
        ).fetchone()[0] == 0

    for sid in fixture["all_ids"]:
        assert client.get(f"{API}/sessions/{sid}").status_code == 404
    assert client.get(f"{API}/batches/{fixture['batch_id']}").status_code == 404
    assert client.get(f"{API}/sessions").json()["sessions"] == []
    scan = client.post(f"{API}/dispatch/scan", json={"repo": str(fixture["root"])})
    assert scan.status_code == 200, scan.text
    assert client.get(f"{API}/sessions").json()["sessions"] == []

    assert _git_state(
        fixture["root"], fixture["source_worktree"], fixture["candidate_worktree"],
    ) == before_git
    assert fixture["source_worktree"].is_dir()
    assert fixture["candidate_worktree"].is_dir()
    assert _git(
        fixture["root"], "rev-parse", "--verify", f"refs/heads/{fixture['source_branch']}",
    ) == fixture["source_sha"]
    assert _git(
        fixture["root"], "rev-parse", "--verify", f"refs/heads/{fixture['candidate_branch']}",
    ) == fixture["candidate_sha"]


def test_terminal_legacy_member_batch_migrates_and_deletes_as_one_unit(
    tmp_path,
):
    fixture = _seed_legacy_member_batch(tmp_path, batch_status="terminated")
    with fixture["client"].app.state.connect() as conn:
        conn.execute(
            """UPDATE wb_conflict_session
               SET repo_lock_held=1,repo_lock_oid='legacy-lock',
                   repo_lock_remote_version=4,repo_lock_repo='owner/repo',
                   repo_lock_phase='验收合并'
               WHERE batch_id=?""",
            (fixture["batch_id"],),
        )
        conn.execute(
            "UPDATE wb_conflict_agent_config SET review_lock_minutes=45 WHERE id=1",
        )
        conn.commit()
    fixture["client"].close()
    client = _client(tmp_path)
    before_git = _git_state(
        fixture["root"], fixture["source_worktree"], fixture["candidate_worktree"],
    )

    with client.app.state.connect() as conn:
        batch = conn.execute(
            "SELECT agent_session_id,current_session_id FROM wb_conflict_batch WHERE id=?",
            (fixture["batch_id"],),
        ).fetchone()
        legacy_locks = conn.execute(
            """SELECT repo_lock_held,repo_lock_oid,repo_lock_remote_version,
                      repo_lock_repo,repo_lock_phase
               FROM wb_conflict_session WHERE batch_id=?""",
            (fixture["batch_id"],),
        ).fetchall()
    assert batch["agent_session_id"] == fixture["current_member"]
    assert batch["current_session_id"] == fixture["current_member"]
    assert all(row["repo_lock_held"] == 0 for row in legacy_locks)
    assert all(row["repo_lock_oid"] == "" for row in legacy_locks)
    assert all(row["repo_lock_remote_version"] == 0 for row in legacy_locks)
    assert all(row["repo_lock_repo"] == "" for row in legacy_locks)
    assert all(row["repo_lock_phase"] == "" for row in legacy_locks)

    entry = fixture["member_ids"][1]
    archived = client.post(f"{API}/sessions/{entry}/archive")
    assert archived.status_code == 200, archived.text
    restored = client.post(f"{API}/sessions/{entry}/restore")
    assert restored.status_code == 200, restored.text
    response = client.delete(f"{API}/sessions/{entry}")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["deleted"] is True
    assert payload["batch_id"] == fixture["batch_id"]
    assert payload["session_id"] == entry
    assert set(payload["session_ids"]) == set(fixture["member_ids"])
    assert payload["counts"]["wb_conflict_session"] == 2
    assert payload["counts"]["wb_conflict_batch"] == 1
    assert payload["counts"]["wb_main_agent_task"] == 1
    assert payload["counts"]["wb_queue"] == 2
    assert payload["worktree_cleanup"]["deleted"] is False

    with client.app.state.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_batch WHERE id=?",
            (fixture["batch_id"],),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_session WHERE batch_id=?",
            (fixture["batch_id"],),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_queue WHERE kind IN "
            "('conflict_agent','main_agent_subtask')",
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_main_agent_task WHERE id=?",
            (fixture["task_id"],),
        ).fetchone()[0] == 0
    assert _git_state(
        fixture["root"], fixture["source_worktree"], fixture["candidate_worktree"],
    ) == before_git


def test_active_legacy_member_batch_is_not_migrated_or_deleted(tmp_path):
    fixture = _seed_legacy_member_batch(tmp_path, batch_status="processing")
    client = fixture["client"]
    with client.app.state.connect() as conn:
        conflict_agent._init(conn)
        conn.commit()
        batch = conn.execute(
            "SELECT agent_session_id,current_session_id FROM wb_conflict_batch WHERE id=?",
            (fixture["batch_id"],),
        ).fetchone()
    assert batch["agent_session_id"] == ""
    assert batch["current_session_id"] == fixture["current_member"]

    before_git = _git_state(
        fixture["root"], fixture["source_worktree"], fixture["candidate_worktree"],
    )
    rejected = client.delete(f"{API}/sessions/{fixture['member_ids'][1]}")
    assert rejected.status_code == 409, rejected.text
    assert "保留" in rejected.json()["detail"]

    with client.app.state.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_batch WHERE id=?",
            (fixture["batch_id"],),
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_session WHERE batch_id=?",
            (fixture["batch_id"],),
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_queue WHERE kind IN "
            "('conflict_agent','main_agent_subtask')",
        ).fetchone()[0] == 2
    assert _git_state(
        fixture["root"], fixture["source_worktree"], fixture["candidate_worktree"],
    ) == before_git


@pytest.mark.parametrize("queue_status", ["uncertain", "cancel_uncertain"])
def test_owned_batch_delete_rejects_uncertain_queue_and_keeps_records(
    tmp_path, queue_status,
):
    fixture = _seed_owned_batch(tmp_path, batch_status="terminated")
    client = fixture["client"]
    queue_id = f"unsafe-{queue_status}"
    with client.app.state.connect() as conn:
        conn.execute(
            """INSERT INTO wb_queue(
                   id,kind,item_id,repository_id,exclusive_write,status,
                   created
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                queue_id,
                "conflict_agent",
                fixture["owner_id"],
                str(fixture["root"]),
                1,
                queue_status,
                NOW,
            ),
        )
        conn.commit()

    rejected = client.delete(f"{API}/sessions/{fixture['member_ids'][0]}")
    assert rejected.status_code == 409, rejected.text
    assert "执行队列" in rejected.json()["detail"]
    _assert_batch_records_exist(client, fixture)
    with client.app.state.connect() as conn:
        assert conn.execute(
            "SELECT status FROM wb_queue WHERE id=?", (queue_id,),
        ).fetchone()["status"] == queue_status


def test_owned_batch_delete_rejects_active_states_runtime_and_subtasks(tmp_path):
    fixture = _seed_owned_batch(tmp_path, batch_status="terminated")
    client = fixture["client"]
    member_id = fixture["member_ids"][0]
    active_states = (
        "processing", "queued", "paused", "failed",
        "waiting_acceptance", "watching", "running",
    )
    for index, state in enumerate(active_states):
        with client.app.state.connect() as conn:
            conn.execute(
                "UPDATE wb_conflict_batch SET status=? WHERE id=?",
                (state, fixture["batch_id"]),
            )
            conn.commit()
        entry = fixture["owner_id"] if index % 2 == 0 else member_id
        rejected = client.delete(f"{API}/sessions/{entry}")
        assert rejected.status_code == 409, (state, rejected.text)
        assert "终止" in rejected.json()["detail"]
        assert "保留" in rejected.json()["detail"]
        _assert_batch_records_exist(client, fixture)

    with client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_batch SET status='completed' WHERE id=?",
            (fixture["batch_id"],),
        )
        conn.commit()
    with conflict_agent._ACTIVE_LOCK:
        conflict_agent._ACTIVE_RUNS[member_id] = {
            "database": None,
            "proc": None,
            "processes": [],
            "stop": conflict_agent.threading.Event(),
            "cancelled": False,
        }
    try:
        busy = client.delete(f"{API}/sessions/{fixture['owner_id']}")
    finally:
        with conflict_agent._ACTIVE_LOCK:
            conflict_agent._ACTIVE_RUNS.pop(member_id, None)
    assert busy.status_code == 409, busy.text
    assert "运行" in busy.json()["detail"]
    assert "保留" in busy.json()["detail"]
    _assert_batch_records_exist(client, fixture)

    with client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_main_agent_task SET status='running' WHERE id=?",
            (fixture["task_id"],),
        )
        conn.commit()
    subtask = client.delete(f"{API}/sessions/{member_id}")
    assert subtask.status_code == 409, subtask.text
    assert "子任务" in subtask.json()["detail"]
    assert "保留" in subtask.json()["detail"]
    _assert_batch_records_exist(client, fixture)


def test_owned_batch_delete_rolls_back_all_tables_on_mid_transaction_failure(tmp_path):
    fixture = _seed_owned_batch(tmp_path, batch_status="terminated")
    client = fixture["client"]
    with client.app.state.connect() as conn:
        conn.execute(
            """CREATE TRIGGER fail_batch_lifecycle_delete
               BEFORE DELETE ON wb_conflict_batch
               BEGIN
                   SELECT RAISE(ABORT, 'simulated lifecycle failure');
               END"""
        )
        conn.commit()

    try:
        with pytest.raises(sqlite3.IntegrityError, match="simulated lifecycle failure"):
            client.delete(f"{API}/sessions/{fixture['owner_id']}")
    finally:
        with client.app.state.connect() as conn:
            conn.execute("DROP TRIGGER IF EXISTS fail_batch_lifecycle_delete")
            conn.commit()

    _assert_batch_records_exist(client, fixture)
    with client.app.state.connect() as conn:
        for table in (
            "wb_conflict_message", "wb_conflict_pending_message",
            "wb_conflict_event", "wb_conflict_triage",
        ):
            placeholders = ",".join("?" for _ in fixture["all_ids"])
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE session_id IN ({placeholders})",
                fixture["all_ids"],
            ).fetchone()[0] == 3
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_batch_removed WHERE batch_id=?",
            (fixture["batch_id"],),
        ).fetchone()[0] == 1
