import subprocess

import pytest
from fastapi.testclient import TestClient

import git_tree
from main import create_app


def git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def configure(repo):
    git(repo, "config", "user.name", "FlowPilot Test")
    git(repo, "config", "user.email", "test@example.com")


def commit(repo, filename, content, message):
    (repo / filename).write_text(content, encoding="utf-8")
    git(repo, "add", filename)
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def remote_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWPILOT_GIT_PROXY", "direct")
    bare = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(bare)],
        check=True, capture_output=True,
    )
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(bare), str(seed)],
                   check=True, capture_output=True)
    configure(seed)
    commit(seed, "README.md", "initial\n", "initial commit")
    git(seed, "push", "-u", "origin", "main")
    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(bare), str(local)],
                   check=True, capture_output=True)
    configure(local)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", str(bare), str(other)],
                   check=True, capture_output=True)
    configure(other)
    return bare, local, other


def test_sync_remote_to_local_fast_forwards_only_local(remote_repo):
    bare, local, other = remote_repo
    remote_sha = commit(other, "remote.txt", "from remote\n", "remote change")
    git(other, "push", "origin", "main")
    before = git(local, "rev-parse", "main")

    result = git_tree.sync_branch(
        repo=str(local), branch="main", remote="origin", direction="remote-to-local",
    )

    assert result["before"] == before
    assert result["after"] == remote_sha
    assert result["remote_after"] == remote_sha
    assert result["ahead"] == 0 and result["behind"] == 0
    assert [step["action"] for step in result["steps"]] == ["fetch", "fast-forward"]
    assert result["steps"][-1]["status"] == "success"
    assert git(local, "rev-parse", "main") == remote_sha
    assert (local / "remote.txt").read_text(encoding="utf-8") == "from remote\n"
    assert git(bare, "rev-parse", "main") == remote_sha


def test_sync_local_to_remote_pushes_without_force(remote_repo):
    bare, local, _ = remote_repo
    remote_before = git(bare, "rev-parse", "main")
    local_sha = commit(local, "local.txt", "from local\n", "local change")

    result = git_tree.sync_branch(
        repo=str(local), branch="main", remote="origin", direction="local-to-remote",
    )

    assert result["before"] == local_sha
    assert result["remote_before"] == remote_before
    assert result["remote_after"] == local_sha
    assert result["steps"][-1]["action"] == "push"
    assert result["steps"][-1]["status"] == "success"
    assert git(bare, "rev-parse", "main") == local_sha
    assert git(local, "rev-parse", "main") == local_sha
    assert git(local, "rev-parse", "origin/main") == local_sha


def test_sync_local_to_remote_stops_when_remote_is_ahead(remote_repo):
    bare, local, other = remote_repo
    remote_sha = commit(other, "remote.txt", "remote\n", "remote change")
    git(other, "push", "origin", "main")
    local_before = git(local, "rev-parse", "main")

    with pytest.raises(git_tree.GitError, match="尚未包含"):
        git_tree.sync_branch(
            repo=str(local), branch="main", remote="origin", direction="local-to-remote",
        )

    assert git(bare, "rev-parse", "main") == remote_sha
    assert git(local, "rev-parse", "main") == local_before


def test_sync_uses_configured_upstream_branch_in_both_directions(remote_repo):
    bare, local, other = remote_repo
    git(local, "switch", "-c", "topic/local")
    commit(local, "topic.txt", "topic\n", "topic commit")
    git(local, "push", "-u", "origin", "topic/local:topic/remote")
    git(local, "branch", "--set-upstream-to=origin/topic/remote", "topic/local")
    local_sha = commit(local, "topic-2.txt", "topic 2\n", "second topic commit")

    pushed = git_tree.sync_branch(
        repo=str(local), branch="topic/local", remote="origin", direction="local-to-remote",
    )

    assert pushed["remote_branch"] == "topic/remote"
    assert git(bare, "rev-parse", "refs/heads/topic/remote") == local_sha
    assert git(local, "rev-parse", "origin/topic/remote") == local_sha

    git(other, "fetch", "origin")
    git(other, "switch", "-c", "topic/remote", "--track", "origin/topic/remote")
    remote_sha = commit(other, "from-remote.txt", "remote\n", "remote topic commit")
    git(other, "push", "origin", "topic/remote")

    pulled = git_tree.sync_branch(
        repo=str(local), branch="topic/local", remote="origin", direction="remote-to-local",
    )

    assert pulled["remote_branch"] == "topic/remote"
    assert pulled["after"] == remote_sha
    assert git(local, "rev-parse", "topic/local") == remote_sha
    assert git(local, "rev-parse", "--abbrev-ref", "topic/local@{upstream}") == (
        "origin/topic/remote"
    )


