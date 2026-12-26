import io
import json
import os
from queue import Queue
import threading

import pytest

import codex_adapter
import codex_main_agent


def test_main_agent_process_args_omit_removed_codex_feature():
    args = codex_main_agent._process_args("codex")

    assert "incremental_tools_legacy_gcp" not in args


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop installation")
def test_desktop_codex_without_path(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(codex_adapter.shutil, "which", lambda name: None)
    monkeypatch.setattr(codex_adapter, "_windows_service_image_path", lambda name: None)
    root = tmp_path / "OpenAI" / "Codex" / "bin"
    assert codex_adapter.executable() is None
    current = root / "version" / "codex.exe"
    current.parent.mkdir(parents=True)
    current.touch()
    old = root / "codex.exe"
    old.touch()
    os.utime(old, (1, 1))
    assert codex_adapter.executable() == str(current)
    monkeypatch.setattr(codex_adapter.shutil, "which", lambda name: str(old) if name == "codex.exe" else None)
    assert codex_adapter.executable() == str(old)


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop installation")
def test_desktop_runtime_preferred_over_path_codex(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    old_path = tmp_path / "old" / "codex.exe"
    old_path.parent.mkdir(parents=True)
    old_path.touch()
    monkeypatch.setattr(
        codex_adapter.shutil, "which",
        lambda name: str(old_path) if name == "codex.exe" else None,
    )

    resources = tmp_path / "desktop" / "app" / "resources"
    resources.mkdir(parents=True)
    service = resources / "codex-windows-sandbox-service.exe"
    service.touch()
    current = resources / "codex.exe"
    current.touch()
    monkeypatch.setattr(
        codex_adapter, "_windows_service_image_path",
        lambda name: str(service),
    )

    assert codex_adapter.executable() == str(current)


class KeepOpenBytesIO(io.BytesIO):
    def close(self):
        self.flush()


class FakeProcess:
    def __init__(self, stdout, stdin=None):
        self.stdin = stdin or KeepOpenBytesIO()
        self.stdout = stdout
        self.stderr = io.BytesIO()
        self.pid = None

    def poll(self):
        return 0

    def wait(self, timeout=None):
        close = getattr(self.stdout, "close", None)
        if close:
            close()
        return 0

    def terminate(self):
        pass

    def kill(self):
        pass


def lines(*events):
    return b"".join(json.dumps(event).encode() + b"\n" for event in events)


def test_turn_params_optional_reasoning_effort(tmp_path):
    base = codex_main_agent._turn_params("thread", str(tmp_path), "text", "code", "")
    explicit = codex_main_agent._turn_params("thread", str(tmp_path), "text", "code", "", reasoning_effort=" high ")
    assert "effort" not in base
    assert explicit["effort"] == "high"


def thread_result(
    worktree, *, mode="readonly", thread_id="thread-main", ephemeral=False,
):
    if mode == "readonly":
        sandbox = {"type": "readOnly", "networkAccess": False}
    elif mode == "full":
        sandbox = {"type": "dangerFullAccess"}
    else:
        sandbox = {
            "type": "workspaceWrite",
            "writableRoots": [str(worktree)],
            "networkAccess": False,
            "excludeTmpdirEnvVar": False,
            "excludeSlashTmp": False,
        }
    return {
        "thread": {
            "id": thread_id,
            "ephemeral": ephemeral,
            "cwd": str(worktree),
        },
        "cwd": str(worktree),
        "runtimeWorkspaceRoots": [str(worktree)],
        "approvalPolicy": "never",
        "sandbox": sandbox,
    }


def test_dynamic_tools_keep_only_existing_function_schemas():
    tools = codex_main_agent.dynamic_tools([
        {
            "type": "function",
            "function": {
                "name": "delegate_task",
                "description": "delegate",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {"type": "function", "function": {"name": "delegate_task"}},
    ])
    assert tools == [{
        "type": "function",
        "name": "delegate_task",
        "description": "delegate",
        "inputSchema": {"type": "object", "properties": {}},
    }]


def test_steer_params_target_active_turn_and_images(tmp_path):
    image = tmp_path / "screen.png"
    image.write_bytes(b"fake-image")
    params = codex_main_agent._steer_params(
        "thread-1",
        "turn-1",
        "补充要求",
        image_paths=[str(image)],
        client_message_id="message-1",
    )
    assert params == {
        "threadId": "thread-1",
        "expectedTurnId": "turn-1",
        "clientUserMessageId": "message-1",
        "input": [
            {"type": "text", "text": "补充要求", "text_elements": []},
            {"type": "localImage", "path": str(image)},
        ],
    }


def test_codex_main_turn_steers_pending_input_into_active_turn(tmp_path):
    worktree = tmp_path.resolve()
    script = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(worktree)},
        {"id": 3, "result": {"turn": {"id": "turn-1"}}},
        {"id": 4, "result": {"turnId": "turn-1"}},
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "item": {
                    "type": "agentMessage",
                    "id": "answer",
                    "text": "已按补充要求继续。",
                },
            },
        },
        {
            "method": "turn/completed",
            "params": {
                "threadId": "thread-main",
                "turn": {"id": "turn-1", "status": "completed", "items": []},
            },
        },
    )))
    candidates = iter([{
        "id": "followup-1",
        "text": "补充要求",
        "image_paths": [],
    }])
    delivered = []
    result = codex_main_agent.run_turn(
        worktree=str(worktree),
        mode="readonly",
        developer_instructions="rules",
        user_input="任务",
        tools=[],
        timeout=5,
        binary="fake-codex",
        process_factory=lambda *args, **kwargs: script,
        next_steer=lambda thread_id, turn_id: next(candidates, None),
        on_steered=lambda candidate, thread_id, turn_id, response: delivered.append((
            candidate["id"], thread_id, turn_id, response["turnId"],
        )),
    )
    assert result["reply"] == "已按补充要求继续。"
    assert delivered == [("followup-1", "thread-main", "turn-1", "turn-1")]
    sent = [json.loads(line) for line in script.stdin.getvalue().splitlines()]
    steer = next(item for item in sent if item.get("method") == "turn/steer")
    assert steer["params"] == {
        "threadId": "thread-main",
        "expectedTurnId": "turn-1",
        "clientUserMessageId": "followup-1",
        "input": [
            {"type": "text", "text": "补充要求", "text_elements": []},
        ],
    }


