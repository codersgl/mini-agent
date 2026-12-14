"""会话 turn 调度器（Phase 1）：状态机 eligibility 与 mailbox 顺序。"""

from __future__ import annotations

from pathlib import Path

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    ToolRequest,
    UserMessage,
)
from mini_agent.interfaces.web.session_registry import SessionRegistry
from mini_agent.interfaces.web.turn_scheduler import TurnScheduler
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

    def schedule(self, *, tool_call_id: str, tool_name: str, params: dict) -> str:
        return self.task_id


def _make(store, model, *, with_port=False):
    registry = SessionRegistry(
        store,
        factory=lambda **kw: Agent(
            model=model,
            tools=default_registry(),
            config=AgentConfig(system_prompt="test", context_window=1000),
            history=kw.get("history"),
        ),
        task_port_factory=(lambda _sid: FakePort()) if with_port else None,
    )
    return TurnScheduler(store, registry, backoff_base=10.0)


def test_scheduler_suspended_only_runs_matching_resume(tmp_path: Path) -> None:
    """suspended 时即使 notify 排在队列前面，也只放行匹配的 resume。"""
    store = SqliteHistoryStore(tmp_path / "sessions.db")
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
    store.set_session_state("s1", "suspended", awaiting_tool_call_id="call_wait")
    t_notify = store.enqueue_session_turn("s1", "notify", {"content": "notify"})
    t_resume = store.enqueue_session_turn(
        "s1", "resume", {"tool_call_id": "call_wait", "content": "resume"}
    )
    model = ScriptedModel(
        AssistantMessage(content="resume-ok"), AssistantMessage(content="notify-ok")
    )
    scheduler = _make(store, model)

    assert scheduler.run_once() == 1
    assert store.get_session_turn(t_resume)["state"] == "done"
    assert store.get_session_turn(t_notify)["state"] == "queued"
    assert store.get_session_state("s1")["phase"] == "idle"
    assert len(model.calls) == 1
    assert model.calls[0][-1].content == "resume"

    assert scheduler.run_once() == 1
    assert store.get_session_turn(t_notify)["state"] == "done"
    assert store.load("s1")[-1].content == "notify-ok"


def test_scheduler_turn_that_suspends_enters_suspended_state(tmp_path: Path) -> None:
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    store.enqueue_session_turn("s1", "user", {"message": "go"})
    model = ScriptedModel(
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(
                    id="call_wait",
                    tool_name="background_bash_wait",
                    params={"command": "echo hi"},
                )
            ],
        )
    )
    scheduler = _make(store, model, with_port=True)
    assert scheduler.run_once() == 1
    state = store.get_session_state("s1")
    assert state["phase"] == "suspended"
    assert state["awaiting_tool_call_id"] == "call_wait"


def test_scheduler_failure_requeues_with_backoff_and_last_error(tmp_path: Path) -> None:
    class BoomModel:
        def __call__(self, messages):
            raise RuntimeError("boom")

    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    turn_id = store.enqueue_session_turn("s1", "user", {"message": "go"})
    scheduler = _make(store, BoomModel())

    assert scheduler.run_once() == 1
    turn = store.get_session_turn(turn_id)
    assert turn["state"] == "queued"
    assert turn["attempts"] == 1
    assert "boom" in (turn["last_error"] or "")
    assert store.get_session_state("s1")["phase"] == "idle"
    # 退避窗口内不会再空转重试。
    assert scheduler.run_once() == 0


