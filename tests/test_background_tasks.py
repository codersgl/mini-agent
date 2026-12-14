"""后台任务（提交即回执 + 完成通知）的核心、存储与 worker 测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    MiniAgentError,
    NotificationMessage,
    TaskSuspended,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
from mini_agent.core.events import RunFinished, TaskSubmitted, ToolCallStarted
from mini_agent.core.messages import Context
from mini_agent.interfaces.web.sessions import SessionManager
from mini_agent.interfaces.web.tasks import continuation_content
from mini_agent.interfaces.worker import BackgroundTaskWorker
from mini_agent.providers.openai import _to_wire
from mini_agent.storage import SqliteHistoryStore
from mini_agent.tools import default_registry


class ScriptedModel:
    def __init__(self, *responses: AssistantMessage) -> None:
        self.responses = list(responses)
        self.calls: list[list] = []

    def __call__(self, messages):
        self.calls.append(list(messages))
        return self.responses.pop(0)


class FakePort:
    def __init__(self, task_id: str = "task-1") -> None:
        self.task_id = task_id
        self.calls: list[dict] = []

    def schedule(self, *, tool_call_id: str, tool_name: str, params: dict) -> str:
        self.calls.append(
            {
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "params": params,
            }
        )
        return self.task_id


def _agent(model, port=None) -> Agent:
    return Agent(
        model=model,
        tools=default_registry(),
        config=AgentConfig(system_prompt="test"),
        deferred=port,
    )


def test_background_bash_returns_ack_then_notification_turn() -> None:
    """background_bash: 立即回 ack（TaskSubmitted + ToolResponse），回合不挂起。"""
    model = ScriptedModel(
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(
                    id="call_1",
                    tool_name="background_bash",
                    params={"command": "echo hi"},
                )
            ],
        ),
        AssistantMessage(content="已提交，先做别的"),
        AssistantMessage(content="收到任务结果，继续处理"),
    )
    port = FakePort()
    agent = _agent(model, port)

    events = list(agent.run_stream("run it"))

    assert isinstance(events[0], ToolCallStarted)
    assert any(isinstance(e, TaskSubmitted) for e in events)
    assert any(isinstance(e, RunFinished) for e in events)  # 回合没挂起，正常结束
    assert port.calls[0]["params"]["command"] == "echo hi"
    ack = next(m for m in agent.history if isinstance(m, ToolResponse))
    assert ack.tool_call_id == "call_1" and "task-1" in ack.content

    # 任务完成后：以 NotificationMessage 起新回合（没有额外的 user 消息）。
    follow = list(
        agent.notify(
            continuation_content(
                {
                    "task_id": "task-1",
                    "task_status": "succeeded",
                    "exit_code": 0,
                    "output_preview": "hi",
                    "output_path": "/tmp/task-1.log",
                }
            )
        )
    )
    assert any(isinstance(e, RunFinished) for e in follow)
    notes = [m for m in agent.history if isinstance(m, NotificationMessage)]
    assert len(notes) == 1 and "task-1" in notes[0].content
    assert agent.history[-1].content == "收到任务结果，继续处理"


def test_background_bash_wait_still_suspends() -> None:
    """挂起型变体 background_bash_wait 仍走 TaskSuspended → resume。"""
    model = ScriptedModel(
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(
                    id="call_1",
                    tool_name="background_bash_wait",
                    params={"command": "echo hi"},
                )
            ],
        ),
        AssistantMessage(content="done"),
    )
    port = FakePort()
    agent = _agent(model, port)

    events = list(agent.run_stream("run it"))
    assert isinstance(events[-1], TaskSuspended)
    assert not any(isinstance(m, ToolResponse) for m in agent.history)
    assert agent.has_unanswered_tool_requests()

    follow = list(agent.resume("call_1", "等待型结果"))
    assert any(isinstance(e, RunFinished) for e in follow)
    assert any(
        isinstance(m, ToolResponse) and m.content == "等待型结果" for m in agent.history
    )
    assert not agent.has_unanswered_tool_requests()


def test_run_stream_rejects_new_turn_while_tool_call_unanswered() -> None:
    """挂起型回合未续跑时不能直接开新回合（否则历史序列非法）。"""
    model = ScriptedModel(
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(
                    id="call_1",
                    tool_name="background_bash_wait",
                    params={"command": "echo hi"},
                )
            ],
        )
    )
    agent = _agent(model, FakePort())

    list(agent.run_stream("run it"))
    before = len(agent.history)
    with pytest.raises(MiniAgentError):
        list(agent.run_stream("next question"))
    assert len(agent.history) == before


def test_background_tool_without_port_falls_back_to_tool_failure() -> None:
    model = ScriptedModel(
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(
                    id="call_1",
                    tool_name="background_bash",
                    params={"command": "echo hi"},
                )
            ],
        ),
        AssistantMessage(content="oh"),
    )
    agent = _agent(model, port=None)
    events = list(agent.run_stream("go"))
    assert not any(isinstance(e, TaskSubmitted) for e in events)
    assert any(isinstance(e, RunFinished) for e in events)


def test_notification_message_roundtrip_and_wire_mapping() -> None:
    note = NotificationMessage(content="[系统通知] 后台任务完成")
    assert Context.from_dict(note.to_dict()) == note
    assert _to_wire([note]) == [
        {"role": "user", "content": f"[系统通知]\n{note.content}"}
    ]


def test_storage_task_queue_lifecycle(tmp_path: Path) -> None:
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.create_background_task(
        task_id="t1",
        session_id="s1",
        tool_call_id="c1",
        command="echo hi",
        cwd=str(tmp_path),
        timeout=30,
    )
    task = store.get_background_task("t1")
    assert task is not None and task["status"] == "queued"
    assert store.has_pending_continuation("s1")

    claimed = store.claim_background_task("w1", lease_seconds=30)
    assert claimed is not None and claimed["task_id"] == "t1"
    assert claimed["status"] == "running" and claimed["attempt"] == 1

    store.finish_background_task(
        "t1", status="succeeded", exit_code=0, output_preview="hi"
    )
    ready = store.list_ready_continuations()
    assert [item["task_id"] for item in ready] == ["t1"]
    assert ready[0]["kind"] == "notify"
    assert store.claim_task_continuation("t1") is True
    assert store.claim_task_continuation("t1") is False  # CAS 只能抢到一次


def test_worker_runs_queued_task(tmp_path: Path) -> None:
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.create_background_task(
        task_id="t1",
        session_id="s1",
        tool_call_id="c1",
        command="echo hello-worker",
        cwd=str(tmp_path),
        timeout=30,
    )
    worker = BackgroundTaskWorker(
        store, tasks_dir=tmp_path / "tasks", lease_seconds=30, poll_interval=0.01
    )
    assert worker.run_once() is True
    task = store.get_background_task("t1")
    assert task is not None
    assert task["status"] == "succeeded"
    assert task["exit_code"] == 0
    assert "hello-worker" in (task["output_preview"] or "")


def test_continuation_content_formats_preview() -> None:
    text = continuation_content(
        {
            "task_id": "t1",
            "task_status": "succeeded",
            "exit_code": 0,
            "output_preview": "hello",
            "output_path": "/tmp/t1.log",
        }
    )
    assert "后台任务 t1" in text
    assert "exit code: 0" in text
    assert "hello" in text


def test_manager_processes_ready_continuation(tmp_path: Path) -> None:
    """端到端：提交→worker 跑完→manager 以通知起新回合→历史落盘。"""
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    model = ScriptedModel(
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(
                    id="call_1",
                    tool_name="background_bash",
                    params={"command": "echo manager-e2e"},
                )
            ],
        ),
        AssistantMessage(content="已提交，继续做别的"),
        AssistantMessage(content="通知后继续处理"),
    )

    def factory(**kwargs):
        return Agent(
            model=model,
            tools=default_registry(),
            config=AgentConfig(system_prompt="test", context_window=1000),
            history=kwargs.get("history"),
        )

    manager = SessionManager(store=store, factory=factory)
    agent = manager.get("s1").agent

    events = list(agent.run_stream("go"))
    assert any(isinstance(e, TaskSubmitted) for e in events)
    manager.save("s1", agent)

    worker = BackgroundTaskWorker(
        store, tasks_dir=tmp_path / "tasks", lease_seconds=30, poll_interval=0.01
    )
    assert worker.run_once() is True

    assert manager.process_task_continuations() == 1
    history = store.load("s1")
    assert any(isinstance(m, NotificationMessage) for m in history)
    assert history[-1].content == "通知后继续处理"


def test_web_background_task_notify_end_to_end(tmp_path: Path) -> None:
    TestClient = pytest.importorskip("fastapi.testclient").TestClient

    from mini_agent.interfaces.web import SecurityConfig, create_app

    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    model = ScriptedModel(
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(
                    id="call_1",
                    tool_name="background_bash",
                    params={"command": "echo web-e2e"},
                )
            ],
        ),
        AssistantMessage(content="已提交"),
        AssistantMessage(content="web 通知后继续"),
    )

    def factory(**kwargs):
        return Agent(
            model=model,
            tools=default_registry(),
            config=AgentConfig(system_prompt="test", context_window=1000),
            history=kwargs.get("history"),
        )

    manager = SessionManager(store=store, factory=factory)
    client = TestClient(
        create_app(manager, static_dir=None, security=SecurityConfig(token="t"))
    )
    client.headers["Authorization"] = "Bearer t"

    response = client.post("/sessions/s1/messages", json={"message": "go"})
    assert response.status_code == 200
    assert response.json()["suspended"] is False
    assert client.get("/sessions/s1/status").json()["pending_continuation"] is True
    assert len(client.get("/sessions/s1/tasks").json()) == 1

    worker = BackgroundTaskWorker(
        store, tasks_dir=tmp_path / "tasks", lease_seconds=30, poll_interval=0.01
    )
    assert worker.run_once() is True
    assert manager.process_task_continuations() == 1

    history = store.load("s1")
    assert any(isinstance(m, NotificationMessage) for m in history)
    assert history[-1].content == "web 通知后继续"
    assert client.get("/sessions/s1/status").json()["pending_continuation"] is False


def test_worker_runs_pre_bash_hook(tmp_path: Path, monkeypatch) -> None:
    """worker 必须与 BashTool 一样先跑 pre_bash 钩子，被拒时不得执行命令。"""
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text(
        '[hooks]\npre_bash = ["exit 3"]\n', encoding="utf-8"
    )
    monkeypatch.setenv("MINI_AGENT_HOME", str(home))

    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.create_background_task(
        task_id="t1",
        session_id="s1",
        tool_call_id="c1",
        command="echo should-not-run",
        cwd=str(tmp_path),
        timeout=30,
    )
    worker = BackgroundTaskWorker(
        store, tasks_dir=tmp_path / "tasks", lease_seconds=30, poll_interval=0.01
    )
    assert worker.run_once() is True
    task = store.get_background_task("t1")
    assert task is not None and task["status"] == "failed"
    assert "pre_bash" in (task["output_preview"] or "")
    assert "should-not-run" not in (task["output_preview"] or "")


def test_worker_applies_shell_environment_policy(tmp_path: Path, monkeypatch) -> None:
    """worker 的子进程环境同样走 shell_environment_policy 过滤。"""
    monkeypatch.setenv("MY_API_TOKEN", "leak-me")
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.create_background_task(
        task_id="t1",
        session_id="s1",
        tool_call_id="c1",
        command='printf %s "$MY_API_TOKEN"',
        cwd=str(tmp_path),
        timeout=30,
    )
    worker = BackgroundTaskWorker(
        store,
        tasks_dir=tmp_path / "tasks",
        lease_seconds=30,
        poll_interval=0.01,
        env_policy={"inherit": "all", "ignore_default_excludes": False},
    )
    assert worker.run_once() is True
    task = store.get_background_task("t1")
    assert task is not None and task["status"] == "succeeded"
    assert "leak-me" not in (task["output_preview"] or "")


def _sse_events(body: str) -> list[dict]:
    import json

    return [
        json.loads(line[6:])
        for line in body.splitlines()
        if line.startswith("data: ")
    ]


def test_web_queues_message_while_background_bash_wait_suspended(
    tmp_path: Path,
) -> None:
    """挂起型回合未续跑时，同会话新消息进队列，续跑完成后自动送出。"""
    TestClient = pytest.importorskip("fastapi.testclient").TestClient

    from mini_agent.interfaces.web import SecurityConfig, create_app

    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    model = ScriptedModel(
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(
                    id="call_1",
                    tool_name="background_bash_wait",
                    params={"command": "echo hi"},
                )
            ],
        ),
        AssistantMessage(content="续跑完成"),
        AssistantMessage(content="排队回答一"),
        AssistantMessage(content="排队回答二"),
        AssistantMessage(content="后续回答"),
    )

    def factory(**kwargs):
        return Agent(
            model=model,
            tools=default_registry(),
            config=AgentConfig(system_prompt="test", context_window=1000),
            history=kwargs.get("history"),
        )

    manager = SessionManager(store=store, factory=factory)
    client = TestClient(
        create_app(manager, static_dir=None, security=SecurityConfig(token="t"))
    )
    client.headers["Authorization"] = "Bearer t"

    first = client.post("/sessions/s1/messages", json={"message": "go"})
    assert first.status_code == 200
    assert first.json()["suspended"] is True
    before = len(store.load("s1"))

    queued = client.post("/sessions/s1/messages", json={"message": "又一条"})
    assert queued.status_code == 200
    assert queued.json()["queued"] is True
    assert queued.json()["queue_position"] == 1
    assert len(store.load("s1")) == before

    queued_stream = client.post(
        "/sessions/s1/messages/stream", json={"message": "又一条 stream"}
    )
    assert queued_stream.status_code == 200
    events = _sse_events(queued_stream.text)
    assert events == [{"type": "queued", "queue_position": 2}]
    assert len(store.load("s1")) == before

    worker = BackgroundTaskWorker(
        store, tasks_dir=tmp_path / "tasks", lease_seconds=30, poll_interval=0.01
    )
    assert worker.run_once() is True
    assert manager.process_task_continuations() == 1
    assert not manager.get("s1").agent.has_unanswered_tool_requests()
    history = store.load("s1")
    assert history[-1].content == "排队回答二"
    user_texts = [m.content for m in history if m.type == "user"]
    assert user_texts[-2:] == ["又一条", "又一条 stream"]

    after = client.post("/sessions/s1/messages", json={"message": "继续"})
    assert after.status_code == 200
    assert after.json()["content"] == "后续回答"


def test_web_task_endpoints_require_token(tmp_path: Path) -> None:
    TestClient = pytest.importorskip("fastapi.testclient").TestClient

    from mini_agent.interfaces.web import SecurityConfig, create_app

    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])

    def factory(**kwargs):
        raise AssertionError("不应构造 Agent")

    manager = SessionManager(store=store, factory=factory)
    client = TestClient(
        create_app(manager, static_dir=None, security=SecurityConfig(token="t"))
    )
    # 未带 token：任务端点与 /sessions 一样必须 401，而不是进入 handler（404）。
    assert client.get("/tasks/nope").status_code == 401
    assert client.post("/tasks/nope/cancel").status_code == 401

    client.headers["Authorization"] = "Bearer t"
    assert client.get("/tasks/nope").status_code == 404


def test_process_task_continuations_can_scope_to_session(tmp_path: Path) -> None:
    """process_task_continuations(session_id=...) 只处理指定会话的续跑项。"""
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    store.save("s2", [])
    for task_id, session_id in (("t1", "s1"), ("t2", "s2")):
        store.create_background_task(
            task_id=task_id,
            session_id=session_id,
            tool_call_id=f"call-{session_id}",
            command="echo hi",
            cwd=str(tmp_path),
            timeout=30,
        )
        store.finish_background_task(task_id, status="succeeded", exit_code=0)
    model = ScriptedModel(AssistantMessage(content="s1 续跑完成"))

    def factory(**kwargs):
        return Agent(
            model=model,
            tools=default_registry(),
            config=AgentConfig(system_prompt="test", context_window=1000),
            history=kwargs.get("history"),
        )

    manager = SessionManager(store=store, factory=factory)
    assert manager.process_task_continuations(session_id="s1") == 1

    states = {
        row["task_id"]: row["state"]
        for row in store.list_task_continuations(session_id="s1")
    }
    assert states == {"t1": "continued"}
    s2_state = store.list_task_continuations(session_id="s2")[0]["state"]
    assert s2_state == "pending"


def test_web_continue_endpoint_is_scoped_to_path_session(tmp_path: Path) -> None:
    TestClient = pytest.importorskip("fastapi.testclient").TestClient

    from mini_agent.interfaces.web import SecurityConfig, create_app

    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    store.save("s2", [])
    for task_id, session_id in (("t1", "s1"), ("t2", "s2")):
        store.create_background_task(
            task_id=task_id,
            session_id=session_id,
            tool_call_id=f"call-{session_id}",
            command="echo hi",
            cwd=str(tmp_path),
            timeout=30,
        )
        store.finish_background_task(task_id, status="succeeded", exit_code=0)
    model = ScriptedModel(AssistantMessage(content="s1 续跑完成"))

    def factory(**kwargs):
        return Agent(
            model=model,
            tools=default_registry(),
            config=AgentConfig(system_prompt="test", context_window=1000),
            history=kwargs.get("history"),
        )

    manager = SessionManager(store=store, factory=factory)
    client = TestClient(
        create_app(manager, static_dir=None, security=SecurityConfig(token="t"))
    )
    client.headers["Authorization"] = "Bearer t"

    response = client.post("/sessions/s1/tasks/continue")
    assert response.status_code == 200
    assert response.json() == {"processed": 1}
    assert store.list_task_continuations(session_id="s1")[0]["state"] == "migrated"
    assert store.list_session_turns("s1")[0]["state"] == "done"
    assert store.list_session_turns("s2")[0]["state"] == "queued"


def test_delete_session_clears_queued_messages(tmp_path: Path) -> None:
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    manager = SessionManager(store=store)
    manager.queue_message("s1", "hi")
    assert manager.queued_message_count("s1") == 1

    assert manager.delete("s1") is True
    assert manager.queued_message_count("s1") == 0


def test_delete_workspace_clears_queued_messages(tmp_path: Path) -> None:
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    manager = SessionManager(store=store, default_workspace_root=tmp_path)
    workspace = manager.create_workspace("w", tmp_path)
    store.save("s1", [])
    store.set_session_workspace("s1", workspace.id)
    manager.queue_message("s1", "hi")
    assert manager.queued_message_count("s1") == 1

    assert manager.delete_workspace(workspace.id) is True
    assert manager.queued_message_count("s1") == 0


def test_queued_messages_survive_new_manager(tmp_path: Path) -> None:
    """待发消息落库（pending_messages 表）：换一个 SessionManager/进程仍在。"""
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    manager = SessionManager(store=store)
    assert manager.queue_message("s1", "hello") == 1
    assert manager.queued_message_count("s1") == 1

    reopened = SessionManager(store=SqliteHistoryStore(tmp_path / "sessions.db"))
    assert reopened.queued_message_count("s1") == 1
    assert [row["message"] for row in reopened.store.list_pending_messages("s1")] == [
        "hello"
    ]


def test_task_tools_expose_unified_task_mode() -> None:
    from mini_agent.tools.background import (
        BackgroundBashTool,
        BackgroundBashWaitTool,
    )

    assert BackgroundBashTool().task_mode == "notify"
    assert BackgroundBashWaitTool().task_mode == "resume"


def test_agent_accepts_task_mode_only_tool() -> None:
    """只声明 task_mode（不声明旧的双 ClassVar）的工具也能走统一的调度路径。"""
    from dataclasses import dataclass
    from typing import ClassVar

    from mini_agent import Tool

    @dataclass(kw_only=True)
    class _ModeOnlyTool(Tool):
        task_mode: ClassVar[str] = "notify"
        name: str = "mode_only"
        description: str = "task_mode-only tool"

        def __call__(self, params: dict) -> str:
            raise RuntimeError("should be scheduled")

    model = ScriptedModel(
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(id="c1", tool_name="mode_only", params={"x": 1})
            ],
        ),
        AssistantMessage(content="ok"),
    )
    tools = default_registry()
    tools.register(_ModeOnlyTool())
    agent = Agent(
        model=model,
        tools=tools,
        config=AgentConfig(system_prompt="test"),
        deferred=FakePort(),
    )

    events = list(agent.run_stream("go"))

    assert any(isinstance(e, TaskSubmitted) for e in events)
    assert agent._task_mode("mode_only") == "notify"


def test_process_task_continuations_defers_notify_while_turn_suspended(
    tmp_path: Path,
) -> None:
    """同会话还有未应答的 tool_call 时，先把 resume 跑了，别让 notify 拼出非法序列。"""
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    # 手工还原一个 background_bash_wait 挂起回合：assistant 的 tool_call 还没被应答。
    store.save(
        "s1",
        [
            UserMessage(content="go"),
            AssistantMessage(
                content="",
                tool_calls=[
                    ToolRequest(
                        id="call_wait",
                        tool_name="background_bash_wait",
                        params={"command": "echo hi"},
                    )
                ],
            ),
        ],
    )
    store.create_background_task(
        task_id="task-notify",
        session_id="s1",
        tool_call_id="call_bg",
        command="echo bg",
        cwd=str(tmp_path),
        timeout=30,
        kind="notify",
    )
    store.create_background_task(
        task_id="task-resume",
        session_id="s1",
        tool_call_id="call_wait",
        command="echo hi",
        cwd=str(tmp_path),
        timeout=30,
        kind="resume",
    )
    store.finish_background_task("task-notify", status="failed", exit_code=-15)
    store.finish_background_task(
        "task-resume", status="succeeded", exit_code=0, output_preview="hi"
    )
    model = ScriptedModel(
        AssistantMessage(content="resume-ok"),
        AssistantMessage(content="notify-ok"),
    )

    def factory(**kwargs):
        return Agent(
            model=model,
            tools=default_registry(),
            config=AgentConfig(system_prompt="test", context_window=1000),
            history=kwargs.get("history"),
        )

    manager = SessionManager(store=store, factory=factory)
    assert manager.process_task_continuations() == 1
    states = {
        row["task_id"]: row["state"]
        for row in store.list_task_continuations(session_id="s1")
    }
    assert states == {"task-notify": "pending", "task-resume": "continued"}
    assert len(model.calls) == 1  # notify 被跳过，只有 resume 真正调了模型
    assert not manager.get("s1").agent.has_unanswered_tool_requests()
    assert store.load("s1")[-1].content == "resume-ok"

    # 挂起回合收尾之后，notify 才能轮到并正常完成。
    assert manager.process_task_continuations() == 1
    states = {
        row["task_id"]: row["state"]
        for row in store.list_task_continuations(session_id="s1")
    }
    assert states == {"task-notify": "continued", "task-resume": "continued"}
    assert len(model.calls) == 2
    assert store.load("s1")[-1].content == "notify-ok"


def test_notify_rejects_new_turn_while_tool_call_unanswered() -> None:
    """挂起型回合未续跑时不能直接 notify（否则历史序列非法）。"""
    model = ScriptedModel(
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(
                    id="call_1",
                    tool_name="background_bash_wait",
                    params={"command": "echo hi"},
                )
            ],
        )
    )
    agent = _agent(model, FakePort())
    list(agent.run_stream("run it"))
    before = len(agent.history)
    with pytest.raises(MiniAgentError):
        list(agent.notify("系统通知"))
    assert len(agent.history) == before
