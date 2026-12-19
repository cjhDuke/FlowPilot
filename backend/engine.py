from collections import deque
from io import BytesIO
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from office_documents import extract_docx, extract_pptx
from agents import ROLES, assess, identify, review
from document_tools import aggregate, extract, prioritize, summarize


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Node(Contract):
    id: str = Field(min_length=1)
    tool: str
    params: dict[str, str] = Field(default_factory=dict)
    x: float = 0
    y: float = 0


class Edge(Contract):
    source: str
    target: str


class Workflow(Contract):
    version: Literal[1] = 1
    nodes: list[Node] = Field(max_length=64)
    edges: list[Edge] = Field(max_length=256)


TOOLS = {
    "read": {"label": "读取文档", "params": ["file_id"], "inputs": [0, 0], "output": "text", "owner": "reader"},
    "section": {"label": "添加小节", "params": ["heading"], "inputs": [1, 1], "output": "text", "owner": "writer"},
    "join": {"label": "合并文本", "params": [], "inputs": [2, 64], "output": "text", "owner": "writer"},
    "report": {"label": "生成报告", "params": ["title"], "inputs": [1, 1], "output": "markdown", "owner": "writer"},
    "extract": {"label":"提取需求与任务", "params":[], "inputs":[1,1], "output":"tasks", "external":True, "owner": "analyst"},
    "prioritize": {"label":"计算任务优先级", "params":[], "inputs":[1,1], "input_type":"tasks", "output":"ranked", "owner": "priority"},
    "aggregate": {"label":"筛选汇总任务", "params":["level"], "inputs":[1,1], "input_type":"ranked", "output":"text", "owner": "priority"},
    "summarize": {"label":"按章提炼知识点", "params":[], "inputs":[1,1], "output":"text", "external":True, "owner": "tutor"},
    "identify": {"label":"识别编号需求", "params":[], "inputs":[1,1], "output":"tasks", "owner": "analyst"},
    "risk": {"label":"评审风险", "params":["mode"], "inputs":[1,1], "input_type":"tasks", "output":"assessment", "external":True, "owner": "risk"},
    "acceptance": {"label":"设计验收用例", "params":["mode"], "inputs":[1,1], "input_type":"tasks", "output":"assessment", "external":True, "owner": "tester"},
    "review": {"label":"核对评审结果", "params":[], "inputs":[2,2], "input_type":"assessment", "output":"text", "owner": "reviewer"},
}


def tool_catalog():
    catalog = {}
    for key, tool in TOOLS.items():
        name, goal = ROLES[tool["owner"]]
        public = {k: v for k, v in tool.items() if k != "owner"}
        catalog[key] = {**public, "agent": {"id": tool["owner"], "name": name, "goal": goal}}
    return catalog


def uses_model(node):
    return TOOLS[node.tool].get("external", False) and node.params.get("mode") != "本地"


def collaboration_flow(file_id, online=False):
    mode = "DeepSeek" if online else "本地"
    return Workflow(nodes=[
        Node(id="source", tool="read", params={"file_id":file_id}, x=0, y=96),
        Node(id="tasks", tool="extract" if online else "identify", x=232, y=96),
        Node(id="risks", tool="risk", params={"mode":mode}, x=464, y=0),
        Node(id="tests", tool="acceptance", params={"mode":mode}, x=464, y=192),
        Node(id="check", tool="review", x=696, y=96),
        Node(id="delivery", tool="report", params={"title":"需求协作评审报告"}, x=928, y=96),
    ], edges=[Edge(source=a, target=b) for a, b in (
        ("source","tasks"), ("tasks","risks"), ("tasks","tests"),
        ("risks","check"), ("tests","check"), ("check","delivery"),
    )])


def compile_graph(flow):
    nodes = {}
    parents = {}
    children = {}
    for node in flow.nodes:
        if node.id in nodes:
            raise ValueError(f"{node.id}：节点 ID 重复")
        if node.tool not in TOOLS:
            raise ValueError(f"{node.id}：未注册工具 {node.tool}")
        keys = TOOLS[node.tool]["params"]
        if set(node.params) != set(keys) or not all(node.params[key].strip() for key in keys):
            raise ValueError(f"{node.id}：参数应为 {keys} 且不可为空")
        if node.tool == "aggregate" and node.params["level"] not in ("全部","高","中","低"):
            raise ValueError(f"{node.id}：筛选级别须为全部、高、中或低")
        if node.tool in ("risk", "acceptance") and node.params["mode"] not in ("本地", "DeepSeek"):
            raise ValueError(f"{node.id}：协作方式须为本地或 DeepSeek")
        nodes[node.id] = node
        parents[node.id], children[node.id] = [], []
    if not nodes:
        raise ValueError("画布为空，请先在画布上添加至少一个节点再保存或运行。")
    for edge in flow.edges:
        source, target = edge.source, edge.target
        if source not in nodes or target not in nodes:
            raise ValueError(f"{source} → {target}：节点不存在")
        if source in parents[target]:
            raise ValueError(f"{source} → {target}：连线重复")
        parents[target].append(source)
        children[source].append(target)
    remaining = {key: len(value) for key, value in parents.items()}
    ready = deque(key for key in nodes if not remaining[key])
    order = []
    while ready:
        current = ready.popleft()
        order.append(nodes[current])
        for child in children[current]:
            remaining[child] -= 1
            if not remaining[child]:
                ready.append(child)
    if len(order) != len(nodes):
        raise ValueError("环路阻塞节点：" + "、".join(key for key in nodes if remaining[key])
                         + "。工作流必须无环，请删除这些节点之间形成回路的其中一条连线。")
    for node in order:
        low, high = TOOLS[node.tool]["inputs"]
        if not low <= len(parents[node.id]) <= high:
            raise ValueError(f"{node.id}：需要 {low}–{high} 个上游文本")
        for upstream in parents[node.id]:
            if TOOLS[nodes[upstream].tool]["output"] != TOOLS[node.tool].get("input_type", "text"):
                raise ValueError(f"{upstream} → {node.id}：输出类型不匹配")
        if node.tool == "review":
            left, right = parents[node.id]
            if {nodes[left].tool, nodes[right].tool} != {"risk", "acceptance"} or parents[left] != parents[right]:
                raise ValueError(f"{node.id}：请连接基于同一份任务清单的风险评审和验收设计。")
    return order, parents


