import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

import change_git


def git(path, *args, input_bytes=None):
    exe = shutil.which("git.exe" if os.name == "nt" else "git")
    return subprocess.run([exe, *args], cwd=path, input=input_bytes, check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode().strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "test")
    git(root, "config", "user.email", "test@example.invalid")
    git(root, "config", "core.autocrlf", "false")
    (root / "file.txt").write_text("base\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "base")
    return root


def candidate(root, work, content="candidate\n"):
    (work / "file.txt").write_text(content)
    git(work, "add", "file.txt")
    tree = git(work, "write-tree")
    base = git(root, "rev-parse", "HEAD")
    return git(root, "commit-tree", tree, "-p", base, input_bytes=b"candidate\n")


def test_inspect_and_target_rules(repo):
    result = change_git.inspect(str(repo), "new-branch")
    assert result == {"head": git(repo, "rev-parse", "HEAD"), "branch": "main", "changes": [], "target_old": ""}
    assert change_git.tip(str(repo), "missing") == ""
    with pytest.raises(ValueError, match="分支"):
        change_git.inspect(str(repo), "../bad")
    git(repo, "symbolic-ref", "refs/heads/alias", "refs/heads/main")
    with pytest.raises(ValueError, match="符号引用"):
        change_git.inspect(str(repo), "alias")
    git(repo, "config", "filter.example.smudge", "never-run")
    with pytest.raises(ValueError):
        change_git.inspect(str(repo), "release")


def test_create_verify_and_remove(repo):
    head, key = git(repo, "rev-parse", "HEAD"), str(uuid.uuid4())
    work = Path(change_git.create(str(repo), head, key))
    assert work.exists()
    change_git.verify(str(repo), str(work), head, key)
    change_git.remove(str(repo), str(work), head, key)
    assert not work.exists()
    assert not work.parent.exists()


def test_deliver_cas_accepts_commit_tree_candidate(repo):
    head, branch, target = git(repo, "rev-parse", "HEAD"), "main", "deliver"
    key = str(uuid.uuid4())
    work = Path(change_git.create(str(repo), head, key))
    oid = candidate(repo, work)
    change_git.deliver(str(repo), head, branch, target, "", oid)
    assert change_git.tip(str(repo), target) == oid
    assert git(work, "rev-parse", "HEAD") == head  # detached worktree HEAD is untouched
    change_git.clean_candidate(str(repo), str(work), head, key, oid)
    assert not work.exists()


def test_deliver_rejects_changed_target(repo):
    head = git(repo, "rev-parse", "HEAD")
    target_oid = git(repo, "rev-parse", "HEAD")
    git(repo, "branch", "target")
    oid = git(repo, "commit-tree", git(repo, "rev-parse", "HEAD^{tree}"), "-p", head,
              input_bytes=b"different commit\n")
    with pytest.raises(ValueError, match="目标"):
        change_git.deliver(str(repo), head, "main", "target", "", oid)
    assert change_git.tip(str(repo), "target") == target_oid


def test_clean_candidate_rejects_ignored_extra(repo):
    head, key = git(repo, "rev-parse", "HEAD"), str(uuid.uuid4())
    work = Path(change_git.create(str(repo), head, key))
    oid = candidate(repo, work)
    git(work, "config", "core.excludesFile", str(repo.parent / "ignore"))
    (repo.parent / "ignore").write_text("extra\n")
    (work / "extra").write_text("must remain")
    with pytest.raises(ValueError, match="忽略|额外"):
        change_git.clean_candidate(str(repo), str(work), head, key, oid)
    assert work.exists()
    (work / "extra").unlink()
    change_git.clean_candidate(str(repo), str(work), head, key, oid)


def test_clean_candidate_allows_tracked_subdirectories(repo):
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("base\n")
    git(repo, "add", "src/app.py")
    git(repo, "commit", "-qm", "nested file")
    head, key = git(repo, "rev-parse", "HEAD"), str(uuid.uuid4())
    work = Path(change_git.create(str(repo), head, key))
    (work / "src" / "app.py").write_text("updated\n")
    git(work, "add", "src/app.py")
    tree = git(work, "write-tree")
    oid = git(repo, "commit-tree", tree, "-p", head, input_bytes=b"nested candidate\n")
    change_git.clean_candidate(str(repo), str(work), head, key, oid)
    assert not work.exists()
