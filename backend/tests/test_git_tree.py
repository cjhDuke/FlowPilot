import sqlite3
import subprocess
from contextlib import closing, contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import git_tree


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                            text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def repository(tmp_path):
    repo = tmp_path / "demo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "FlowPilot Test")
    git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("initial\n", encoding="utf-8")
    git(repo, "add", "README.md")
    git(repo, "commit", "-m", "initial commit")
    git(repo, "branch", "feature/topology")
    git(repo, "switch", "feature/topology")
    (repo / "feature.txt").write_text("feature\n", encoding="utf-8")
    git(repo, "add", "feature.txt")
    git(repo, "commit", "-m", "add topology view")
    git(repo, "switch", "main")
    (repo / "main.txt").write_text("main\n", encoding="utf-8")
    git(repo, "add", "main.txt")
    git(repo, "commit", "-m", "advance main")
    git(repo, "remote", "add", "origin", "https://example.com/demo.git")
    git(repo, "update-ref", "refs/remotes/origin/main", "main")
    git(repo, "update-ref", "refs/remotes/origin/feature/topology", "feature/topology")
    git(repo, "config", "branch.main.remote", "origin")
    git(repo, "config", "branch.main.merge", "refs/heads/main")
    git(repo, "config", "branch.feature/topology.remote", "origin")
    git(repo, "config", "branch.feature/topology.merge", "refs/heads/feature/topology")
    worktree = tmp_path / "feature-worktree"
    git(repo, "worktree", "add", str(worktree), "feature/topology")
    return repo, worktree


def test_overview_and_worktrees(repository):
    repo, worktree = repository
    (worktree / "draft.txt").write_text("uncommitted\n", encoding="utf-8")

    info = git_tree.overview(str(repo))

    assert info["name"] == "demo"
    assert info["path"] == str(repo)
    assert info["key"] == str(repo)
    assert info["head"]["branch"] == "main"
    assert info["upstream"] == "origin/main"
    assert {ref["name"] for ref in info["refs"]} >= {
        "main", "feature/topology", "origin/main", "origin/feature/topology",
    }
    assert len(info["worktrees"]) == 2
    feature_tree = next(item for item in info["worktrees"] if item["branch"] == "feature/topology")
    assert feature_tree["path"] == str(worktree)
    assert feature_tree["dirty"] == 1
    assert feature_tree["label"] == "WT1"
    assert "HEAD" not in feature_tree
    assert feature_tree["head"].startswith(feature_tree["short"])


def test_commits_and_commit_detail(repository):
    repo, _ = repository

    history = git_tree.commits(repo=str(repo), ref="refs/heads/main")
    assert [item["subject"] for item in history["commits"]][:2] == [
        "advance main", "initial commit",
    ]
    assert history["has_more"] is False

    feature = git_tree.commits(repo=str(repo), ref="refs/heads/feature/topology")
    assert feature["commits"][0]["subject"] == "add topology view"
    detail = git_tree.commit_detail(repo=str(repo), sha=feature["commits"][0]["sha"])
    assert detail["subject"] == "add topology view"
    assert [item["path"] for item in detail["files"]] == ["feature.txt"]
    assert detail["additions"] == 1
    assert "+feature" in detail["patch"]

    searched = git_tree.commits(repo=str(repo), query="topology")
    assert len(searched["commits"]) == 1


def test_topology_contains_branch_pointers_and_upstream(repository):
    repo, worktree = repository
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    git_tree.init(connection)

    data = git_tree.topology(connection, repo=str(worktree))

    assert data["main"] == "main"
    assert data["key"] == str(repo)
    assert len(data["worktrees"]) == 2
    lane = next(item for item in data["lanes"] if item["branch"] == "feature/topology")
    assert lane["ahead"] == 1
    assert lane["behind"] == 1
    assert lane["merged"] is False
    assert lane["worktree"] == str(worktree)
    assert lane["upstream"] == "origin/feature/topology"
    assert lane["up_ahead"] == 0
    assert {ref["name"] for ref in lane["pointers"]} == {"origin/feature/topology"}
    assert lane["commits"][0]["subject"] == "add topology view"


def test_topology_marks_merged_remote_refs_but_keeps_main_remote(repository):
    repo, _ = repository
    root = git(repo, "rev-list", "--max-parents=0", "HEAD")
    git(repo, "update-ref", "refs/remotes/origin/merged-old", root)
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    git_tree.init(connection)

    data = git_tree.topology(connection, repo=str(repo))

    assert "origin/merged-old" in data["merged_remote_refs"]
    assert "origin/main" not in data["merged_remote_refs"]
    assert "origin/feature/topology" not in data["merged_remote_refs"]


def test_rejects_missing_folder_and_invalid_ref(repository):
    repo, _ = repository
    with pytest.raises(git_tree.GitError, match="文件夹不存在"):
        git_tree.overview(str(repo / "missing"))
    with pytest.raises(git_tree.GitError, match="不合法"):
        git_tree.commits(repo=str(repo), ref="--all")
    with pytest.raises(git_tree.GitError, match="提交编号"):
        git_tree.commit_detail(repo=str(repo), sha="not-a-sha")


@pytest.fixture
def service(tmp_path):
    database = tmp_path / "git.sqlite3"

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def make_app():
        app = FastAPI()
        with connect() as conn:
            git_tree.init(conn)
        git_tree.register(app, connect)
        return TestClient(app)

    return make_app


