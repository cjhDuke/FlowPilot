import json

import pytest

import conflict_test_policy as policy


def _facts(**overrides):
    value = {
        "changed": {"backend/core.py"},
        "original": set(),
        "candidate": {"backend/core.py", "backend/tests/test_core.py"},
        "conflicts": set(),
        "source_changed": {"backend/core.py"},
        "source_conflicts": set(),
        "tests_changed": set(),
        "required_paths": {"backend/core.py"},
        "minimum_scope": "affected_modules",
        "modules": set(),
        "test_files": {"backend/tests/test_core.py"},
        "has_python": True,
        "has_python_source": True,
        "package_test": None,
        "package_build": False,
        "instructions": "`python -m pytest -q` `npm test` `node --test`",
    }
    value.update(overrides)
    return value


def _selection(scope, checks, coverage=None, limitations=None):
    return {
        "scope": scope,
        "summary": "依据真实依赖选择",
        "checks": checks,
        "coverage": coverage or [],
        "limitations": limitations or [],
        "preserved": [],
    }


def _pytest_case(identifier="backend/tests/test_core.py::test_value"):
    file, selector = identifier.split("::", 1)
    return {
        "id": "pytest::" + identifier,
        "kind": "pytest",
        "file": file,
        "selector": selector,
        "name": selector,
        "whole_file": False,
        "reason": "直接依赖 core",
        "integration": False,
    }


@pytest.mark.parametrize("ambiguous", [False, True])
def test_reconcile_selection_against_candidate_only(monkeypatch, ambiguous):
    old, actual = "tests/test_old.py", "tests/test_actual.py"
    files = {old, actual}
    facts = _facts(candidate=files | {"backend/core.py"}, test_files=files,
                   tests_changed=files, required_paths=files | {"backend/core.py"})
    monkeypatch.setattr(policy, "collect_facts", lambda *args: facts)
    monkeypatch.setattr(policy, "_tree_source", lambda path, tree, name:
                        "def test_other(): pass\n" + ("def test_value(): pass" if ambiguous or name == actual else ""))
    manifest = {
        "scope": "affected_modules", "summary": "检查接口",
        "checks": [_pytest_case(old + "::test_value"), _pytest_case(old + "::test_other")],
        "coverage": [{"paths": ["backend/core.py"], "reason": "回归",
                      "checks": ["pytest::" + actual + "::test_value"]}],
    }
    report = {}
    with pytest.raises(ValueError, match="覆盖项"):
        policy.capture_selection(report, policy.SELECTION_START + json.dumps(manifest) + policy.SELECTION_END)
    if ambiguous:
        with pytest.raises(ValueError, match="覆盖项"):
            policy.build_plan(".", "tree", "base", [], True, report)
        assert "agent_selection" not in report
        return
    plan = policy.build_plan(".", "tree", "base", [], True, report)
    assert set(plan["required_cases"]) == {actual + "::test_value", old + "::test_other"}
    assert {p for item in plan["coverage"] for p in item["paths"]} == facts["required_paths"]
    assert "selection_draft" not in report


def test_file_only_broad_plan_reports_all_missing_selectors_and_integration(monkeypatch):
    files = ["backend/tests/test_main_agents.py", "backend/tests/test_attachments.py"]
    plan = {"scope": "broad", "summary": "跨模块验证", "checks": [
        {"kind": "pytest", "file": name, "name": "回归", "reason": "附件查询"}
        for name in files
    ]}
    with pytest.raises(ValueError) as error:
        policy._normalize_manifest(plan)
    for field in [*files, "selector", "integration=true"]:
        assert field in str(error.value)
    for item in plan["checks"]:
        item.update(selector="test_attach", whole_file=True)
    with pytest.raises(ValueError, match="整文件"):
        policy._normalize_manifest(plan)
    for item in plan["checks"]:
        item.pop("whole_file")
    plan["checks"][0]["integration"] = "false"
    with pytest.raises(ValueError, match="布尔"):
        policy._normalize_manifest(plan)
    plan["checks"][0]["integration"] = True
    plan["coverage"] = [{"paths": ["backend/core.py"], "reason": "验证附件查询链路",
                         "checks": ["pytest::" + name + "::test_attach" for name in files]}]
    monkeypatch.setattr(policy, "_tree_source", lambda *args: "def test_attach(): pass")
    policy.validate_selection(policy._normalize_manifest(plan), ".", "tree", _facts(candidate=set(files)))


