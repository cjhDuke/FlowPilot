"""Role-specific review agents. They communicate through validated handoffs, never shared chat history."""
import json
import re

from pydantic import BaseModel, Field

from document_tools import Task, TaskList, structured
from memory import format_context


# The same owner may run several tools. The UI groups those steps by owner.
ROLES = {
    "reader": ("资料专员", "读取指定文件，向分析人员交付可核对的原文。"),
    "analyst": ("需求分析师", "从材料中拆分开发任务，每项任务都保留原文依据。"),
    "risk": ("风险评审师", "独立评审每项任务的边界和风险，提出防范建议。"),
    "tester": ("验收设计师", "为每项任务设计可操作的检查步骤和预期结果。"),
    "reviewer": ("交付校对员", "核对两份交付与任务的对应关系，汇合风险和验收建议。"),
    "writer": ("报告编辑", "按连线顺序组织素材，整理成可下载的 Markdown 报告。"),
    "tutor": ("课程研究员", "按原文目录提炼要点，并核实引文是否属于相应章节。"),
    "priority": ("计划专员", "按强制约束、一般功能和统计需求排序，再按指定级别筛选。"),
}
class Finding(BaseModel):
    id: int = Field(ge=1)
    source: str = Field(min_length=1)
    observation: str = Field(min_length=1)
    action: str = Field(min_length=1)


class Findings(BaseModel):
    items: list[Finding] = Field(min_length=1)


class Handoff(BaseModel):
    role: str
    tasks: list[Task]
    findings: list[Finding]