def test_sync_both_pulls_then_pushes(remote_repo):
    bare, local, other = remote_repo
    remote_sha = commit(other, "remote.txt", "remote\n", "remote commit")
    git(other, "push", "origin", "main")

    pulled = git_tree.sync_branch(
        repo=str(local), branch="main", remote="origin", direction="both",
    )
    assert pulled["after"] == remote_sha
    assert pulled["remote_after"] == remote_sha
    assert [step["action"] for step in pulled["steps"]] == ["fetch", "fast-forward", "push"]
    assert [step["status"] for step in pulled["steps"]] == ["success", "success", "none"]

    local_sha = commit(local, "local.txt", "local\n", "local commit")
    pushed = git_tree.sync_branch(
        repo=str(local), branch="main", remote="origin", direction="both",
    )
    assert pushed["after"] == local_sha
    assert pushed["remote_after"] == local_sha
    assert [step["action"] for step in pushed["steps"]] == ["fetch", "fast-forward", "push"]
    assert [step["status"] for step in pushed["steps"]] == ["success", "none", "success"]
    assert git(bare, "rev-parse", "main") == local_sha


def test_sync_both_stops_on_diverged_branches_without_force(remote_repo):
    bare, local, other = remote_repo
    local_sha = commit(local, "local.txt", "local\n", "local commit")
    remote_sha = commit(other, "remote.txt", "remote\n", "remote commit")
    git(other, "push", "origin", "main")

    with pytest.raises(git_tree.GitError, match="已经分叉"):
        git_tree.sync_branch(
            repo=str(local), branch="main", remote="origin", direction="both",
        )

    assert git(local, "rev-parse", "main") == local_sha
    assert git(bare, "rev-parse", "main") == remote_sha


def test_sync_remote_blocks_dirty_worktree(remote_repo):
    bare, local, other = remote_repo
    remote_sha = commit(other, "remote.txt", "remote\n", "remote commit")
    git(other, "push", "origin", "main")
    before = git(local, "rev-parse", "main")
    (local / "draft.txt").write_text("uncommitted\n", encoding="utf-8")

    with pytest.raises(git_tree.GitError, match="未提交改动"):
        git_tree.sync_branch(
            repo=str(local), branch="main", remote="origin", direction="remote-to-local",
        )

    assert git(local, "rev-parse", "main") == before
    assert git(bare, "rev-parse", "main") == remote_sha


def test_sync_remote_updates_unchecked_out_branch_ref(remote_repo):
    bare, local, other = remote_repo
    initial = git(local, "rev-parse", "main")
    git(local, "branch", "topic/async", initial)
    git(local, "push", "-u", "origin", "topic/async")
    git(other, "fetch", "origin")
    git(other, "switch", "-c", "topic/async", "--track", "origin/topic/async")
    remote_sha = commit(other, "async.txt", "async\n", "async change")
    git(other, "push", "origin", "topic/async")

    result = git_tree.sync_branch(
        repo=str(local), branch="topic/async", remote="origin",
        direction="remote-to-local",
    )

    assert result["after"] == remote_sha
    assert git(local, "rev-parse", "topic/async") == remote_sha
    assert git(local, "branch", "--show-current") == "main"
    assert git(local, "rev-parse", "main") == initial
    assert not (local / "async.txt").exists()


