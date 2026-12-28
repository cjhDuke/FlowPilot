from fastapi.testclient import TestClient

import github_issue_attachments
import github_issues
import github_sync_demo
from main import ROOT, create_app


def _prepare_demo(monkeypatch, tmp_path, mode):
    monkeypatch.setenv(github_sync_demo.ENV_MODE, mode)
    monkeypatch.setenv(
        "FLOWPILOT_REQUIREMENT_ATTACHMENT_DIR",
        str(tmp_path / "attachments"),
    )
    monkeypatch.setattr(github_sync_demo, "_installed_mode", "")
    for module, name in (
        (github_issues, "repo_info"),
        (github_issues, "pull_issues"),
        (github_issue_attachments, "sync_issue_attachments"),
    ):
        monkeypatch.setattr(module, name, getattr(module, name))


def test_restore_demo_seeds_errored_issue_and_restores_in_place(
    tmp_path, monkeypatch,
):
    _prepare_demo(monkeypatch, tmp_path, "restore")
    app = create_app(tmp_path / "restore.sqlite3", start_auto_sync=True)
    assert app.state.github_auto_sync is None

    with TestClient(app) as client:
        params = {"repo": str(ROOT)}
        before = client.get("/api/kanban", params=params).json()
        assert len(before) == 1
        original = before[0]
        assert original["github_issue_deleted"] is True
        assert original["github_number"] is None
        assert original["status"] == "doing"
        assert original["assignee"] == github_sync_demo.DEMO_ASSIGNEE
        assert len(original["attachments"]) == 1

        synced = client.post(
            "/api/kanban/github/sync",
            json={"repo": str(ROOT)},
        )
        assert synced.status_code == 200, synced.text
        assert synced.json()["restored"] == 1
        assert synced.json()["unlinked"] == 0

        restored = client.get("/api/kanban", params=params).json()
        assert len(restored) == 1
        card = restored[0]
        assert card["id"] == original["id"]
        assert card["github_issue_deleted"] is False
        assert card["github_number"] == github_sync_demo.DEMO_ISSUE_NUMBER
        assert card["github_url"].endswith(
            f"/issues/{github_sync_demo.DEMO_ISSUE_NUMBER}",
        )
        assert card["status"] == "doing"
        assert card["assignee"] == github_sync_demo.DEMO_ASSIGNEE
        assert [item["id"] for item in card["attachments"]] == [
            item["id"] for item in original["attachments"]
        ]

        repeated = client.post(
            "/api/kanban/github/sync",
            json={"repo": str(ROOT)},
        )
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["restored"] == 0
        assert len(client.get("/api/kanban", params=params).json()) == 1


def test_error_demo_returns_structured_sync_failure_without_mutating_board(
    tmp_path, monkeypatch,
):
    _prepare_demo(monkeypatch, tmp_path, "error")
    app = create_app(tmp_path / "error.sqlite3", start_auto_sync=True)

    with TestClient(app) as client:
        params = {"repo": str(ROOT)}
        before = client.get("/api/kanban", params=params).json()
        assert len(before) == 1

        response = client.post(
            "/api/kanban/github/sync",
            json={"repo": str(ROOT)},
        )

        assert response.status_code == 500
        assert response.headers["content-type"].startswith("application/json")
        detail = response.json()["detail"]
        assert detail["code"] == "github_sync_failed"
        assert "模拟 GitHub 同步异常" in detail["message"]
        after = client.get("/api/kanban", params=params).json()
        assert [item["id"] for item in after] == [item["id"] for item in before]
        assert after[0]["github_issue_deleted"] is True
