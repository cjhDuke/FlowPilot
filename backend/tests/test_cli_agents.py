import json
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import pytest
import os

from backend import cli_agents


def test_list_agents_builtin():
    agents = cli_agents.list_agents(probe_versions=False)
    ids = [a["id"] for a in agents]
    expected = [
        "codex", "claude", "agy", "aider", "opencode",
        "goose", "qwen", "cursor", "copilot", "cline",
        "aliyun", "offline"
    ]
    for exp in expected:
        assert exp in ids


def test_custom_agent_crud_and_persistence():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        cli_agents.init_tables(db_path)
        conn = sqlite3.connect(db_path)

        # Add custom agent
        created = cli_agents.add_custom_agent(
            conn,
            name="MyCustomCLI",
            binary="python",
            args_template=["-c", "print('hello')"],
            input_mode="arg",
            description="Test custom agent"
        )
        assert created["id"].startswith("custom:")
        assert created["name"] == "MyCustomCLI"

        # List agents with conn
        agents = cli_agents.list_agents(conn=conn)
        custom_items = [a for a in agents if a["custom"]]
        assert len(custom_items) == 1
        assert custom_items[0]["id"] == created["id"]

        # Delete custom agent
        success = cli_agents.delete_custom_agent(conn, created["id"])
        assert success is True

        agents_after = cli_agents.list_agents(conn=conn)
        assert len([a for a in agents_after if a["custom"]]) == 0

        conn.close()


def test_is_valid_executor():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        cli_agents.init_tables(db_path)
        conn = sqlite3.connect(db_path)

        assert cli_agents.is_valid_executor("codex", conn) is True
        assert cli_agents.is_valid_executor("aliyun", conn) is True
        assert cli_agents.is_valid_executor("offline", conn) is True
        assert cli_agents.is_valid_executor("nonexistent", conn) is False
        assert cli_agents.is_valid_executor("custom:invalid_id!", conn) is False

        created = cli_agents.add_custom_agent(
            conn, name="TestCLI", binary="python", args_template=["--version"]
        )
        custom_id = created["id"]
        assert cli_agents.is_valid_executor(custom_id, conn) is True

        conn.close()


def test_execute_cli_agent_errors():
    # Unknown executor or missing binary error
    with pytest.raises(ValueError):
        cli_agents.execute_cli_agent(
            executor="nonexistent_binary_agent_xyz",
            prompt="hello",
            cwd="."
        )


def test_execute_cli_agent_success_and_failure():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        cli_agents.init_tables(db_path)
        conn = sqlite3.connect(db_path)

        # Success custom agent using sys.executable
        succ_agent = cli_agents.add_custom_agent(
            conn,
            name="PySuccess",
            binary=sys.executable,
            args_template=["-c", "import sys; print('SUCCESS:' + sys.argv[1])", "{prompt}"],
            input_mode="arg"
        )
        res = cli_agents.execute_cli_agent(
            executor=succ_agent["id"],
            prompt="HelloPython",
            cwd=tmpdir,
            conn=conn
        )
        assert res["ok"] is True
        assert "SUCCESS:HelloPython" in res["stdout"]

        # Failure custom agent (non-zero exit code)
        fail_agent = cli_agents.add_custom_agent(
            conn,
            name="PyFail",
            binary=sys.executable,
            args_template=["-c", "import sys; sys.exit(42)"],
            input_mode="arg"
        )
        with pytest.raises(ValueError, match="执行失败"):
            cli_agents.execute_cli_agent(
                executor=fail_agent["id"],
                prompt="fail",
                cwd=tmpdir,
                conn=conn
            )

        conn.close()


def test_execute_cli_agent_passes_model_to_command(monkeypatch, tmp_path):
    import io
    captured = {}

    class FakeProcess:
        stdout = io.BytesIO(b"ok\n")
        stderr = io.BytesIO(b"")
        stdin = None
        pid = 123
        returncode = 0
        def wait(self, timeout=None):
            return 0
        def kill(self):
            pass

    def fake_popen(args, **kwargs):
        captured["args"] = args
        return FakeProcess()

    monkeypatch.setattr(cli_agents.shutil, "which", lambda _: "fake-cli")
    monkeypatch.setattr(cli_agents.subprocess, "Popen", fake_popen)
    result = cli_agents.execute_cli_agent("codex", "prompt", str(tmp_path), model="model-test")
    assert result["ok"] is True
    assert "model=\"model-test\"" in captured["args"]


def test_build_cli_args_model_effort_routing_and_templates():
    from backend.cli_agents import build_cli_args, BUILTIN_AGENTS
    defs = {agent["id"]: agent for agent in BUILTIN_AGENTS}
    codex = build_cli_args(defs["codex"], "p", ".")
    assert not any("model=" in arg or "model_reasoning_effort=" in arg for arg in codex)
    codex = build_cli_args(defs["codex"], "p", ".", model="gpt-5.4", reasoning_effort="high")
    assert codex.index('model="gpt-5.4"') < codex.index("-")
    assert codex.index('model_reasoning_effort="high"') < codex.index("-")
    claude = build_cli_args(defs["claude"] , "p", ".", model="deepseek-chat", reasoning_effort="high")
    assert claude[-4:] == ["--model", "deepseek-chat", "--effort", "high"]
    agy = build_cli_args(defs["agy"], "p", ".", model="gemini-4-neon-high", reasoning_effort="high")
    assert agy[-2:] == ["--model", "gemini-4-neon-high"]
    assert "--effort" not in agy
    custom = {"id": "custom:x", "exec_args": ["--model", "{model}", "--effort", "{reasoning_effort}"]}
    assert build_cli_args(custom, "p", ".", model="m", reasoning_effort="high") == ["--model", "m", "--effort", "high"]
    assert build_cli_args(custom, "p", ".") == []


