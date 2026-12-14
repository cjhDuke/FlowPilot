"""Small, offline audit for Responses-style request payloads."""

import re


_TOOL_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")


def audit_request(payload: dict, expected: str) -> dict:
    """Summarize tool names and whether the request contains only expected text."""
    names = []
    seen = set()
    extra = False
    invalid = False

    def add_name(value):
        nonlocal extra
        if type(value) is not str or _TOOL_NAME.fullmatch(value) is None:
            value = "unknown"
            extra = True
        if value not in seen:
            seen.add(value)
            names.append(value)

    def scan_tools(value):
        nonlocal extra
        if type(value) is not list:
            add_name("unknown")
            extra = True
            return
        for tool in value:
            if type(tool) is not dict:
                add_name("unknown")
                extra = True
                continue
            is_namespace = tool.get("type") == "namespace"
            if not is_namespace and "name" in tool:
                add_name(tool["name"])
            elif not is_namespace and type(tool.get("function")) is dict and "name" in tool["function"]:
                add_name(tool["function"]["name"])
            elif not is_namespace and "namespace" not in tool and "tools" not in tool:
                add_name("unknown")
                extra = True
            # Namespace containers may contain nested tool definitions.
            if "tools" in tool:
                scan_tools(tool["tools"])
            for key, child in tool.items():
                if key not in {"name", "function", "namespace", "tools", "type", "description", "parameters", "strict"}:
                    extra = True
            if "namespace" in tool and type(tool["namespace"]) is not str:
                extra = True

    def read_text_content(content):
        nonlocal extra, invalid
        if type(content) is str:
            return content
        if type(content) is not list:
            invalid = True
            extra = True
            return None
        chunks = []
        for part in content:
            if type(part) is not dict or part.get("type") != "input_text" or type(part.get("text")) is not str:
                extra = True
                invalid = True
                continue
            if set(part) != {"type", "text"}:
                extra = True
            chunks.append(part["text"])
        return "".join(chunks)

    try:
        if type(payload) is not dict or type(expected) is not str:
            return {"tools": [], "matched": False, "extra": True, "reason": "请求结构异常"}

        for key in payload:
            if key not in {"input", "tools", "instructions", "model"}:
                extra = True
        if "instructions" in payload and payload["instructions"] not in (None, ""):
            extra = True
        if "model" in payload and type(payload["model"]) is not str:
            extra = True
        if "tools" in payload:
            scan_tools(payload["tools"])

        if "input" not in payload:
            invalid = True
            extra = True
            input_items = []
        elif type(payload["input"]) is str:
            input_items = [payload["input"]]
        elif type(payload["input"]) is list:
            input_items = payload["input"]
        else:
            input_items = []
            invalid = True
            extra = True

        user_texts = []
        for item in ([] if type(payload.get("input")) is str else input_items):
            if type(item) is not dict:
                invalid = True
                extra = True
                continue
            if "tools" in item:
                scan_tools(item["tools"])
            role = item.get("role")
            if role != "user":
                extra = True
                if role is None:
                    invalid = True
                continue
            if set(item) - {"role", "content", "tools"}:
                extra = True
            if "content" not in item:
                invalid = True
                extra = True
                continue
            text = read_text_content(item["content"])
            if text is not None:
                user_texts.append(text)

        if type(payload["input"]) is str:
            user_texts = [payload["input"]]
        matched = not invalid and len(user_texts) == 1 and user_texts[0] == expected and not extra
        if invalid:
            reason = "请求结构异常"
        elif names:
            reason = "请求包含工具"
        elif extra:
            reason = "请求包含额外上下文"
        elif matched:
            reason = "请求内容匹配"
        else:
            reason = "用户内容不匹配"
        return {"tools": names, "matched": matched, "extra": extra, "reason": reason}
    except Exception:
        return {"tools": names, "matched": False, "extra": True, "reason": "请求结构异常"}