def test_sync_both_creates_missing_remote_branch_with_upstream(remote_repo):
    bare, local, _ = remote_repo
    git(local, "switch", "-c", "topic/new")
    local_sha = commit(local, "new.txt", "new\n", "new branch commit")

    result = git_tree.sync_branch(
        repo=str(local), branch="topic/new", remote="origin", direction="both",
    )

    assert result["remote_before"] == ""
    assert result["remote_after"] == local_sha
    assert [step["status"] for step in result["steps"]] == ["success", "skipped", "success"]
    assert git(bare, "rev-parse", "refs/heads/topic/new") == local_sha
    assert git(local, "rev-parse", "--abbrev-ref", "topic/new@{upstream}") == (
        "origin/topic/new"
    )


def test_sync_branch_api_records_operation(remote_repo, tmp_path):
    _, local, other = remote_repo
    remote_sha = commit(other, "remote.txt", "remote\n", "remote commit")
    git(other, "push", "origin", "main")
    database = tmp_path / "sync.sqlite3"

    with TestClient(create_app(database)) as client:
        response = client.post("/api/git/branches/sync", json={
            "repo": str(local), "branch": "main", "remote": "origin",
            "direction": "remote-to-local",
        })
        assert response.status_code == 200, response.text
        assert response.json()["after"] == remote_sha

        log = client.get("/api/git/operations/log", params={"repo": str(local)}).json()
        assert log["entries"][0]["action"] == "branch-sync"
        assert log["entries"][0]["status"] == "success"


def test_remote_only_branch_is_listed_and_created_by_sync(remote_repo, tmp_path):
    _, local, other = remote_repo
    git(other, "switch", "-c", "feat/remote-only")
    remote_sha = commit(other, "remote-only.txt", "from remote\n", "remote-only commit")
    git(other, "push", "origin", "feat/remote-only")
    assert git(local, "branch", "--list", "feat/remote-only") == ""
    ref = "refs/remotes/origin/feat/remote-only"
    assert git(local, "for-each-ref", "--format=%(refname)", ref) == ""

    with TestClient(create_app(tmp_path / "remote-branches.sqlite3")) as client:
        response = client.get("/api/git/remotes/branches", params={
            "repo": str(local), "remote": "origin",
        })
        assert response.status_code == 200, response.text
        assert "feat/remote-only" in response.json()["branches"]
    assert git(local, "for-each-ref", "--format=%(refname)", ref) == ""

    result = git_tree.sync_branch(
        repo=str(local), branch="feat/remote-only", remote="origin",
        direction="both",
    )

    assert any(step["action"] == "create" and step["status"] == "success"
               for step in result["steps"])
    assert "已从 origin/feat/remote-only 创建本地分支" in result["message"]
    assert git(local, "rev-parse", "refs/heads/feat/remote-only") == remote_sha
    assert git(local, "rev-parse", "--abbrev-ref", "feat/remote-only@{upstream}") == (
        "origin/feat/remote-only"
    )
    assert git(local, "rev-parse", "--abbrev-ref", "HEAD") == "main"


def test_sync_branch_rejects_push_when_local_branch_is_missing(remote_repo):
    _, local, other = remote_repo
    git(other, "switch", "-c", "feat/remote-only")
    commit(other, "remote-only.txt", "from remote\n", "remote-only commit")
    git(other, "push", "origin", "feat/remote-only")

    with pytest.raises(git_tree.GitError, match="本地没有分支"):
        git_tree.sync_branch(
            repo=str(local), branch="feat/remote-only", remote="origin",
            direction="local-to-remote",
        )

    assert git(local, "branch", "--list", "feat/remote-only") == ""


@pytest.fixture
def fork_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWPILOT_GIT_PROXY", "direct")
    upstream = tmp_path / "upstream.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(upstream)],
        check=True, capture_output=True,
    )
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(upstream), str(seed)],
                   check=True, capture_output=True)
    configure(seed)
    commit(seed, "README.md", "initial\n", "initial commit")
    git(seed, "push", "-u", "origin", "main")
    fork = tmp_path / "fork.git"
    subprocess.run(["git", "clone", "--bare", str(upstream), str(fork)],
                   check=True, capture_output=True)
    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(fork), str(local)],
                   check=True, capture_output=True)
    configure(local)
    git(local, "remote", "add", "upstream", str(upstream))
    upstream_writer = tmp_path / "upstream_writer"
    subprocess.run(["git", "clone", str(upstream), str(upstream_writer)],
                   check=True, capture_output=True)
    configure(upstream_writer)
    fork_writer = tmp_path / "fork_writer"
    subprocess.run(["git", "clone", str(fork), str(fork_writer)],
                   check=True, capture_output=True)
    configure(fork_writer)
    return upstream, fork, local, upstream_writer, fork_writer