def test_codex_main_turn_keeps_pending_input_when_steer_is_rejected(tmp_path):
    worktree = tmp_path.resolve()
    script = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(worktree)},
        {"id": 3, "result": {"turn": {"id": "turn-1"}}},
        {
            "id": 4,
            "error": {"code": -32603, "message": "activeTurnNotSteerable"},
        },
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "item": {
                    "type": "agentMessage",
                    "id": "answer",
                    "text": "先完成当前任务。",
                },
            },
        },
        {
            "method": "turn/completed",
            "params": {
                "threadId": "thread-main",
                "turn": {"id": "turn-1", "status": "completed", "items": []},
            },
        },
    )))
    candidates = iter([{
        "id": "followup-1",
        "text": "补充要求",
        "image_paths": [],
    }])
    delivered = []
    result = codex_main_agent.run_turn(
        worktree=str(worktree),
        mode="readonly",
        developer_instructions="rules",
        user_input="任务",
        tools=[],
        timeout=5,
        binary="fake-codex",
        process_factory=lambda *args, **kwargs: script,
        next_steer=lambda thread_id, turn_id: next(candidates, None),
        on_steered=lambda candidate, thread_id, turn_id, response: delivered.append(candidate),
    )
    assert result["reply"] == "先完成当前任务。"
    assert delivered == []
    sent = [json.loads(line) for line in script.stdin.getvalue().splitlines()]
    assert len([item for item in sent if item.get("method") == "turn/steer"]) == 1


