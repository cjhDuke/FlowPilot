#!/usr/bin/env python3
"""Build and verify the Windows x64 portable ZIP using only the stdlib."""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_PY = ("agents.py", "deepseek_api.py", "document_tools.py", "engine.py", "main.py", "planner.py")
EXAMPLES = (
    "demo-52b85900/A.json", "demo-52b85900/B.json",
    "样例/分支汇合回放.json", "样例/课程资料.pdf",
    "样例/需求协作回放.json", "样例/需求样例.txt",
)
DESKTOP_DLLS = ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll")
RUNTIME_FILES = {
    "python.exe", "pythonw.exe", "python312.dll", "python3.dll", "python312.zip",
    "python312._pth", "python.cat", "LICENSE.txt", "vcruntime140.dll", "vcruntime140_1.dll",
    "sqlite3.dll", "libcrypto-3.dll", "libssl-3.dll", "libffi-8.dll",
}
BAD_PARTS = {"__pycache__", "tests", "test", "testing", "logs", "log", "cache", ".git"}
BAD_SUFFIXES = {".pyc", ".pyo", ".log", ".sqlite", ".sqlite3", ".db", ".pem", ".key"}
SECRET_NAME = re.compile(r"(^|[._-])(secret|secrets|credential|credentials|token|apikey|api_key)([._-]|$)", re.I)


def included(path: Path) -> bool:
    parts = {p.casefold() for p in path.parts}
    name = path.name.casefold()
    # Public trust store and the API-key authentication implementation are dependencies.
    suffix = path.as_posix().casefold()
    ca_bundle = suffix.endswith("site-packages/certifi/cacert.pem")
    auth_module = suffix.endswith("site-packages/fastapi/security/api_key.py")
    return not (
        parts & BAD_PARTS or any(part.startswith(".") for part in path.parts)
        or (name.endswith(tuple(BAD_SUFFIXES)) and not ca_bundle)
        or (SECRET_NAME.search(path.name) and not auth_module)
        or path.name.startswith("~")
    )


def add_file(zf: zipfile.ZipFile, source: Path, archive_name: str) -> None:
    if source.is_symlink():
        raise ValueError(f"拒绝打包链接: {archive_name}")
    if source.is_file() and included(Path(archive_name)):
        zf.write(source, archive_name)


def add_tree(zf: zipfile.ZipFile, base: Path, archive_base: str, *, frontend: bool = False) -> None:
    for source in sorted(base.rglob("*")):
        relative = source.relative_to(base)
        if not included(relative):
            continue
        if frontend and (source.name.casefold() == "studio.css" or source.name.casefold().endswith(".map")):
            continue
        if source.is_symlink():
            raise ValueError(f"拒绝打包链接: {archive_base}/{relative.as_posix()}")
        if source.is_file():
            add_file(zf, source, f"{archive_base}/{relative.as_posix()}")


def verify(archive: Path, digest_file: Path, expected: set[str], version: str) -> str:
    with zipfile.ZipFile(archive) as zf:
        bad = zf.testzip()
        if bad:
            raise ValueError(f"ZIP CRC 错误: {bad}")
        names = zf.namelist()
        if len(names) != len(set(names)):
            raise ValueError("ZIP 中存在重复路径")
        actual = set(names)
        if actual != expected:
            raise ValueError(f"ZIP 布局与白名单不一致（缺少 {len(expected - actual)} 项，多出 {len(actual - expected)} 项）")
        for name in names:
            path = Path(name)
            if not name.startswith("FlowPilot/") or not included(path):
                raise ValueError("ZIP 含被禁止的路径")
            if path.name.casefold() in {".env", "config.ini", "config.json", "settings.json"}:
                raise ValueError("ZIP 含可疑配置文件")
        if zf.read("FlowPilot/VERSION").decode("utf-8").strip() != version:
            raise ValueError("ZIP 内 VERSION 不匹配")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    wanted = f"{digest}  {archive.name}\n"
    if digest_file.read_text(encoding="ascii") != wanted:
        raise ValueError("SHA256 文件内容不匹配")
    return digest


