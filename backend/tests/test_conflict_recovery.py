import conflict_recovery


def test_preflight_reports_reusable_dependencies_and_tools(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    worktree = tmp_path / "worktree"
    (repo / ".venv").mkdir(parents=True)
    (repo / "node_modules").mkdir()
    worktree.mkdir()
    (worktree / "node_modules").mkdir()
    monkeypatch.setattr(
        conflict_recovery.shutil,
        "which",
        lambda name: f"C:/tools/{name}" if name == "node" else None,
    )

    summary = conflict_recovery.preflight(
        repo, worktree, linked=("node_modules",),
    )

    assert summary == "，".join([
        ".venv 未发现", "node_modules 就绪", "node 可用", "npm 未发现",
        "已联接 node_modules",
    ])


def test_transient_matches_only_retryable_transport_failures():
    for message in (
        "HTTP 502 Bad Gateway",
        "connection reset by peer",
        "could not resolve host: github.com",
        "网络超时，请重试",
    ):
        assert conflict_recovery.transient(message) is True
    for message in ("HTTP 422 invalid review", "merge conflict", "assertion failed"):
        assert conflict_recovery.transient(message) is False