def test_codex_main_turn_starts_ephemeral_readonly_thread_for_drafts(tmp_path):
    worktree = tmp_path.resolve()
    script = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(
            worktree, thread_id="thread-draft", ephemeral=True,
        )},
        {"id": 3, "result": {"turn": {"id": "turn-draft"}}},
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-draft",
                "turnId": "turn-draft",
                "item": {
                    "type": "agentMessage",
                    "id": "draft-message",
                    "text": '{"title":"fix: 真实文案"}',
                },
            },
        },
        {
            "method": "turn/completed",
            "params": {
                "threadId": "thread-draft",
                "turn": {"id": "turn-draft", "status": "completed", "items": []},
            },
        },
    )))
    result = codex_main_agent.run_turn(
        worktree=str(worktree),
        mode="readonly",
        developer_instructions="rules",
        user_input="根据差异生成文案。",
        tools=[],
        external_session_id="",
        ephemeral=True,
        timeout=5,
        binary="fake-codex",
        process_factory=lambda *args, **kwargs: script,
    )
    assert result["reply"] == '{"title":"fix: 真实文案"}'
    assert result["external_session_id"] == "thread-draft"
    sent = [json.loads(line) for line in script.stdin.getvalue().splitlines()]
    start = next(item for item in sent if item.get("method") == "thread/start")
    assert start["params"]["ephemeral"] is True
    assert start["params"]["dynamicTools"] == []
    assert start["params"]["sandbox"] == "read-only"
    assert not any(item.get("method") == "thread/resume" for item in sent)


def test_codex_main_turn_uses_dynamic_tools_and_filters_hidden_reasoning(tmp_path):
    worktree = tmp_path.resolve()
    script = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(worktree)},
        {"id": 3, "result": {"turn": {"id": "turn-1"}}},
        {
            "method": "item/tool/call",
            "id": 77,
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "callId": "call-1",
                "namespace": None,
                "tool": "delegate_task",
                "arguments": {"title": "子任务"},
            },
        },
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "item": {"type": "reasoning", "id": "r1", "text": "hidden chain"},
            },
        },
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "item": {"type": "agentMessage", "id": "a1", "text": "可见回复"},
            },
        },
        {
            "method": "turn/completed",
            "params": {
                "threadId": "thread-main",
                "turn": {"id": "turn-1", "status": "completed", "items": []},
            },
        },
    )))
    events = []
    tool_calls = []
    result = codex_main_agent.run_turn(
        worktree=str(worktree),
        mode="readonly",
        developer_instructions="你是本轮主 Agent，可以主动调用 delegate_task。",
        user_input="请派发子任务。",
        tools=[{
            "type": "function",
            "name": "delegate_task",
            "description": "delegate",
            "inputSchema": {"type": "object", "properties": {}},
        }],
        timeout=5,
        binary="fake-codex",
        on_event=events.append,
        on_tool=lambda name, arguments, call_id, turn_id: (
            tool_calls.append((name, arguments, call_id, turn_id)),
            {"ok": True, "task_id": "task-1"},
        )[1],
        process_factory=lambda *args, **kwargs: script,
    )
    assert result["external_session_id"] == "thread-main"
    assert result["external_turn_id"] == "turn-1"
    assert result["reply"] == "可见回复"
    assert tool_calls == [(
        "delegate_task", {"title": "子任务"}, "call-1", "turn-1",
    )]
    kinds = [event["type"] for event in events]
    assert "tool_call" in kinds and "tool_result" in kinds
    assert "agent_message" in kinds
    assert all(event.get("text") != "hidden chain" for event in events)

    sent = [json.loads(line) for line in script.stdin.getvalue().splitlines()]
    thread_start = next(item for item in sent if item.get("method") == "thread/start")
    assert thread_start["params"]["ephemeral"] is False
    assert thread_start["params"]["sandbox"] == "read-only"
    assert thread_start["params"]["dynamicTools"][0]["name"] == "delegate_task"
    assert thread_start["params"]["developerInstructions"] == "你是本轮主 Agent，可以主动调用 delegate_task。"
    turn_start = next(item for item in sent if item.get("method") == "turn/start")
    assert turn_start["params"]["sandboxPolicy"] == {
        "type": "readOnly",
        "networkAccess": False,
    }
    assert "additionalContext" not in turn_start["params"]
    assert sent[-1]["id"] == 77
    assert sent[-1]["result"]["success"] is True