def test_profile_persists_reasoning_effort_and_agent_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('model = "local"', encoding="utf-8")
    path = os.path.join(tmp_path, "profiles.db")
    cli_agents.init_tables(path)
    conn = sqlite3.connect(path)
    stored = cli_agents.upsert_agent_profile(conn, "codex", {"reasoning_effort": "high"})
    assert stored["reasoning_effort"] == "high"
    assert cli_agents.get_agent_profiles(conn)["codex"]["reasoning_effort"] == "high"
    codex = next(agent for agent in cli_agents.list_agents(conn) if agent["id"] == "codex")
    assert codex["models"] == ["local"] and codex["reasoning_efforts"] and codex["supports_reasoning_effort"]
    conn.close()


def test_discover_cli_models_reads_local_codex_cache(monkeypatch, tmp_path):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    home = tmp_path
    codex_dir = home / ".codex"
    codex_dir.mkdir()
    (codex_dir / "models_cache.json").write_text(json.dumps({"models": [
        {"slug": "local-new", "visibility": "list", "priority": 1},
        {"slug": "hidden", "visibility": "hide", "priority": 0},
        {"slug": "local-old", "visibility": "list", "priority": 2},
    ]}), encoding="utf-8")
    (codex_dir / "config.toml").write_text('model = "configured"\n', encoding="utf-8")
    monkeypatch.setattr(cli_agents.Path, "home", lambda: home)

    assert cli_agents.discover_cli_models("codex", ["old-model"]) == [
        "configured", "local-new", "local-old"
    ]


def test_codex_catalog_uses_cli_home_and_refreshes_without_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        'model = "chosen"\nmodel_catalog_json = "local.json"\n[profiles.review]\nmodel = "review"\n',
        encoding="utf-8",
    )
    (tmp_path / "models_cache.json").write_text(
        json.dumps({"models": [{"slug": "chosen"}, {"slug": "cached"}]}), encoding="utf-8"
    )
    catalog = tmp_path / "local.json"
    catalog.write_text(json.dumps({"models": [
        {"slug": "router/model", "priority": 2}, {"id": "extra", "priority": 1},
        {"slug": "internal", "visibility": "hide"}, {"id": "   "}, None,
    ]}), encoding="utf-8-sig")
    assert cli_agents.discover_cli_models("codex", ["stale"]) == [
        "chosen", "extra", "router/model", "cached", "review"
    ]
    catalog.write_text("{", encoding="utf-8")
    assert cli_agents.discover_cli_models("codex", ["stale"]) == ["chosen", "cached", "review"]


def test_discover_cli_models_refresh_prefers_live_codex_catalog(monkeypatch):
    monkeypatch.setattr(cli_agents, "_LIVE_MODEL_CACHE", {})
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"models": [
                {"slug": "live-hidden", "visibility": "hide", "priority": 0},
                {"slug": "live-later", "visibility": "list", "priority": 2},
                {"slug": "live-first", "visibility": "list", "priority": 1},
            ]}),
            stderr="",
        )

    monkeypatch.setattr(
        cli_agents,
        "codex_adapter",
        SimpleNamespace(executable=lambda: "Codex CLI.exe"),
    )
    monkeypatch.setattr(cli_agents.subprocess, "run", fake_run)

    assert cli_agents.discover_cli_models("codex", refresh=True) == [
        "live-first", "live-later",
    ]
    assert calls[0][0] == ["Codex CLI.exe", "debug", "models"]
    assert calls[0][1]["timeout"] == 10
    monkeypatch.setattr(
        cli_agents.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("not running")),
    )
    assert cli_agents.discover_cli_models("codex") == [
        "live-first", "live-later",
    ]