def test_fixed_gate_uses_project_suites_without_agent_manifest():
    selection = policy.fixed_gate_selection({
        "has_python": True,
        "package_test": "node --test frontend/*.test.mjs",
        "instructions": "pytest -q\nnpm test",
        "required_paths": {"backend/example.py", "frontend/view.js"},
    })

    assert selection["fixed_gate"] is True
    assert selection["scope"] == "full"
    assert {item["id"] for item in selection["checks"]} == {
        "suite::npm test", "suite::pytest",
    }
    assert set(selection["coverage"][0]["paths"]) == {
        "backend/example.py", "frontend/view.js",
    }
    assert "选测清单" not in selection["summary"]


def test_build_plan_fixed_gate_ignores_legacy_manifest(monkeypatch):
    facts = _facts(package_test=None, package_scripts={})
    monkeypatch.setattr(policy, "collect_facts", lambda *args: facts)
    report = {
        "agent_selection": {
            "scope": "docs_only", "summary": "旧清单", "checks": [],
            "coverage": [], "limitations": [],
        },
        "required_case_ids": ["stale::selector"],
        "selection_scope": "docs_only",
    }

    plan = policy.build_plan(".", "tree", "base", [], True, report, fixed_gate=True)

    assert plan["selection_source"] == "fixed_gate"
    assert plan["scope"] == "full"
    assert plan["required_cases"] == ["suite::pytest"]
    assert "stale::selector" not in plan["required_cases"]


def test_fixed_gate_skip_ignores_required_cases_from_an_earlier_tree(monkeypatch):
    facts = _facts(
        changed={"docs/guide.md"}, original={"docs/guide.md"},
        candidate={"docs/guide.md"}, source_changed={"docs/guide.md"},
        source_conflicts=set(), required_paths=set(), minimum_scope="docs_only",
    )
    monkeypatch.setattr(policy, "collect_facts", lambda *args: facts)
    report = {"required_case_ids": ["suite::pytest"]}

    plan = policy.build_plan(".", "tree", "base", [], True, report, fixed_gate=True)

    assert plan["skip"] is True
    assert plan["selection_source"] == "rule_skip"
    assert plan["required_cases"] == []
    assert "仅文档改动" in plan["summary"]


def test_fixed_gate_plan_skips_legacy_path_analysis_and_reduces_git_commands(monkeypatch):
    calls = []
    files = (
        "backend/core.py",
        "backend/tests/test_core.py",
        "custom/data.bin",
        "docs/guide.md",
    )

    def fake_git(_path, *args):
        calls.append(args)
        if args[:2] == ("diff", "--name-only"):
            return "backend/core.py\0custom/data.bin\0docs/guide.md\0"
        if args[:2] == ("diff", "--stat"):
            return " backend/core.py | 1 +\n"
        if args[:2] == ("ls-tree", "-r"):
            return "\0".join(files) + "\0"
        if args == ("show", "tree:package.json"):
            return "{}"
        if args == ("show", "base:AGENTS.md"):
            return "`python -m pytest -q`"
        return ""

    def unexpected(*args, **kwargs):
        pytest.fail("固定门禁不应调用旧选测、逐路径校验或深复制")

    monkeypatch.setattr(policy, "_git", fake_git)
    for name in ("_minimum_scope", "validate_selection", "deepcopy"):
        monkeypatch.setattr(policy, name, unexpected)
    with policy.selection_reads():
        first = policy.build_plan(".", "tree", "base", [], True, {}, fixed_gate=True)
        assert first == policy.build_plan(".", "tree", "base", [], True, {}, fixed_gate=True)

    assert len(calls) == 4  # One diff, two tree listings, one baseline AGENTS.md.
    assert not any(args[:2] == ("diff", "--stat") for args in calls)
    assert first["selection_source"] == "fixed_gate"
    assert first["required_cases"] == ["suite::pytest"]
    assert first["summary"] == "固定交付门禁：pytest"
    assert set(first["coverage"][0]["paths"]) == {
        "backend/core.py", "custom/data.bin",
    }


