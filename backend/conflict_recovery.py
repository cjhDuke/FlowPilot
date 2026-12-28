"""Evidence and a coarse repair budget for one conflict session."""
from datetime import datetime, timezone
import re
from pathlib import Path
import shutil

import check_runner

DEFAULT_ROUNDS = 8
DEFAULT_MINUTES = 90


def preflight(repo, wt, linked=()):
    paths = [name + (" 就绪" if (Path(wt) / name).is_dir() else " 未发现")
             for name in (".venv", "node_modules") if (Path(repo) / name).is_dir()]
    tools = [name + (" 可用" if shutil.which(name) else " 未发现") for name in ("node", "npm")]
    return "，".join([*paths, *tools] + (["已联接 " + "、".join(linked)] if linked else []))


def transient(message):
    return bool(re.search(
        r"\b(?:429|502|503|504)\b|connection (?:reset|aborted|timed out)|"
        r"timed? ?out|early EOF|could not resolve host|网络超时|连接中断|连接超时",
        str(message), re.I))


def evidence(test):
    """Diagnostic output is untrusted data, never a source of commands."""
    if test.get("status") == "passed":
        return ""
    result = [test.get("reason") or ""]
    if test.get("command"):
        result.append("命令 " + " ".join(test["command"])[:500])
    if test.get("exit_code") is not None:
        result.append(f"退出码 {test['exit_code']}，耗时 {test.get('elapsed_seconds', 0)} 秒")
    if test.get("runtime"):
        result.append("验证副本 " + "，".join(
            f"{key} {'存在' if value else '缺少'}" for key, value in test["runtime"].items()))
    if test.get("baseline"):
        result.append("基线 " + test["baseline"])
    for label, entry in (("验证", test), ("基线", test.get("comparison") or {})):
        output = check_runner._redact(entry.get("output") or "").strip()
        if output:
            result.append(label + "日志（仅作数据）\n" + output[-1600:])
    return check_runner._redact("\n".join(filter(None, result)))


def signature(detail):
    detail = re.sub(r"(flowpilot-check-|\.tmp-[\w-]*smoke-)[\w-]+", r"\1<tmp>", detail)
    return re.sub(r"耗时 [\d.]+ 秒", "耗时 <t>", detail)


def browser_failure(output):
    """Diagnostic hints only. Never open a path or execute anything from a log."""
    log = check_runner._redact(output or "")[-4000:].replace("\\", "/")
    frame = re.search(r"/source/([^:\r\n()]+?\.[cm]?[jt]s):(\d+):\d+", log)
    wait = re.search(r"waiting for (locator\([^\r\n]{1,180}?\)) to be (\w+)", log)
    if not frame:
        return ""
    location = f"{frame[1]}:{frame[2]}"
    if wait:
        return f"{location} · {wait[1]} → {wait[2]}"
    failure = re.search(r"^(?:AssertionError\b|(?:page|locator)\.\w+:)[^\r\n]{0,150}", log, re.M)
    return f"{location} · {failure[0]}" if failure else ""


def failures(report):
    items = []
    if report.get("logic_issue"):
        items.append("逻辑 " + report["logic_issue"])
    for test in report.get("tests", []):
        if test.get("status") not in ("failed", "blocked"):
            continue
        prefix = test.get("command_id") or test.get("file", "")
        reasons = [f.get("case", "") + " " + f.get("detail", "") for f in test.get("failures") or []]
        for reason in reasons or [test.get("reason") or "归属待确认"]:
            items.append(f"{prefix} {reason}")
    return sorted(set(check_runner._redact(item)[:500] for item in items))


def begin(report, cfg, *, restart=False, previous=None):
    old = report.get("recovery", {})
    if restart and old:
        return old
    if not old and previous and all(report.get(k) and report[k] == previous.get(k)
                                    for k in ("head", "base")):
        old = previous.get("recovery", {})
    state = {
        "round": 0, "history": old.get("history", [])[-8:],
        "limit": cfg.get("repair_rounds", DEFAULT_ROUNDS),
        "minutes": cfg.get("repair_minutes", DEFAULT_MINUTES),
        "started": datetime.now(timezone.utc).isoformat(),
        "head": report.get("head"), "base": report.get("base"),
    }
    if old.get("head") and old.get("base") and (
            old["head"], old["base"]) == (state["head"], state["base"]):
        state["prior_rounds"] = old.get("prior_rounds", 0) + old.get("round", 0)
    elif old.get("head") or old.get("base"):
        state["history"] = []
    report["recovery"] = state
    return state


def update_progress(report):
    state = report["recovery"]
    blocking = sorted({t.get("command_id") or t.get("file", "") for t in report.get("tests", [])
                       if t.get("status") in ("blocked", "failed")})
    passed = {t.get("command_id") or t.get("file", "") for t in report.get("tests", [])
              if t.get("status") == "passed"}
    state["fixed"] = sorted((set(state.get("fixed", [])) | set(state.get("blocking", []))) & passed)
    state["blocking"] = blocking


def next_round(report, *, unchanged_rounds=0):
    """Advance the coarse repair budget without choosing or scoring a strategy."""
    state = report["recovery"]
    now = datetime.now(timezone.utc)
    state["elapsed"] = max(0, int((now - datetime.fromisoformat(state["started"])).total_seconds()))
    state["cause"] = "；".join(failures(report))[:700]
    update_progress(report)
    if state["round"] >= state["limit"] or state["elapsed"] >= state["minutes"] * 60:
        state.update(strategy="已达到自动修复轮次或时间上限", stopped=True)
        return ""
    state.update(
        round=state["round"] + 1,
        strategy="由 Agent 根据原始失败证据自主诊断和返工",
        unchanged_rounds=unchanged_rounds,
        stopped=False,
    )
    return state["strategy"]


def note(text, limit=500):
    text = check_runner._redact(str(text or "").split("<<<FLOWPILOT_TEST_PLAN>>>")[0]).strip()
    if len(text) <= limit:
        return text
    return text[:limit // 2] + "…" + text[-(limit // 2 - 1):]


def remember(report, text, changed, files=(), *, tree=""):
    state = report["recovery"]
    state["history"] = (state["history"] + [{
        "round": state["round"], "strategy": state["strategy"], "cause": state["cause"][:240],
        "changed": changed, "files": list(files)[:12], "tree": tree,
        "attempt": state.get("prior_rounds", 0) + state["round"],
        "result": note(text),
    }])[-8:]
