"""In-process cache for conflict validation results.

Only successful, non-empty test runs are cached.  Keys include the exported
Git tree, the complete check request, the executable/environment description,
the shared dependency contents, and the local runtime versions.
"""
from __future__ import annotations

from collections import OrderedDict
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import sysconfig
import threading

import worktree_env


CACHE_LIMIT = 256
_RUNTIME_TIMEOUT = 10
_KEY_SCHEMA = "flowpilot-conflict-validation-key-v1"
_FINGERPRINT_SCHEMA = "flowpilot-conflict-fingerprint-v1"

_lock = threading.RLock()
_results: OrderedDict[str, dict] = OrderedDict()


class _Unavailable(Exception):
    """A required input could not be inspected with certainty."""


def clear() -> None:
    """Clear reusable validation results."""
    with _lock:
        _results.clear()


def _lru_get(cache: OrderedDict, lookup_key):
    value = cache.get(lookup_key)
    if value is not None:
        cache.move_to_end(lookup_key)
    return value


def _lru_put(cache: OrderedDict, lookup_key, value, limit: int) -> None:
    cache[lookup_key] = value
    cache.move_to_end(lookup_key)
    while len(cache) > limit:
        cache.popitem(last=False)


def _regular_digest(path, expected=None):
    # Windows ctime is creation time. Even matching size and timestamps cannot
    # prove that an installed dependency still has the same contents.
    with open(path, "rb") as source:
        before = os.fstat(source.fileno())
        if expected and not os.path.samestat(before, expected):
            raise _Unavailable
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        after = os.fstat(source.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise _Unavailable
        return digest


def _field(hasher, tag: bytes, value: bytes) -> None:
    hasher.update(tag)
    hasher.update(len(value).to_bytes(8, "big"))
    hasher.update(value)


def _name_bytes(name: str) -> bytes:
    return name.encode("utf-8", "surrogatepass")


def _directory_digest(directory, active):
    directory = Path(directory).resolve(strict=True)
    if directory in active:
        raise _Unavailable
    active.add(directory)
    digest = hashlib.sha256()
    try:
        with os.scandir(directory) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                path = Path(entry.path)
                _field(digest, b"N", _name_bytes(entry.name))
                if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                    path = path.resolve(strict=True)
                    _field(digest, b"L", _name_bytes(str(path)))
                info = path.stat()
                _field(digest, b"M", str(info.st_mode).encode())
                if stat.S_ISDIR(info.st_mode):
                    _field(digest, b"D", _directory_digest(path, active).encode())
                elif stat.S_ISREG(info.st_mode):
                    _field(digest, b"F", _regular_digest(str(path), info).encode())
                else:
                    raise _Unavailable
        return digest.hexdigest()
    finally:
        active.remove(directory)


def _shared_dependency(root, name):
    path = root / name
    try:
        path.lstat()
    except FileNotFoundError:
        return {"name": name, "state": "missing"}
    path = path.resolve(strict=True)
    return {"name": name, "target": str(path), "digest": _directory_digest(path, set())}


def _run_version(argv: list[str]):
    options = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": _RUNTIME_TIMEOUT,
        "check": False,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }
    try:
        return subprocess.run(argv, **options)
    except OSError:
        if os.name != "nt" or Path(argv[0]).suffix.lower() not in {".cmd", ".bat"}:
            raise
        command = subprocess.list2cmdline(argv)
        shell = os.environ.get("COMSPEC") or "cmd.exe"
        return subprocess.run([shell, "/d", "/s", "/c", command], **options)


def _probe_version(executable: str) -> str:
    try:
        completed = _run_version([executable, "--version"])
    except (OSError, subprocess.SubprocessError) as error:
        raise _Unavailable from error
    if completed.returncode != 0:
        raise _Unavailable
    value = (completed.stdout or "").strip() or (completed.stderr or "").strip()
    if not value:
        raise _Unavailable
    return value.splitlines()[0][:256]


def _tool_runtime(command):
    found = shutil.which(command)
    if not found:
        return {"available": False}
    resolved = str(Path(found).resolve(strict=True))
    return {"path": resolved, "version": _probe_version(resolved)}


def _runtime_versions(root):
    # check_runner starts sys.executable even if the target repository has
    # its own, different virtual environment.
    shared = (root / ".venv").resolve()
    libraries = {Path(sysconfig.get_path(k)).resolve() for k in ("purelib", "platlib")}
    external = {str(path): _directory_digest(path, set()) for path in libraries
                if not path.is_relative_to(shared)}
    return {
        "python": {"version": sys.version, "executable": sys.executable, "external": external},
        "node": _tool_runtime("node"),
        "npm": _tool_runtime("npm"),
    }


def fingerprint(root) -> str | None:
    """Return a content-based dependency and runtime fingerprint."""
    try:
        root_path = Path(root).resolve(strict=True)
        if not root_path.is_dir():
            return None
        names = tuple(getattr(worktree_env, "SHARED_DIRS", ()))
        dependencies = [
            _shared_dependency(root_path, name)
            for name in sorted(set(names))
        ]
        payload = {
            "schema": _FINGERPRINT_SCHEMA,
            "dependencies": dependencies,
            "runtimes": _runtime_versions(root_path),
        }
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (OSError, TypeError, ValueError, RuntimeError, _Unavailable):
        return None
    return hashlib.sha256(encoded).hexdigest()


def key(root, tree, item, description, dependency_fingerprint):
    """Do not reuse a result if any required input is unavailable."""
    if not (tree and dependency_fingerprint and item.get("argv") and description.get("environment")):
        return None
    try:
        payload = [_KEY_SCHEMA, os.path.normcase(os.path.abspath(root)), tree,
                   {"cwd": ".", **item}, description, dependency_fingerprint]
        encoded = json.dumps(payload, sort_keys=True, allow_nan=False).encode()
    except (TypeError, ValueError, UnicodeError):
        return None
    return hashlib.sha256(encoded).hexdigest()


def get(cache_key) -> dict | None:
    """Return an isolated copy of a cached successful result."""
    if not isinstance(cache_key, str) or not cache_key:
        return None
    with _lock:
        result = _lru_get(_results, cache_key)
        if result is None:
            return None
        try:
            return copy.deepcopy(result)
        except Exception:
            return None


def put(cache_key, result) -> bool:
    """Store a passed result that contains at least one completed case."""
    if not isinstance(cache_key, str) or not cache_key or not isinstance(result, dict):
        return False
    completed = result.get("completed_cases")
    if (
        result.get("status") != "passed"
        or type(completed) is not int
        or completed <= 0
        or result.get("timed_out") is True
        or result.get("no_tests") is True
    ):
        return False
    try:
        stored = copy.deepcopy(result)
    except Exception:
        return False
    with _lock:
        _lru_put(_results, cache_key, stored, CACHE_LIMIT)
    return True