def test_discover_cli_models_refresh_falls_back_when_live_probe_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_agents, "_LIVE_MODEL_CACHE", {})
    monkeypatch.setattr(cli_agents, "_MODEL_CACHE_FILE", tmp_path / "no_cache.json")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('model = "configured"\n', encoding="utf-8")
    (tmp_path / "models_cache.json").write_text(
        json.dumps({"models": [{"slug": "cached"}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cli_agents.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("not running")),
    )

    assert cli_agents.discover_cli_models("codex", refresh=True) == [
        "configured", "cached",
    ]


def test_list_agents_does_not_reinject_saved_rule_models(tmp_path, monkeypatch):
    db_path = os.path.join(tmp_path, "registry.db")
    cli_agents.init_tables(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE wb_main_agent_rule("
        "kind TEXT, executor_id TEXT, base_executor_id TEXT, model TEXT)"
    )
    conn.execute(
        "INSERT INTO wb_main_agent_rule(kind,executor_id,base_executor_id,model) "
        "VALUES('cli','codex-old','codex','removed-route/model')"
    )
    conn.commit()
    monkeypatch.setattr(
        cli_agents,
        "discover_cli_models",
        lambda agent_id, fallback_models=None, *, refresh=False: ["live-model"],
    )

    codex = next(
        agent for agent in cli_agents.list_agents(conn=conn) if agent["id"] == "codex"
    )
    assert codex["models"] == ["live-model"]
    conn.close()


def test_claude_local_models_and_damaged_hooks(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    for key in cli_agents._CLAUDE_MODELS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ANTHROPIC_MODEL", "environment")
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({
        "model": "configured", "availableModels": ["configured", "custom-route"],
        "env": {"ANTHROPIC_DEFAULT_HAIKU_MODEL": "small", "ANTHROPIC_AUTH_TOKEN": "private"},
    }), encoding="utf-8")
    assert cli_agents.discover_cli_models("claude", ["stale"]) == [
        "environment", "configured", "small", "custom-route"
    ]
    path.write_text('{"env":{"ANTHROPIC_MODEL":"route","TOKEN":"private"},"hooks":{,}', encoding="utf-8")
    assert cli_agents.discover_cli_models("claude") == ["environment", "route"]


def test_local_provider_models_and_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_agents.Path, "home", lambda: tmp_path)
    (tmp_path / ".qwen").mkdir()
    (tmp_path / ".qwen" / "settings.json").write_text(json.dumps({
        "model": {"name": "default"}, "modelProviders": {"openai": [{"id": "extra"}]}
    }), encoding="utf-8")
    assert cli_agents.discover_cli_models("qwen", ["fallback"]) == ["default", "extra"]
    monkeypatch.delitem(cli_agents._LIVE_MODEL_CACHE, "agy", raising=False)
    monkeypatch.setattr(cli_agents, "_MODEL_CACHE_FILE", tmp_path / "no_cache.json")
    assert cli_agents.discover_cli_models("agy", ["fallback"]) == ["fallback"]
    assert not next(a["models"] for a in cli_agents.list_agents() if a["id"] == "agy")
    monkeypatch.setenv("OPENCODE_CONFIG", str(tmp_path / "opencode.json"))
    (tmp_path / "opencode.json").write_text(json.dumps({
        "provider": {"vendor": {"models": {"custom": {}, "other": {}}}}
    }), encoding="utf-8")
    assert cli_agents.discover_cli_models("opencode") == ["vendor/custom", "vendor/other"]


def test_dsh_custom_models_and_default_follow_profile_config(tmp_path, monkeypatch):
    dsh_home = tmp_path / ".dsh"
    desktop = dsh_home / "profiles" / "desktop"
    desktop.mkdir(parents=True)
    (desktop / "cordis.patch.yml").write_text(
        "- id: agent-default-model\n"
        "  config:\n"
        "    provider: custom-provider\n"
        "    model: model-b\n"
        "- id: llm-pi-ai\n"
        "  config:\n"
        "    providers:\n"
        "      custom-provider:\n"
        "        api: openai-completions\n"
        "        baseURL: https://example.test/v1\n"
        "        models:\n"
        "          - id: model-a\n"
        "          - id: model-b\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DSH_HOME", str(dsh_home))

    assert cli_agents.discover_cli_models("dsh", ["stale"]) == [
        "model-b",
        "model-a",
        "deepseek-flash",
        "deepseek-v4-pro",
    ]
    assert cli_agents.default_model_for_executor("dsh") == "model-b"
    dsh = next(item for item in cli_agents.list_agents() if item["id"] == "dsh")
    assert dsh["default_model"] == "model-b"
    assert dsh["models"] == [
        "model-b",
        "model-a",
        "deepseek-flash",
        "deepseek-v4-pro",
    ]


def test_build_cli_env_overrides_and_execute_passes_env(monkeypatch, tmp_path):
    expected = {
        "codex": {"OPENAI_API_KEY": "k", "OPENAI_BASE_URL": "u"},
        "claude": {"ANTHROPIC_API_KEY": "k", "ANTHROPIC_BASE_URL": "u"},
        "agy": {"OPENAI_API_KEY": "k", "OPENAI_BASE_URL": "u"},
        "aider": {"OPENAI_API_KEY": "k", "OPENAI_API_BASE": "u", "OPENAI_BASE_URL": "u"},
    }
    for cli, env in expected.items():
        assert cli_agents.build_cli_env_overrides(cli, api_key="k", base_url="u") == env

    import io
    captured = {}

    class FakeProcess:
        stdout = io.BytesIO(b"ok\n")
        stderr = io.BytesIO(b"")
        stdin = None
        pid = 123
        returncode = 0
        def wait(self, timeout=None): return 0
        def kill(self): pass

    def fake_popen(args, **kwargs):
        captured.update(kwargs)
        return FakeProcess()

    monkeypatch.setattr(cli_agents.shutil, "which", lambda _: "fake-cli")
    monkeypatch.setattr(cli_agents.subprocess, "Popen", fake_popen)
    cli_agents.execute_cli_agent("codex", "prompt", str(tmp_path), env_overrides={"OPENAI_API_KEY": "secret"})
    assert captured["env"]["OPENAI_API_KEY"] == "secret"


def test_codex_json_output_parser_extracts_events_result_and_usage():
    lines = [
        {"type": "thread.started", "thread_id": "thread-1"},
        {"type": "turn.started"},
        {
            "type": "item.started",
            "item": {
                "id": "cmd-1",
                "type": "command_execution",
                "command": "pytest -q",
                "status": "in_progress",
            },
        },
        {
            "type": "item.completed",
            "item": {
                "id": "cmd-1",
                "type": "command_execution",
                "command": "pytest -q",
                "status": "completed",
                "exit_code": 0,
                "aggregated_output": "10 passed",
            },
        },
        {
            "type": "item.completed",
            "item": {
                "id": "file-1",
                "type": "file_change",
                "status": "completed",
                "changes": [{"path": "backend/app.py", "kind": "update"}],
            },
        },
        {
            "type": "item.completed",
            "item": {
                "id": "msg-1",
                "type": "agent_message",
                "text": "修复完成",
            },
        },
        {
            "type": "turn.completed",
            "usage": {
                "input_tokens": 120,
                "cached_input_tokens": 20,
                "output_tokens": 30,
            },
        },
    ]
    raw = "\n".join(json.dumps(item, ensure_ascii=False) for item in lines)

    parsed = cli_agents.parse_codex_output(raw)

    assert parsed["structured"] is True
    assert parsed["text"] == "修复完成"
    assert parsed["usage"]["total_tokens"] == 150
    assert [event["title"] for event in parsed["events"] if event["kind"] == "command"] == [
        "命令开始", "命令结束",
    ]
    assert any(event["kind"] == "file_change" for event in parsed["events"])
    assert any(event["kind"] == "text" and event["detail"] == "修复完成" for event in parsed["events"])
    assert any(event["title"] == "Token 统计" for event in parsed["events"])
    assert cli_agents.extract_codex_result(raw) == "修复完成"
    assert cli_agents.extract_codex_result("普通文本") == "普通文本"


def test_codex_plain_config_warning_is_diagnostic_only():
    raw = (
        "Codex is ignoring 1 unrecognized configuration setting. "
        "Check for typos or deprecated settings.\n"
        "  user (config.toml): `computer_use.windows.always_allowed_app_ids` is ignored."
    )
    parsed = cli_agents.parse_codex_output(raw)

    assert parsed["structured"] is False
    assert parsed["text"] == ""
    assert parsed["warning_only"] is True
    assert parsed["errors"] == []


def test_codex_recoverable_tool_error_preserves_completed_result():
    raw = "\n".join(json.dumps(item, ensure_ascii=False) for item in [
        {"type": "thread.started", "thread_id": "thread-recoverable"},
        {"type": "error", "message": "unsupported call: update_plan"},
        {"type": "agent_message", "message": "已完成"},
        {"type": "turn.completed"},
    ])
    parsed = cli_agents.parse_codex_output(raw)

    assert parsed["completed"] is True
    assert parsed["text"] == "已完成"
    assert parsed["errors"] == []
    assert any(
        event["kind"] == "progress"
        and event["data"].get("recoverable") is True
        and event["data"].get("tool") == "update_plan"
        for event in parsed["events"]
    )


def test_codex_reconnect_error_preserves_completed_result():
    raw = "\n".join(json.dumps(item, ensure_ascii=False) for item in [
        {"type": "thread.started", "thread_id": "thread-reconnect"},
        {
            "type": "error",
            "message": "Reconnecting... 2/5 (workspace routing discovery timed out)",
        },
        {"type": "agent_message", "message": "已完成"},
        {"type": "turn.completed"},
    ])
    parsed = cli_agents.parse_codex_output(raw)

    assert parsed["completed"] is True
    assert parsed["text"] == "已完成"
    assert parsed["errors"] == []
    assert any(
        event["kind"] == "progress"
        and event["data"].get("diagnostic") is True
        and event["data"].get("fatal") is False
        and event["data"].get("retry") is True
        and event["detail"] ==
        "Reconnecting... 2/5 (workspace routing discovery timed out)"
        for event in parsed["events"]
    )
    assert not any(event["kind"] == "error" for event in parsed["events"])


def test_execute_codex_jsonl_returns_final_text_not_raw_json(monkeypatch, tmp_path):
    import io

    raw = "\n".join(json.dumps(item, ensure_ascii=False) for item in [
        {"type": "thread.started", "thread_id": "thread-1"},
        {"type": "item.completed", "item": {
            "id": "msg-1", "type": "agent_message", "text": "最终回复",
        }},
        {"type": "turn.completed", "usage": {"input_tokens": 8, "output_tokens": 2}},
    ])
    captured = {}

    class FakeProcess:
        stdout = io.BytesIO((raw + "\n").encode("utf-8"))
        stderr = io.BytesIO(b"diagnostic line\n")
        stdin = None
        pid = 123
        returncode = 0

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    def fake_popen(args, **kwargs):
        captured["args"] = args
        return FakeProcess()

    monkeypatch.setattr(cli_agents, "codex_adapter", None)
    monkeypatch.setattr(cli_agents.shutil, "which", lambda _: "fake-codex")
    monkeypatch.setattr(cli_agents.subprocess, "Popen", fake_popen)

    streamed = []
    result = cli_agents.execute_cli_agent(
        "codex", "prompt", str(tmp_path),
        on_output=lambda stream, line: streamed.append((stream, line)),
    )

    assert "--json" in captured["args"]
    assert result["stdout"] == "最终回复"
    assert result["text"] == "最终回复"
    assert result["structured"] is True
    assert "thread.started" in result["raw_stdout"]
    assert "thread.started" not in result["stdout"]
    assert result["structured_events"]
    assert result["stderr"] == ""
    assert not any(stream == "stderr" for stream, _line in streamed)


def test_execute_codex_reconnect_keeps_completed_result(monkeypatch, tmp_path):
    import io

    raw = "\n".join(json.dumps(item, ensure_ascii=False) for item in [
        {"type": "thread.started", "thread_id": "thread-reconnect"},
        {
            "type": "error",
            "message": "Reconnecting... 2/5 (workspace routing discovery timed out)",
        },
        {"type": "agent_message", "message": "完整结论"},
        {"type": "turn.completed", "usage": {"input_tokens": 8, "output_tokens": 2}},
    ])

    class FakeProcess:
        stdout = io.BytesIO((raw + "\n").encode("utf-8"))
        stderr = io.BytesIO(b"")
        stdin = None
        pid = 123
        returncode = 0

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    monkeypatch.setattr(cli_agents, "codex_adapter", None)
    monkeypatch.setattr(cli_agents.shutil, "which", lambda _: "fake-codex")
    monkeypatch.setattr(cli_agents.subprocess, "Popen", lambda *args, **kwargs: FakeProcess())

    result = cli_agents.execute_cli_agent("codex", "prompt", str(tmp_path))

    assert result["ok"] is True
    assert result["text"] == "完整结论"
    assert result["exit_code"] == 0
    assert not any(event["kind"] == "error" for event in result["structured_events"])
    assert any(
        event["kind"] == "progress"
        and event["data"].get("retry") is True
        for event in result["structured_events"]
    )


@pytest.mark.parametrize(
    ("events", "returncode", "message"),
    [
        (
            [
                {"type": "error", "message": "Reconnecting... 2/5 (timed out)"},
                {"type": "agent_message", "message": "部分结果"},
                {"type": "turn.completed"},
                {"type": "turn.failed", "message": "quota exceeded"},
            ],
            0,
            "quota exceeded",
        ),
        (
            [
                {"type": "error", "message": "Reconnecting... 2/5 (timed out)"},
                {"type": "agent_message", "message": "部分结果"},
                {"type": "turn.completed"},
            ],
            1,
            "code=1",
        ),
        (
            [
                {"type": "error", "message": "Reconnecting... 2/5 (timed out)"},
                {"type": "turn.completed"},
            ],
            0,
            "未返回最终结果",
        ),
        (
            [
                {"type": "error", "message": "Reconnecting... 2/5 (timed out)"},
                {"type": "error", "message": "turn cancelled"},
                {"type": "agent_message", "message": "部分结果"},
                {"type": "turn.completed"},
            ],
            0,
            "turn cancelled",
        ),
    ],
)
def test_execute_codex_reconnect_still_fails_without_successful_result(
    monkeypatch, tmp_path, events, returncode, message,
):
    import io

    raw = "\n".join(json.dumps(item, ensure_ascii=False) for item in events)

    class FakeProcess:
        stdout = io.BytesIO((raw + "\n").encode("utf-8"))
        stderr = io.BytesIO(b"")
        stdin = None
        pid = 123

        def __init__(self):
            self.returncode = returncode

        def wait(self, timeout=None):
            return returncode

        def kill(self):
            pass

    monkeypatch.setattr(cli_agents, "codex_adapter", None)
    monkeypatch.setattr(cli_agents.shutil, "which", lambda _: "fake-codex")
    monkeypatch.setattr(cli_agents.subprocess, "Popen", lambda *args, **kwargs: FakeProcess())

    with pytest.raises(ValueError, match=message):
        cli_agents.execute_cli_agent("codex", "prompt", str(tmp_path))


def test_execute_codex_explicit_error_event_fails_even_with_zero_exit(monkeypatch, tmp_path):
    import io

    raw = json.dumps({"type": "error", "message": "quota exceeded"}, ensure_ascii=False) + "\n"

    class FakeProcess:
        stdout = io.BytesIO(raw.encode("utf-8"))
        stderr = io.BytesIO(b"")
        stdin = None
        pid = 123
        returncode = 0

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    monkeypatch.setattr(cli_agents, "codex_adapter", None)
    monkeypatch.setattr(cli_agents.shutil, "which", lambda _: "fake-codex")
    monkeypatch.setattr(cli_agents.subprocess, "Popen", lambda *args, **kwargs: FakeProcess())

    with pytest.raises(ValueError, match="quota exceeded"):
        cli_agents.execute_cli_agent("codex", "prompt", str(tmp_path))


def test_execute_failure_uses_stderr_tail(monkeypatch, tmp_path):
    import io

    stderr_text = "\n".join(f"line-{index}" for index in range(1, 31)) + "\nlast diagnostic\n"

    class FakeProcess:
        stdout = io.BytesIO(b"")
        stderr = io.BytesIO(stderr_text.encode("utf-8"))
        stdin = None
        pid = 123
        returncode = 2

        def wait(self, timeout=None):
            return 2

        def kill(self):
            pass

    monkeypatch.setattr(cli_agents, "codex_adapter", None)
    monkeypatch.setattr(cli_agents.shutil, "which", lambda _: "fake-codex")
    monkeypatch.setattr(cli_agents.subprocess, "Popen", lambda *args, **kwargs: FakeProcess())

    streamed = []
    with pytest.raises(ValueError) as excinfo:
        cli_agents.execute_cli_agent(
            "codex", "prompt", str(tmp_path),
            on_output=lambda stream, line: streamed.append((stream, line)),
        )
    message = str(excinfo.value)
    assert "stderr 尾段" in message
    assert "last diagnostic" in message
    assert "line-1\n" not in message
    stderr_events = [line for stream, line in streamed if stream == "stderr"]
    assert len(stderr_events) == 1
    assert "last diagnostic" in stderr_events[0]
    assert "line-1\n" not in stderr_events[0]


def test_live_cli_models_agy_parses_tab_output(tmp_path, monkeypatch):
    monkeypatch.delitem(cli_agents._LIVE_MODEL_CACHE, "agy", raising=False)
    cache_file = tmp_path / "cli_models_cache.json"
    monkeypatch.setattr(cli_agents, "_MODEL_CACHE_FILE", cache_file)
    monkeypatch.setattr(cli_agents.shutil, "which", lambda name: "fake-agy.exe" if name == "agy" else None)

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["stdin"] = kwargs.get("stdin")
        return SimpleNamespace(
            returncode=0,
            stdout=(
                "Fetching available models...\n"
                "gemini-4-neon-high\tGemini Neon (High)\n"
                "claude-sonnet-5-5-medium\tClaude Sonnet 5.5 (Medium)\n"
                "gemini-4-neon-high\tGemini Neon (High)\n"
                "\n"
            ),
        )

    monkeypatch.setattr(cli_agents.subprocess, "run", fake_run)
    models = cli_agents.discover_cli_models("agy", refresh=True)
    assert captured["cmd"] == ["fake-agy.exe", "models"]
    assert captured["stdin"] == cli_agents.subprocess.DEVNULL
    assert models == ["gemini-4-neon-high", "claude-sonnet-5-5-medium"]
    assert cli_agents._LIVE_MODEL_CACHE["agy"] == ["gemini-4-neon-high", "claude-sonnet-5-5-medium"]
    # Simulate restart: clear memory cache and verify disk cache restores models immediately
    monkeypatch.delitem(cli_agents._LIVE_MODEL_CACHE, "agy", raising=False)
    assert cli_agents.discover_cli_models("agy", refresh=False) == [
        "gemini-4-neon-high", "claude-sonnet-5-5-medium",
    ]


def test_build_cli_args_agy_resolves_model_and_effort_without_conflict(tmp_path, monkeypatch):
    agy_def = next(item for item in cli_agents.BUILTIN_AGENTS if item["id"] == "agy")
    monkeypatch.setattr(cli_agents, "_MODEL_CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setitem(cli_agents._LIVE_MODEL_CACHE, "agy", [
        "gemini-helium-low", "gemini-helium-medium", "gemini-helium-high", "gemini-helium-xhigh",
        "claude-opus-5-5-low", "claude-opus-5-5-high",
        "gemini-pro-orchestrator-neon",
    ])

    # Matching suffix: keep model, omit redundant --effort
    args1 = cli_agents.build_cli_args(
        agy_def, "hi", str(tmp_path), model="gemini-helium-low", reasoning_effort="low",
    )
    assert "--model" in args1 and "gemini-helium-low" in args1
    assert "--effort" not in args1

    # Different effort: rewrite suffix to valid variant, never pass conflicting --effort
    args2 = cli_agents.build_cli_args(
        agy_def, "hi", str(tmp_path), model="gemini-helium-low", reasoning_effort="high",
    )
    assert "--model" in args2 and "gemini-helium-high" in args2
    assert "--effort" not in args2

    # Orchestrator has no effort variants: omit --effort
    args3 = cli_agents.build_cli_args(
        agy_def, "hi", str(tmp_path), model="gemini-pro-orchestrator-neon", reasoning_effort="high",
    )
    assert "--model" in args3 and "gemini-pro-orchestrator-neon" in args3
    assert "--effort" not in args3

    # No explicit model: --effort is passed directly
    args4 = cli_agents.build_cli_args(
        agy_def, "hi", str(tmp_path), model="", reasoning_effort="high",
    )
    assert "--model" not in args4
    assert "--effort" in args4 and "high" in args4


def test_structured_output_parser_normalizes_claude_stream_json():
    lines = [
        {"type": "system", "subtype": "init", "session_id": "claude-session", "cwd": "D:/repo"},
        {
            "type": "assistant",
            "session_id": "claude-session",
            "message": {
                "role": "assistant",
                "content": [{
                    "type": "tool_use",
                    "id": "tool-command",
                    "name": "Bash",
                    "input": {"command": "pytest -q"},
                }],
            },
        },
        {
            "type": "user",
            "session_id": "claude-session",
            "message": {
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": "tool-command",
                    "content": "10 passed",
                    "is_error": False,
                }],
            },
        },
        {
            "type": "assistant",
            "session_id": "claude-session",
            "message": {
                "role": "assistant",
                "content": [{
                    "type": "tool_use",
                    "id": "tool-image",
                    "name": "Read",
                    "input": {"file_path": "screens/home.png"},
                }],
            },
        },
        {
            "type": "user",
            "session_id": "claude-session",
            "message": {
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": "tool-image",
                    "content": "image loaded",
                }],
            },
        },
        {
            "type": "assistant",
            "session_id": "claude-session",
            "message": {
                "role": "assistant",
                "content": [{
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": "A" * 512,
                    },
                }],
            },
        },
        {
            "type": "result",
            "subtype": "success",
            "session_id": "claude-session",
            "result": "Claude 完成",
            "usage": {"input_tokens": 10, "output_tokens": 4},
        },
    ]

    raw = "\n".join(json.dumps(item, ensure_ascii=False) for item in lines)
    parsed = cli_agents.parse_cli_output("claude", raw)

    assert parsed["structured"] is True
    assert parsed["completed"] is True
    assert parsed["text"] == "Claude 完成"
    assert parsed["session_id"] == "claude-session"
    assert parsed["usage"]["total_tokens"] == 14
    commands = [event for event in parsed["events"] if event["kind"] == "command"]
    assert [event["data"]["phase"] for event in commands] == ["started", "completed"]
    assert {event["data"]["call_id"] for event in commands} == {"tool-command"}
    assert commands[-1]["data"]["output"] == "10 passed"
    images = [event for event in parsed["events"] if event["kind"] == "image"]
    assert len(images) == 1
    assert images[0]["data"]["path"] == "screens/home.png"
    assert images[0]["data"]["filename"] == "home.png"
    assert "url" not in images[0]["data"]
    assert "source" not in images[0]["data"]