def test_codex_main_turn_resumes_workspace_session_and_enforces_workspace_write(tmp_path):
    worktree = tmp_path.resolve()
    script = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(
            worktree, mode="code", thread_id="thread-existing",
        )},
        {"id": 3, "result": {"turn": {"id": "turn-2"}}},
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-existing",
                "turnId": "turn-2",
                "item": {"type": "agentMessage", "id": "a2", "text": "继续完成"},
            },
        },
        {
            "method": "turn/completed",
            "params": {
                "threadId": "thread-existing",
                "turn": {"id": "turn-2", "status": "completed", "items": []},
            },
        },
    )))
    result = codex_main_agent.run_turn(
        worktree=str(worktree),
        mode="code",
        developer_instructions="你是本轮主 Agent，可以主动调用 delegate_task。",
        user_input="继续。",
        tools=[],
        application_context={"flowpilot_task_routes": "最新路由表"},
        external_session_id="thread-existing",
        timeout=5,
        binary="fake-codex",
        process_factory=lambda *args, **kwargs: script,
    )
    assert result["external_session_id"] == "thread-existing"
    sent = [json.loads(line) for line in script.stdin.getvalue().splitlines()]
    resume = next(item for item in sent if item.get("method") == "thread/resume")
    assert resume["params"]["threadId"] == "thread-existing"
    assert resume["params"]["cwd"] == str(worktree)
    # Codex 0.177.x 在 Windows 上把旧 sandbox="workspace-write" 降级成 readOnly；
    # 可写会话改用新版命名权限配置，旧的 sandbox 字段不能再同时提交。
    assert resume["params"]["permissions"] == ":workspace"
    assert "sandbox" not in resume["params"]
    assert resume["params"]["excludeTurns"] is True
    assert resume["params"]["developerInstructions"] == "你是本轮主 Agent，可以主动调用 delegate_task。"
    turn_start = next(item for item in sent if item.get("method") == "turn/start")
    assert turn_start["params"]["sandboxPolicy"] == {
        "type": "workspaceWrite",
        "writableRoots": [str(worktree)],
        "networkAccess": False,
        "excludeTmpdirEnvVar": False,
        "excludeSlashTmp": False,
    }
    assert turn_start["params"]["additionalContext"] == {
        "flowpilot_task_routes": {
            "kind": "application",
            "value": "最新路由表",
        },
    }


def test_codex_main_turn_resumes_full_access_session(tmp_path):
    worktree = tmp_path.resolve()
    script = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(
            worktree, mode="full", thread_id="thread-full",
        )},
        {"id": 3, "result": {"turn": {"id": "turn-full"}}},
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-full",
                "turnId": "turn-full",
                "item": {"type": "agentMessage", "id": "a-full", "text": "已切换完全访问"},
            },
        },
        {
            "method": "turn/completed",
            "params": {
                "threadId": "thread-full",
                "turn": {"id": "turn-full", "status": "completed", "items": []},
            },
        },
    )))
    result = codex_main_agent.run_turn(
        worktree=str(worktree),
        mode="full",
        developer_instructions="rules",
        user_input="重命名分支。",
        tools=[],
        external_session_id="thread-full",
        timeout=5,
        binary="fake-codex",
        process_factory=lambda *args, **kwargs: script,
    )
    assert result["reply"] == "已切换完全访问"
    sent = [json.loads(line) for line in script.stdin.getvalue().splitlines()]
    resume = next(item for item in sent if item.get("method") == "thread/resume")
    assert resume["params"]["permissions"] == ":danger-full-access"
    assert "sandbox" not in resume["params"]
    turn_start = next(item for item in sent if item.get("method") == "turn/start")
    assert turn_start["params"]["sandboxPolicy"] == {"type": "dangerFullAccess"}


def test_codex_main_turn_reports_resume_failure_without_starting_new_thread(tmp_path):
    worktree = tmp_path.resolve()
    script = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "error": {"code": -32000, "message": "thread not found"}},
    )))
    with pytest.raises(codex_main_agent.MainAgentResumeError, match="恢复外部 Codex 会话失败"):
        codex_main_agent.run_turn(
            worktree=str(worktree),
            mode="readonly",
            developer_instructions="rules",
            user_input="继续。",
            tools=[],
            external_session_id="missing-thread",
            timeout=5,
            binary="fake-codex",
            process_factory=lambda *args, **kwargs: script,
        )
    sent = [json.loads(line) for line in script.stdin.getvalue().splitlines()]
    assert not any(item.get("method") == "thread/start" for item in sent)


