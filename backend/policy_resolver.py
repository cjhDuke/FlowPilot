"""S7.1 policy resolution, tool probing, and hard-constraint checks."""
from __future__ import annotations

import copy
import shutil
from typing import Any

import aliyun_adapter
import codex_adapter


DEFAULT_POLICY: dict[str, Any] = {
    "allowed_executors": ["codex", "aliyun", "offline"],
    "role_bindings": {
        "planner": "codex",
        "developer": "codex",
        "reviewer": "aliyun",
        "verifier": "offline",
    },
    "max_concurrency": 2,
    "max_rework_rounds": 2,
    "allow_external": False,
    "write_scope": {
        "mode": "isolated",
        "allowed_paths": [],
        "forbidden_paths": [".git", ".env"],
    },
    "budget_limit": {
        "max_duration_sec": 1800,
        "max_tokens": 0,
    },
    "forbid_upgrade": True,
    "require_verified_model": False,
    "fallback_mode": "pause",
    "project_params": {},
}

_EXECUTOR_NAMES = ("codex", "claude", "aliyun", "offline")


def _reason_from_exception(exc: Exception, fallback: str) -> str:
    text = str(exc).strip()
    return text or fallback


def probe_executors(conn, probe_override: dict | None = None) -> dict:
    """Probe all supported executors and return normalized capability metadata."""
    probes: dict[str, dict[str, Any]] = {
        "offline": {
            "ready": True,
            "external": False,
            "cost_tier": 0,
            "quota": "local",
            "model_verification": "verified",
            "model": "offline-deterministic",
            "reason": "本地离线执行器可用。",
        }
    }

    try:
        codex_status = codex_adapter.probe()
        if not isinstance(codex_status, dict):
            codex_status = {"ready": False, "reason": "Codex 探测结果格式无效。"}
    except Exception as exc:  # noqa: BLE001 - probe failures must degrade safely
        codex_status = {"ready": False, "reason": _reason_from_exception(exc, "Codex 探测失败。")}
    probes["codex"] = {
        "ready": bool(codex_status.get("ready")),
        "external": True,
        "cost_tier": 2,
        "quota": "unknown",
        "model_verification": "unverified",
        "model": codex_status.get("model", "") if isinstance(codex_status.get("model"), str) else "",
        "reason": str(codex_status.get("reason") or ("已就绪。" if codex_status.get("ready") else "Codex 当前不可用。")),
    }

    try:
        cli_path = shutil.which("claude")
    except Exception as exc:  # noqa: BLE001
        cli_path = None
        cli_reason = _reason_from_exception(exc, "claude 探测失败。")
    else:
        cli_reason = "已找到 claude 可执行文件。" if cli_path else "未找到 claude 可执行文件。"
    probes["claude"] = {
        "ready": bool(cli_path),
        "external": True,
        "cost_tier": 3,
        "quota": "unknown",
        "model_verification": "unverified",
        "model": "",
        "reason": cli_reason,
    }

    try:
        aliyun_status = aliyun_adapter.probe(conn)
        if not isinstance(aliyun_status, dict):
            aliyun_status = {"ready": False, "reason": "阿里云配置探测结果格式无效。"}
    except Exception as exc:  # noqa: BLE001
        aliyun_status = {"ready": False, "reason": _reason_from_exception(exc, "阿里云配置探测失败。")}
    probes["aliyun"] = {
        "ready": bool(aliyun_status.get("ready")),
        "external": True,
        "cost_tier": 1,
        "quota": "unknown",
        "model_verification": "verified",
        "model": aliyun_status.get("model", "") if isinstance(aliyun_status.get("model"), str) else "",
        "reason": str(aliyun_status.get("reason") or ("已就绪。" if aliyun_status.get("ready") else "阿里云配置当前不可用。")),
    }

    if isinstance(probe_override, dict):
        for name, override in probe_override.items():
            if name not in _EXECUTOR_NAMES or not isinstance(override, dict):
                continue
            previous_ready = probes[name]["ready"]
            probes[name].update(copy.deepcopy(override))
            if "reason" not in override:
                if not probes[name].get("ready") and previous_ready:
                    probes[name]["reason"] = "执行器被模拟为不可用。"
                elif probes[name].get("ready") and not previous_ready:
                    probes[name]["reason"] = "执行器被模拟为可用。"
    return probes