def test_fixed_gate_keeps_baseline_command_and_complete_suite_checks(monkeypatch):
    facts = _facts(
        package_test="node --test frontend/*.test.mjs",
        package_scripts={"test": "node --test frontend/*.test.mjs"},
        instructions="`python -m pytest -q`",
    )
    monkeypatch.setattr(policy, "collect_facts", lambda *args: facts)

    with pytest.raises(ValueError, match="npm test"):
        policy.build_plan(".", "tree", "base", [], True, {}, fixed_gate=True)

    facts["instructions"] = "`python -m pytest -q` `npm test`"
    plan = policy.build_plan(".", "tree", "base", [], True, {}, fixed_gate=True)
    assert set(plan["required_cases"]) == {"suite::pytest", "suite::npm test"}

    allowed = policy._standard_commands(facts["instructions"])
    partial = policy.fixed_gate_selection(facts)
    partial["checks"] = [
        check for check in partial["checks"] if check.get("runner") != "npm test"
    ]
    with pytest.raises(ValueError, match="缺少项目完整测试套件：npm test"):
        policy._validate_fixed_gate_selection(partial, facts, allowed)

    command_facts = _facts(
        has_python=False,
        candidate={"backend/core.py"},
        package_test=None,
        package_scripts={},
        instructions="`scripts/build.ps1`",
    )
    command_selection = policy.fixed_gate_selection(command_facts)
    with pytest.raises(ValueError, match="AGENTS.md"):
        policy._validate_fixed_gate_selection(command_selection, command_facts, set())
    policy._validate_fixed_gate_selection(
        command_selection,
        command_facts,
        policy._standard_commands(command_facts["instructions"]),
    )


def test_fixed_gate_collector_rejects_unsafe_changed_paths(monkeypatch):
    monkeypatch.setattr(
        policy, "_git",
        lambda *args: "../outside.py\0" if args[1:3] == ("diff", "--name-only") else "",
    )

    with pytest.raises(ValueError, match="无法安全识别的路径"):
        policy.build_plan(".", "tree", "base", [], True, {}, fixed_gate=True)


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        ("", "无净改动"),
        ("docs/guide.md\0", "仅文档改动"),
    ],
)
def test_fixed_gate_skip_avoids_gate_reads(monkeypatch, changed, expected):
    calls = []

    def fake_git(_path, *args):
        calls.append(args)
        if args[:2] == ("diff", "--name-only"):
            return changed
        if args[:2] == ("ls-tree", "-r"):
            return "docs/guide.md\0"
        return ""

    monkeypatch.setattr(policy, "_git", fake_git)
    plan = policy.build_plan(".", "tree", "base", [], True, {}, fixed_gate=True)

    assert plan["skip"] is True
    assert plan["selection_source"] == "rule_skip"
    assert expected in plan["summary"]
    assert not any(args[0] == "show" for args in calls)
    assert not any(args[:2] == ("diff", "--stat") for args in calls)


def test_prompt_example_parses_and_dependencies_are_not_documents():
    example = policy.extract_selection(policy.selection_contract())
    assert example["scope"] == "integration" and example["checks"][0]["integration"]
    for name in ("requirements.txt", "backend/requirements/dev.txt", "CMakeLists.txt"):
        assert not policy._document(name)
    assert policy._document("docs/help.txt")


def test_node_subset_requires_unchanged_declared_npm_runner_and_matching_path():
    script = "node --test frontend/*.test.mjs"
    facts = _facts(base_package_test=script, package_test=script)
    file = "frontend/main-agents.test.mjs"
    assert policy._declared_node_test({"npm test"}, facts, file)
    assert not policy._declared_node_test(set(), facts, file)
    assert not policy._declared_node_test({"npm test"}, facts, "other/" + file)
    facts["package_test"] = "node --test"
    assert not policy._declared_node_test({"npm test"}, facts, file)
    facts.update(base_package_test="npm run custom", package_test="npm run custom")
    assert not policy._declared_node_test({"npm test"}, facts, file)


def test_docs_only_scope_allows_skipping_functional_tests(monkeypatch):
    facts = _facts(
        changed={"docs/guide.md"},
        source_changed=set(),
        required_paths=set(),
        minimum_scope="docs_only",
        has_python=False,
    )
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    checks, coverage = policy.validate_selection(
        _selection("docs_only", []), ".", "tree", facts,
    )
    assert checks == {} and coverage == {}