def test_structured_output_parser_normalizes_opencode_json():
    lines = [
        {
            "type": "step_start",
            "sessionID": "opencode-session",
            "part": {"type": "step-start"},
        },
        {
            "type": "tool_use",
            "sessionID": "opencode-session",
            "part": {
                "type": "tool",
                "callID": "call-shell",
                "tool": "bash",
                "state": {
                    "status": "running",
                    "input": {"command": "git status --short"},
                },
            },
        },
        {
            "type": "tool_use",
            "sessionID": "opencode-session",
            "part": {
                "type": "tool",
                "callID": "call-shell",
                "tool": "bash",
                "state": {
                    "status": "completed",
                    "input": {"command": "git status --short"},
                    "output": "M backend/app.py",
                    "metadata": {"exit": 0},
                },
            },
        },
        {
            "type": "tool_use",
            "sessionID": "opencode-session",
            "part": {
                "type": "tool",
                "callID": "call-image",
                "tool": "read",
                "state": {
                    "status": "completed",
                    "input": {"filePath": "screens/detail.webp"},
                    "output": "loaded",
                },
            },
        },
        {
            "type": "text",
            "sessionID": "opencode-session",
            "part": {"type": "text", "text": "OpenCode 完成"},
        },
        {
            "type": "step_finish",
            "sessionID": "opencode-session",
            "part": {
                "type": "step-finish",
                "tokens": {"input": 7, "output": 3, "cache": {"read": 2}},
            },
        },
    ]

    parsed = cli_agents.parse_cli_output(
        "opencode",
        "\n".join(json.dumps(item, ensure_ascii=False) for item in lines),
    )

    assert parsed["structured"] is True
    assert parsed["completed"] is True
    assert parsed["text"] == "OpenCode 完成"
    assert parsed["session_id"] == "opencode-session"
    assert parsed["usage"] == {
        "cached_input_tokens": 2,
        "input_tokens": 7,
        "output_tokens": 3,
        "total_tokens": 10,
    }
    commands = [event for event in parsed["events"] if event["kind"] == "command"]
    assert [event["data"]["phase"] for event in commands] == ["started", "completed"]
    assert commands[-1]["data"]["exit_code"] == 0
    assert commands[-1]["data"]["output"] == "M backend/app.py"
    images = [event for event in parsed["events"] if event["kind"] == "image"]
    assert [event["data"]["path"] for event in images] == ["screens/detail.webp"]
    assert images[0]["data"]["mime"] == "image/webp"


