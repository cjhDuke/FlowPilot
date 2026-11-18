from hashlib import sha256
from pathlib import Path
import re
import subprocess
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "02-代码管理"
TARGET = ROOT / "06-演示与答辩" / "FlowPilot课程提交包.zip"
SECRET = re.compile(rb"(?<![a-zA-Z0-9_])sk-[a-zA-Z0-9_-]{20,}")


def collect():
    members = {ROOT/"README.md",ROOT/"FlowPilot.exe"}
    for directory in ("01-项目说明","03-需求与设计","04-测试与验收","05-实验报告","06-演示与答辩"):
        members.update(path for path in (ROOT/directory).rglob("*") if path.is_file() and path.suffix.lower() in {".md",".txt",".docx",".pptx",".pdf",".json",".png",".webm"})
    members.update(path for path in CODE.iterdir() if path.is_file() and path.suffix in {".py",".txt",".ps1"})
    for directory in ("delivery","desktop","frontend"):
        source = CODE/directory
        members.update(path for path in source.iterdir() if path.is_file() and path.suffix in {".py",".mjs",".cs",".ps1",".ts",".tsx",".json",".yaml",".css",".html"})
    for sub in ("desktop/lib","frontend/dist"):
        members.update(path for path in (CODE/sub).rglob("*") if path.is_file())
    for path in sorted(members):
        yield path,path.relative_to(ROOT).as_posix()
    wheels = sorted((CODE/"data/release-wheels").glob("*.whl"))
    if not wheels:
        raise ValueError("离线 wheels 未准备")
    for path in wheels:
        yield path,"02-代码管理/wheels/"+path.name


def main():
    contents = list(collect())
    for path,name in contents:
        if path.suffix in {".py",".md",".txt",".ts",".tsx",".js",".json",".ps1",".mjs",".cs",".yaml",".html"} and SECRET.search(path.read_bytes()):
            raise ValueError("发现疑似密钥，不打包：" + name)
    history = subprocess.check_output(["git", "bundle", "create", "-", "HEAD"], cwd=ROOT)
    candidate = TARGET.with_suffix(f".{uuid4().hex}.tmp")
    with ZipFile(candidate,"w",ZIP_DEFLATED) as archive:
        for path,name in contents:
            archive.write(path,"FlowPilot/"+name)
        archive.writestr("FlowPilot/06-演示与答辩/FlowPilot.bundle", history)
    with ZipFile(candidate) as archive:
        if archive.testzip() is not None:
            raise ValueError("打包后 CRC 校验失败")
    candidate.replace(TARGET)
    print(f"{len(contents)+1} files; SHA256={sha256(TARGET.read_bytes()).hexdigest()}\n{TARGET}")


if __name__=="__main__":
    main()
