"""Offline workbench smoke host. Only Codex probes/executors are substituted."""
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))
import host
import codex_adapter
import change_agent

db = Path(os.environ["FLOWPILOT_DB"])
if db.exists() or not db.parent.name.startswith(".workbench-smoke-"):
    raise SystemExit("Requires a new isolated smoke database")

test_home = db.parent
Path.home = classmethod(lambda cls: test_home)

probe = lambda: dict(
    installed=True, version="fixture-codex", launch="可启动", auth="离线模拟",
    transport="fixture", isolation="独立隔离工作树", ready=True,
    completed="未核验", checked_at="2026-12-14T00:00:00Z", reason="",
)
codex_adapter.probe = probe


def analyze(root, head, goal, acceptance, focus_files=None, timeout=240):
    assert not focus_files
    paths = ["alpha.js", "beta.js"]
    return json.dumps({
        "summary": "离线模拟分析报告：已检查 alpha.js 与 beta.js",
        "references": [{"path": name, "line": 1, "reason": "临时仓库中的源文件"} for name in paths],
        "plan": ["按模块职责分别核对实现"],
        "checks": ["确认两个模块均保留原有导出"],
        "unknowns": [],
    }, ensure_ascii=False)


def modify(workspace, task, timeout=300):
    root = Path(workspace).resolve()
    assert root.is_relative_to(test_home / ".codex" / "worktrees")
    if task.get("feedback"):
        assert "alpha = 10" in (root / "alpha.js").read_text()
        (root / "beta.js").write_text("export const beta = 21\n", encoding="utf-8")
        return "已修正 beta 导出。"
    (root / "alpha.js").write_text("export const alpha = 10\n", encoding="utf-8")
    (root / "beta.js").write_text("export const beta = 20\n", encoding="utf-8")
    return "离线模拟修改已分别更新 alpha.js 与 beta.js。"


codex_adapter.execute_agent = analyze
change_agent.execute_codex = modify
host.main()
