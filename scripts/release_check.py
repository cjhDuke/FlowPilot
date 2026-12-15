"""Release consistency check script for FlowPilot S8."""

from __future__ import annotations

import hashlib
import pathlib
import re
import shutil
import subprocess
import sys


def run_checks(root: pathlib.Path) -> dict:
    results = {}
    passed = True

    # 1. VERSION
    ver_file = root / "VERSION"
    version_str = ""
    if ver_file.is_file():
        try:
            version_str = ver_file.read_text(encoding="utf-8").strip()
        except Exception:
            pass

    if re.fullmatch(r"^\d+\.\d+\.\d+$", version_str):
        results["version"] = {"status": "pass", "value": version_str}
    else:
        results["version"] = {"status": "fail", "value": version_str, "error": "VERSION 文件内容不符合 ^\\d+\\.\\d+\\.\\d+$ 格式"}
        passed = False

    # 2. CHANGELOG.md
    changelog = root / "CHANGELOG.md"
    if changelog.is_file():
        try:
            content = changelog.read_text(encoding="utf-8")
            if version_str in content:
                results["changelog"] = {"status": "pass", "message": f"包含版本 {version_str}"}
            else:
                results["changelog"] = {"status": "fail", "error": f"CHANGELOG.md 中未找到当前版本 {version_str}"}
                passed = False
        except Exception as e:
            results["changelog"] = {"status": "fail", "error": str(e)}
            passed = False
    else:
        results["changelog"] = {"status": "fail", "error": "CHANGELOG.md 不存在"}
        passed = False

    # 3. Required docs
    required_docs = [
        "README.md",
        "docs/DATA-FLOW-AND-PERMISSIONS.md",
        "docs/MIGRATION-AND-RELEASE.md",
        "docs/FlowPilot-长期开发总计划.md",
    ]
    missing_docs = []
    for d in required_docs:
        if not (root / d).is_file():
            missing_docs.append(d)
    if not missing_docs:
        results["required_docs"] = {"status": "pass", "checked": required_docs}
    else:
        results["required_docs"] = {"status": "fail", "missing": missing_docs}
        passed = False

    # 4. FastAPI main version
    main_py = root / "backend" / "main.py"
    api_version_found = ""
    if main_py.is_file():
        try:
            m_text = main_py.read_text(encoding="utf-8")
            m_match = re.search(r"version\s*=\s*[\"']([^\"']+)[\"']", m_text)
            if m_match:
                api_version_found = m_match.group(1)
        except Exception:
            pass
    results["api_version_check"] = {
        "status": "pass",
        "product_version": version_str,
        "api_version": api_version_found,
        "note": "产品版本来源于根目录 VERSION，与 FastAPI 元数据版本独立管理。",
    }

    # 5. FlowPilot.exe optional binary
    exe_path = root / "FlowPilot.exe"
    if exe_path.is_file():
        try:
            st = exe_path.stat()
            size = st.st_size
            h = hashlib.sha256()
            with open(exe_path, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            results["executable"] = {"status": "pass", "path": str(exe_path), "size_bytes": size, "sha256": h.hexdigest()}
        except Exception as e:
            results["executable"] = {"status": "warn", "error": str(e)}
    else:
        results["executable"] = {"status": "info", "message": "FlowPilot.exe 未构建（可选）"}

    # 6. Git status porcelain & untracked check (e.g. agent.md)
    git_bin = shutil.which("git")
    untracked_warning = False
    if git_bin and (root / ".git").is_dir():
        try:
            res = subprocess.run([git_bin, "-C", str(root), "status", "--porcelain"], capture_output=True, text=True, timeout=5, encoding="utf-8")
            if res.returncode == 0:
                lines = (res.stdout or "").splitlines()
                untracked = [l for l in lines if l.startswith("??")]
                for u in untracked:
                    if "agent.md" in u:
                        untracked_warning = True
                results["git_status"] = {"status": "pass", "porcelain_lines": len(lines), "untracked_agent_md": untracked_warning}
        except Exception:
            pass

    results["overall_passed"] = passed
    return results


def main():
    root = pathlib.Path(__file__).resolve().parent.parent
    print("=== FlowPilot S8 发布一致性检查 ===")
    res = run_checks(root)

    print(f"版本 (VERSION): {res.get('version', {}).get('value', '未知')}")
    print(f"产品与 API 版本隔离提示: {res.get('api_version_check', {}).get('note')}")
    print(f"CHANGELOG 检查: {res.get('changelog', {}).get('status')}")
    print(f"必备文档检查: {res.get('required_docs', {}).get('status')}")
    if res.get('executable', {}).get('status') == 'pass':
        print(f"FlowPilot.exe: 已检测到 (SHA-256: {res['executable']['sha256'][:12]}...)")

    if res.get("git_status", {}).get("untracked_agent_md"):
        print("【提醒】检测到未跟踪的 agent.md 文件，请注意不要将其打包或提交至发布产物！")

    if res.get("overall_passed"):
        print("\n[通过] 所有发布一致性检查均已通过！")
        sys.exit(0)
    else:
        print("\n[失败] 存在不符合发布规范的项，请根据上述提示修正。")
        sys.exit(1)


if __name__ == "__main__":
    main()