def test_structured_output_parser_supports_generic_jsonl_and_plain_text():
    raw = "\n".join(json.dumps(item, ensure_ascii=False) for item in [
        {"type": "session.started", "session_id": "generic-session"},
        {
            "type": "function_call",
            "call_id": "call-generic",
            "name": "shell",
            "arguments": '{"command":"echo hi"}',
        },
        {
            "type": "function_call_output",
            "call_id": "call-generic",
            "output": "hi",
        },
        {"type": "assistant_message", "text": "通用 CLI 完成"},
    ])

    parsed = cli_agents.parse_cli_output("cursor", raw)
    assert parsed["structured"] is True
    assert parsed["session_id"] == "generic-session"
    assert parsed["text"] == "通用 CLI 完成"
    commands = [event for event in parsed["events"] if event["kind"] == "command"]
    assert [event["data"]["phase"] for event in commands] == ["started", "completed"]
    assert commands[-1]["data"]["command"] == "echo hi"
    assert commands[-1]["data"]["output"] == "hi"

    plain = cli_agents.parse_cli_output("qwen", "  plain CLI output  \n")
    assert plain["structured"] is False
    assert plain["events"] == []
    assert plain["text"] == "plain CLI output"


def test_generic_cli_tool_error_is_recorded_without_overriding_final_result():
    raw = "\n".join(json.dumps(item, ensure_ascii=False) for item in [
        {
            "type": "tool_result",
            "call_id": "call-plan",
            "tool": "update_plan",
            "is_error": True,
            "content": "unsupported call: update_plan",
        },
        {"type": "assistant_message", "text": "通用 CLI 已完成"},
    ])
    parsed = cli_agents.parse_cli_output("cursor", raw)

    assert parsed["text"] == "通用 CLI 已完成"
    assert parsed["errors"] == []
    results = [event for event in parsed["events"] if event["kind"] == "tool_result"]
    assert len(results) == 1
    assert results[0]["data"]["is_error"] is True
    assert results[0]["data"]["recoverable"] is True


