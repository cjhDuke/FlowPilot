"""Read-only access to committed text in a local Git working tree."""

import os
import re
import shutil
import subprocess
from pathlib import Path

MAX_FILES = 10_000
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
_SENSITIVE_PARTS = {
    ".env", ".ssh", ".aws", ".azure", ".gnupg", ".config", "secrets",
    "secret", "credentials", "credential", "private", "certs", "certificates",
    "keys", "key", "tokens", "token", "凭据", "密钥", "机密",
}
_SENSITIVE_NAMES = re.compile(
    r"(^|[._-])(id_rsa|id_ed25519|known_hosts|authorized_keys|\.env(?:\..*)?|"
    r"credentials?(?:\..*)?|secrets?(?:\..*)?|.*(?:token|secret|credential|password|passwd|private[-_]?key).*)$",
    re.IGNORECASE,
)
_EXCLUDED_PARTS = {"node_modules", ".venv", "venv", "vendor", "dist", "build", "__pycache__", ".git",
                   "data", "local-course-materials", "release"}
_GIT = None


def _error(message):
    raise ValueError(message)


def _git(path, *args, input_bytes=None, allowed=(0,)):
    global _GIT
    if _GIT is None:
        found = shutil.which("git.exe" if os.name == "nt" else "git")
        if not found:
            _error("未找到本机 Git，无法安全读取仓库。")
        _GIT = str(Path(found).resolve(strict=True))
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull, "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0", "GIT_PAGER": "cat", "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_ATTR_NOSYSTEM": "1", "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_CONFIG_COUNT": "5", "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": os.devnull, "GIT_CONFIG_KEY_1": "core.fsmonitor",
        "GIT_CONFIG_VALUE_1": "false", "GIT_CONFIG_KEY_2": "core.pager",
        "GIT_CONFIG_VALUE_2": "cat", "GIT_CONFIG_KEY_3": "credential.helper",
        "GIT_CONFIG_VALUE_3": "", "GIT_CONFIG_KEY_4": "protocol.allow",
        "GIT_CONFIG_VALUE_4": "never",
    })
    try:
        result = subprocess.run(
            [_GIT, "-c", "diff.external=", "-c", "core.safecrlf=false", *args],
            cwd=path, env=env, input=input_bytes, stdout=subprocess.PIPE,
            stdin=subprocess.DEVNULL if input_bytes is None else None,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stderr=subprocess.PIPE, check=False, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        _error("无法安全读取本地 Git 仓库，请检查 Git 安装、路径及仓库状态。")
    if result.returncode not in allowed:
        _error("无法读取本地 Git 仓库或提交，请检查路径和仓库状态。")
    return result.stdout


def _root(path):
    try:
        if str(path).replace("\\", "/").startswith("//") or not Path(path).is_absolute():
            _error("请选择本机绝对路径。")
        supplied = Path(path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError):
        _error("仓库路径无效或不存在。")
    if str(supplied).replace("\\", "/").startswith("//") or not supplied.is_dir():
        _error("仓库路径必须是本机目录。")
    raw = _git(supplied, "rev-parse", "--show-toplevel").decode("utf-8", "strict").strip()
    root = Path(raw).resolve(strict=True)
    if not root.is_dir():
        _error("无法确认 Git 工作树根目录。")
    return root


def _tree(root, head):
    raw = _git(root, "ls-tree", "-r", "-z", "-l", "--full-tree", head)
    entries = {}
    for row in raw.split(b"\0"):
        if not row:
            continue
        try:
            metadata, name = row.split(b"\t", 1)
            mode, kind, oid, size = metadata.decode("ascii").split()
            relative = name.decode("utf-8", "strict")
            size = int(size)
        except (ValueError, UnicodeError):
            continue
        if relative.startswith("/") or "\\" in relative or any(p in ("", ".", "..") for p in relative.split("/")):
            continue
        entries[relative] = (mode, kind, oid, size)
        if len(entries) > MAX_FILES:
            _error("仓库文件数量超过只读分析上限，请缩小范围。")
    return entries


def _safe_text_path(relative, entry):
    parts = relative.split("/")
    if entry[0] != "100644" and entry[0] != "100755":
        return False
    if entry[1] != "blob" or any(part.casefold() in _EXCLUDED_PARTS for part in parts):
        return False
    if any(part.casefold() in _SENSITIVE_PARTS for part in parts):
        return False
    if _SENSITIVE_NAMES.search(parts[-1]):
        return False
    if Path(parts[-1]).suffix.casefold() in {".pem", ".key", ".p12", ".pfx", ".cer", ".crt", ".kdb", ".jks"}:
        return False
    return True


def _read_texts(root, entries):
    """Batch-read bounded object IDs; no checkout, attributes, or per-file process."""
    selected = [(name, entry) for name, entry in entries.items()
                if _safe_text_path(name, entry) and entry[3] <= MAX_FILE_BYTES]
    if not selected:
        return {}
    payload = b"".join(entry[2].encode("ascii") + b"\n" for _, entry in selected)
    raw = _git(root, "cat-file", "--batch", input_bytes=payload)
    cursor, texts = 0, {}
    for name, entry in selected:
        line_end = raw.find(b"\n", cursor)
        if line_end < 0:
            _error("Git 返回的对象数据不完整。")
        header = raw[cursor:line_end].split()
        if len(header) != 3 or header[1] != b"blob":
            _error("Git 返回了无效的文件对象。")
        try:
            size = int(header[2])
        except ValueError:
            _error("Git 返回了无效的文件大小。")
        start, end = line_end + 1, line_end + 1 + size
        if size != entry[3] or end >= len(raw) or raw[end:end + 1] != b"\n":
            _error("Git 返回的对象大小不匹配。")
        content = raw[start:end]
        cursor = end + 1
        if b"\0" in content:
            continue
        try:
            texts[name] = content.decode("utf-8")
        except UnicodeDecodeError:
            continue
    return texts


def _reject_clean_filters(root):
    # Query only repository-local config. Global/system config is disabled for all Git calls.
    result = _git(root, "config", "--includes", "--name-only", "--get-regexp",
                  r"^filter\..*\.(clean|process)$", allowed=(0, 1))
    if result:
        _error("仓库配置了 Git clean/process 过滤器，为避免执行外部程序已拒绝读取。")


def ranked_snapshot(path, rank):
    """Select a bounded subset of safe committed files, without reading working changes."""
    root = _root(path)
    if root != Path(path).resolve(strict=True):
        _error("请选择仓库根目录。")
    _reject_clean_filters(root)
    head = _git(root, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    candidates = []
    for name, entry in _tree(root, head).items():
        if _safe_text_path(name, entry) and entry[3] <= MAX_FILE_BYTES:
            priority = rank(name)
            if priority is not None:
                candidates.append((priority, name, entry))
    chosen, remaining = {}, MAX_TOTAL_BYTES
    for _, name, entry in sorted(candidates, key=lambda row: row[0], reverse=True):
        if entry[3] <= remaining:
            chosen[name] = entry
            remaining -= entry[3]
    return head, _read_texts(root, chosen)


def inspect_repo(path: str) -> dict:
    """Return local metadata and eligible committed text paths; never read worktree content."""
    root = _root(path)
    head = _git(root, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii", "strict").strip()
    _reject_clean_filters(root)
    branch = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD", allowed=(0, 1)).decode("utf-8", "replace").strip()
    if not branch:
        branch = "（分离头指针）"
    status = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=all")
    changes = []
    for row in status.split(b"\0"):
        if row:
            changes.append(row.decode("utf-8", "replace"))
    entries = _tree(root, head)
    eligible = [(relative, entry) for relative, entry in entries.items()
                if _safe_text_path(relative, entry) and entry[3] <= MAX_FILE_BYTES]
    # Listing a project should not load unselected blobs. Validate UTF-8 at preview.
    files = [name for name, _ in eligible if Path(name).suffix.lower() not in {
        ".png", ".jpg", ".gif", ".woff", ".woff2", ".pdf", ".exe", ".zip", ".ico", ".db", ".sqlite3"}]
    return {"root": str(root), "branch": branch, "head": head, "changes": changes, "files": files}


def snapshot(path: str, head: str, files: list[str]) -> dict[str, str]:
    """Read requested, eligible UTF-8 blobs from the exact supplied commit."""
    root = _root(path)
    _reject_clean_filters(root)
    if not isinstance(head, str) or not re.fullmatch(r"[0-9a-fA-F]{40,64}", head):
        _error("基准提交无效，请重新检查仓库。")
    resolved = _git(root, "rev-parse", "--verify", f"{head}^{{commit}}").decode("ascii", "strict").strip()
    if resolved.casefold() != head.casefold():
        _error("基准提交无效，请重新检查仓库。")
    if not isinstance(files, list) or not files or len(files) > MAX_FILES or any(not isinstance(item, str) for item in files):
        _error("文件清单无效或超过只读分析上限。")
    if len(set(files)) != len(files):
        _error("文件清单包含重复路径。")
    entries = _tree(root, resolved)
    chosen = {}
    for relative in files:
        if (not relative or relative.startswith(("/", "\\")) or "\\" in relative
                or any(part in ("", ".", "..") for part in relative.split("/"))):
            _error("文件路径越界或格式无效。")
        entry = entries.get(relative)
        if entry is None or not _safe_text_path(relative, entry):
            _error("文件不在指定提交的安全文本范围内。")
        if entry[3] > MAX_FILE_BYTES:
            _error("文件超过单文件只读分析上限，请缩小范围。")
        chosen[relative] = entry
    if sum(entry[3] for entry in chosen.values()) > MAX_TOTAL_BYTES:
        _error("文件总量超过只读分析上限，请缩小范围。")
    result = _read_texts(root, chosen)
    if len(result) != len(chosen):
        _error("文件不是受支持的 UTF-8 文本。")
    return {relative: result[relative] for relative in files}
