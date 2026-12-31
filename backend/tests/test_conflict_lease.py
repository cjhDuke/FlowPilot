from contextlib import contextmanager
import subprocess

import pytest

import conflict_agent
import conflict_lease
import sqlite_runtime
from test_conflict_resolution import _client


def _git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


def _insert_session(conn, session_id, repo_root, *, status="queued"):
    now = conflict_agent._now()
    conn.execute(
        """INSERT INTO wb_conflict_session(
               id,requirement_id,repo_root,status,created,updated
           ) VALUES(?,?,?,?,?,?)""",
        (session_id, f"req-{session_id}", str(repo_root), status, now, now),
    )


def _git_workspace(tmp_path):
    root = tmp_path / "repo"
    linked = tmp_path / "linked"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.test")
    (root / "file.txt").write_text("base\n", encoding="utf-8")
    _git(root, "add", "file.txt")
    _git(root, "commit", "-m", "base")
    _git(root, "worktree", "add", "-b", "feature/linked", str(linked), "main")
    return root, linked


def _database(tmp_path):
    request = tmp_path / "conflict.sqlite3"
    db = sqlite_runtime.connect(request)
    conflict_agent._init(db)
    return request, db


def _process_leases(tmp_path, monkeypatch):
    lock_root = tmp_path / "process-locks"
    lock_root.mkdir()

    @contextmanager
    def process_lease(_root, key):
        path = lock_root / f"{key}.lock"
        try:
            with path.open("x", encoding="utf-8"):
                pass
        except FileExistsError:
            yield False
            return
        try:
            yield True
        finally:
            path.unlink()

    monkeypatch.setattr(
        conflict_lease.Path,
        "home",
        classmethod(lambda cls: tmp_path / "home"),
    )
    return process_lease


def test_repo_lease_mutex_and_version_are_shared_across_linked_worktrees(
    tmp_path, monkeypatch,
):
    root, linked = _git_workspace(tmp_path)
    database, db = _database(tmp_path)
    try:
        _insert_session(db, "first", root)
        _insert_session(db, "second", linked)
        db.execute("UPDATE wb_conflict_session SET turn_claimed=1")
        db.commit()
        process_lease = _process_leases(tmp_path, monkeypatch)
        first = conflict_lease.RepoLease(root, conflict_lease.row(db, "first"))
        second = conflict_lease.RepoLease(linked, conflict_lease.row(db, "second"))

        with first.holding(db, process_lease, "批次合并"):
            active = first.check(db)
            assert active["repo_lock_held"] == 1
            assert active["repo_lock_version"] == 1
            assert active["repo_lock_phase"] == "批次合并"
            with pytest.raises(conflict_lease.LockError, match="已有冲突执行轮次"):
                with second.holding(db, process_lease, "冲突处理"):
                    pytest.fail("同一仓库的第二个执行轮次不应进入")
            untouched = conflict_lease.row(db, "second")
            assert untouched["repo_lock_held"] == 0
            assert untouched["repo_lock_version"] == 0

        released = conflict_lease.row(db, "first")
        assert released["repo_lock_held"] == 0
        assert released["repo_lock_phase"] == ""
    finally:
        db.close()
    assert database.is_file()


@pytest.mark.parametrize("change", ["cancelled", "version", "turn"])
def test_repo_lease_check_fences_cancelled_or_superseded_turn(
    tmp_path, monkeypatch, change,
):
    root, _linked = _git_workspace(tmp_path)
    _database_path, db = _database(tmp_path)
    try:
        _insert_session(db, "leased", root)
        db.execute(
            "UPDATE wb_conflict_session SET turn_claimed=1 WHERE id='leased'",
        )
        db.commit()
        process_lease = _process_leases(tmp_path, monkeypatch)
        lease = conflict_lease.RepoLease(root, conflict_lease.row(db, "leased"))

        with lease.holding(db, process_lease, "冲突处理"):
            if change == "cancelled":
                db.execute(
                    "UPDATE wb_conflict_session SET status='cancelled' "
                    "WHERE id='leased'",
                )
            elif change == "version":
                db.execute(
                    "UPDATE wb_conflict_session "
                    "SET repo_lock_version=repo_lock_version+1 WHERE id='leased'",
                )
            else:
                db.execute(
                    "UPDATE wb_conflict_session SET turn_claimed=0 "
                    "WHERE id='leased'",
                )
            db.commit()
            with pytest.raises(conflict_lease.LockError, match="已失效"):
                lease.check(db)
    finally:
        db.close()


def test_initialization_clears_legacy_lock_metadata_without_remote_tag(
    tmp_path, monkeypatch,
):
    root, _linked = _git_workspace(tmp_path)
    _database_path, db = _database(tmp_path)
    try:
        _insert_session(db, "legacy", root)
        db.execute(
            """UPDATE wb_conflict_session
               SET repo_lock_held=1,repo_lock_oid='legacy-tag',
                   repo_lock_remote_version=7,repo_lock_repo='owner/repo',
                   repo_lock_phase='验收合并'
               WHERE id='legacy'""",
        )
        db.commit()

        conflict_agent._init(db)
        db.commit()
        recovered = conflict_lease.row(db, "legacy")
        assert recovered["repo_lock_held"] == 0
        assert recovered["repo_lock_oid"] == ""
        assert recovered["repo_lock_remote_version"] == 0
        assert recovered["repo_lock_repo"] == ""
        assert recovered["repo_lock_phase"] == ""

        db.execute(
            "UPDATE wb_conflict_session SET status='queued',turn_claimed=1 "
            "WHERE id='legacy'",
        )
        db.commit()
        lease = conflict_lease.RepoLease(root, conflict_lease.row(db, "legacy"))
        with lease.holding(db, _process_leases(tmp_path, monkeypatch), "冲突处理"):
            assert lease.check(db)["repo_lock_held"] == 1
    finally:
        db.close()