def self_check(archive: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="flowpilot-package-check-") as temp:
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(temp)
        app = Path(temp) / "FlowPilot" / "app"
        python = app / "runtime" / "python.exe"
        for code, label in (("import ssl, sqlite3, httpx; c=httpx.Client(); c.close()", "运行时依赖"),
                            ("import sys; sys.path.insert(0, 'desktop'); import host", "应用入口 desktop/host.py")):
            result = subprocess.run([str(python), "-c", code], cwd=app, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=45)
            if result.returncode:
                detail = result.stderr.decode("utf-8", "replace").splitlines()
                reason = detail[-1] if detail else "子进程异常退出"
                raise ValueError(f"打包自检失败: {label}（{reason}）")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="输出目录（默认 release）")
    args = parser.parse_args()
    root = ROOT
    version_path = root / "VERSION"
    if not version_path.is_file():
        parser.error("仓库根缺少 VERSION")
    version = version_path.read_text(encoding="utf-8-sig").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", version):
        parser.error("VERSION 格式无效")

    output = (args.output or root / "release").resolve()
    output.mkdir(parents=True, exist_ok=True)
    filename = f"FlowPilot-v{version}-windows-x64.zip"
    archive, checksum = output / filename, output / f"{filename}.sha256"
    if archive.exists() or checksum.exists():
        parser.error("输出目标已存在；请指定空目录以避免覆盖")

    required = [root / "FlowPilot.exe", root / "使用说明.txt", version_path,
                root / "THIRD-PARTY-NOTICES.txt",
                *(root / "app" / name for name in APP_PY), root / "app/desktop/host.py",
                *(root / "app/desktop/lib" / name for name in (*DESKTOP_DLLS, "LICENSE.txt")),
                *(root / "app/examples" / name for name in EXAMPLES),
                root / "app/frontend/dist/index.html"]
    runtime = root / "app/runtime"
    runtime_names = RUNTIME_FILES | {p.name for p in runtime.glob("*.pyd")}
    required += [runtime / name for name in runtime_names]
    required.append(runtime / "Lib/site-packages/certifi/cacert.pem")
    missing = [str(p.relative_to(root)) for p in required if not p.is_file()]
    if missing:
        parser.error("发行所需文件缺失: " + ", ".join(missing))

    entries = []
    for source, target in ((root / "FlowPilot.exe", "FlowPilot.exe"),
                           (root / "使用说明.txt", "使用说明.txt"),
                           (version_path, "VERSION"),
                           (root / "THIRD-PARTY-NOTICES.txt", "THIRD-PARTY-NOTICES.txt")):
        entries.append((source, f"FlowPilot/{target}"))
    entries += [(root / "app" / name, f"FlowPilot/app/{name}") for name in APP_PY]
    entries.append((root / "app/desktop/host.py", "FlowPilot/app/desktop/host.py"))
    entries += [(root / "app/desktop/lib" / name, f"FlowPilot/app/desktop/lib/{name}")
                for name in (*DESKTOP_DLLS, "LICENSE.txt")]
    entries += [(root / "app/examples" / name, f"FlowPilot/app/examples/{name}") for name in EXAMPLES]

    # Only publish completed, verified files. A failed check must not leave a release.
    with tempfile.TemporaryDirectory(dir=output) as staging:
        archive = Path(staging) / filename
        checksum = Path(staging) / (filename + ".sha256")
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for source, name in entries:
                add_file(zf, source, name)
            add_tree(zf, root / "app/frontend/dist", "FlowPilot/app/frontend/dist", frontend=True)
            runtime = root / "app/runtime"
            for name in sorted(runtime_names):
                add_file(zf, runtime / name, f"FlowPilot/app/runtime/{name}")
            add_tree(zf, runtime / "Lib", "FlowPilot/app/runtime/Lib")
        expected = {name for _, name in entries}
        expected.update(f"FlowPilot/app/frontend/dist/{p.relative_to(root / 'app/frontend/dist').as_posix()}"
                        for p in (root / "app/frontend/dist").rglob("*")
                        if p.is_file() and included(p.relative_to(root / "app/frontend/dist"))
                        and not p.name.casefold().endswith(".map") and p.name.casefold() != "studio.css")
        expected.update(f"FlowPilot/app/runtime/{name}" for name in runtime_names)
        expected.update(f"FlowPilot/app/runtime/Lib/{p.relative_to(runtime / 'Lib').as_posix()}"
                        for p in (runtime / "Lib").rglob("*")
                        if p.is_file() and included(p.relative_to(runtime / "Lib")))
        expected.update({"FlowPilot/app/runtime/Lib/site-packages/certifi/cacert.pem",
                         "FlowPilot/app/runtime/Lib/site-packages/fastapi/security/api_key.py"})
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        checksum.write_text(f"{digest}  {filename}\n", encoding="ascii", newline="\n")
        digest = verify(archive, checksum, expected, version)
        self_check(archive)
        archive.rename(output / archive.name)
        checksum.rename(output / checksum.name)
    print(f"已验证: {filename} ({len(expected)} 个文件, SHA256 {digest})")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        print(f"打包失败: {exc}", file=sys.stderr)
        raise SystemExit(1)