@pytest.mark.parametrize("executor", ["opencode", "qwen", "aider", "custom:local"])
def test_openai_provider_preserves_native_cli_variables(executor):
    env = cli_agents.build_cli_env_overrides(executor, api_key="fake", base_url="https://example.test", protocol="openai")
    assert env["OPENAI_API_KEY"] == "fake" and env["OPENAI_BASE_URL"] == "https://example.test"
    assert "ANTHROPIC_API_KEY" not in env


def test_cli_templates_do_not_rewrite_prompt_or_grant_unrestricted_permissions():
    defs = {agent["id"]: agent for agent in cli_agents.BUILTIN_AGENTS}
    prompt = "literal {cwd} {model} {reasoning_effort}"
    custom = {"id": "custom:example", "exec_args": ["--model", "{model}", "--prompt", "{prompt}"]}
    assert cli_agents.build_cli_args(custom, prompt, ".") == ["--prompt", prompt]
    for name in ("agy", "claude"):
        assert "--dangerously-skip-permissions" not in cli_agents.build_cli_args(defs[name], prompt, ".")
    for name, flag, value in (("claude", "--tools", "Read,Grep,Glob"), ("aider", "--chat-mode", "ask"),
                              ("opencode", "--agent", "plan")):
        args = cli_agents.build_cli_args(defs[name], prompt, ".", mode="readonly")
        assert args[args.index(flag) + 1] == value
    args = cli_agents.build_cli_args(defs["opencode"], prompt, ".", resume_session_id="ses_test")
    assert args[-2:] == ["--session", "ses_test"]
    assert not cli_agents.supports_cli_resume("custom:example")