def read_document(filename, content):
    suffix = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if suffix in {"txt", "md", "markdown"}:
        try:
            result = content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("TXT、MD 和 Markdown 必须使用 UTF-8 编码") from error
    elif suffix == "docx":
        result = extract_docx(content)
    elif suffix == "pptx":
        result = extract_pptx(content)
    elif suffix in {"doc", "ppt"}:
        raise ValueError(f"不支持旧版 {suffix.upper()} 格式，请先用 Office/WPS 另存为 DOCX 或 PPTX 后重新上传")
    elif suffix == "pdf":
        try:
            reader = PdfReader(BytesIO(content))
            if reader.is_encrypted:
                raise ValueError("不支持加密 PDF，请先去除文档密码或另存为未加密的 PDF 后重新上传")
            result = "\n".join(page.extract_text() or "" for page in reader.pages)
        except PyPdfError as error:
            raise ValueError(f"PDF 解析失败：{error}。若这是扫描件或图片版 PDF，请另存为文字版 PDF 或 TXT 后重新上传") from error
    else:
        raise ValueError("不支持的文档格式，请上传 TXT、MD、Markdown、文本型 PDF、DOCX 或 PPTX")
    if not result.strip():
        raise ValueError("未读取到文本；请使用非空文本或包含正文内容的文档")
    return result


DOCUMENT_LIMIT = 20 * 1024 * 1024
ANALYSIS_LIMIT = 256_000


def _read_handler(node, inputs, read_file, api_key, memory=None):
    return read_file(node.params["file_id"])


def _section_handler(node, inputs, read_file, api_key, memory=None):
    return f"## {node.params['heading']}\n\n{inputs[0]}"


def _join_handler(node, inputs, read_file, api_key, memory=None):
    return "\n\n".join(inputs)


def _report_handler(node, inputs, read_file, api_key, memory=None):
    return f"# {node.params['title']}\n\n{inputs[0]}\n"


def _extract_handler(node, inputs, read_file, api_key, memory=None):
    return extract(inputs[0], api_key, memory)


def _identify_handler(node, inputs, read_file, api_key, memory=None):
    return identify(inputs[0])


def _assess_handler(node, inputs, read_file, api_key, memory=None):
    return assess(node.tool, inputs[0], node.params["mode"], api_key, TOOLS[node.tool]["owner"], memory)


def _assess_local_handler(node, inputs, read_file, api_key, memory=None):
    return assess(node.tool, inputs[0], "本地", api_key, TOOLS[node.tool]["owner"])


def _review_handler(node, inputs, read_file, api_key, memory=None):
    return review(inputs)


def _prioritize_handler(node, inputs, read_file, api_key, memory=None):
    return prioritize(inputs[0])


def _aggregate_handler(node, inputs, read_file, api_key, memory=None):
    return aggregate(inputs[0], node.params["level"])


def _summarize_handler(node, inputs, read_file, api_key, memory=None):
    return summarize(inputs[0], api_key, memory)


HANDLERS = {
    "read": _read_handler,
    "section": _section_handler,
    "join": _join_handler,
    "report": _report_handler,
    "extract": _extract_handler,
    "identify": _identify_handler,
    "risk": _assess_handler,
    "acceptance": _assess_handler,
    "review": _review_handler,
    "prioritize": _prioritize_handler,
    "aggregate": _aggregate_handler,
    "summarize": _summarize_handler,
}


LOCAL_FALLBACK = {
    "extract": _identify_handler,
    "risk": _assess_local_handler,
    "acceptance": _assess_local_handler,
}


def evaluate(node, inputs, read_file, api_key, memory=None):
    # Keep large local conversions separate from model requests and branching analyses.
    local_text = node.tool in {"read", "section", "join", "report"}
    if not local_text and any(len(text) > ANALYSIS_LIMIT for text in inputs):
        raise ValueError("分析内容超过 256000 字符，请拆分文档后重试。")
    if node.tool == "join" and sum(map(len, inputs)) > DOCUMENT_LIMIT:
        raise ValueError("合并后的文本过大，请减少输入文档。")
    handler = HANDLERS.get(node.tool)
    if handler is None:
        raise ValueError(f"没有可执行实现：{node.tool}")
    degraded = False
    if uses_model(node):
        # 外部模型调用失败（网络、额度、格式等）时，回退到本地规则兜底。
        try:
            result = handler(node, inputs, read_file, api_key, memory)
        except Exception:
            fallback = LOCAL_FALLBACK.get(node.tool)
            if fallback is None:
                raise
            result = fallback(node, inputs, read_file, api_key)
            degraded = True
    else:
        result = handler(node, inputs, read_file, api_key, memory)
    # Leave room for the Markdown title when the source is exactly at the upload limit.
    limit = DOCUMENT_LIMIT + 4096 if local_text else ANALYSIS_LIMIT
    if len(result) > limit:
        raise ValueError(f"单节点文本超过 {limit} 字符上限，请拆分文档。")
    return result, degraded