def _apply_nested_layer(
    effective: dict[str, Any],
    sources: dict[str, Any],
    layer: dict[str, Any],
    label: str,
) -> None:
    for field, value in layer.items():
        if value is None:
            continue
        current = effective.get(field)
        if isinstance(value, dict) and isinstance(current, dict):
            field_sources = sources.setdefault(field, {})
            for key, nested_value in value.items():
                if nested_value is None:
                    continue
                current[key] = copy.deepcopy(nested_value)
                field_sources[key] = label
        else:
            effective[field] = copy.deepcopy(value)
            if isinstance(value, dict):
                sources[field] = {key: label for key in value}
            else:
                sources[field] = label


def _add_option(options: list[str], message: str) -> None:
    if message not in options:
        options.append(message)


def _violation(code: str, role: str, executor: str, message: str) -> dict[str, str]:
    return {
        "code": code,
        "role": role,
        "executor": executor,
        "message": message,
    }


def _probe_for(probes: dict, executor: str) -> dict[str, Any]:
    probe = probes.get(executor)
    if isinstance(probe, dict):
        return probe
    return {
        "ready": False,
        "external": executor in {"codex", "aliyun", "claude"},
        "cost_tier": 99,
        "quota": "unknown",
        "model_verification": "unverified",
        "model": "",
        "reason": "执行器未注册或无法探测。",
    }


def _candidate_order(name: str, probe: dict[str, Any]) -> tuple[int, int, str]:
    return (int(probe.get("cost_tier", 99)), 0 if name == "offline" else 1, name)