def test_first_custom_probe_persists_success_and_failure(tmp_path, monkeypatch):
    path = str(tmp_path / "cli.sqlite3")
    cli_agents.init_tables(path)
    with sqlite3.connect(path) as conn:
        for success in (True, False):
            item = cli_agents.add_custom_agent(conn, "custom" + str(success), sys.executable, [], "stdin")
            monkeypatch.setattr(cli_agents, "execute_cli_agent", lambda *a, **kw: {
                "ok": success, "text": "OK" if success else "部分输出", "error": "" if success else "中断",
            })
            result = cli_agents.test_cli_agent(conn, item["id"])
            assert result["ok"] is success
            profile = cli_agents.get_agent_profiles(conn)[item["id"]]
            assert profile["last_test_ok"] == int(success)
            assert profile["reasoning_effort"] == ""
    conn.close()


def test_cli_probe_rejects_empty_result(monkeypatch):
    monkeypatch.setattr(cli_agents, "execute_cli_agent", lambda *a, **kw: {"ok": True, "stdout": " "})
    result = cli_agents.test_cli_agent(None, "opencode")
    assert not result["ok"] and "未返回文本" in result["error"]


def test_build_cli_args_enables_structured_output_without_duplicates():
    defs = {agent["id"]: agent for agent in cli_agents.BUILTIN_AGENTS}
    claude = cli_agents.build_cli_args(defs["claude"], "hello", ".")
    assert claude.count("--output-format") == 1
    assert claude[claude.index("--output-format") + 1] == "stream-json"
    assert claude.count("--verbose") == 1

    claude_explicit = cli_agents.build_cli_args(
        defs["claude"],
        "hello",
        ".",
        extra_args=["--output-format", "json", "--verbose"],
    )
    assert claude_explicit.count("--output-format") == 1
    assert claude_explicit.count("--verbose") == 1

    opencode = cli_agents.build_cli_args(defs["opencode"], "hello", ".")
    assert opencode[0] == "run"
    assert opencode[opencode.index("--format") + 1] == "json"
    assert opencode.count("--format") == 1

    opencode_explicit = cli_agents.build_cli_args(
        defs["opencode"],
        "hello",
        ".",
        extra_args=["--format", "json"],
    )
    assert opencode_explicit.count("--format") == 1
