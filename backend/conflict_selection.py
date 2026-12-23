"""Precise test selection for conflict merge verification."""
import json
from pathlib import PurePosixPath
import re

import git_tree
import repositories


DIRECT = "直接改动"
NAME = "名称匹配"
CONTENT = "内容引用"
SUITE = "套件兜底"
_REASON_ORDER = (DIRECT, NAME, CONTENT, SUITE)

_ARTIFACT_DIRECTORIES = {
    ".angular", ".cache", ".next", ".nuxt", ".output", ".parcel-cache",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".svelte-kit", ".turbo",
    ".vite", "__pycache__", "build", "coverage", "dist", "htmlcov",
    "node_modules", "out", "storybook-static", "target", "vendor",
}


def _git(path, *args):
    return git_tree._run(path, list(args), timeout=120).stdout.decode("utf-8")


def _paths(path, *args):
    return set(_git(path, *args).split("\0")) - {""}


def _test_kind(name):
    path = PurePosixPath(name)
    if path.suffix == ".py" and (path.stem.startswith("test_") or path.stem.endswith("_test")):
        return "pytest"
    if re.search(r"\.(?:test|spec)\.[cm]?[jt]s$", path.name):
        return "node"
    return ""


def _stem(path):
    name = PurePosixPath(path).stem.lower().removeprefix("test_").removesuffix("_test")
    return re.sub(r"[-_.]", "_", name.removesuffix(".test").removesuffix(".spec"))


def _matches(source, test):
    stem = _stem(source)
    test_stem = _stem(test)
    return source == test or bool(stem and f"_{stem}_" in f"_{test_stem}_")


def _code(path):
    return PurePosixPath(path).suffix.lower() in {
        ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    }


def _area(name):
    if name.startswith("frontend/"):
        return "node"
    if name.startswith("backend/") or name.endswith(".py"):
        return "pytest"
    if _code(name) or name.endswith((".css", ".html")) or name in (
            "package.json", "package-lock.json"):
        return "node"
    return ""


def _artifact(name):
    parts = PurePosixPath(name.replace("\\", "/")).parts
    return any(part.casefold() in _ARTIFACT_DIRECTORIES for part in parts[:-1])


def _patterns(source):
    file = PurePosixPath(source)
    if file.suffix == ".py" and file.stem != "__init__":
        return {f"import {file.stem}", f"from {file.stem} import"}
    if _code(source):
        return {f"/{file.name}"}
    return set()


def _grep(path, tree, patterns, tests):
    # Keep literal paths within the Windows command-line limit.
    names = sorted(tests)
    for start in range(0, len(names), 64):
        matches = repositories._git(
            str(path), "--literal-pathspecs", "grep", "-l", "-z", "-I", "-F", "-f", "-", tree,
            "--", *names[start:start + 64],
            input_bytes="\n".join(sorted(patterns)).encode("utf-8"), allowed=(0, 1),
        )
        for row in matches.split(b"\0"):
            if row:
                yield row.decode("utf-8").partition(":")[2]


def _associate(path, tree, tests, sources):
    selected = {}
    eligible = {name for name in tests if _test_kind(name) and not _artifact(name)}
    sources = {name for name in sources if not _artifact(name)}

    for source in sources & eligible:
        selected[source] = {DIRECT}

    by_area = {}
    for test in eligible:
        if _area(test) == _test_kind(test):
            by_area.setdefault(_area(test), set()).add(test)
    source_by_area = {}
    for source in sources - eligible:
        area = _area(source)
        if area:
            source_by_area.setdefault(area, set()).add(source)

    for area, area_sources in source_by_area.items():
        area_tests = by_area.get(area, set())
        for source in area_sources:
            for test in area_tests:
                if _matches(source, test) and DIRECT not in selected.get(test, set()):
                    selected.setdefault(test, set()).add(NAME)

        patterns = set()
        for source in area_sources:
            patterns.update(_patterns(source))
        if patterns:
            for test in _grep(path, tree, patterns, area_tests):
                if DIRECT not in selected.get(test, set()):
                    selected.setdefault(test, set()).add(CONTENT)
    return selected


def _merge_selection(target, incoming):
    for name, reasons in incoming.items():
        target.setdefault(name, set()).update(reasons)


def _selected_tests(path, tree, tests, sources):
    return set(_associate(path, tree, tests, sources))


def _reason_text(reasons):
    if DIRECT in reasons:
        return DIRECT
    return "、".join(reason for reason in _REASON_ORDER if reason in reasons)


def plan(path, tree, base, head, conflicts, select_optional):
    changed = _paths(path, "diff", "--name-only", "--no-renames", "-z", base, tree)
    original = _paths(path, "ls-tree", "-r", "--name-only", "-z", base)
    candidate = _paths(path, "ls-tree", "-r", "--name-only", "-z", tree)
    previous = _paths(path, "ls-tree", "-r", "--name-only", "-z", head)
    tests = {
        name for name in original | candidate | previous
        if _test_kind(name) and not _artifact(name)
    }
    conflicts = {name for name in conflicts if not _artifact(name)}

    required_selection = {}
    unmatched = set()
    for source in sorted(conflicts):
        associated = _associate(path, tree, tests, {source})
        _merge_selection(required_selection, associated)
        area = _area(source)
        if area and not associated:
            unmatched.add(area)
    optional_selection = (
        _associate(path, tree, tests, changed - conflicts) if select_optional else {}
    )

    reasons = {}
    _merge_selection(reasons, required_selection)
    _merge_selection(reasons, optional_selection)
    required = set(required_selection)
    selected = required | set(optional_selection)

    if select_optional:
        for source in changed:
            area = _area(source)
            if not area or _artifact(source):
                continue
            if not any(_area(name) == area for name in selected):
                unmatched.add(area)

    suites = {}
    if "node" in unmatched and "package.json" in candidate:
        package = json.loads(_git(path, "show", f"{tree}:package.json"))
        if package.get("scripts", {}).get("test"):
            suites["npm test"] = "node"
    if "pytest" in unmatched:
        suites["pytest"] = "pytest"

    selected = {
        name for name in selected
        if name not in candidate or DIRECT in reasons[name] or _test_kind(name) not in suites.values()
    }
    reasons = {name: value for name, value in reasons.items() if name in selected}
    selected.update(suites)
    required = (required & selected) | suites.keys()
    for name in suites:
        reasons[name] = {SUITE}

    return (
        changed,
        original,
        candidate,
        required,
        selected,
        suites,
        {name: _reason_text(reasons[name]) for name in sorted(selected)},
    )