def test_agent_scope_must_cover_path_minimum_and_not_understate_conflicts(monkeypatch):
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    with pytest.raises(ValueError, match="未覆盖规则下限"):
        policy.validate_selection(
            _selection("docs_only", []), ".", "tree",
            _facts(minimum_scope="conflict_modules", source_conflicts={"backend/core.py"}),
        )
    with pytest.raises(ValueError, match="未覆盖规则要求"):
        policy.validate_selection(
            _selection("affected_modules", [_pytest_case()]), ".", "tree", _facts(),
        )


def test_cross_module_scope_requires_integration_or_suite(monkeypatch):
    facts = _facts(minimum_scope="integration", modules={"backend", "frontend"})
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    check = _pytest_case()
    selection = _selection("integration", [check], [{
        "paths": ["backend/core.py"], "checks": [check["id"]],
        "reason": "真实依赖",
    }])
    with pytest.raises(ValueError, match="集成测试或全量套件"):
        policy.validate_selection(selection, ".", "tree", facts)
    check["integration"] = True
    policy.validate_selection(selection, ".", "tree", facts)


def test_integration_check_must_cover_conflicting_modules(monkeypatch):
    paths = {"backend/core.py", "frontend/view.js"}
    facts = _facts(minimum_scope="integration", source_conflicts=paths, required_paths=paths)
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    unit = _pytest_case()
    interaction = dict(_pytest_case("tests/test_flow.py::test_flow"), integration=True)
    coverage = [{"paths": sorted(paths), "checks": [unit["id"]], "reason": "分别回归"}]
    plan = _selection("integration", [unit, interaction], coverage)
    with pytest.raises(ValueError, match="关联到实际"):
        policy.validate_selection(plan, ".", "tree", facts)
    coverage.append({"paths": ["backend/core.py"], "checks": [interaction["id"]], "reason": "接口交互"})
    with pytest.raises(ValueError, match="frontend"):
        policy.validate_selection(plan, ".", "tree", facts)
    coverage[-1]["paths"].append("frontend/view.js")
    policy.validate_selection(plan, ".", "tree", facts)


def test_missing_tests_require_limited_build_or_static_check(monkeypatch):
    facts = _facts(
        instructions=(
            "```powershell\n"
            ".\\scripts\\build.ps1\n"
            "```\n"
        ),
    )
    command = {
        "id": "command::scripts/build.ps1",
        "kind": "command",
        "argv": ["scripts/build.ps1"],
        "purpose": "build",
        "label": "构建",
        "reason": "模块没有对应测试",
        "limitation": "构建不能覆盖运行时行为",
        "integration": False,
    }
    selection = _selection("affected_modules", [command], [{
        "paths": ["backend/core.py"], "checks": [command["id"]],
        "reason": "没有对应测试",
    }])
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    with pytest.raises(ValueError, match="标记验证局限"):
        command["limitation"] = ""
        policy.validate_selection(selection, ".", "tree", facts)
    command["limitation"] = "构建不能覆盖运行时行为"
    policy.validate_selection(selection, ".", "tree", facts)


def test_command_must_be_declared_in_agents(monkeypatch):
    command = {
        "id": "command::python -m arbitrary",
        "kind": "command",
        "argv": ["python", "-m", "arbitrary"],
        "purpose": "static",
        "label": "任意检查",
        "reason": "补充检查",
        "limitation": "未覆盖运行时",
        "integration": False,
    }
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    with pytest.raises(ValueError, match="AGENTS.md"):
        policy.validate_selection(
            _selection("affected_modules", [command], [{
                "paths": ["backend/core.py"], "checks": [command["id"]],
                "reason": "补充",
            }]),
            ".", "tree", _facts(),
        )


def test_full_scope_requires_all_standard_suites(monkeypatch):
    facts = _facts(minimum_scope="full", package_test="node --test")
    suite = {
        "id": "suite::pytest", "kind": "suite", "runner": "pytest",
        "reason": "全量", "integration": True,
    }
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    with pytest.raises(ValueError, match="npm test"):
        policy.validate_selection(
            _selection("full", [suite], [{
                "paths": ["backend/core.py"], "checks": [suite["id"]],
                "reason": "全量验证",
            }]),
            ".", "tree", facts,
        )


