from pathlib import Path
import subprocess

import pytest

import conflict_agent as ca
import conflict_batch_integration as bi
import conflict_report
from test_conflict_resolution import _client


def _git(path, *args):
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        text=True, capture_output=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


def _merge_repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.test")
    (root / "sample.py").write_text("VALUE = 0\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "base")
    base = _git(root, "rev-parse", "HEAD")
    heads = {}
    for number in (1, 2):
        _git(root, "checkout", "-q", "-b", f"pr/{number}", base)
        (root / "sample.py").write_text(
            f"VALUE = {number}\n", encoding="utf-8",
        )
        _git(root, "commit", "-am", f"PR {number}")
        heads[number] = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "main")
    return root, base, heads


def test_inspect_merges_requires_independent_merge_commit_and_conflict_evidence(
    tmp_path,
):
    root, base, heads = _merge_repo(tmp_path)
    _git(root, "checkout", "-q", "-b", "integration", base)
    _git(root, "merge", "--no-ff", heads[1], "-m", "Merge PR #1")
    merged = subprocess.run(
        ["git", "-C", str(root), "merge", "--no-ff", "--no-commit", heads[2]],
        text=True, capture_output=True,
    )
    assert merged.returncode != 0
    (root / "sample.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(root, "add", "sample.py")
    _git(root, "commit", "-m", "Merge PR #2 and resolve conflict")
    items = [
        {"id": f"pr-{number}", "pr_number": number, "pr_head_sha": heads[number]}
        for number in (1, 2)
    ]
    evidence = bi.inspect_merges(root, base, items)
    assert evidence["all_merged"] is True
    assert evidence["clean"] is True
    by_pr = {item["pr_number"]: item for item in evidence["merges"]}
    assert by_pr[1]["merge_commit"]
    assert heads[2] in by_pr[2]["merge_parents"]
    assert by_pr[2]["changed_files"] == ["sample.py"]
    assert by_pr[2]["conflict_files"] == ["sample.py"]
    assert by_pr[2]["conflict_resolved"] is True
    assert by_pr[2]["merge_parents"][0] != heads[2]

    _git(root, "checkout", "-q", "-b", "fast-forward-only", base)
    _git(root, "merge", "--ff-only", heads[1])
    short = bi.inspect_merges(root, base, [items[0]])
    assert short["all_merged"] is False
    assert "独立" in short["merges"][0]["error"]


def test_publish_target_refuses_when_remote_target_advanced(tmp_path):
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "--bare")
    root, base, heads = _merge_repo(tmp_path)
    _git(root, "remote", "add", "origin", str(remote))
    _git(root, "push", "origin", "main:main")
    _git(root, "checkout", "-q", "-b", "integration", base)
    _git(root, "merge", "--no-ff", heads[1], "-m", "Merge PR #1")
    integration_head = _git(root, "rev-parse", "HEAD")

    other = tmp_path / "other"
    subprocess.run(
        ["git", "clone", str(remote), str(other)],
        check=True, capture_output=True, text=True,
    )
    _git(other, "config", "user.name", "Other")
    _git(other, "config", "user.email", "other@example.test")
    _git(other, "checkout", "-q", "-B", "main", "origin/main")
    (other / "other.txt").write_text("remote advanced\n", encoding="utf-8")
    _git(other, "add", "other.txt")
    _git(other, "commit", "-m", "advance remote")
    _git(other, "push", "origin", "main")
    advanced = _git(other, "rev-parse", "HEAD")

    with pytest.raises(bi.BatchIntegrationError, match="目标分支已变化"):
        bi.publish_target(root, "origin", "main", base, integration_head)
    assert _git(remote, "rev-parse", "refs/heads/main") == advanced


def test_batch_verification_exposes_candidate_snapshot_only(tmp_path):
    client = _client(tmp_path)
    empty = {"repo_root": str(tmp_path), "agent_session_id": ""}
    with client.app.state.connect() as conn:
        public = ca._verification_public(conn, empty)
    assert public["has_data"] is False
    assert public["status"] == "none"
    assert public["summary"] == "暂无"
    assert public["base"] == public["head"] == public["tree"] == "暂无"
    assert set(public) == {
        "status", "has_data", "summary", "base", "head", "tree", "updated",
    }

    report = {
        "status": "agent_review", "summary": "Agent 候选待验收",
        "base": "b", "head": "h", "tree": "t", "updated": "now",
    }
    with client.app.state.connect() as conn:
        conflict_report.save(conn, "agent-1", report)
        conn.commit()
        public = ca._verification_public(conn, {
            "repo_root": str(tmp_path), "agent_session_id": "agent-1",
        })
    assert public["has_data"] is True
    assert public == {
        "status": "agent_review",
        "has_data": True,
        "summary": "Agent 候选待验收",
        "base": "b",
        "head": "h",
        "tree": "t",
        "updated": "now",
    }
