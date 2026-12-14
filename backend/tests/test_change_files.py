import os
import shutil
import subprocess
import hashlib
import uuid
from pathlib import Path

import pytest

import change_files

_WORKTREE_GROUPS = {}


def git(path, *args, input_bytes=None):
    exe = shutil.which("git.exe" if os.name == "nt" else "git")
    return subprocess.run([exe, *args], cwd=path, input=input_bytes, check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


@pytest.fixture
def repo(tmp_path, request):
    root = tmp_path / "sample"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "core.autocrlf", "false")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "src").mkdir()
    (root / "src/a.txt").write_bytes(b"old\n")
    (root / ".gitignore").write_text("*.ignored\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "base")
    group = Path.home() / ".codex" / "worktrees" / f"flowpilot-files-{uuid.uuid4()}"
    _WORKTREE_GROUPS[root.resolve()] = group
    def cleanup():
        candidate = group / "sample"
        if candidate.exists():
            subprocess.run([shutil.which("git.exe" if os.name == "nt" else "git"),
                            "worktree", "remove", "--force", str(candidate)],
                           cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        git(root, "worktree", "prune")
        if group.exists():
            group.rmdir()
        _WORKTREE_GROUPS.pop(root.resolve(), None)
    request.addfinalizer(cleanup)
    return root


def make_worktree(root, head, name):
    wt = _WORKTREE_GROUPS[root.resolve()] / "sample"
    wt.parent.mkdir(parents=True, exist_ok=True)
    git(root, "worktree", "add", "--detach", str(wt), head)
    return wt


def test_validate_apply_and_diff_roundtrip(repo):
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    ops = change_files.validate(str(repo), head, [
        {"kind": "modify", "path": "src/a.txt", "sha256": hashlib.sha256(b"old\n").hexdigest(), "content": "new\n"},
        {"kind": "add", "path": "src/b.txt", "content": "added\n"},
    ])
    assert ops[0]["sha256"]
    assert ops[1]["sha256"] == ""
    assert change_files.validate(str(repo), head, ops) == ops
    wt = make_worktree(repo, head, "approved-worktree")
    candidate = change_files.apply(str(wt), head, ops)
    assert git(repo, "rev-parse", "HEAD").decode().strip() == head
    diffs = change_files.diff(str(repo), head, candidate)
    assert {d["path"] for d in diffs} == {"src/a.txt", "src/b.txt"}
    assert all(d["patch"] for d in diffs)
    change_files.check(str(wt), head, candidate)
    git(repo, "worktree", "remove", "--force", str(wt))


@pytest.mark.parametrize("op", [
    {"kind": "modify", "path": "src/a.txt", "sha256": "bad", "content": "x"},
    {"kind": "delete", "path": "src/a.txt", "content": "x", "sha256": "bad"},
    {"kind": "add", "path": "../escape", "content": "x"},
    {"kind": "add", "path": ".env", "content": "x"},
    {"kind": "modify", "path": "src/a.txt", "content": "old\n"},
    {"kind": "add", "path": ".gitattributes", "content": "x"},
    {"kind": "add", "path": "C:/outside", "content": "x"},
    {"kind": "add", "path": "src/file:stream", "content": "x"},
    {"kind": "add", "path": "src/CON.txt", "content": "x"},
    {"kind": "add", "path": "src/.git/config", "content": "x"},
    {"kind": "add", "path": ".env", "content": "x"},
    {"kind": "add", "path": "src/b", "content": "\x00"},
])
def test_validate_rejects_invalid_ops(repo, op):
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    with pytest.raises(ValueError, match="[一-鿿]"):
        change_files.validate(str(repo), head, [op])


def test_rename_and_delete(repo):
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    sha = hashlib.sha256(b"old\n").hexdigest()
    ops = change_files.validate(str(repo), head, [
        {"kind": "rename", "path": "src/a.txt", "to": "src/moved.txt", "sha256": sha},
    ])
    wt = make_worktree(repo, head, "rename-worktree")
    candidate = change_files.apply(str(wt), head, ops)
    d = change_files.diff(str(repo), head, candidate)
    assert d and d[0]["kind"] == "rename" and d[0]["to"] == "src/moved.txt"
    git(repo, "worktree", "remove", "--force", str(wt))


def test_delete_apply_and_diff(repo):
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    ops = change_files.validate(str(repo), head, [
        {"kind": "delete", "path": "src/a.txt", "sha256": hashlib.sha256(b"old\n").hexdigest()},
    ])
    wt = make_worktree(repo, head, "delete-worktree")
    candidate = change_files.apply(str(wt), head, ops)
    assert "src/a.txt" not in change_files._tree_map(wt, candidate)
    changes = change_files.diff(str(repo), head, candidate)
    assert len(changes) == 1 and changes[0]["kind"] == "delete"
    git(repo, "worktree", "remove", "--force", str(wt))


def test_validate_rejects_empty_operations(repo):
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    with pytest.raises(ValueError, match="[一-鿿]"):
        change_files.validate(str(repo), head, [])


def test_check_rejects_extra_ignored_file(repo):
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    tree = git(repo, "rev-parse", f"{head}^{{tree}}").decode().strip()
    candidate = git(repo, "commit-tree", tree, "-p", head, input_bytes=b"candidate\n").decode().strip()
    wt = make_worktree(repo, head, "extra-worktree")
    (wt / "secret.ignored").write_text("extra", encoding="utf-8")
    with pytest.raises(ValueError, match="忽略项"):
        change_files.check(str(wt), head, candidate)
