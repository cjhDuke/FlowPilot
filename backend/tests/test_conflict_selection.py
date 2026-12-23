import json
import subprocess

import conflict_selection as selection


def _run(root, *args):
    result = subprocess.run(
        ["git", *args], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    return result.stdout.decode("utf-8").strip()


def _plan(tmp_path, base_files, staged_files, *, conflicts=(), select_optional=True):
    root = tmp_path / "repo"
    root.mkdir()
    _run(root, "init", "-q")
    _run(root, "config", "user.name", "Conflict Test")
    _run(root, "config", "user.email", "conflict@example.test")
    for name, content in base_files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _run(root, "add", ".")
    _run(root, "commit", "-q", "--allow-empty", "-m", "base")
    base = _run(root, "rev-parse", "HEAD")

    for name, content in staged_files.items():
        target = root / name
        if content is None:
            target.rename(tmp_path / target.name)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    _run(root, "add", "-A")
    tree = _run(root, "write-tree")
    return root, selection.plan(
        root, tree, base, base, list(conflicts), select_optional,
    )


def test_build_artifacts_are_ignored_for_matching_and_suite_fallback(tmp_path):
    root, result = _plan(
        tmp_path,
        {"package.json": json.dumps({"scripts": {"test": "node --test"}})},
        {
            "frontend/dist/shared.js": "export const shared = 1\n",
            "frontend/dist/test_shared.js": "test('bundle', () => {})\n",
            "frontend/build/consumer.test.js": "import '/shared.js'\n",
        },
        conflicts=["frontend/dist/shared.js"],
    )
    changed, _, _, required, selected, suites, reasons = result
    assert "frontend/dist/shared.js" in changed
    assert required == selected == set()
    assert suites == reasons == {}


def test_name_and_content_matches_are_isolated_by_stack(tmp_path):
    root, result = _plan(
        tmp_path,
        {
            "frontend/webwidget.test.js": "import './webwidget.ts'\n",
            "frontend/page.test.js": "import './webwidget.ts'\n",
            "backend/test_servercore.py": "from servercore import value\n",
            "backend/test_integration.py": "from servercore import value\n",
            "backend/test_webwidget.py": "def test_cross_stack_name():\n    pass\n",
            "frontend/servercore.test.js": "import servercore\n",
        },
        {
            "frontend/webwidget.ts": "export const webwidget = 1\n",
            "backend/servercore.py": "value = 1\n",
        },
    )
    _, _, _, required, selected, suites, reasons = result
    assert required == set()
    assert selected == {
        "frontend/webwidget.test.js",
        "frontend/page.test.js",
        "backend/test_servercore.py",
        "backend/test_integration.py",
    }
    assert suites == {}
    assert reasons["frontend/webwidget.test.js"] == "名称匹配、内容引用"
    assert reasons["frontend/page.test.js"] == "内容引用"
    assert reasons["backend/test_servercore.py"] == "名称匹配、内容引用"
    assert reasons["backend/test_integration.py"] == "内容引用"
    assert "frontend/servercore.test.js" not in selected
    assert "backend/test_webwidget.py" not in selected


def test_changed_test_is_selected_directly(tmp_path):
    root, result = _plan(
        tmp_path,
        {},
        {"backend/test_direct.py": "def test_direct():\n    assert True\n"},
    )
    _, _, _, required, selected, suites, reasons = result
    assert required == set()
    assert selected == {"backend/test_direct.py"}
    assert suites == {}
    assert reasons == {"backend/test_direct.py": "直接改动"}


def test_deleted_test_stays_selected_when_suite_fallback_runs(tmp_path):
    root, result = _plan(
        tmp_path,
        {"backend/test_removed.py": "def test_removed():\n    pass\n"},
        {
            "backend/test_removed.py": None,
            "backend/new_module.py": "value = 1\n",
        },
        conflicts=["backend/new_module.py"],
    )
    _, original, candidate, required, selected, suites, reasons = result
    assert "backend/test_removed.py" in original
    assert "backend/test_removed.py" not in candidate
    assert "backend/test_removed.py" in selected
    assert suites == {"pytest": "pytest"}
    assert required == {"pytest"}
    assert selected == {"backend/test_removed.py", "pytest"}
    assert reasons["backend/test_removed.py"] == "直接改动"
    assert reasons["pytest"] == "套件兜底"


def test_unmatched_areas_use_existing_suites(tmp_path):
    root, result = _plan(
        tmp_path,
        {"package.json": json.dumps({"scripts": {"test": "node --test"}})},
        {
            "frontend/theme.css": "body {}\n",
            "backend/empty_module.py": "value = 1\n",
        },
        conflicts=["backend/empty_module.py"],
    )
    _, _, _, required, selected, suites, reasons = result
    assert suites == {"npm test": "node", "pytest": "pytest"}
    assert required == selected == {"npm test", "pytest"}
    assert reasons == {"npm test": "套件兜底", "pytest": "套件兜底"}


def test_one_unmatched_conflict_still_uses_suite(tmp_path):
    root, result = _plan(
        tmp_path,
        {"backend/test_known.py": "def test_known():\n    pass\n"},
        {
            "backend/known.py": "value = 1\n",
            "backend/unmatched.py": "value = 1\n",
        },
        conflicts=["backend/known.py", "backend/unmatched.py"],
    )
    _, _, _, required, selected, suites, reasons = result
    assert suites == {"pytest": "pytest"}
    assert required == selected == {"pytest"}
    assert reasons == {"pytest": "套件兜底"}


def test_conflict_content_reference_avoids_suite(tmp_path):
    root, result = _plan(
        tmp_path,
        {"backend/test_integration.py": "from core import value\n"},
        {"backend/core.py": "value = 1\n"},
        conflicts=["backend/core.py"],
    )
    _, _, _, required, selected, suites, reasons = result
    assert suites == {}
    assert required == selected == {"backend/test_integration.py"}
    assert reasons == {"backend/test_integration.py": "内容引用"}


def test_conflict_required_and_scoped_changes_are_selected_together(tmp_path):
    root, result = _plan(
        tmp_path,
        {
            "backend/test_core.py": "from core import value\n",
            "backend/test_helper.py": "from helper import value\n",
        },
        {
            "backend/core.py": "value = 2\n",
            "backend/helper.py": "value = 2\n",
        },
        conflicts=["backend/core.py"],
    )
    _, _, _, required, selected, suites, reasons = result
    assert suites == {}
    assert required == {"backend/test_core.py"}
    assert selected == {"backend/test_core.py", "backend/test_helper.py"}
    assert reasons == {
        "backend/test_core.py": "名称匹配、内容引用",
        "backend/test_helper.py": "名称匹配、内容引用",
    }


def test_select_optional_false_ignores_unrelated_changed_files(tmp_path):
    root, result = _plan(
        tmp_path,
        {},
        {
            "frontend/shared.ts": "export const shared = 1\n",
            "frontend/shared.test.js": "import './shared.ts'\n",
            "backend/new_module.py": "value = 1\n",
        },
        conflicts=["backend/new_module.py"],
        select_optional=False,
    )
    _, _, _, required, selected, suites, reasons = result
    assert suites == {"pytest": "pytest"}
    assert required == selected == {"pytest"}
    assert reasons == {"pytest": "套件兜底"}
