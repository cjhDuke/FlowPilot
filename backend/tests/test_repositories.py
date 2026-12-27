import os
import shutil
import subprocess
from pathlib import Path

import pytest

import repositories


def _run_git(path, *args):
    git = shutil.which("git.exe" if os.name == "nt" else "git")
    assert git
    return subprocess.run([str(Path(git).resolve()), *args], cwd=path, check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "仓库"
    root.mkdir()
    _run_git(root, "init", "-q")
    _run_git(root, "config", "user.name", "FlowPilot Test")
    _run_git(root, "config", "user.email", "test@example.invalid")
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("print('HEAD')\n", encoding="utf-8", newline="\n")
    (root / "src" / "orders.py").write_text(
        "class Order:\n    count: int\ndef reserve(order, limit=42):\n    return 'internal-only'\n",
        encoding="utf-8")
    (root / "data").mkdir()
    (root / "data" / "private.txt").write_text("private", encoding="utf-8")
    (root / "local-course-materials").mkdir()
    (root / "local-course-materials" / "course.txt").write_text("private", encoding="utf-8")
    (root / "release").mkdir()
    (root / "release" / "bundle.txt").write_text("private", encoding="utf-8")
    (root / ".env").write_text("TOKEN=never", encoding="utf-8")
    _run_git(root, "add", ".")
    _run_git(root, "commit", "-qm", "initial")
    return root


def test_planning_inventory_uses_only_committed_declarations(repo):
    from panorama_planning import Technical, ground, inventory
    (repo / "src" / "orders.py").write_text("def dirty(): pass", encoding="utf-8")
    source = inventory(str(repo), "reserve")
    assert set(source["files"]["src/orders.py"]) == {"Order", "reserve"}
    assert source["参数与结构字段"]["src/orders.py"] == {"Order": ["count"], "reserve": ["order", "limit"]}
    assert "internal-only" not in str(source) and "dirty" not in str(source)
    plan = Technical(interfaces=[
        dict(name=n, source="src/orders.py", mode="已有", contract="查询") for n in ("reserve", "dirty")])
    assert [i.mode for i in ground(plan, source).interfaces] == ["已有", "待核实"]
    assert inventory("", "reserve") == {}


def test_inspect_and_snapshot_use_head_without_changing_dirty_repository(repo):
    (repo / "src" / "app.py").write_text("print('working tree')\n", encoding="utf-8")
    _run_git(repo, "add", "src/app.py")
    (repo / "src" / "app.py").write_text("print('unstaged')\n", encoding="utf-8")
    (repo / "untracked.txt").write_text("untracked", encoding="utf-8")
    before = (_run_git(repo, "rev-parse", "HEAD"), _run_git(repo, "status", "--porcelain=v1", "-z"),
              (repo / "src" / "app.py").read_bytes(), _run_git(repo, "diff", "--cached", "--binary"))

    info = repositories.inspect_repo(str(repo))
    files = repositories.snapshot(str(repo), info["head"], ["src/app.py"])

    after = (_run_git(repo, "rev-parse", "HEAD"), _run_git(repo, "status", "--porcelain=v1", "-z"),
             (repo / "src" / "app.py").read_bytes(), _run_git(repo, "diff", "--cached", "--binary"))
    assert before == after
    assert info["root"] == str(repo.resolve())
    assert info["branch"]
    assert info["head"] == before[0].decode().strip()
    assert info["changes"]
    assert "src/app.py" in info["files"]
    assert not any(name.startswith(("data/", "release/", "local-course-materials/")) or name == ".env"
                   for name in info["files"])
    assert files == {"src/app.py": "print('HEAD')\n"}


@pytest.mark.parametrize("path", ["../outside.txt", "/outside.txt", "src\\app.py", "src/../app.py", ".env",
                                   "data/private.txt", "release/bundle.txt", "local-course-materials/course.txt"])
def test_snapshot_rejects_unsafe_or_out_of_scope_paths(repo, path):
    info = repositories.inspect_repo(repo)
    with pytest.raises(ValueError, match="[一-鿿]"):
        repositories.snapshot(repo, info["head"], [path])


def test_rejects_repository_clean_filter_before_status(repo):
    marker = repo.parent / "filter-ran"
    command = f"echo ran>{marker}"
    _run_git(repo, "config", "filter.hostile.clean", command)
    with pytest.raises(ValueError, match="过滤器"):
        repositories.inspect_repo(repo)
    assert not marker.exists()


def test_rejects_process_filter(repo):
    _run_git(repo, "config", "filter.hostile.process", "some-filter")
    with pytest.raises(ValueError, match="过滤器"):
        repositories.inspect_repo(repo)


def test_detached_head_is_reported(repo):
    head = _run_git(repo, "rev-parse", "HEAD").decode().strip()
    _run_git(repo, "checkout", "-q", "--detach", head)
    assert repositories.inspect_repo(repo)["branch"] == "（分离头指针）"


def test_snapshot_rejects_invalid_head_and_limits(repo, monkeypatch):
    info = repositories.inspect_repo(repo)
    with pytest.raises(ValueError, match="提交"):
        repositories.snapshot(repo, "HEAD", ["src/app.py"])
    monkeypatch.setattr(repositories, "MAX_FILE_BYTES", 2)
    with pytest.raises(ValueError, match="上限"):
        repositories.snapshot(repo, info["head"], ["src/app.py"])


def test_limit_applies_only_to_selected_files(repo, monkeypatch):
    monkeypatch.setattr(repositories, "MAX_TOTAL_BYTES", 2)
    info = repositories.inspect_repo(repo)
    assert "src/app.py" in info["files"]
    with pytest.raises(ValueError, match="总量"):
        repositories.snapshot(repo, info["head"], ["src/app.py"])


def test_inherited_git_environment_cannot_redirect_repository(repo, monkeypatch):
    monkeypatch.setenv("GIT_DIR", str(repo.parent / "not-a-repository"))
    monkeypatch.setenv("GIT_WORK_TREE", str(repo.parent))
    info = repositories.inspect_repo(repo)
    assert info["root"] == str(repo.resolve())


def test_symlinks_are_never_candidates(repo):
    # Create a symlink tree entry without creating a filesystem link.
    git = str(Path(shutil.which("git.exe" if os.name == "nt" else "git")).resolve())
    oid = subprocess.run([git, "hash-object", "-w", "--stdin"], cwd=repo, input=b"outside-target",
                         stdout=subprocess.PIPE, check=True).stdout.decode().strip()
    _run_git(repo, "update-index", "--add", "--cacheinfo", "120000," + oid + ",src/link.txt")
    _run_git(repo, "commit", "-qm", "symlink entry")
    info = repositories.inspect_repo(repo)
    assert "src/link.txt" not in info["files"]
    with pytest.raises(ValueError, match="安全文本"):
        repositories.snapshot(repo, info["head"], ["src/link.txt"])
