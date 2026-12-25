import importlib.util
import re
from pathlib import Path

from main import app_factory, create_app

ROOT = Path(__file__).resolve().parents[2]


def test_product_and_api_versions(tmp_path):
    version = (ROOT / "VERSION").read_text().strip()
    releases = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert version == re.search(r"^## \[(\d+\.\d+\.\d+)\]", releases, re.M)[1]
    assert create_app(tmp_path / "api.db").version == "0.4"


def test_app_factory_keeps_desktop_handshake_stdout_clean(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("FLOWPILOT_DB", str(tmp_path / "desktop.db"))
    monkeypatch.setenv("FLOWPILOT_GITHUB_AUTO_SYNC", "0")

    app_factory()

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "[FlowPilot]" in captured.err


def test_desktop_defaults_to_workbench_with_legacy_fallback(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("desktop_host", ROOT / "desktop/host.py")
    host = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(host)
    monkeypatch.setattr(host, "ROOT", tmp_path)
    path = tmp_path / "frontend/dist/workbench"
    path.mkdir(parents=True)
    monkeypatch.delenv("FLOWPILOT_PREVIEW", raising=False)
    for name in ["index.html", "style.css", "app.js"]:
        assert host.startup_path() == "/"
        (path / name).touch()
    assert host.startup_path() == "/"
    monkeypatch.setenv("FLOWPILOT_PREVIEW", "0")
    assert host.startup_path() == "/"
    monkeypatch.setenv("FLOWPILOT_PREVIEW", "1")
    assert host.startup_path() == "/workbench/"
