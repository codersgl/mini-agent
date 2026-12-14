"""协作式中断（CancelToken / Cancelled）的单元测试。"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, ClassVar

import pytest

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    Cancelled,
    CancelToken,
    MessageDone,
    TextChunk,
    ToolRegistry,
)
from mini_agent.core.agent import INTERRUPTED_TOOL_RESULT
from mini_agent.core.messages import ToolRequest
from mini_agent.tools.base import Tool
from mini_agent.tools.shell import BashTool


def test_cancel_token_runs_registered_callbacks_once() -> None:
    token = CancelToken()
    calls: list[str] = []

    assert token.is_cancelled() is False
    token.register(lambda: calls.append("a"))
    token.register(lambda: calls.append("b"))

    token.cancel()
    token.cancel()  # 幂等：不会重复触发

    assert token.is_cancelled() is True
    assert sorted(calls) == ["a", "b"]


def test_cancel_token_register_after_cancel_runs_immediately() -> None:
    token = CancelToken()
    token.cancel()
    calls: list[str] = []
    token.register(lambda: calls.append("late"))
    assert calls == ["late"]


def test_raise_if_cancelled() -> None:
    token = CancelToken()
    token.raise_if_cancelled()  # 未取消：不抛
    token.cancel()
    with pytest.raises(Cancelled):
        token.raise_if_cancelled()


class _ChunkModel:
    def stream(self, messages):
        for part in ["a", "b", "c", "d"]:
            time.sleep(0.02)
            yield TextChunk(text=part)
        yield MessageDone(message=AssistantMessage(content="abcd"))


def _agent(model, tools: ToolRegistry | None = None) -> Agent:
    return Agent(
        model=model,
        tools=tools or ToolRegistry(),
        config=AgentConfig(system_prompt="t", context_window=1000),
    )


def test_agent_stops_mid_stream_on_cancel() -> None:
    agent = _agent(_ChunkModel())
    token = CancelToken()
    stream = agent.run_stream("hi", cancel=token)

    first = next(stream)
    assert first.type == "text"
    token.cancel()

    with pytest.raises(Cancelled):
        for _ in stream:
            pass


@dataclass(kw_only=True)
class _BlockingTool(Tool):
    cancellable: ClassVar[bool] = True
    name: str = "block"
    description: str = "block until cancelled"

    def __call__(
        self, params: dict[str, Any], *, cancel: CancelToken | None = None
    ) -> str:
        release = threading.Event()
        if cancel is not None:
            cancel.register(release.set)
        release.wait(timeout=10)
        if cancel is not None:
            cancel.raise_if_cancelled()
        return "ok"


class _ToolCallingModel:
    def stream(self, messages):
        has_tool = any(getattr(m, "type", None) == "tool" for m in messages)
        if not has_tool:
            yield MessageDone(
                message=AssistantMessage(
                    content="",
                    tool_calls=[ToolRequest(id="c1", tool_name="block", params={})],
                )
            )
        else:
            yield TextChunk(text="done")
            yield MessageDone(message=AssistantMessage(content="done"))


def test_agent_cancel_mid_tool_keeps_history_consistent() -> None:
    tools = ToolRegistry()
    tools.register(_BlockingTool())
    agent = _agent(_ToolCallingModel(), tools)
    token = CancelToken()
    outcome: dict[str, str] = {}

    def run() -> None:
        try:
            for _ in agent.run_stream("go", cancel=token):
                pass
            outcome["result"] = "finished"
        except Cancelled:
            outcome["result"] = "cancelled"

    worker = threading.Thread(target=run)
    worker.start()
    time.sleep(0.2)
    token.cancel()
    worker.join(timeout=5)

    assert outcome.get("result") == "cancelled"
    tool_messages = [m for m in agent.history if m.type == "tool"]
    assert tool_messages
    assert tool_messages[-1].content == INTERRUPTED_TOOL_RESULT


def test_bash_tool_cancels_running_command(tmp_path) -> None:
    tool = BashTool(root=tmp_path)
    token = CancelToken()

    def canceller() -> None:
        time.sleep(0.3)
        token.cancel()

    thread = threading.Thread(target=canceller)
    started = time.monotonic()
    thread.start()
    try:
        with pytest.raises(Cancelled):
            tool({"command": "sleep 30", "timeout": 60}, cancel=token)
    finally:
        thread.join()

    assert time.monotonic() - started < 5