def identify(text):
    """The offline analyst uses numbered requirements, or one explicit requirement per line."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    numbered = re.compile(r"^(?:R(?:EQ)?[-_ ]?\d+|\d+[、.）)])[\s:：.-]*", re.IGNORECASE)
    candidates = [line for line in lines if numbered.match(line)]
    if not candidates:
        candidates = [line for line in lines if re.search(r"必须|可以|应当|需要|不得|支持|能够|允许|禁止", line)]
    if not candidates:
        raise ValueError("未识别到独立需求。请使用 R1、R2 等编号，或选择在线模型解析自由文本。")
    items = [Task(source=line, task=numbered.sub("", line).strip()) for line in candidates]
    return TaskList(items=items).model_dump_json()


def local_findings(task, role):
    text = task.source
    if re.search(r"数量|库存不足|额度|上限|下限|金额", text):
        risk = ("边界值和并发操作可能使数量超出允许范围。", "提交时复核可用量，在同一次操作中完成校验和更新。")
        test = ("分别提交零、恰好可用和超过可用量的请求。", "仅接受合法数量，拒绝时保持原有数据。")
    elif re.search(r"导出|报表|下载", text):
        risk = ("导出结果可能越过筛选范围或访问权限。", "复用查询的权限和筛选条件，检查起止日期。")
        test = ("准备范围内外的数据，以授权和未授权身份分别导出。", "授权文件仅包含所选范围的记录，未授权请求无法获取数据。")
    elif re.search(r"查询|搜索|筛选", text):
        risk = ("无结果或切换筛选条件时可能误用上一次的结果。", "覆盖空结果和连续筛选场景。")
        test = ("先使用可命中条件查询，再切换到无匹配条件。", "首次返回匹配项，第二次显示空结果且不保留旧数据。")
    elif re.search(r"权限|角色|管理员|登录|密码", text):
        risk = ("用户身份或权限变化后可能继续访问受限资源。", "在服务端核对当前身份和授权范围。")
        test = ("用已授权和未授权的账号分别执行目标操作。", "只有已授权的账号可完成操作。")
    else:
        risk = ("异常输入下的行为需要确认。", "与需求方补充失败处理和数据一致性要求。")
        test = ("按该需求准备有效输入并执行任务，再尝试缺失必填项的输入。", "正常操作符合原文，输入缺失时给出可定位的提示。")
    return risk if role == "risk" else test


def assess(tool, raw, mode, api_key, role, memory=None):
    tasks = TaskList.model_validate_json(raw).items
    if mode == "本地":
        findings = []
        for index, task in enumerate(tasks, 1):
            observation, action = local_findings(task, role)
            findings.append(Finding(id=index, source=task.source, observation=observation, action=action))
    else:
        name, goal = ROLES[role]
        fields = ("observation 写风险，action 写应对建议" if role == "risk" else
                  "observation 写具体操作和输入条件，action 写可核验的预期结果")
        instruction = (
            f"你是{name}。{goal}你接收了需求分析师的任务清单。{fields}。"
            '每个 id 恰好返回一次，不能合并或增加任务。只提出有依据的建议，未知条件标为待确认。'
            '返回 {"items":[{"id":1,"source":"任务原文中支持该结论的连续原文片段","observation":"…","action":"…"}]}。'
        )
        context = format_context(memory)
        if context:
            instruction += "\n" + context
        payload = [{"id": i, **task.model_dump()} for i, task in enumerate(tasks, 1)]
        result = structured(json.dumps(payload, ensure_ascii=False), instruction, Findings, api_key)
        findings = sorted(result.items, key=lambda item: item.id)
        if [item.id for item in findings] != list(range(1, len(tasks) + 1)):
            raise ValueError(f"{name}交付的任务编号有遗漏、重复或越界，无法合并。"
                             "请重试一次；仍失败请更换模型，或把该节点改为本地规则。")
        for finding, task in zip(findings, tasks):
            if finding.source not in task.source:
                raise ValueError(f"{name}交付的引用无法在任务原文中定位，无法合并。"
                                 "请重试一次；仍失败请更换模型，或把该节点改为本地规则。")
    return Handoff(role=role, tasks=tasks, findings=findings).model_dump_json()


def _table_cell(text):
    return text.replace("|", "\\|").replace("\n", " ")


def review(inputs):
    answers = {item.role: item for item in map(Handoff.model_validate_json, inputs)}
    risk, tester = answers["risk"], answers["tester"]
    if risk.tasks != tester.tasks:
        raise ValueError("风险与验收建议的来源任务不同，无法合并。"
                         "请确认风险与验收两个节点连接的是同一份任务清单，然后重新运行。")
    n = len(risk.tasks)
    # 逐条对齐：每条任务必须恰好对应一条风险、一条验收，编号连续一致。
    for handoff, label in ((risk, "风险"), (tester, "验收")):
        if [item.id for item in handoff.findings] != list(range(1, n + 1)):
            raise ValueError(f"{label}评审的任务编号有遗漏、重复或越界，无法合并。"
                             "请重试一次；仍失败请更换模型，或把该节点改为本地规则。")

    lines = [f"共核对 {n} 项任务，每项均含风险评审和验收设计。"]
    rows = ["| 需求 | 风险 | 验收操作 | 预期结果 |", "| --- | --- | --- | --- |"]
    for task, issue, case in zip(risk.tasks, risk.findings, tester.findings, strict=True):
        rows.append(f"| {_table_cell(task.task)} | {_table_cell(issue.observation)} | "
                    f"{_table_cell(case.observation)} | {_table_cell(case.action)} |")
    lines.append("## 需求追踪矩阵\n\n" + "\n".join(rows))
    lines.append("## 逐条详情")
    for i, (task, issue, case) in enumerate(zip(risk.tasks, risk.findings, tester.findings, strict=True), 1):
        lines.append(f"## {i}. {task.task}\n\n- 原文依据：{task.source}\n"
                     f"- 风险：{issue.observation}\n- 应对建议：{issue.action}\n"
                     f"- 验收操作：{case.observation}\n- 预期结果：{case.action}")
    return "\n\n".join(lines)


class AnalysisReference(BaseModel, extra="forbid", strict=True):
    path: str = Field(min_length=1, max_length=1024)
    line: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000, pattern=r"\S")


class AnalysisReport(BaseModel, extra="forbid", strict=True):
    summary: str = Field(min_length=1, max_length=8000, pattern=r"\S")
    references: list[AnalysisReference] = Field(min_length=1, max_length=50)
    plan: list[str] = Field(min_length=1, max_length=50)
    checks: list[str] = Field(min_length=1, max_length=50)
    unknowns: list[str] = Field(max_length=50)

    @classmethod
    def checked(cls, raw, files):
        if not isinstance(raw, str) or len(raw) > 64000:
            raise ValueError("报告过大或为空")
        result = cls.model_validate_json(raw)
        if any(not item.strip() for item in result.plan + result.checks + result.unknowns):
            raise ValueError("报告存在空白步骤")
        for ref in result.references:
            if ref.path not in files or ref.line > len(files[ref.path].splitlines()):
                raise ValueError("引用超出预览范围")
        return result.model_dump()

    @classmethod
    def checked_repo(cls, raw, root, head):
        if not isinstance(raw, str) or len(raw) > 64000:
            raise ValueError("报告过大或为空")
        result = cls.model_validate_json(raw)
        if any(not item.strip() for item in result.plan + result.checks + result.unknowns):
            raise ValueError("报告存在空白步骤")
        import repositories
        ref_paths = list({ref.path for ref in result.references})
        repo_files = repositories.snapshot(root, head, ref_paths)
        for ref in result.references:
            if ref.path not in repo_files or ref.line > len(repo_files[ref.path].splitlines()):
                raise ValueError("引用超出仓库文件范围")
        return result.model_dump()
