from collections import deque
from io import BytesIO
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pypdf import PdfReader
from pypdf.errors import PyPdfError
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
}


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
    return order, parents


def read_document(filename, content):
    if filename.lower().endswith(".txt"):
        try:
            result = content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("TXT 必须使用 UTF-8 编码") from error
    else:
        try:
            reader = PdfReader(BytesIO(content))
            if reader.is_encrypted:
                raise ValueError("不支持加密 PDF")
            result = "\n".join(page.extract_text() or "" for page in reader.pages)
        except PyPdfError as error:
            raise ValueError(f"PDF 解析失败：{error}") from error
    if not result.strip():
        raise ValueError("未读取到文本；请使用非空 TXT 或含文本层的 PDF")
    return result


def evaluate(node, inputs, read_file, api_key):
    if node.tool == "read":
        result = read_file(node.params["file_id"])
    elif node.tool == "section":
        result = f"## {node.params['heading']}\n\n{inputs[0]}"
    elif node.tool == "join":
        result = "\n\n".join(inputs)
    elif node.tool == "extract":
        result = extract(inputs[0], api_key)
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
    if len(result) > 256_000:
        raise ValueError("单节点文本超过 256000 字符上限")
    return result
