import os
from types import SimpleNamespace

import pytest

import check_runner
import conflict_agent as ca
from test_conflict_resolution import _client, _remote_batch_fixture


API = "/api/workbench/conflict-agents"


@pytest.fixture(scope="session", autouse=True)
def _leave_pytest_temps_removable(tmp_path_factory):
    yield
    if os.name == "nt":
        check_runner._make_tree_writable(tmp_path_factory.getbasetemp())


def _ordered_batch_env(tmp_path_factory, monkeypatch, numbers, label="order"):
    path = tmp_path_factory.mktemp(label)
    client = _client(path)
    monkeypatch.setattr(ca, "_ACTIVE_RUNS", {})
    root, _, pulls, _ = _remote_batch_fixture(client, path, monkeypatch, numbers=numbers)
    jobs = []
    client.app.state.workbench_scheduler.enqueue = (
        lambda **kw: jobs.append(kw) or {"id": "queued"}
    )
    return SimpleNamespace(client=client, root=root, pulls=pulls, jobs=jobs)


def test_new_batch_orders_unsorted_pr_numbers_by_number(tmp_path_factory, monkeypatch):
    env = _ordered_batch_env(tmp_path_factory, monkeypatch, (9, 7, 8), "order-new")

    response = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [9, 7, 8],
    })
    assert response.status_code == 202, response.text
    data = response.json()
    sessions = data["sessions"]

    assert [item["pr_number"] for item in sessions] == [7, 8, 9]
    assert [item["batch_order"] for item in sessions] == [1, 2, 3]
    assert [item["batch_position"] for item in sessions] == [1, 2, 3]
    assert [item["batch_total"] for item in sessions] == [3, 3, 3]
    assert data["session_id"] == sessions[0]["id"]

    listed = env.client.get(API + "/sessions").json()["sessions"]
    assert [item["pr_number"] for item in listed] == [7, 8, 9]
    assert [item["batch_position"] for item in listed] == [1, 2, 3]


def test_append_smaller_pr_keeps_current_and_sorts_pending(tmp_path_factory, monkeypatch):
    env = _ordered_batch_env(tmp_path_factory, monkeypatch, (5, 7, 8), "order-append")
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [7, 8],
    }).json()
    batch_id = created["batch"]["id"]
    current_id = created["session_id"]
    with env.client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET status='running',turn_claimed=1 WHERE id=?",
            (current_id,),
        )
        conn.commit()

    response = env.client.post(
        API + f"/batches/{batch_id}/pulls", json={"pr_numbers": [5]},
    )
    assert response.status_code == 202, response.text
    data = response.json()
    sessions = data["sessions"]

    assert data["session_id"] == current_id
    assert data["batch"]["current_session_id"] == current_id
    assert [item["pr_number"] for item in sessions] == [7, 5, 8]
    assert [item["batch_order"] for item in sessions] == [1, 2, 3]
    assert [item["batch_position"] for item in sessions] == [1, 2, 3]

    listed = env.client.get(API + "/sessions").json()["sessions"]
    assert [item["pr_number"] for item in listed] == [5, 7, 8]
    assert {item["pr_number"]: item["batch_position"] for item in listed} == {
        5: 2, 7: 1, 8: 3,
    }


def test_auto_discovery_sorts_pending_after_history(tmp_path_factory, monkeypatch):
    env = _ordered_batch_env(tmp_path_factory, monkeypatch, (8,), "order-discover")
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [8], "watch_new_prs": True,
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    with env.client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET status='merged',pr_state='merged' "
            "WHERE batch_id=? AND pr_number=8",
            (batch_id,),
        )
        conn.execute(
            "UPDATE wb_conflict_batch SET status='watching',current_session_id='' WHERE id=?",
            (batch_id,),
        )
        conn.commit()

    for number in (6, 5):
        pull = dict(env.pulls[0])
        pull.update(
            number=number,
            title=f"Remote PR {number}",
            html_url=f"https://github.test/pull/{number}",
            base=dict(pull["base"]),
            head={**pull["head"], "ref": f"feature/remote-{number}"},
        )
        env.pulls.append(pull)

    scanned = env.client.post(API + "/dispatch/scan", json={"repo": str(env.root)})
    assert scanned.status_code == 200, scanned.text
    with env.client.app.state.connect() as conn:
        rows = conn.execute(
            "SELECT pr_number,batch_order FROM wb_conflict_session "
            "WHERE batch_id=? ORDER BY batch_order",
            (batch_id,),
        ).fetchall()
    assert [(row[0], row[1]) for row in rows] == [(8, 1), (5, 2), (6, 3)]

    listed = env.client.get(API + "/sessions").json()["sessions"]
    assert [item["pr_number"] for item in listed] == [5, 6, 8]
    assert {item["pr_number"]: item["batch_position"] for item in listed} == {
        8: 1, 5: 2, 6: 3,
    }


def test_sessions_use_effective_order_for_legacy_batches_and_non_pr_rows(
    tmp_path_factory, monkeypatch,
):
    env = _ordered_batch_env(tmp_path_factory, monkeypatch, (7, 8, 9), "order-legacy")
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [9, 8, 7],
    }).json()
    batch_id = created["batch"]["id"]
    by_pr = {item["pr_number"]: item["id"] for item in created["sessions"]}
    with env.client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET status='ready',turn_claimed=0 WHERE batch_id=?",
            (batch_id,),
        )
        conn.execute(
            "UPDATE wb_conflict_session SET status='queued' WHERE id=?",
            (by_pr[8],),
        )
        conn.execute(
            "UPDATE wb_conflict_session SET batch_order=CASE pr_number "
            "WHEN 8 THEN 1 WHEN 9 THEN 2 ELSE 3 END WHERE batch_id=?",
            (batch_id,),
        )
        conn.execute(
            "UPDATE wb_conflict_batch SET status='processing',current_session_id=? WHERE id=?",
            (by_pr[8], batch_id),
        )
        conn.execute(
            """INSERT INTO wb_conflict_session(
                   id,requirement_id,source_kind,repo_root,status,created,updated
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                "legacy-non-pr-old", "legacy-non-pr-old", "requirement", str(env.root),
                "ready", "2026-12-20T00:00:00+00:00", "2026-12-20T00:00:00+00:00",
            ),
        )
        conn.execute(
            """INSERT INTO wb_conflict_session(
                   id,requirement_id,source_kind,repo_root,status,created,updated
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                "legacy-non-pr-new", "legacy-non-pr-new", "requirement", str(env.root),
                "ready", "2026-12-21T00:00:00+00:00", "2026-12-21T00:00:00+00:00",
            ),
        )
        conn.commit()

    listed = env.client.get(API + "/sessions").json()["sessions"]
    assert [item["pr_number"] for item in listed] == [7, 8, 9, None, None]
    assert [item["id"] for item in listed[-2:]] == [
        "legacy-non-pr-new", "legacy-non-pr-old",
    ]
    assert {item["pr_number"]: item["batch_position"] for item in listed[:3]} == {
        7: 2, 8: 1, 9: 3,
    }

    with env.client.app.state.connect() as conn:
        ordered = ca._normalize_batch_order(conn, batch_id)
        conn.commit()
        rows = conn.execute(
            "SELECT pr_number,batch_order FROM wb_conflict_session "
            "WHERE batch_id=? ORDER BY batch_order",
            (batch_id,),
        ).fetchall()
    assert ordered == [by_pr[8], by_pr[7], by_pr[9]]
    assert [(row[0], row[1]) for row in rows] == [(8, 1), (7, 2), (9, 3)]