def resolve_policy(
    template_default,
    template_ver_policy,
    repo_override,
    run_override,
    conn,
    template_category: str = "",
    goal: str = "",
    probe_override: dict | None = None,
    required_roles: list[str] | None = None,
) -> dict:
    """Merge policy layers and return effective policy, provenance, and constraints."""
    del goal
    effective = copy.deepcopy(DEFAULT_POLICY)
    sources: dict[str, Any] = {}
    for field, value in effective.items():
        if isinstance(value, dict):
            sources[field] = {key: "default" for key in value}
        else:
            sources[field] = "default"

    for label, layer in (
        ("template_default", template_default),
        ("template_ver", template_ver_policy),
        ("repo_override", repo_override),
        ("run_override", run_override),
    ):
        if isinstance(layer, dict):
            _apply_nested_layer(effective, sources, layer, label)

    probes = probe_executors(conn, probe_override)
    violations: list[dict[str, str]] = []
    options: list[str] = []
    fallback_applied: list[dict[str, str]] = []
    needs_external_confirm = False
    allowed = list(effective.get("allowed_executors") or [])
    allowed_set = set(allowed)
    fallback_mode = effective.get("fallback_mode", "pause")
    forbid_upgrade = bool(effective.get("forbid_upgrade", True))
    allow_external = bool(effective.get("allow_external", False))
    require_verified_model = bool(effective.get("require_verified_model", False))
    require_known_quota = bool(effective.get("require_known_quota", False))
    role_bindings = effective.get("role_bindings")
    if not isinstance(role_bindings, dict):
        role_bindings = {}
        effective["role_bindings"] = role_bindings
    roles = list(required_roles or [])
    if not roles:
        for layer in (template_default, template_ver_policy, run_override):
            if isinstance(layer, dict) and isinstance(layer.get("required_roles"), list):
                roles = [
                    role for role in layer["required_roles"]
                    if isinstance(role, str) and role
                ]
                if roles:
                    break
    if not roles:
        role_map = {
            "small-fix": ["developer"],
            "cross-module-feature": ["planner", "developer"],
            "diff-review": ["reviewer"],
            "release-prep": ["verifier"],
        }
        roles = list(role_map.get(template_category, []))
    if not roles:
        explicit_roles: list[str] = []
        for layer in (template_default, template_ver_policy, repo_override, run_override):
            bindings = layer.get("role_bindings") if isinstance(layer, dict) else None
            if isinstance(bindings, dict):
                for role in bindings:
                    if role not in explicit_roles:
                        explicit_roles.append(role)
        roles = explicit_roles or list(role_bindings.keys())

    for role in roles:
        executor = role_bindings.get(role)
        if not executor or not isinstance(executor, str):
            violations.append(_violation(
                "role_binding_missing", role, "",
                f"必需角色 {role} 未绑定执行器，已暂停等待人工配置。",
            ))
            _add_option(options, "为该必需角色配置允许且已就绪的执行器后重新预览。")
            continue

        probe = _probe_for(probes, executor)
        if executor not in allowed_set:
            violations.append(_violation(
                "executor_not_allowed", role, executor,
                f"角色 {role} 绑定的执行器 {executor} 不在 allowed_executors 中。",
            ))
            _add_option(options, "调整 allowed_executors 或角色绑定后重新预览，系统不会静默切换。")
            continue

        if not probe.get("ready"):
            target_tier = int(probe.get("cost_tier", 99))
            allowed_ready = {
                name: _probe_for(probes, name)
                for name in allowed
                if _probe_for(probes, name).get("ready")
            }
            applied = False
            if fallback_mode == "lighter_allowed":
                lower_candidates = [
                    (name, candidate_probe)
                    for name, candidate_probe in allowed_ready.items()
                    if int(candidate_probe.get("cost_tier", 99)) <= target_tier
                    and (not candidate_probe.get("external") or allow_external)
                ]
                lower_candidates.sort(key=lambda item: _candidate_order(item[0], item[1]))
                if lower_candidates:
                    replacement, replacement_probe = lower_candidates[0]
                    role_bindings[role] = replacement
                    sources.setdefault("role_bindings", {})[role] = "fallback"
                    fallback_applied.append({
                        "role": role,
                        "from": executor,
                        "to": replacement,
                        "reason": "tool_unavailable",
                    })
                    executor, probe, applied = replacement, replacement_probe, True
                else:
                    expensive = [
                        (name, candidate_probe)
                        for name, candidate_probe in allowed_ready.items()
                        if int(candidate_probe.get("cost_tier", 99)) > target_tier
                    ]
                    if expensive and forbid_upgrade:
                        violations.append(_violation(
                            "upgrade_forbidden", role, executor,
                            f"执行器 {executor} 不可用，且策略禁止静默升级到更昂贵执行器。",
                        ))
                        _add_option(options, "恢复更轻量执行器，或由人工明确修改 forbid_upgrade 策略后重新预览。")
                    elif expensive:
                        usable_expensive = [
                            (name, candidate_probe)
                            for name, candidate_probe in expensive
                            if not candidate_probe.get("external") or allow_external
                        ]
                        if usable_expensive:
                            usable_expensive.sort(key=lambda item: _candidate_order(item[0], item[1]))
                            replacement, replacement_probe = usable_expensive[0]
                            role_bindings[role] = replacement
                            sources.setdefault("role_bindings", {})[role] = "fallback"
                            fallback_applied.append({
                                "role": role,
                                "from": executor,
                                "to": replacement,
                                "reason": "upgrade_allowed_by_policy",
                            })
                            executor, probe, applied = replacement, replacement_probe, True
            elif fallback_mode == "offline":
                offline_probe = _probe_for(probes, "offline")
                if "offline" in allowed_set and offline_probe.get("ready"):
                    role_bindings[role] = "offline"
                    sources.setdefault("role_bindings", {})[role] = "fallback"
                    fallback_applied.append({
                        "role": role,
                        "from": executor,
                        "to": "offline",
                        "reason": "tool_unavailable",
                    })
                    executor, probe, applied = "offline", offline_probe, True
            if not applied:
                if not any(v["code"] == "upgrade_forbidden" and v["role"] == role for v in violations):
                    violations.append(_violation(
                        "tool_unavailable", role, executor,
                        f"角色 {role} 所需的执行器 {executor} 当前不可用，已暂停且不会静默切换。",
                    ))
                    _add_option(options, "修复、安装或登录所需执行器，或人工调整回退策略后重新预览。")
                continue

        if probe.get("external") and not allow_external:
            needs_external_confirm = True
            _add_option(options, "启动前需在批准确认中明确勾选允许本次外发范围。")
            has_nonexternal = any(
                name in allowed_set and _probe_for(probes, name).get("ready")
                and not _probe_for(probes, name).get("external")
                for name in probes
            )
            if fallback_mode == "pause" and not has_nonexternal:
                violations.append(_violation(
                    "external_confirmation_required", role, executor,
                    f"角色 {role} 使用外部执行器 {executor}，确认外发前不得启动。",
                ))
                _add_option(options, "在批准确认中明确勾选允许外发，或改用已就绪的非外发执行器。")

        if require_verified_model and probe.get("model_verification") != "verified":
            violations.append(_violation(
                "model_unverified", role, executor,
                f"角色 {role} 的执行器 {executor} 无法核验最终模型，违反 require_verified_model。",
            ))
            _add_option(options, "改用支持模型可核验的执行器，或人工调整 require_verified_model 后重新预览。")

        if require_known_quota and probe.get("quota") == "unknown":
            violations.append(_violation(
                "quota_unknown", role, executor,
                f"角色 {role} 的执行器 {executor} 未公开实际额度，无法满足已知额度要求。",
            ))
            _add_option(options, "改用额度已知的执行器，或人工调整额度要求后重新预览。")

    unknown_external = [
        name for name in _EXECUTOR_NAMES
        if _probe_for(probes, name).get("external")
        and _probe_for(probes, name).get("quota") == "unknown"
    ]
    transparency_notes: list[str] = []
    if unknown_external:
        transparency_notes.append(
            f"{'、'.join(unknown_external)} 为外部工具；外部工具未公开实际额度，显示为未知。"
        )

    constraints_check = {
        "blocked": bool(violations),
        "violations": violations,
        "options": options,
        "needs_external_confirm": needs_external_confirm,
        "fallback_applied": fallback_applied,
        "transparency_notes": transparency_notes,
    }
    return {
        "effective": effective,
        "sources": sources,
        "tool_probes": probes,
        "constraints_check": constraints_check,
        "transparency_notes": transparency_notes,
    }


