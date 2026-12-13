"""Load the local collaboration settings and start the shared web server."""

from __future__ import annotations

import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_env_file(path: Path) -> None:
    if not path.is_file():
        raise SystemExit("没有找到 .env。请先复制 .env.example 为 .env，并填写邀请码和会话密钥。")

    for line_number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        if "=" not in entry:
            raise SystemExit(f".env 第 {line_number} 行格式无效，应为 KEY=VALUE。")
        name, value = entry.split("=", 1)
        name, value = name.strip(), value.strip()
        if value[:1] in ("'", '"') and value[-1:] == value[:1]:
            value = value[1:-1]
        if not name or not name.replace("_", "").isalnum():
            raise SystemExit(f".env 第 {line_number} 行配置名无效。")
        os.environ[name] = value


def main() -> None:
    load_env_file(ROOT / ".env")

    invite = os.environ.get("FLOWPILOT_INVITE_CODE", "")
    secret = os.environ.get("FLOWPILOT_SESSION_SECRET", "")
    if len(invite) < 16:
        raise SystemExit("FLOWPILOT_INVITE_CODE 至少需要 16 个字符。")
    if len(secret.encode("utf-8")) < 32:
        raise SystemExit("FLOWPILOT_SESSION_SECRET 至少需要 32 字节。")

    try:
        port = int(os.environ.get("FLOWPILOT_PORT", "8000"))
    except ValueError as error:
        raise SystemExit("FLOWPILOT_PORT 必须是 1 到 65535 之间的端口号。") from error
    if not 1 <= port <= 65535:
        raise SystemExit("FLOWPILOT_PORT 必须是 1 到 65535 之间的端口号。")

    sys.path.insert(0, str(ROOT / "app"))
    import uvicorn
    from main import app_factory

    uvicorn.run(app_factory(), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()