def test_codex_main_turn_retries_transient_active_writer_on_resume(
    tmp_path, monkeypatch,
):
    worktree = tmp_path.resolve()
    script = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "error": {
            "code": -32000,
            "message": "thread already has an active writer",
        }},
        {"id": 3, "result": thread_result(
            worktree, mode="readonly", thread_id="thread-retry",
        )},
        {"id": 4, "result": {"turn": {"id": "turn-retry"}}},
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-retry",
                "turnId": "turn-retry",
                "item": {"type": "agentMessage", "id": "a-retry", "text": "恢复成功"},
            },
        },
        {
            "method": "turn/completed",
            "params": {
                "threadId": "thread-retry",
                "turn": {"id": "turn-retry", "status": "completed", "items": []},
            },
        },
    )))
    monkeypatch.setattr(codex_main_agent, "sleep", lambda _seconds: None)
    result = codex_main_agent.run_turn(
        worktree=str(worktree),
        mode="readonly",
        developer_instructions="rules",
        user_input="继续。",
        tools=[],
        external_session_id="thread-retry",
        timeout=5,
        binary="fake-codex",
        process_factory=lambda *args, **kwargs: script,
    )
    assert result["reply"] == "恢复成功"
    sent = [json.loads(line) for line in script.stdin.getvalue().splitlines()]
    resumes = [item for item in sent if item.get("method") == "thread/resume"]
    assert len(resumes) == 2
    assert not any(item.get("method") == "thread/start" for item in sent)


class BlockingStdout:
    def __init__(self, initial):
        self.queue = Queue()
        self.closed = False
        for line in initial:
            self.queue.put(line)

    def feed(self, event):
        self.queue.put(json.dumps(event).encode() + b"\n")

    def readline(self, limit):
        line = self.queue.get()
        return b"" if line is None else line

    def close(self):
        if not self.closed:
            self.closed = True
            self.queue.put(None)


class ReactiveStdin:
    def __init__(self, stdout):
        self.stdout = stdout
        self.messages = []

    def write(self, data):
        message = json.loads(data)
        self.messages.append(message)
        if message.get("method") == "turn/interrupt":
            self.stdout.feed({
                "method": "turn/completed",
                "params": {
                    "threadId": "thread-main",
                    "turn": {"id": "turn-1", "status": "interrupted", "items": []},
                },
            })

    def flush(self):
        pass

    def close(self):
        self.stdout.close()


def test_codex_main_turn_cancels_with_turn_interrupt(tmp_path):
    worktree = tmp_path.resolve()
    stdout = BlockingStdout(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(worktree)},
        {"id": 3, "result": {"turn": {"id": "turn-1"}}},
    ).splitlines(keepends=True))
    stdin = ReactiveStdin(stdout)
    process = FakeProcess(stdout, stdin)
    cancelled = threading.Event()
    threading.Timer(0.1, cancelled.set).start()

    with pytest.raises(codex_main_agent.MainAgentCancelled):
        codex_main_agent.run_turn(
            worktree=str(worktree),
            mode="readonly",
            developer_instructions="rules",
            user_input="取消测试",
            tools=[],
            timeout=5,
            binary="fake-codex",
            cancel_check=cancelled.is_set,
            process_factory=lambda *args, **kwargs: process,
        )
    interrupt = next(
        item for item in stdin.messages if item.get("method") == "turn/interrupt"
    )
    assert interrupt["params"] == {
        "threadId": "thread-main",
        "turnId": "turn-1",
    }


def test_codex_main_turn_times_out_and_interrupts(tmp_path):
    worktree = tmp_path.resolve()
    stdout = BlockingStdout(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(worktree)},
        {"id": 3, "result": {"turn": {"id": "turn-1"}}},
    ).splitlines(keepends=True))
    stdin = ReactiveStdin(stdout)
    process = FakeProcess(stdout, stdin)

    with pytest.raises(codex_main_agent.MainAgentTimeout):
        codex_main_agent.run_turn(
            worktree=str(worktree),
            mode="readonly",
            developer_instructions="rules",
            user_input="超时测试",
            tools=[],
            timeout=0.05,
            binary="fake-codex",
            process_factory=lambda *args, **kwargs: process,
        )
    assert any(
        item.get("method") == "turn/interrupt"
        for item in stdin.messages
    )


