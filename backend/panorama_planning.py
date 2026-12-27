"""Bounded source inventory and advisory scheduling for panorama snapshots."""
import ast
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

import repositories

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]


def relative_path(value):
    path = value.replace("\\", "/").removeprefix("./")
    if ":" in path or any(p in ("", ".", "..") for p in path.split("/")) or not path.isprintable():
        raise ValueError("技术规划仅允许仓库相对路径")
    return path


class Interface(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Short
    mode: Literal["已有", "扩展", "新建", "待核实"]
    contract: Short
    source: str = Field(default="", max_length=180)

    @field_validator("source")
    @classmethod
    def validate_source(cls, value):
        return relative_path(value) if value else ""


class Technical(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    files: list[Short] = Field(default_factory=list, max_length=10)
    interfaces: list[Interface] = Field(default_factory=list, max_length=6)
    shared: list[Short] = Field(default_factory=list, max_length=8)
    risks: list[Short] = Field(default_factory=list, max_length=5)
    foundation: bool = False
    baseline: str = Field(default="", pattern=r"^(?:[0-9a-f]{12})?$")

    @field_validator("files")
    @classmethod
    def validate_paths(cls, values):
        return list(dict.fromkeys(relative_path(v) for v in values))


_SKIP = re.compile(r"(?i)(?:^|/)(?:\.|vendor/|node_modules/|build/|generated/)|secret|credential|password|private.key|api.key|token|\.min\.")
_SOURCE = re.compile(r"^[\w./ -]{1,160}\.(?:py|[cm]?[jt]sx?|go|rs|java|kt|cs|php|cpp|h|vue|rb)$")
_DECL = re.compile(
    r"(?m)^[ \t]*(?:(?:export|default|public|private|static|async|pub|abstract|final)\s+)*"
    r"(?:class|def|function|interface|type|enum|struct|func|fn|const|record|trait)\s+(\w{2,64})\b"
    r"|^[ \t]*@[\w.]+\.(get|put|post|patch|delete)\(['\"](/[\w/{}.-]{1,90})['\"]"
    r"|^[ \t]*(?:public|protected)\s+(?:static\s+)?[\w<>]+[ \t]+(\w{2,64})\("
)


def _shapes(code, names):
    """Only expose identifiers, never literal defaults, decorators or docstrings."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, RecursionError, ValueError):
        return {}
    shapes = {}
    for item in ast.walk(tree):
        if isinstance(item, ast.ClassDef):
            fields = [f.target.id for f in item.body
                      if isinstance(f, ast.AnnAssign) and isinstance(f.target, ast.Name)]
        elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fields = [arg.arg for arg in item.args.posonlyargs + item.args.args + item.args.kwonlyargs]
        else:
            continue
        if item.name in names:
            shapes[item.name] = [f for f in fields if len(f) <= 48 and not _SKIP.search(f)][:10]
    return shapes


def inventory(repo, query):
    """Read regular blobs from one Git commit. Never follow links or send bodies."""
    if not repo or not Path(repo).is_absolute() or repo.startswith(("\\\\", "//")):
        return {}

    tokens = set(re.findall(r"[a-z_][a-z_0-9]{2,}|[\u4e00-\u9fff]{2,}", query.lower())[:160])

    def score(value):
        value = value.lower()
        return sum(token in value for token in tokens)

    def rank(path):
        if _SOURCE.fullmatch(path) and not _SKIP.search(path):
            return (score(path), not re.search(r"(?i)test|spec", path),
                    bool(re.search(r"(?i)api|model|schema|service|router|types|common", path)))
        return None

    try:
        head, texts = repositories.ranked_snapshot(repo, rank)
        if not texts:
            return {}
        rows = []
        for path, code in texts.items():
            names = [a or d or f"{b.upper()} {c}" for a, b, c, d in _DECL.findall(code)]
            names = [n for n in dict.fromkeys(names) if not _SKIP.search(n)]
            names.sort(key=score, reverse=True)
            rows.append((score(path)*3 + score(" ".join(names)), path, names[:18]))
        rows.sort(key=lambda row: -row[0])
        files, shapes, remaining = {}, {}, 12000
        for _, path, names in rows:
            shape = _shapes(texts[path], names) if path.endswith(".py") else {}
            size = len(path) + len(str(names)) + len(str(shape))
            if size > remaining:
                continue
            remaining -= size
            files[path] = names
            if shape:
                shapes[path] = shape
            if remaining < 100:
                break
        return {"baseline": head[:12], "files": files, "参数与结构字段": shapes}
    except (OSError, ValueError):
        return {}


def ground(technical, source):
    technical.baseline = source.get("baseline", "")
    for api in technical.interfaces:
        symbols = source.get("files", {}).get(api.source, [])
        if api.mode in ("已有", "扩展") and api.name not in symbols:
            api.mode = "待核实"
        elif api.mode == "新建" and any(api.name in names for names in source.get("files", {}).values()):
            api.mode = "待核实"
    return technical


def coordinate(nodes):
    """Keep hard dependencies separate from conservative file/API conflict advice."""
    active = [n for n in nodes if n["kind"] == "requirement" and n["status"] in ("confirmed", "pending")]
    active.sort(key=lambda n: (n["stage"], ["high", "medium", "low"].index(n["priority"]), n["id"]))
    result, writes, uncertain = {}, {}, set()
    for n in active:
        key = n["id"]
        tech = n.get("technical") or {}
        if (not tech.get("baseline") or tech.get("risks")
                or any(i["mode"] == "待核实" for i in tech.get("interfaces", []))):
            uncertain.add(key)
        targets = {p.casefold() for p in tech.get("files", [])}
        targets.update(i["source"].casefold() for i in tech.get("interfaces", [])
                       if i["mode"] != "已有" and i["source"])
        targets.update(i["name"].casefold() for i in tech.get("interfaces", []) if i["mode"] != "已有")
        deps = [result.get(d) for d in n["dependsOn"]]
        blocked = any(not d or not d["wave"] for d in deps)
        wave = 1 + max((d["wave"] for d in deps if d), default=0)
        conflicts = {}
        for other, paths in writes.items():
            overlap = sorted(targets & paths)
            if overlap:
                conflicts[other] = overlap
                result[other]["conflicts"][key] = overlap
        occupied = {result[k]["wave"] for k in conflicts}
        while wave in occupied:
            wave += 1
        writes[key] = targets
        result[key] = dict(wave=0 if blocked else wave, conflicts=conflicts, parallel=[])
    for key, info in result.items():
        if info["wave"] and writes[key] and key not in uncertain:
            info["parallel"] = [k for k, peer in result.items()
                                if k != key and writes[k] and k not in uncertain and peer["wave"] == info["wave"]]
    return result


def handoff(items, node, info):
    tech = node.get("technical")
    if not tech and not any(items[d].get("technical") for d in node["dependsOn"]):
        return ""
    tech = tech or Technical().model_dump()
    lines = ["技术规划 · 建议第%d批 · 基线 %s（领取后核对当前源码）" %
             (info["wave"], tech["baseline"] or "未取得源码")]
    for label, ids in (("前置", node["dependsOn"]), ("可并行候选", info["parallel"])):
        if ids:
            lines.append(label + "：" + "、".join(items[k]["title"] for k in ids[:6]))
    if tech["foundation"]:
        lines.append("公共前置：统一实现并验证以下契约，后续需求复用。")
    for dep in node["dependsOn"]:
        parent = items[dep].get("technical") or {}
        if parent.get("shared"):
            lines.append("复用前置结构与模块：" + "、".join(parent["shared"]))
        for api in parent.get("interfaces", []):
            lines.append(f"沿用前置契约 {api['name']}：{api['contract']}")
    for api in tech["interfaces"]:
        lines.append(f"{api['mode']} {api['name']}：{api['contract']} {api['source']}".rstrip())
    for label, values in (("改动文件", tech["files"]), ("共享结构与模块", tech["shared"]), ("风险", tech["risks"])):
        if values:
            lines.append(label + "：" + "、".join(values))
    for key, overlap in list(info["conflicts"].items())[:6]:
        lines.append(f"协调 {items[key]['title']}：{', '.join(overlap)}")
    return "\n\n" + "\n".join(lines)