def test_fork_sync_fast_forwards_fork_and_then_local_can_pull(fork_repo):
    upstream, fork, local, upstream_writer, _ = fork_repo
    upstream_sha = commit(
        upstream_writer, "upstream.txt", "from upstream\n", "upstream change",
    )
    git(upstream_writer, "push", "origin", "main")
    local_before = git(local, "rev-parse", "main")

    result = git_tree.sync_fork(
        repo=str(local), branch="main",
        fork_remote="origin", upstream_remote="upstream",
    )

    assert result["state"] == "synced"
    assert result["after"] == upstream_sha
    assert result["upstream"] == upstream_sha
    assert result["ahead"] == 0 and result["behind"] == 0
    assert [step["action"] for step in result["steps"]] == ["fetch", "push"]
    assert git(fork, "rev-parse", "main") == upstream_sha
    assert git(local, "rev-parse", "main") == local_before
    assert git(local, "rev-parse", "origin/main") == upstream_sha

    pulled = git_tree.sync_branch(
        repo=str(local), branch="main", remote="origin", direction="remote-to-local",
    )
    assert pulled["after"] == upstream_sha
    assert git(local, "rev-parse", "main") == upstream_sha


def test_fork_sync_reports_ahead_without_pushing_upstream(fork_repo):
    upstream, fork, local, _, fork_writer = fork_repo
    fork_sha = commit(fork_writer, "fork.txt", "from fork\n", "fork change")
    git(fork_writer, "push", "origin", "main")
    upstream_before = git(upstream, "rev-parse", "main")

    result = git_tree.sync_fork(
        repo=str(local), branch="main",
        fork_remote="origin", upstream_remote="upstream",
    )

    assert result["state"] == "ahead"
    assert result["ahead"] == 1
    assert result["after"] == fork_sha
    assert result["steps"][-1]["status"] == "skipped"
    assert git(upstream, "rev-parse", "main") == upstream_before
    assert git(fork, "rev-parse", "main") == fork_sha


def test_fork_sync_stops_on_diverged_fork_without_writes(fork_repo):
    upstream, fork, local, upstream_writer, fork_writer = fork_repo
    commit(upstream_writer, "upstream.txt", "upstream\n", "upstream change")
    git(upstream_writer, "push", "origin", "main")
    commit(fork_writer, "fork.txt", "fork\n", "fork change")
    git(fork_writer, "push", "origin", "main")
    upstream_before = git(upstream, "rev-parse", "main")
    fork_before = git(fork, "rev-parse", "main")

    with pytest.raises(git_tree.GitError, match="已经分叉"):
        git_tree.sync_fork(
            repo=str(local), branch="main",
            fork_remote="origin", upstream_remote="upstream",
        )

    assert git(upstream, "rev-parse", "main") == upstream_before
    assert git(fork, "rev-parse", "main") == fork_before


def test_fork_sync_api_records_operation(fork_repo, tmp_path):
    _, fork, local, upstream_writer, _ = fork_repo
    upstream_sha = commit(
        upstream_writer, "upstream.txt", "from upstream\n", "upstream change",
    )
    git(upstream_writer, "push", "origin", "main")
    database = tmp_path / "fork-sync.sqlite3"

    with TestClient(create_app(database)) as client:
        response = client.post("/api/git/fork/sync", json={
            "repo": str(local), "branch": "main",
            "fork_remote": "origin", "upstream_remote": "upstream",
        })
        assert response.status_code == 200, response.text
        assert response.json()["after"] == upstream_sha
        assert git(fork, "rev-parse", "main") == upstream_sha

        log = client.get("/api/git/operations/log", params={"repo": str(local)}).json()
        assert log["entries"][0]["action"] == "fork-sync"
        assert log["entries"][0]["status"] == "success"