def test_codex_main_turn_has_no_total_timeout_by_default(tmp_path):
    worktree = tmp_path.resolve()
    stdout = BlockingStdout(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(worktree)},
        {"id": 3, "result": {"turn": {"id": "turn-1"}}},
    ).splitlines(keepends=True))
    stdin = ReactiveStdin(stdout)
    process = FakeProcess(stdout, stdin)

    def finish():
        stdout.feed({
            "method": "turn/completed",
            "params": {
                "threadId": "thread-main",
                "turn": {
                    "id": "turn-1",
                    "status": "completed",
                    "items": [{"type": "agentMessage", "text": "完成"}],
                },
            },
        })

    timer = threading.Timer(0.1, finish)
    timer.start()
    try:
        result = codex_main_agent.run_turn(
            worktree=str(worktree),
            mode="readonly",
            developer_instructions="rules",
            user_input="无限时执行测试",
            tools=[],
            binary="fake-codex",
            process_factory=lambda *args, **kwargs: process,
        )
    finally:
        timer.cancel()

    assert result["reply"] == "完成"
    assert not any(item.get("method") == "turn/interrupt" for item in stdin.messages)


def test_codex_main_turn_syncs_user_choice_and_keeps_inline_question_options(tmp_path):
    worktree = tmp_path.resolve()
    script = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(worktree)},
        {"id": 3, "result": {"turn": {"id": "turn-1"}}},
        {
            "method": "item/tool/requestUserInput",
            "id": 88,
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "itemId": "question-1",
                "isBlocking": True,
                "questions": [{
                    "id": "scope",
                    "header": "修改范围",
                    "question": "要修改哪些页面？",
                    "isOther": False,
                    "isSecret": False,
                    "options": [
                        {"label": "仅当前页面", "description": "只改当前页"},
                        {"label": "全部页面", "description": "同步所有页面"},
                    ],
                }],
            },
        },
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "item": {
                    "type": "agentMessage",
                    "id": "answer-1",
                    "text": "已按你的选择继续。",
                    "questions": [{
                        "title": "视觉风格",
                        "options": ["简洁", "丰富"],
                    }],
                },
            },
        },
        {
            "method": "turn/completed",
            "params": {
                "threadId": "thread-main",
                "turn": {"id": "turn-1", "status": "completed", "items": []},
            },
        },
    )))
    events = []
    polls = 0

    def next_answer(_prompt_id):
        nonlocal polls
        polls += 1
        return None if polls == 1 else {"scope": ["全部页面"]}

    result = codex_main_agent.run_turn(
        worktree=str(worktree),
        mode="readonly",
        developer_instructions="rules",
        user_input="请处理页面样式。",
        tools=[],
        timeout=5,
        binary="fake-codex",
        on_event=events.append,
        next_user_input_answer=next_answer,
        process_factory=lambda *args, **kwargs: script,
    )

    request_event = next(event for event in events if event["type"] == "user_input_request")
    assert request_event["questions"][0]["options"][0] == {
        "label": "仅当前页面",
        "description": "只改当前页",
    }
    resolved = next(event for event in events if event["type"] == "user_input_resolved")
    assert resolved["reason"] == "answered"
    assert resolved["answers"] == {"scope": ["全部页面"]}
    agent_message = next(
        event for event in events
        if event["type"] == "agent_message" and event.get("text")
    )
    assert agent_message["questions"] == [{
        "title": "视觉风格",
        "options": ["简洁", "丰富"],
    }]
    assert result["reply"] == "已按你的选择继续。"

    sent = [json.loads(line) for line in script.stdin.getvalue().splitlines()]
    response = next(item for item in sent if item.get("id") == 88)
    assert response == {
        "id": 88,
        "result": {"answers": {"scope": {"answers": ["全部页面"]}}},
    }


