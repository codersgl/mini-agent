import json

import pytest

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    MaxStepsExceeded,
    MessageDone,
    ReasoningChunk,
    ReasoningDelta,
    RunFinished,
    TextChunk,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
    ToolRequest,
)
from mini_agent.tools import default_registry


class ScriptedStreamModel:
    """按顺序回放预设的流片段。"""

    def __init__(self, *rounds) -> None:
        self.rounds = list(rounds)
        self.calls: list[list] = []

    def stream(self, messages):
        self.calls.append(list(messages))
        yield from self.rounds.pop(0)


class PlainModel:
    """只实现一次性调用，用于验证退化路径。"""

    def __call__(self, messages):
        return AssistantMessage(content="plain")


def _agent(model, max_step: int = 4) -> Agent:
    return Agent(
        model=model,
        tools=default_registry(),
        config=AgentConfig(max_step=max_step, system_prompt="test"),
    )


def test_reasoning_deltas_are_emitted_before_text() -> None:
    model = ScriptedStreamModel(
        [
            ReasoningChunk(text="think"),
            ReasoningChunk(text="ing"),
            TextChunk(text="answer"),
            MessageDone(message=AssistantMessage(content="answer")),
        ]
    )

    events = list(_agent(model).run_stream("hi"))

    assert [type(event) for event in events] == [
        ReasoningDelta,
        ReasoningDelta,
        TextDelta,
        RunFinished,
    ]
    reasoning = "".join(
        e.text for e in events if isinstance(e, ReasoningDelta)
    )
    assert reasoning == "thinking"
    assert events[-1].message.content == "answer"


def test_text_deltas_then_done() -> None:
    model = ScriptedStreamModel(
        [
            TextChunk(text="he"),
            TextChunk(text="llo"),
            MessageDone(message=AssistantMessage(content="hello")),
        ]
    )
    events = list(_agent(model).run_stream("hi"))

    assert [type(event) for event in events] == [TextDelta, TextDelta, RunFinished]
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "hello"
    assert events[-1].message.content == "hello"


def test_tool_call_events_round_trip() -> None:
    request = ToolRequest(id="call_1", tool_name="echo", params={"text": "hi"})
    model = ScriptedStreamModel(
        [MessageDone(message=AssistantMessage(content="", tool_calls=[request]))],
        [MessageDone(message=AssistantMessage(content="done"))],
    )
    agent = _agent(model)

    events = list(agent.run_stream("say hi"))

    assert [event.type for event in events] == ["tool_call", "tool_result", "done"]
    started, finished = events[0], events[1]
    assert isinstance(started, ToolCallStarted)
    assert started.tool_name == "echo"
    assert isinstance(finished, ToolCallFinished)
    assert finished.content == "hi"
    assert [m.type for m in agent.history] == [
        "system",
        "user",
        "assistant",
        "tool",
        "assistant",
    ]


def test_non_streaming_model_falls_back() -> None:
    events = list(_agent(PlainModel()).run_stream("hi"))

    assert [event.type for event in events] == ["text", "done"]
    assert events[0].text == "plain"
    assert events[-1].message.content == "plain"


def test_max_step_exceeded() -> None:
    request = ToolRequest(id="call_1", tool_name="echo", params={"text": "x"})
    model = ScriptedStreamModel(
        [MessageDone(message=AssistantMessage(content="", tool_calls=[request]))],
        [MessageDone(message=AssistantMessage(content="", tool_calls=[request]))],
    )

    with pytest.raises(MaxStepsExceeded):
        list(_agent(model, max_step=2).run_stream("loop"))


def test_events_are_json_serializable() -> None:
    request = ToolRequest(id="call_1", tool_name="echo", params={"text": "hi"})
    model = ScriptedStreamModel(
        [MessageDone(message=AssistantMessage(content="", tool_calls=[request]))],
        [MessageDone(message=AssistantMessage(content="done"))],
    )

    for event in _agent(model).run_stream("hi"):
        json.dumps(event.to_dict(), ensure_ascii=False)