def test_fork_main_sync_updates_origin_and_local_main_in_one_operation(fork_repo):
    upstream, fork, local, upstream_writer, _ = fork_repo
    upstream_sha = commit(
        upstream_writer, "upstream.txt", "from upstream\n", "upstream change",
    )
    git(upstream_writer, "push", "origin", "main")

    result = git_tree.sync_fork_main(
        repo=str(local), fork_remote="origin", upstream_remote="upstream",
    )

    assert result["state"] == "synced"
    assert result["upstream"] == upstream_sha
    assert result["fork_before"] != upstream_sha
    assert result["fork_after"] == upstream_sha
    assert result["local_after"] == upstream_sha
    assert [step["action"] for step in result["steps"]] == ["fetch", "push", "local"]
    assert git(fork, "rev-parse", "main") == upstream_sha
    assert git(local, "rev-parse", "main") == upstream_sha
    assert git(local, "rev-parse", "origin/main") == upstream_sha
    assert (local / "upstream.txt").read_text(encoding="utf-8") == "from upstream\n"

    repeated = git_tree.sync_fork_main(
        repo=str(local), fork_remote="origin", upstream_remote="upstream",
    )
    assert repeated["state"] == "up_to_date"
    assert [step["action"] for step in repeated["steps"]] == ["fetch", "sync"]


def test_fork_main_sync_updates_local_main_without_switching_current_worktree(fork_repo):
    _, fork, local, upstream_writer, _ = fork_repo
    git(local, "checkout", "-b", "feature/current")
    feature_before = git(local, "rev-parse", "HEAD")
    upstream_sha = commit(
        upstream_writer, "upstream.txt", "from upstream\n", "upstream change",
    )
    git(upstream_writer, "push", "origin", "main")

    result = git_tree.sync_fork_main(
        repo=str(local), fork_remote="origin", upstream_remote="upstream",
    )

    assert result["local_after"] == upstream_sha
    assert git(local, "rev-parse", "main") == upstream_sha
    assert git(local, "rev-parse", "HEAD") == feature_before
    assert git(local, "branch", "--show-current") == "feature/current"
    assert git(fork, "rev-parse", "main") == upstream_sha


def test_fork_main_sync_preflights_local_and_does_not_push_when_local_diverged(fork_repo):
    upstream, fork, local, upstream_writer, _ = fork_repo
    commit(local, "local.txt", "local\n", "local change")
    commit(upstream_writer, "upstream.txt", "upstream\n", "upstream change")
    git(upstream_writer, "push", "origin", "main")
    fork_before = git(fork, "rev-parse", "main")
    local_before = git(local, "rev-parse", "main")

    with pytest.raises(git_tree.GitError, match="已分叉"):
        git_tree.sync_fork_main(
            repo=str(local), fork_remote="origin", upstream_remote="upstream",
        )

    assert git(fork, "rev-parse", "main") == fork_before
    assert git(local, "rev-parse", "main") == local_before
    assert git(upstream, "rev-parse", "main") != fork_before


def test_fork_main_sync_rejects_dirty_main_worktree_before_push(fork_repo):
    _, fork, local, upstream_writer, _ = fork_repo
    commit(upstream_writer, "upstream.txt", "upstream\n", "upstream change")
    git(upstream_writer, "push", "origin", "main")
    fork_before = git(fork, "rev-parse", "main")
    (local / "README.md").write_text("dirty\n", encoding="utf-8")

    with pytest.raises(git_tree.GitError, match="未提交改动"):
        git_tree.sync_fork_main(
            repo=str(local), fork_remote="origin", upstream_remote="upstream",
        )

    assert git(fork, "rev-parse", "main") == fork_before
    assert git(local, "rev-parse", "main") == fork_before