def test_marker_parser_and_merge_only_add_checks():
    old = policy._normalize_manifest({
        "scope": "affected_modules",
        "summary": "首次选择",
        "checks": [{
            "kind": "pytest",
            "file": "backend/tests/test_core.py",
            "selector": "test_value",
            "reason": "直接依赖",
        }],
        "coverage": [{
            "paths": ["backend/core.py"],
            "checks": ["pytest::backend/tests/test_core.py::test_value"],
            "reason": "调用 core.value",
        }],
    })
    text = policy.SELECTION_START + "\n" + json.dumps({
        "scope": "affected_modules",
        "summary": "补充另一用例",
        "checks": [{
            "kind": "pytest",
            "file": "backend/tests/test_other.py",
            "selector": "test_extra",
            "reason": "同为公共接口调用方",
        }],
    }) + "\n" + policy.SELECTION_END
    merged = policy.merge_selection(old, policy.extract_selection(text))
    identifiers = {item["id"] for item in merged["checks"]}
    assert identifiers == {
        "pytest::backend/tests/test_core.py::test_value",
        "pytest::backend/tests/test_other.py::test_extra",
    }
    assert "pytest::backend/tests/test_core.py::test_value" in merged["preserved"]


def test_agent_selection_builds_exact_case_plan(monkeypatch):
    facts = _facts()
    report = {
        "agent_selection": _selection(
            "affected_modules",
            [_pytest_case()],
            [{
                "paths": ["backend/core.py"],
                "checks": ["pytest::backend/tests/test_core.py::test_value"],
                "reason": "test_value 直接使用 core",
            }],
        ),
    }
    monkeypatch.setattr(
        policy, "collect_facts", lambda *args: facts,
    )
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    plan = policy.build_plan(
        ".", "tree", "base", [], True, report,
    )
    group, = plan["files"]
    assert group["file"] == "backend/tests/test_core.py"
    assert [case["selector"] for case in group["cases"]] == [
        "backend/tests/test_core.py::test_value",
    ]
    assert group["cases"][0]["reason"] == "直接依赖 core"
    assert plan["required_cases"] == [
        "backend/tests/test_core.py::test_value",
    ]


def test_repair_changes_require_expanded_coverage_and_keep_old_checks(monkeypatch):
    old_check = _pytest_case()
    old = _selection("affected_modules", [old_check], [{
        "paths": ["backend/core.py"], "checks": [old_check["id"]],
        "reason": "直接依赖 core",
    }])
    facts = _facts(
        changed={"backend/core.py", "backend/helper.py"},
        source_changed={"backend/core.py", "backend/helper.py"},
        required_paths={"backend/core.py", "backend/helper.py"},
    )
    monkeypatch.setattr(policy, "collect_facts", lambda *args: facts)
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    report = {"agent_selection": old}
    with pytest.raises(ValueError, match="backend/helper.py"):
        policy.build_plan(".", "tree", "base", [], True, report)

    added = _pytest_case("backend/tests/test_helper.py::test_helper")
    report["agent_selection"] = policy.merge_selection(old, _selection(
        "affected_modules", [added], [{
            "paths": ["backend/helper.py"], "checks": [added["id"]],
            "reason": "修复新增对 helper 的依赖",
        }],
    ))
    plan = policy.build_plan(".", "tree", "base", [], True, report)
    assert {case["id"] for case in plan["files"] for case in case["cases"]} == {
        "backend/tests/test_core.py::test_value",
        "backend/tests/test_helper.py::test_helper",
    }
    assert old_check["id"] in plan["preserved"]
    assert "backend/helper.py" in {
        path for item in plan["coverage"] for path in item["paths"]
    }


def test_build_plan_skips_no_net_change_and_docs_only_without_agent_selection(monkeypatch):
    facts = _facts(
        changed=set(),
        source_changed=set(),
        required_paths=set(),
        minimum_scope="docs_only",
    )
    monkeypatch.setattr(policy, "collect_facts", lambda *args: facts)
    report = {}
    plan = policy.build_plan(".", "tree", "base", [], True, report)
    assert plan["skip"] is True
    assert report["selection_source"] == "rule_skip"
    assert "无净改动" in plan["summary"]
    assert plan["files"] == [] and plan["commands"] == []

    docs = _facts(
        changed={"docs/guide.md"},
        source_changed=set(),
        required_paths=set(),
        minimum_scope="docs_only",
    )
    monkeypatch.setattr(policy, "collect_facts", lambda *args: docs)
    report = {}
    plan = policy.build_plan(".", "tree", "base", [], True, report)
    assert plan["skip"] is True
    assert report["selection_source"] == "rule_skip"
    assert "仅文档改动" in plan["summary"]
    assert report.get("agent_selection") is None


