import concurrent.futures
import os

import pytest

import conflict_cache
import worktree_env


@pytest.fixture(autouse=True)
def clear_results():
    conflict_cache.clear()
    yield
    conflict_cache.clear()


def _runtime(monkeypatch):
    monkeypatch.setattr(
        conflict_cache,
        "_runtime_versions",
        lambda root: {
            "python": {"version": "3.14.7"},
            "node": {"available": True, "version": "v24.15.0"},
            "npm": {"available": True, "version": "11.4.2"},
        },
    )


def _fingerprint(root, monkeypatch):
    _runtime(monkeypatch)
    return conflict_cache.fingerprint(root)


def test_fingerprint_tracks_shared_contents(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(worktree_env, "SHARED_DIRS", (".venv", "node_modules", "missing"))
    package = tmp_path / ".venv" / "lib" / "example.py"
    package.parent.mkdir(parents=True)
    package.write_text("VALUE = 1\n", encoding="utf-8")
    module = tmp_path / "node_modules" / "example" / "index.js"
    module.parent.mkdir(parents=True)
    module.write_text("export const value = 1;\n", encoding="utf-8")

    first = _fingerprint(tmp_path, monkeypatch)
    assert isinstance(first, str) and len(first) == 64
    assert _fingerprint(tmp_path, monkeypatch) == first

    calls = []
    original = conflict_cache._regular_digest

    def digest(path, expected=None):
        calls.append(path)
        return original(path, expected)

    monkeypatch.setattr(conflict_cache, "_regular_digest", digest)
    assert _fingerprint(tmp_path, monkeypatch) == first
    assert calls == [str(package), str(module)]

    package.write_text("VALUE = 2\n", encoding="utf-8")
    changed = _fingerprint(tmp_path, monkeypatch)
    assert changed != first

    (tmp_path / "node_modules" / "empty").mkdir()
    assert _fingerprint(tmp_path, monkeypatch) != changed
    (tmp_path / "missing").mkdir()
    assert _fingerprint(tmp_path, monkeypatch) != changed


def test_fingerprint_handles_linked_shared_directories(tmp_path, monkeypatch):
    monkeypatch.setattr(worktree_env, "SHARED_DIRS", (".venv",))
    environment = tmp_path / "environment"
    file = environment / "package.py"
    environment.mkdir()
    file.write_text("value = 'first'\n", encoding="utf-8")
    root = tmp_path / "worktree"
    root.mkdir()
    target = root / ".venv"
    try:
        target.symlink_to(environment, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks are unavailable")

    first = _fingerprint(root, monkeypatch)
    file.write_text("value = 'other'\n", encoding="utf-8")
    second = _fingerprint(root, monkeypatch)
    assert first and second and first != second


def test_fingerprint_detects_same_size_content_with_preserved_mtime(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(worktree_env, "SHARED_DIRS", ("deps",))
    dependency = tmp_path / "deps" / "module.py"
    dependency.parent.mkdir()
    dependency.write_text("value = 111\n", encoding="utf-8")
    original = dependency.stat()
    first = _fingerprint(tmp_path, monkeypatch)
    assert _fingerprint(tmp_path, monkeypatch) == first

    dependency.write_text("value = 222\n", encoding="utf-8")
    os.utime(dependency, ns=(original.st_atime_ns, original.st_mtime_ns))
    changed = _fingerprint(tmp_path, monkeypatch)
    assert changed != first


def test_fingerprint_returns_none_when_runtime_or_dependency_is_unknown(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(worktree_env, "SHARED_DIRS", ("deps",))

    def unavailable(root):
        raise conflict_cache._Unavailable

    monkeypatch.setattr(conflict_cache, "_runtime_versions", unavailable)
    assert conflict_cache.fingerprint(tmp_path) is None

    _runtime(monkeypatch)
    monkeypatch.setattr(
        conflict_cache,
        "_directory_digest",
        lambda *args: (_ for _ in ()).throw(PermissionError("denied")),
    )
    (tmp_path / "deps").mkdir()
    assert conflict_cache.fingerprint(tmp_path) is None


def _key_inputs(tmp_path):
    item = {
        "kind": "test",
        "argv": ["python", "-m", "pytest", "test_core.py"],
        "cwd": ".",
        "timeout": 600,
    }
    description = {
        "program": "/venv/bin/python",
        "environment": "environment-digest",
        "permissions": "execute",
    }
    return tmp_path, "a" * 40, item, description, "f" * 64


def test_key_covers_every_validation_input(tmp_path):
    root, tree, item, description, fingerprint = _key_inputs(tmp_path)
    original = conflict_cache.key(root, tree, item, description, fingerprint)
    assert isinstance(original, str) and len(original) == 64
    assert original == conflict_cache.key(root, tree, item, description, fingerprint)

    variants = []
    variants.append(conflict_cache.key(root, "b" * 40, item, description, fingerprint))
    variants.append(
        conflict_cache.key(
            root, tree, dict(item, argv=item["argv"] + ["-q"]), description, fingerprint
        )
    )
    variants.append(
        conflict_cache.key(root, tree, dict(item, cwd="backend"), description, fingerprint)
    )
    variants.append(
        conflict_cache.key(
            root,
            tree,
            dict(item, environment={"MODE": "slow"}),
            description,
            fingerprint,
        )
    )
    variants.append(
        conflict_cache.key(
            root,
            tree,
            item,
            dict(description, environment="other-environment-digest"),
            fingerprint,
        )
    )
    variants.append(
        conflict_cache.key(root, tree, item, description, "e" * 64)
    )
    assert all(value and value != original for value in variants)
    assert len(set(variants)) == len(variants)


def test_key_requires_confirmable_inputs(tmp_path):
    root, tree, item, description, fingerprint = _key_inputs(tmp_path)
    assert conflict_cache.key(None, tree, item, description, fingerprint) is None
    assert conflict_cache.key(root, "", item, description, fingerprint) is None
    assert conflict_cache.key(root, tree, item, description, None) is None
    assert conflict_cache.key(root, tree, {"argv": []}, description, fingerprint) is None
    assert conflict_cache.key(root, tree, item, {}, fingerprint) is None
    assert (
        conflict_cache.key(root, tree, item, {"environment": ""}, fingerprint)
        is None
    )


def test_cache_accepts_only_non_empty_passed_results():
    result = {
        "status": "passed",
        "completed_cases": 2,
        "timed_out": False,
        "no_tests": False,
        "reason": "passed",
    }
    assert conflict_cache.put("valid", result)
    assert conflict_cache.get("valid") == result
    assert not conflict_cache.put("failed", dict(result, status="failed"))
    assert not conflict_cache.put("timeout", dict(result, timed_out=True))
    assert not conflict_cache.put("empty", dict(result, completed_cases=0))
    assert not conflict_cache.put("no-tests", dict(result, no_tests=True))
    assert conflict_cache.get("failed") is None


def test_get_returns_an_isolated_copy():
    original = {"status": "passed", "completed_cases": 1, "details": {"value": 1}}
    assert conflict_cache.put("copy", original)
    first = conflict_cache.get("copy")
    first["details"]["value"] = 99
    original["details"]["value"] = 100
    assert conflict_cache.get("copy")["details"]["value"] == 1


def test_cache_is_bounded_and_thread_safe(monkeypatch):
    monkeypatch.setattr(conflict_cache, "CACHE_LIMIT", 8)

    def store(index):
        cache_key = f"key-{index}"
        result = {"status": "passed", "completed_cases": index + 1}
        assert conflict_cache.put(cache_key, result)
        loaded = conflict_cache.get(cache_key)
        assert loaded is None or loaded["completed_cases"] == index + 1
        return loaded

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(store, range(100)))
    assert len(conflict_cache._results) <= 8
    assert conflict_cache.get("key-0") is None
    assert conflict_cache.get("key-99") is not None


def test_replacing_a_symlink_target_changes_fingerprint(tmp_path, monkeypatch):
    monkeypatch.setattr(worktree_env, "SHARED_DIRS", ("deps",))
    first_target = tmp_path / "first.txt"
    second_target = tmp_path / "second.txt"
    first_target.write_text("same", encoding="utf-8")
    second_target.write_text("same", encoding="utf-8")
    dependencies = tmp_path / "deps"
    dependencies.mkdir()
    link = dependencies / "current.txt"
    try:
        link.symlink_to(first_target)
    except OSError:
        pytest.skip("file symlinks are unavailable")
    first = _fingerprint(tmp_path, monkeypatch)
    link.rename(tmp_path / "previous-link")
    link.symlink_to(second_target)
    second = _fingerprint(tmp_path, monkeypatch)
    assert first and second and first != second
