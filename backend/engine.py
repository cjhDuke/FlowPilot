from collections import deque
from io import BytesIO
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from office_documents import extract_docx, extract_pptx
from agents import OWNERS, ROLES, assess, identify, review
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
    "read": {"label": "读取文档", "params": ["file_id"], "inputs": [0, 0], "output": "text"},
    "section": {"label": "添加小节", "params": ["heading"], "inputs": [1, 1], "output": "text"},
    "join": {"label": "合并文本", "params": [], "inputs": [2, 64], "output": "text"},
    "report": {"label": "生成报告", "params": ["title"], "inputs": [1, 1], "output": "markdown"},
    "extract": {"label":"提取需求与任务", "params":[], "inputs":[1,1], "output":"tasks", "external":True},
    "prioritize": {"label":"计算任务优先级", "params":[], "inputs":[1,1], "input_type":"tasks", "output":"ranked"},
    "aggregate": {"label":"筛选汇总任务", "params":["level"], "inputs":[1,1], "input_type":"ranked", "output":"text"},
    "summarize": {"label":"按章提炼知识点", "params":[], "inputs":[1,1], "output":"text", "external":True},
    "identify": {"label":"识别编号需求", "params":[], "inputs":[1,1], "output":"tasks"},
    "risk": {"label":"评审风险", "params":["mode"], "inputs":[1,1], "input_type":"tasks", "output":"assessment", "external":True},
    "acceptance": {"label":"设计验收用例", "params":["mode"], "inputs":[1,1], "input_type":"tasks", "output":"assessment", "external":True},
    "review": {"label":"核对评审结果", "params":[], "inputs":[2,2], "input_type":"assessment", "output":"text"},
}


def tool_catalog():
    catalog = {}
    for key, tool in TOOLS.items():
        owner = OWNERS[key]
        name, goal = ROLES[owner]
        catalog[key] = {**tool, "agent": {"id": owner, "name": name, "goal": goal}}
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
        raise ValueError("画布为空")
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
        raise ValueError("环路阻塞节点：" + "、".join(key for key in nodes if remaining[key]))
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
        raise ValueError(f"不支持旧版 {suffix.upper()} 格式，请先转换为 DOCX 或 PPTX")
    elif suffix == "pdf":
        try:
            reader = PdfReader(BytesIO(content))
            if reader.is_encrypted:
                raise ValueError("不支持加密 PDF")
            result = "\n".join(page.extract_text() or "" for page in reader.pages)
        except PyPdfError as error:
            raise ValueError(f"PDF 解析失败：{error}") from error
    else:
        raise ValueError("不支持的文档格式")
    if not result.strip():
        raise ValueError("未读取到文本；请使用非空文本或包含正文内容的文档")
    return result


DOCUMENT_LIMIT = 20 * 1024 * 1024
ANALYSIS_LIMIT = 256_000


def evaluate(node, inputs, read_file, api_key):
    # Keep large local conversions separate from model requests and branching analyses.
    local_text = node.tool in {"read", "section", "join", "report"}
    if not local_text and any(len(text) > ANALYSIS_LIMIT for text in inputs):
        raise ValueError("分析内容超过 256000 字符，请拆分文档后重试。")
    if node.tool == "join" and sum(map(len, inputs)) > DOCUMENT_LIMIT:
        raise ValueError("合并后的文本过大，请减少输入文档。")
    if node.tool == "read":
        result = read_file(node.params["file_id"])
    elif node.tool == "section":
        result = f"## {node.params['heading']}\n\n{inputs[0]}"
    elif node.tool == "join":
        result = "\n\n".join(inputs)
    elif node.tool == "extract":
        result = extract(inputs[0], api_key)
    elif node.tool == "identify":
        result = identify(inputs[0])
    elif node.tool in ("risk", "acceptance"):
        result = assess(node.tool, inputs[0], node.params["mode"], api_key)
    elif node.tool == "review":
        result = review(inputs)
    elif node.tool == "prioritize":
        result = prioritize(inputs[0])
    elif node.tool == "aggregate":
        result = aggregate(inputs[0], node.params["level"])
    elif node.tool == "summarize":
        result = summarize(inputs[0], api_key)
    elif node.tool == "report":
        result = f"# {node.params['title']}\n\n{inputs[0]}\n"
    else:
        raise ValueError(f"没有可执行实现：{node.tool}")
    # Leave room for the Markdown title when the source is exactly at the upload limit.
    limit = DOCUMENT_LIMIT + 4096 if local_text else ANALYSIS_LIMIT
    if len(result) > limit:
        raise ValueError(f"单节点文本超过 {limit} 字符上限，请拆分文档。")
    return result