def test_api_notes_persist_per_repository(repository, service):
    repo, _ = repository
    make_app = service
    with make_app() as client:
        overview = client.get("/api/git/overview", params={"repo": str(repo)})
        assert overview.status_code == 200
        assert overview.json()["name"] == "demo"

        saved = client.put("/api/git/topology/notes", json={
            "repo": str(repo), "branch": "feature/topology",
            "agent": "Codex", "status": "testing", "note": "等待联调",
        })
        assert saved.status_code == 204

        graph = client.get("/api/git/topology", params={"repo": str(repo)}).json()
        lane = next(item for item in graph["lanes"] if item["branch"] == "feature/topology")
        assert lane["agent"] == "Codex"
        assert lane["status"] == "testing"
        assert lane["note"] == "等待联调"

    with make_app() as restarted:
        graph = restarted.get("/api/git/topology", params={"repo": str(repo)}).json()
        lane = next(item for item in graph["lanes"] if item["branch"] == "feature/topology")
        assert lane["agent"] == "Codex"


def test_api_rejects_unknown_repository(repository, service):
    repo, _ = repository
    with service() as client:
        response = client.get("/api/git/overview", params={"repo": str(repo / "missing")})
        assert response.status_code == 422
        assert "文件夹不存在" in response.json()["detail"]


def test_graph_pages_preserve_real_parents(repository):
    repo, wt = repository
    first = git_tree.graph(str(wt), limit=2)
    assert first["truncated"]
    second = git_tree.graph(str(repo), skip=2)
    assert not second["truncated"]
    root, = second["commits"]
    assert all(c["parents"] == [root["sha"]] for c in first["commits"])
    refs = git_tree.commit_detail(str(wt), git(wt, "rev-parse", "HEAD"))["refs"]
    assert {"group": "branch", "name": "feature/topology"} in refs


def test_create_and_delete_branch(repository):
    repo, _ = repository
    root = git(repo, "rev-list", "--max-parents=0", "HEAD")

    created = git_tree.create_branch(str(repo), "topic/read-only", root)
    assert created["branch"] == "topic/read-only"
    assert git(repo, "rev-parse", "topic/read-only") == root
    with pytest.raises(git_tree.GitError, match="已经存在"):
        git_tree.create_branch(str(repo), "topic/read-only", root)
    with pytest.raises(git_tree.GitError, match="不能删除集成主线"):
        git_tree.delete_branch(sqlite3.connect(":memory:"), str(repo), "main")

    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    git_tree.init(connection)
    assert git_tree.delete_branch(connection, str(repo), "topic/read-only")["branch"] == (
        "topic/read-only"
    )
    assert git(repo, "branch", "--list", "topic/read-only") == ""


def test_delete_protects_checked_out_and_unmerged_branches(repository):
    repo, _ = repository
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    git_tree.init(connection)

    with pytest.raises(git_tree.GitError, match="正在 WT1 中检出"):
        git_tree.delete_branch(connection, str(repo), "feature/topology")

    git(repo, "branch", "topic/unmerged", "feature/topology")
    with pytest.raises(git_tree.GitError, match="尚未合并到当前 HEAD"):
        git_tree.delete_branch(connection, str(repo), "topic/unmerged")
    assert git_tree.delete_branch(connection, str(repo), "topic/unmerged", force=True)


def test_merge_branch_into_target_worktree(repository):
    repo, _ = repository

    result = git_tree.merge_branch(str(repo), source="feature/topology", target="main")

    assert result["action"] == "merge"
    assert result["target"] == "main"
    assert result["short"] == git(repo, "rev-parse", "--short", "HEAD")
    assert git(repo, "merge-base", "--is-ancestor", "feature/topology", "main") == ""
    assert "Merge" in result["subject"] or "合并" in result["subject"]


def test_rebase_branch_in_source_worktree(repository):
    repo, worktree = repository

    result = git_tree.rebase_branch(str(repo), source="feature/topology", target="main")

    assert result["action"] == "rebase"
    assert result["worktree"] == str(worktree)
    assert git(repo, "merge-base", "--is-ancestor", "main", "feature/topology") == ""
    assert git(worktree, "branch", "--show-current") == "feature/topology"


def test_operations_reject_dirty_worktree(repository):
    repo, worktree = repository
    (worktree / "draft.txt").write_text("pending\n", encoding="utf-8")

    with pytest.raises(git_tree.GitError, match="未提交改动"):
        git_tree.rebase_branch(str(repo), source="feature/topology", target="main")


def test_api_branch_create_and_delete(repository, service):
    repo, _ = repository
    with service() as client:
        created = client.post("/api/git/branches", json={
            "repo": str(repo), "name": "api/topic", "start": "HEAD",
        })
        assert created.status_code == 201
        assert created.json()["branch"] == "api/topic"

        removed = client.post("/api/git/branches/delete", json={
            "repo": str(repo), "branch": "api/topic",
        })
        assert removed.status_code == 200
        assert removed.json()["branch"] == "api/topic"


def test_api_merge_and_rebase_operations(repository, service):
    repo, _ = repository
    with service() as client:
        merged = client.post("/api/git/operations", json={
            "repo": str(repo), "action": "merge",
            "source": "feature/topology", "target": "main",
        })
        assert merged.status_code == 200
        assert merged.json()["action"] == "merge"
        assert merged.json()["target"] == "main"

        rebased = client.post("/api/git/operations", json={
            "repo": str(repo), "action": "rebase",
            "source": "feature/topology", "target": "main",
        })
        assert rebased.status_code == 200
        assert rebased.json()["action"] == "rebase"