@pytest.mark.parametrize("ephemeral", [True, False])
def test_conversation_only_checks_thread_and_disables_action_features(tmp_path, ephemeral):
    from codex_rpc import ProtocolError

    workspace = tmp_path.resolve()
    process = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(workspace, ephemeral=ephemeral)},
        {"id": 3, "result": {"turn": {"id": "turn-side"}}},
        {"method": "turn/completed", "params": {
            "threadId": "thread-main",
            "turn": {"id": "turn-side", "status": "completed", "items": [
                {"type": "agentMessage", "id": "message-side", "text": "临时答复"},
            ]},
        }},
    )))
    captured = {}

    def make_process(args, **kwargs):
        captured["args"] = args
        return process

    def run():
        return codex_main_agent.run_turn(
            worktree=str(workspace), mode="readonly", developer_instructions="仅回答",
            user_input="测试", tools=[], ephemeral=True, conversation_only=True,
            binary="fake-codex", process_factory=make_process, timeout=5,
        )

    if ephemeral:
        assert run()["reply"] == "临时答复"
    else:
        with pytest.raises(ProtocolError, match="临时线程"):
            run()

    args = captured["args"]
    disabled = {args[i + 1] for i, arg in enumerate(args) if arg == "--disable"}
    assert {"memories", "shell_tool", "unified_exec", "hooks", "plugins", "multi_agent"} <= disabled
    assert "mcp_servers={}" in args
    sent = [json.loads(line) for line in process.stdin.getvalue().splitlines()]
    assert not any(item.get("method") == "thread/resume" for item in sent)
    start = next(item for item in sent if item.get("method") == "thread/start")
    assert start["params"]["ephemeral"] is True
    assert start["params"]["dynamicTools"] == []
    assert any(item.get("method") == "turn/start" for item in sent) == ephemeral


def test_codex_main_turn_emits_normalized_image_view_events_once(tmp_path):
    worktree = tmp_path.resolve()
    image_item = {
        "type": "imageView",
        "id": "img-1",
        "images": [
            {"path": "screens/home.png"},
            {"url": "https://example.test/diagram.webp?v=1", "mime": "image/webp"},
            {"url": "data:image/png;base64,AAAA"},
        ],
    }
    script = FakeProcess(io.BytesIO(lines(
        {"id": 1, "result": {}},
        {"id": 2, "result": thread_result(worktree)},
        {"id": 3, "result": {"turn": {"id": "turn-1"}}},
        {
            "method": "item/started",
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "item": image_item,
            },
        },
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "item": image_item,
            },
        },
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "item": {
                    "type": "image_view",
                    "id": "img-2",
                    "image": "screens/mobile.png",
                },
            },
        },
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread-main",
                "turnId": "turn-1",
                "item": {"type": "agentMessage", "id": "msg-1", "text": "已查看截图"},
            },
        },
        {
            "method": "turn/completed",
            "params": {
                "threadId": "thread-main",
                "turn": {"id": "turn-1", "status": "completed", "items": [image_item]},
            },
        },
    )))
    events = []

    result = codex_main_agent.run_turn(
        worktree=str(worktree),
        mode="readonly",
        developer_instructions="rules",
        user_input="检查截图",
        tools=[],
        timeout=5,
        binary="fake-codex",
        on_event=events.append,
        process_factory=lambda *args, **kwargs: script,
    )

    assert result["external_session_id"] == "thread-main"
    assert result["reply"] == "已查看截图"
    images = [event for event in events if event["type"] == "image_view"]
    assert len(images) == 3
    assert images[0] == {
        "type": "image_view",
        "item_id": "img-1",
        "path": "screens/home.png",
        "filename": "home.png",
        "mime": "image/png",
        "external_session_id": "thread-main",
        "external_turn_id": "turn-1",
    }
    assert images[1]["item_id"] == "img-1"
    assert images[1]["url"] == "https://example.test/diagram.webp?v=1"
    assert images[1]["filename"] == "diagram.webp"
    assert images[1]["mime"] == "image/webp"
    assert "path" not in images[1]
    assert images[2]["item_id"] == "img-2"
    assert images[2]["path"] == "screens/mobile.png"
    assert images[2]["filename"] == "mobile.png"
    assert images[2]["mime"] == "image/png"
    assert all("base64" not in json.dumps(event) for event in images)