def test_fork_main_sync_api_records_operation(fork_repo, tmp_path):
    _, fork, local, upstream_writer, _ = fork_repo
    upstream_sha = commit(
        upstream_writer, "upstream.txt", "from upstream\n", "upstream change",
    )
    git(upstream_writer, "push", "origin", "main")
    database = tmp_path / "sync-main.sqlite3"

    with TestClient(create_app(database)) as client:
        response = client.post("/api/git/fork/sync-main", json={
            "repo": str(local),
            "fork_remote": "origin", "upstream_remote": "upstream",
        })
        assert response.status_code == 200, response.text
        assert response.json()["local_after"] == upstream_sha
        assert git(fork, "rev-parse", "main") == upstream_sha
        assert git(local, "rev-parse", "main") == upstream_sha

        log = client.get("/api/git/operations/log", params={"repo": str(local)}).json()
        assert log["entries"][0]["action"] == "sync-main"
        assert log["entries"][0]["status"] == "success"


def test_claim_worktree_syncs_fork_origin_and_local_main_from_upstream(fork_repo):
    upstream, fork, local, upstream_writer, _ = fork_repo
    upstream_sha = commit(
        upstream_writer, "upstream.txt", "from upstream\n", "upstream change",
    )
    git(upstream_writer, "push", "origin", "main")
    fork_before = git(fork, "rev-parse", "main")
    local_before = git(local, "rev-parse", "main")
    assert fork_before != upstream_sha and local_before != upstream_sha

    created = git_tree.claim_worktree(
        repo=str(local), branch="feat/sync-claim",
        path=str(local.parent / "claim-sync"), sync_main=True,
    )

    assert git(fork, "rev-parse", "main") == upstream_sha
    assert git(local, "rev-parse", "main") == upstream_sha
    assert git(local, "rev-parse", "origin/main") == upstream_sha
    assert git(created["path"], "rev-parse", "HEAD") == upstream_sha
    assert git(created["path"], "show", "HEAD:upstream.txt") == "from upstream"
    assert created["main_sha"] == upstream_sha
    assert created["upstream"] == "upstream/main"
    assert created["upstream_sha"] == upstream_sha


def test_claim_worktree_does_not_write_when_fork_main_diverged(fork_repo):
    upstream, fork, local, upstream_writer, fork_writer = fork_repo
    commit(upstream_writer, "upstream.txt", "upstream\n", "upstream change")
    git(upstream_writer, "push", "origin", "main")
    commit(fork_writer, "fork.txt", "fork\n", "fork change")
    git(fork_writer, "push", "origin", "main")
    fork_before = git(fork, "rev-parse", "main")
    local_before = git(local, "rev-parse", "main")
    target = local.parent / "claim-diverged"

    with pytest.raises(git_tree.GitError, match="已分叉"):
        git_tree.claim_worktree(
            repo=str(local), branch="feat/sync-claim",
            path=str(target), sync_main=True,
        )

    assert git(fork, "rev-parse", "main") == fork_before
    assert git(local, "rev-parse", "main") == local_before
    assert not target.exists()


def test_fork_branches_lists_remote_only_branch_without_touching_local_refs(
    fork_repo, tmp_path,
):
    upstream, fork, local, upstream_writer, _ = fork_repo
    git(upstream_writer, "branch", "feat/local-cuda-triton")
    git(upstream_writer, "push", "origin", "feat/local-cuda-triton")
    ref = "refs/remotes/upstream/feat/local-cuda-triton"
    assert git(local, "for-each-ref", "--format=%(refname)", ref) == ""

    with TestClient(create_app(tmp_path / "fork-branches.sqlite3")) as client:
        response = client.get("/api/git/fork/branches", params={
            "repo": str(local), "fork_remote": "origin", "upstream_remote": "upstream",
        })
        assert response.status_code == 200, response.text
        result = response.json()

    assert "feat/local-cuda-triton" in result["branches"]
    assert "feat/local-cuda-triton" in result["upstream_branches"]
    assert "feat/local-cuda-triton" not in result["fork_branches"]
    assert result["errors"] == {}
    assert git(local, "for-each-ref", "--format=%(refname)", ref) == ""

    synced = git_tree.sync_fork(
        repo=str(local), branch="feat/local-cuda-triton",
        fork_remote="origin", upstream_remote="upstream",
    )
    assert synced["state"] == "synced"
    assert git(fork, "rev-parse", "refs/heads/feat/local-cuda-triton") == git(
        upstream, "rev-parse", "refs/heads/feat/local-cuda-triton",
    )