def test_scheduler_materializes_finished_tasks(tmp_path: Path) -> None:
    """终态任务按 task_kind 物化成 session turn（先 resume 后 notify）。"""
    store = SqliteHistoryStore(tmp_path / "sessions.db")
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
        task_id="legacy-notify",
        session_id="s1",
        tool_call_id="call_bg",
        command="echo bg",
        cwd=str(tmp_path),
        timeout=30,
        kind="notify",
    )
    store.create_background_task(
        task_id="legacy-resume",
        session_id="s1",
        tool_call_id="call_wait",
        command="echo hi",
        cwd=str(tmp_path),
        timeout=30,
        kind="resume",
    )
    store.finish_background_task("legacy-notify", status="failed", exit_code=-15)
    store.finish_background_task(
        "legacy-resume", status="succeeded", exit_code=0, output_preview="ok"
    )
    model = ScriptedModel(
        AssistantMessage(content="resume-ok"), AssistantMessage(content="notify-ok")
    )
    scheduler = _make(store, model)

    assert scheduler.run_once() == 1
    assert store.get_session_turn("legacy-resume")["state"] == "done"
    assert store.get_session_turn("legacy-notify")["state"] == "queued"
    assert store.get_session_state("s1")["phase"] == "idle"

    assert scheduler.run_once() == 1
    assert store.get_session_turn("legacy-notify")["state"] == "done"


def test_scheduler_queue_message_creates_user_turn(tmp_path: Path) -> None:
    """挂起期消息直接进 mailbox 的 user turn（不再有单独的待发消息表）。"""
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    scheduler = _make(store, ScriptedModel(AssistantMessage(content="ok")))
    assert scheduler.queue_message("s1", "怎么样了", []) == 1
    assert scheduler.queued_message_count("s1") == 1

    turns = store.list_session_turns("s1")
    assert [turn["kind"] for turn in turns] == ["user"]
    assert turns[0]["payload"]["message"] == "怎么样了"

    assert scheduler.run_once() == 1
    assert scheduler.queued_message_count("s1") == 0
    assert store.load("s1")[-1].content == "ok"


def test_scheduler_runs_different_sessions_in_parallel(tmp_path: Path) -> None:
    """跨会话并行：两个会话的 turn 应当同时在跑（顺序执行会在 barrier 上卡住）。"""
    import threading

    barrier = threading.Barrier(2, timeout=5)

    class BarrierModel:
        def __call__(self, messages):
            barrier.wait()
            return AssistantMessage(content="ok")

    store = SqliteHistoryStore(tmp_path / "sessions.db")
    for sid in ("s1", "s2"):
        store.save(sid, [])
        store.enqueue_session_turn(sid, "user", {"message": "go"})
    model = BarrierModel()
    registry = SessionRegistry(
        store,
        factory=lambda **kw: Agent(
            model=model,
            tools=default_registry(),
            config=AgentConfig(system_prompt="test", context_window=1000),
            history=kw.get("history"),
        ),
    )
    scheduler = TurnScheduler(store, registry, backoff_base=10.0)

    assert scheduler.run_once() == 2
    for sid in ("s1", "s2"):
        assert store.get_session_state(sid)["phase"] == "idle"
        assert store.load(sid)[-1].content == "ok"


def test_commit_session_turn_is_atomic_revision_cas(tmp_path: Path) -> None:
    """commit_session_turn 带 revision CAS：不匹配就整体拒绝。"""
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    turn_id = store.enqueue_session_turn("s1", "user", {"message": "go"})
    assert store.claim_session_turn(turn_id, "w1") is True
    turn = store.get_session_turn(turn_id)
    base = turn["base_revision"]
    assert base == store.get_revision("s1")

    assert (
        store.commit_session_turn(
            "s1",
            turn_id,
            [UserMessage(content="x")],
            expected_revision=base - 1,
            phase="idle",
        )
        is False
    )
    assert store.get_revision("s1") == base
    assert store.get_session_turn(turn_id)["state"] == "running"

    assert (
        store.commit_session_turn(
            "s1",
            turn_id,
            [UserMessage(content="x")],
            expected_revision=base,
            phase="idle",
        )
        is True
    )
    assert store.get_revision("s1") == base + 1
    assert store.get_session_turn(turn_id)["state"] == "done"
    assert store.get_session_state("s1")["phase"] == "idle"
    assert store.load("s1")[-1].content == "x"