def test_claim_repo_turn_is_exclusive_and_release_wakes_waiter(tmp_path):
    request = tmp_path / "turns.sqlite3"
    with sqlite_runtime.connect(request) as db:
        conflict_agent._init(db)
        repo = tmp_path / "repo"
        _insert_session(db, "first", repo)
        _insert_session(db, "second", repo)
        _insert_session(db, "other-repo", tmp_path / "other")
        db.commit()

        claimed, owner = conflict_agent._claim_repo_turn(db, "first", str(repo))
        assert claimed is True and owner is None
        claimed, owner = conflict_agent._claim_repo_turn(db, "second", str(repo))
        assert claimed is False and owner["id"] == "first"
        claimed, owner = conflict_agent._claim_repo_turn(
            db, "other-repo", str(tmp_path / "other"),
        )
        assert claimed is True and owner is None
        waiting = conflict_agent._session(db, "second")
        assert waiting["waiting_for"]["session_id"] == "first"
        assert waiting["queue_state"] == "waiting"

        conflict_agent._release_repo_turn(db, "first")
        assert conflict_agent._session(db, "second")["turn_waiting_for"] == ""
        claimed, owner = conflict_agent._claim_repo_turn(db, "second", str(repo))
        assert claimed is True and owner is None


@pytest.mark.parametrize(
    ("status", "merged"),
    [
        ("completed", False),
        ("merged", True),
        ("merged_cleaned", True),
        ("cancelled", False),
        ("terminated", False),
        ("failed", False),
        ("ready", True),
    ],
)
def test_terminal_residual_turn_is_ignored_and_reconciled(
    tmp_path, monkeypatch, status, merged,
):
    root = tmp_path / "repo"
    root.mkdir()
    _database_path, db = _database(tmp_path)
    try:
        db.execute(
            "CREATE TABLE wb_queue("
            "id TEXT,kind TEXT,item_id TEXT,status TEXT)"
        )
        _insert_session(db, "terminal", root, status=status)
        _insert_session(db, "next-turn", root, status="ready")
        db.execute(
            """UPDATE wb_conflict_session
               SET turn_claimed=1,repo_lock_held=1,repo_lock_phase='旧轮次',
                   repo_lock_cli_path='old-path',resume_on_restart=1,
                   pr_state=?
               WHERE id='terminal'""",
            ("merged" if merged else "open",),
        )
        db.commit()
        assert conflict_agent._repo_conflict_owner(db, str(root)) is None

        process_lease = _process_leases(tmp_path, monkeypatch)
        conflict_agent._reconcile_stale_sessions(
            db, str(_database_path), process_lease,
        )
        terminal = conflict_lease.row(db, "terminal")
        assert terminal["status"] == status
        assert terminal["turn_claimed"] == 0
        assert terminal["turn_waiting_for"] == ""
        assert terminal["repo_lock_held"] == 0
        assert terminal["repo_lock_phase"] == ""
        assert terminal["repo_lock_cli_path"] == ""
        assert terminal["resume_on_restart"] == 0

        claimed, owner = conflict_agent._claim_repo_turn(
            db, "next-turn", str(root),
        )
        assert claimed is True and owner is None
        assert conflict_lease.row(db, "next-turn")["turn_claimed"] == 1
    finally:
        db.close()


def test_startup_recovery_clears_merged_turn_without_marking_failed(tmp_path):
    session_id = "00000000-0000-0000-0000-000000000001"
    first = _client(tmp_path)
    first.close()
    request = tmp_path / "conflict.sqlite3"
    with sqlite_runtime.connect(request) as db:
        conflict_agent._init(db)
        now = conflict_agent._now()
        db.execute(
            """INSERT INTO wb_conflict_session(
                   id,requirement_id,repo_root,status,pr_state,
                   turn_claimed,repo_lock_held,repo_lock_phase,
                   resume_on_restart,created,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                session_id, "req-merged", str(tmp_path / "repo"),
                "completed", "merged", 1, 1, "旧轮次", 1, now, now,
            ),
        )
        db.commit()

    recovered = _client(tmp_path)
    try:
        with recovered.app.state.connect() as db:
            row = db.execute(
                "SELECT * FROM wb_conflict_session WHERE id=?",
                (session_id,),
            ).fetchone()
        assert row["status"] == "completed"
        assert row["pr_state"] == "merged"
        assert row["turn_claimed"] == 0
        assert row["repo_lock_held"] == 0
        assert row["repo_lock_phase"] == ""
        assert row["resume_on_restart"] == 0
    finally:
        recovered.close()