def decide_dispatch(
    template_key: str,
    goal: str,
    effective_policy: dict,
    workstream_hints=None,
) -> dict:
    """Choose a single, readonly, or parallel dispatch mode from the approved policy."""
    key = (template_key or "").strip()
    if key in {"diff-review", "release-prep"}:
        mode, count = "readonly", 1
        rationale = "只读/发布准备模板，严禁修改工作区代码，仅启动只读分析或检查。"
    elif key == "small-fix":
        mode, count = "single", 1
        rationale = "小修复默认单执行者路径，避免不必要的第二 Agent 调度与交接开销。"
    elif key == "cross-module-feature":
        goal_text = (goal or "").casefold()
        keywords = ("跨模块", "前后端", "并行", "同时", "以及", "和")
        hints = workstream_hints if isinstance(workstream_hints, list) else []
        multi_module = any(keyword in goal_text for keyword in keywords) or len(hints) >= 2
        if multi_module:
            try:
                max_concurrency = max(1, int(effective_policy.get("max_concurrency", 1)))
            except (TypeError, ValueError):
                max_concurrency = 1
            mode, count = "parallel", min(max_concurrency, 2)
            rationale = "需求涉及多个相对独立的模块边界，适合拆分为并行工作流在独立工作树中推进后统一集成验收。"
        else:
            mode, count = "single", 1
            rationale = "当前需求范围较集中，按需调度建议先走单执行者串行/单人路径以减少合并与上下文同步成本。"
    else:
        mode, count = "single", 1
        rationale = "当前需求范围较集中，按需调度建议先走单执行者串行/单人路径以减少合并与上下文同步成本。"
    return {
        "dispatch_mode": mode,
        "agent_count": count,
        "rationale": rationale,
        "dispatch_rationale": rationale,
    }
