"""Small environment and transient-network helpers for conflict orchestration."""
from pathlib import Path
import re
import shutil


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
