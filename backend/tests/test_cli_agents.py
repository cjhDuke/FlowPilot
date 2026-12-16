import sqlite3
import sys
import tempfile
import pytest
import os

from backend import cli_agents


def test_list_agents_builtin():
    agents = cli_agents.list_agents(probe_versions=False)
    ids = [a["id"] for a in agents]
    expected = [
        "codex", "claude", "gemini", "aider", "opencode",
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
