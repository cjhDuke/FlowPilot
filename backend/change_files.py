"""Safely validate, apply, and inspect text file operations against a Git commit."""
import hashlib
import re
from pathlib import Path

import repositories

MAX_FILES = repositories.MAX_FILES
MAX_FILE_BYTES = repositories.MAX_FILE_BYTES
MAX_TOTAL_BYTES = repositories.MAX_TOTAL_BYTES


def _fail(message):
    raise ValueError(message)


def _commit(root, value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{40,64}", value):
        _fail("提交哈希无效。")
    result = repositories._git(root, "rev-parse", "--verify", f"{value}^{{commit}}").decode("ascii", "strict").strip()
    if result.casefold() != value.casefold():
        _fail("提交哈希无效。")
    return result


def _path(value):
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if (not isinstance(value, str) or not value or value.startswith(("/", "\\")) or "\\" in value
            or "\x00" in value or any(part in ("", ".", "..") for part in value.split("/"))):
        _fail("文件路径越界或格式无效。")
    for part in value.split("/"):
        stem = part.split(".", 1)[0].upper()
        if (re.search(r'[\x00-\x1f<>:"|?*]', part) or part.rstrip(" .") != part or stem in reserved
                or part.casefold() in {".git", ".gitattributes", ".gitmodules", "git~1"}):
            _fail("文件路径包含 Windows 保留名称、盘符、ADS 或受保护的 .git 路径。")
    return value


def _blob(root, entry):
    raw = repositories._git(root, "cat-file", "blob", entry[2])
    if len(raw) != entry[3] or b"\0" in raw:
        _fail("原文件不是受支持的 UTF-8 文本。")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        _fail("原文件不是合法 UTF-8 文本。")


def _validate_ops(root, head, ops):
    entries = repositories._tree(root, head)
    if not isinstance(ops, list) or not ops or len(ops) > MAX_FILES:
        _fail("文件操作清单无效或超过数量上限。")
    touched, result, total = set(), [], 0
    for op in ops:
        if not isinstance(op, dict) or op.get("kind") not in {"add", "modify", "delete", "rename"}:
            _fail("文件操作格式无效。")
        kind, source = op["kind"], _path(op.get("path"))
        if "to" in op and kind != "rename":
            _fail("仅重命名操作可指定新路径。")
        target = _path(op.get("to")) if kind == "rename" else None
        if kind == "rename" and ("to" not in op or target == source):
            _fail("重命名目标无效。")
        if source in touched or (target and target in touched):
            _fail("文件操作包含重复路径。")
        touched.add(source)
        if target:
            touched.add(target)
        old = entries.get(source)
        if kind == "add":
            if old is not None or "content" not in op:
                _fail("新增路径已存在或缺少完整新文本。")
            if not repositories._safe_text_path(source, ("100644", "blob", "", 0)):
                _fail("新增路径不在安全文本范围内。")
            sha = ""
        else:
            if old is None or not repositories._safe_text_path(source, old):
                _fail("原文件不在指定提交的安全文本范围内。")
            if old[3] > MAX_FILE_BYTES:
                _fail("原文件超过单文件大小上限。")
            original = _blob(root, old)
            if kind == "modify" and original == op.get("content"):
                _fail("修改内容与基准相同。")
            sha = hashlib.sha256(original.encode("utf-8")).hexdigest()
            if "sha256" in op and op.get("sha256") != sha:
                _fail("原文件摘要不匹配，请重新校验操作。")
        if kind in {"add", "modify"}:
            if not isinstance(op.get("content"), str):
                _fail("新增和修改操作必须包含完整新文本。")
            try:
                encoded = op["content"].encode("utf-8", "strict")
            except UnicodeEncodeError:
                _fail("新文本不是合法 UTF-8。")
            if b"\0" in encoded:
                _fail("不支持二进制文件内容。")
            if len(encoded) > MAX_FILE_BYTES:
                _fail("单文件超过大小上限。")
            total += len(encoded)
        elif "content" in op:
            _fail("删除和重命名操作不得包含新内容。")
        if target:
            if target in entries or not repositories._safe_text_path(target, ("100644", "blob", "0", 0)):
                _fail("重命名目标不安全或已经存在。")
        total += old[3] if old else 0
        normalized = {"kind": kind, "path": source, "sha256": sha}
        if target:
            normalized["to"] = target
        if kind in {"add", "modify"}:
            normalized["content"] = op["content"]
        result.append(normalized)
    if total > MAX_TOTAL_BYTES:
        _fail("文件操作总量超过大小上限。")
    return result


def validate(root: str, head: str, ops: list[dict]) -> list[dict]:
    root = repositories._root(root)
    repositories._reject_clean_filters(root)
    return _validate_ops(root, _commit(root, head), ops)


def _tree_map(root, commit):
    return repositories._tree(root, commit)


def apply(path: str, head: str, ops: list[dict]) -> str:
    wt = repositories._root(path)
    repositories._reject_clean_filters(wt)
    head = _commit(wt, head)
    actual_head = repositories._git(wt, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    branch = repositories._git(wt, "symbolic-ref", "--quiet", "HEAD", allowed=(0, 1))
    listed = repositories._git(wt, "worktree", "list", "--porcelain", "-z").decode("utf-8", "strict")
    registered = False
    for line in listed.split("\0"):
        if line.startswith("worktree "):
            try:
                if Path(line[9:]).resolve(strict=True) == wt:
                    registered = True
                    break
            except (OSError, RuntimeError):
                continue
    if actual_head != head or branch or not registered or not (wt / ".git").is_file():
        _fail("apply 只允许指定 HEAD 上已创建的 detached worktree。")
    if repositories._git(wt, "status", "--porcelain=v1", "-z", "--ignored=matching", "--untracked-files=all"):
        _fail("写入前工作区不干净。")
    normalized = _validate_ops(wt, head, ops)
    if any(op["kind"] != "add" and "sha256" not in next(src for src in ops if src.get("path") == op["path"])
           for op in normalized):
        _fail("apply 必须提供 validate 返回的原文件摘要。")
    before = _tree_map(wt, head)
    approved = dict(before)
    for op in normalized:
        source = op["path"]
        if op["kind"] in {"delete", "rename"}:
            del approved[source]
        if op["kind"] == "rename":
            approved[op["to"]] = before[source]
        elif op["kind"] in {"add", "modify"}:
            approved[source] = ("100644", "blob", "", len(op["content"].encode("utf-8")))
    # Reject case-fold collisions and links in any parent component before writing.
    folded = {}
    for name in approved:
        key = name.casefold()
        if key in folded and folded[key] != name:
            _fail("批准结果包含 Windows 大小写冲突路径。")
        folded[key] = name
    for op in normalized:
        for name in (op["path"], op.get("to")):
            if not name:
                continue
            dest = wt / name
            if dest.resolve() != dest or dest.is_symlink() or (dest.exists() and dest.stat().st_nlink != 1):
                _fail("工作区路径含链接或别名。")
            if (op["kind"] == "add" or name == op.get("to")) and dest.exists():
                _fail("目标路径已存在。")
    for op in normalized:
        src = wt / Path(op["path"])
        if op["kind"] in {"modify", "delete", "rename"}:
            if src.is_symlink() or not src.is_file():
                _fail("工作区原文件类型或链接路径发生变化。")
            actual_sha = hashlib.sha256(src.read_bytes()).hexdigest()
            if actual_sha != op["sha256"]:
                _fail("工作区原文件摘要不匹配。")
        if op["kind"] == "delete":
            src.unlink()
        elif op["kind"] == "rename":
            dst = wt / Path(op["to"])
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
        else:
            src.parent.mkdir(parents=True, exist_ok=True)
            with src.open("xb" if op["kind"] == "add" else "wb") as output:
                output.write(op["content"].encode("utf-8"))
        if op["kind"] in {"delete", "rename"}:
            for folder in src.parents:
                if folder == wt or any(folder.iterdir()):
                    break
                folder.rmdir()
    paths = sorted({p for op in normalized for p in (op["path"], op.get("to")) if p})
    repositories._git(wt, "--literal-pathspecs", "add", "-A", "--", *paths)
    _assert_no_worktree_extras(wt)
    tree = repositories._git(wt, "write-tree").decode("ascii").strip()
    actual = _tree_map(wt, tree)
    # Verify every blob byte against approved output; preserve original bytes for rename.
    for op in normalized:
        if op["kind"] in {"add", "modify"}:
            expected_path = op["path"]
            entry = actual.get(expected_path)
            if entry is None or _blob(wt, entry) != op["content"]:
                _fail("候选树文本内容与批准结果不一致（包括换行字节）。")
    if set(actual) != set(approved):
        _fail("候选树包含未批准文件或缺少批准文件。")
    for name in approved:
        if name not in {op["path"] for op in normalized if op["kind"] in {"add", "modify"}}:
            baseline_name = next((op["path"] for op in normalized if op["kind"] == "rename" and op["to"] == name), name)
            baseline = before[baseline_name]
            if actual[name][:3] != baseline[:3]:
                _fail("候选树未修改路径与基准内容不一致。")
    for op in normalized:
        final_name = op.get("to", op["path"]) if op["kind"] == "rename" else op["path"]
        if op["kind"] == "delete":
            if final_name in actual:
                _fail("候选树仍包含批准删除的文件。")
            continue
        if op["kind"] == "add":
            expected_mode = "100644"
        else:
            expected_mode = before[op["path"]][0]
        if actual[final_name][0] != expected_mode:
            _fail("候选树文件类型或执行权限与批准结果不一致。")
    parent = _commit(wt, head)
    candidate = repositories._git(wt, "-c", "user.name=FlowPilot", "-c", "user.email=flowpilot@localhost",
                                  "commit-tree", tree, "-p", parent, input_bytes=b"FlowPilot candidate\n").decode("ascii").strip()
    check(str(wt), head, candidate)
    return candidate


def commit_worktree(path: str, head: str) -> str:
    wt = repositories._root(path)
    repositories._reject_clean_filters(wt)
    head = _commit(wt, head)
    actual_head = repositories._git(wt, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    branch = repositories._git(wt, "symbolic-ref", "--quiet", "HEAD", allowed=(0, 1))
    listed = repositories._git(wt, "worktree", "list", "--porcelain", "-z").decode("utf-8", "strict")
    registered = False
    for line in listed.split("\0"):
        if line.startswith("worktree "):
            try:
                if Path(line[9:]).resolve(strict=True) == wt:
                    registered = True
                    break
            except (OSError, RuntimeError):
                continue
    if actual_head != head or branch or not registered or not (wt / ".git").is_file():
        _fail("commit_worktree 只允许指定 HEAD 上已创建的 detached worktree。")
    raw_status = repositories._git(wt, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if not raw_status.strip(b"\0"):
        _fail("Agent 未产生任何文件改动。")
    
    # Check all changed/untracked files
    entries = _tree_map(wt, head)
    total_files = 0
    total_bytes = 0
    
    # Parse porcelain -z output: each record is "XY <path>\0" (plus extra "\0<orig>" for R/C).
    rows = raw_status.split(b"\0")
    i = 0
    while i < len(rows) and rows[i]:
        row = rows[i]
        i += 1
        if len(row) < 4:
            continue
        x, y = row[:2]
        path_bytes = row[3:]
        if x in b"RC" or y in b"RC":
            i += 1
        rel_str = path_bytes.decode("utf-8", "strict")
        _path(rel_str)
        dest = wt / Path(*rel_str.split("/"))
        # Check no symlink in path or parent directories.
        cur = wt
        for part in rel_str.split("/"):
            cur = cur / part
            if cur.is_symlink():
                _fail("工作区路径含符号链接。")
        if not dest.resolve(strict=False).is_relative_to(wt):
            _fail("工作区路径越界。")
        if dest.is_file():
            if dest.stat().st_nlink != 1:
                _fail("工作区路径含硬链接。")
            content_bytes = dest.read_bytes()
            if b"\0" in content_bytes:
                _fail("不支持二进制文件内容。")
            if len(content_bytes) > MAX_FILE_BYTES:
                _fail("单文件超过大小上限。")
            total_bytes += len(content_bytes)
            total_files += 1
            if total_files > MAX_FILES:
                _fail("文件总数超过上限。")
            if total_bytes > MAX_TOTAL_BYTES:
                _fail("文件操作总量超过大小上限。")

    repositories._git(wt, "--literal-pathspecs", "add", "-A")
    if not repositories._git(wt, "diff", "--cached", "--name-only").strip():
        _fail("Agent 未产生任何暂存变更。")
    _assert_no_worktree_extras(wt)
    tree = repositories._git(wt, "write-tree").decode("ascii").strip()
    parent = _commit(wt, head)
    candidate = repositories._git(wt, "-c", "user.name=FlowPilot", "-c", "user.email=flowpilot@localhost",
                                  "commit-tree", tree, "-p", parent, input_bytes=b"FlowPilot candidate\n").decode("ascii").strip()
    check(str(wt), head, candidate)
    return candidate


def _assert_no_worktree_extras(root):
    raw = repositories._git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching")
    # Porcelain XY records allow staged state, but never unstaged, untracked, or ignored entries.
    rows = raw.split(b"\0")
    i = 0
    while i < len(rows) and rows[i]:
        row = rows[i]
        i += 1
        if not row:
            continue
        if len(row) < 4:
            _fail("工作区存在额外文件。")
        x, y = row[:2]
        if y != 32 or row[:2] in {b"??", b"!!"}:
            _fail("工作区存在未暂存改动或额外文件（含忽略项）。")
        if x in b"RC" or y in b"RC":
            i += 1  # porcelain -z emits the second rename/copy path separately


def check(path: str, head: str, candidate: str) -> None:
    root = repositories._root(path)
    head, candidate = _commit(root, head), _commit(root, candidate)
    parents = repositories._git(root, "rev-list", "--parents", "-n", "1", candidate).decode("ascii").split()
    if parents != [candidate, head]:
        _fail("候选提交必须只有指定基准作为父提交。")
    expected = _tree_map(root, candidate)
    index = repositories._git(root, "ls-files", "--stage", "-z")
    indexed = {}
    for row in index.split(b"\0"):
        if row:
            meta, name = row.split(b"\t", 1)
            mode, oid, stage = meta.decode("ascii").split()
            if stage != "0":
                _fail("暂存区存在未合并条目。")
            indexed[name.decode("utf-8", "strict")] = (mode, "blob", oid, 0)
    if {k: v[:3] for k, v in indexed.items()} != {k: v[:3] for k, v in expected.items()}:
        _fail("候选提交与暂存区不一致。")
    _assert_no_worktree_extras(root)


def diff(root: str, head: str, candidate: str) -> list[dict]:
    root = repositories._root(root)
    head, candidate = _commit(root, head), _commit(root, candidate)
    raw = repositories._git(root, "diff-tree", "--no-commit-id", "--name-status", "-r", "-z", "-M", head, candidate)
    fields = raw.split(b"\0")
    result = []
    i = 0
    while i < len(fields) and fields[i]:
        status = fields[i].decode("ascii"); i += 1
        if status.startswith("R"):
            src, dst = fields[i].decode("utf-8", "strict"), fields[i+1].decode("utf-8", "strict"); i += 2
            kind, path = "rename", src
        else:
            path = fields[i].decode("utf-8", "strict"); i += 1
            dst = None
            kind = {"A": "add", "M": "modify", "D": "delete"}.get(status[:1])
            if kind is None:
                _fail("候选差异包含不支持的文件类型。")
        args = ["diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index", "--no-color", head, candidate, "--", path]
        if dst:
            args = ["diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index", "--no-color", head, candidate, "--", path, dst]
        patch = repositories._git(root, "--literal-pathspecs", *args).decode("utf-8", "replace")
        binary = any(line == "GIT binary patch" or line.startswith("Binary files ") for line in patch.splitlines())
        if binary and "Binary files " in patch:
            patch += "\n（二进制文件，无法按文本预览。）\n"
        result.append({"kind": kind, "path": path, "to": dst, "patch": patch, "binary": binary})
    return result