def test_missing_or_invalid_selection_never_falls_back_to_full_suites(monkeypatch):
    monkeypatch.setattr(policy, "collect_facts", lambda *args: _facts())
    report = {}
    with pytest.raises(ValueError, match="缺少冲突处理 Agent 的选测清单"):
        policy.build_plan(".", "tree", "base", [], True, report)
    assert report["selection_source"] == "selection_failed"

    invalid = {"agent_selection": _selection("affected_modules", [_pytest_case()])}
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    with pytest.raises(ValueError, match="未覆盖规则要求"):
        policy.build_plan(".", "tree", "base", [], True, invalid)
    assert invalid["selection_source"] == "selection_failed"
    assert not any(
        item["kind"] == "suite"
        for item in invalid["agent_selection"]["checks"]
    )


def test_nonexistent_case_is_rejected(monkeypatch):
    facts = _facts()
    monkeypatch.setattr(policy, "collect_facts", lambda *args: facts)
    monkeypatch.setattr(
        policy, "_tree_source",
        lambda *args: "def test_existing():\n    pass\n",
    )
    selection = _selection("affected_modules", [_pytest_case()], [{
        "paths": ["backend/core.py"],
        "checks": ["pytest::backend/tests/test_core.py::test_value"],
        "reason": "覆盖核心改动",
    }])
    report = {"agent_selection": selection}
    with pytest.raises(ValueError, match="用例不存在"):
        policy.build_plan(".", "tree", "base", [], True, report)
    assert report["selection_source"] == "selection_failed"


def test_user_requested_full_detection_ignores_negated_requests():
    assert policy.user_requested_full("请跑全量测试，确认没有回归")
    assert policy.user_requested_full("这次执行全部测试和构建")
    assert policy.user_requested_full("请 run all tests")
    assert policy.user_requested_full("不要整组重跑，直接全量测试")
    assert not policy.user_requested_full("不要跑全量测试，只跑相关用例")
    assert not policy.user_requested_full("不用全量，按选测清单执行")
    for sentence in ("不跑全量测试", "不要默认跑全量测试", "如果有必要才跑全量测试",
                     "完整测试清单要保留", "只运行选中的所有用例"):
        assert not policy.user_requested_full(sentence)
    assert not policy.user_requested_full("继续")
    assert not policy.user_requested_full("")


def test_user_full_request_forces_full_scope_and_marks_source(monkeypatch):
    def facts():
        return _facts(minimum_scope="affected_modules", package_test="node --test")

    monkeypatch.setattr(policy, "collect_facts", lambda *args: facts())
    monkeypatch.setattr(policy, "_check_exists", lambda *args: None)
    partial = _selection("affected_modules", [_pytest_case()], [{
        "paths": ["backend/core.py"],
        "checks": ["pytest::backend/tests/test_core.py::test_value"],
        "reason": "直接依赖",
    }])
    report = {"user_requested_full": True, "agent_selection": partial}
    with pytest.raises(ValueError, match="未覆盖规则下限 full"):
        policy.build_plan(".", "tree", "base", [], True, report)
    assert report["selection_source"] == "selection_failed"

    suites = [
        {"id": "suite::pytest", "kind": "suite", "runner": "pytest",
         "reason": "用户要求全量", "integration": True},
        {"id": "suite::npm test", "kind": "suite", "runner": "npm test",
         "reason": "用户要求全量", "integration": True},
    ]
    full = _selection("full", suites, [{
        "paths": ["backend/core.py"],
        "checks": ["suite::pytest", "suite::npm test"],
        "reason": "用户明确要求全量",
    }])
    report = {"user_requested_full": True, "agent_selection": full}
    plan = policy.build_plan(".", "tree", "base", [], True, report)
    assert report["selection_source"] == "user_full"
    assert plan["selection_source"] == "user_full"
    assert plan["scope"] == "full"
    assert {group["file"] for group in plan["files"]} == {"pytest", "npm test"}

    docs = _facts(
        changed={"docs/guide.md"},
        source_changed=set(),
        required_paths=set(),
        minimum_scope="docs_only",
    )
    monkeypatch.setattr(policy, "collect_facts", lambda *args: docs)
    report = {"user_requested_full": True}
    plan = policy.build_plan(".", "tree", "base", [], True, report)
    assert plan["skip"] is True
    assert report["selection_source"] == "rule_skip"
