import json
import unittest

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    MaxStepsExceeded,
    MessageDone,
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


class AgentStreamTest(unittest.TestCase):
    def test_text_deltas_then_done(self) -> None:
        model = ScriptedStreamModel(
            [
                TextChunk(text="he"),
                TextChunk(text="llo"),
                MessageDone(message=AssistantMessage(content="hello")),
            ]
        )
        events = list(_agent(model).run_stream("hi"))

        self.assertEqual(
            [type(event) for event in events],
            [TextDelta, TextDelta, RunFinished],
        )
        self.assertEqual(
            "".join(e.text for e in events if isinstance(e, TextDelta)), "hello"
        )
        self.assertEqual(events[-1].message.content, "hello")

    def test_tool_call_events_round_trip(self) -> None:
        request = ToolRequest(id="call_1", tool_name="echo", params={"text": "hi"})
        model = ScriptedStreamModel(
            [MessageDone(message=AssistantMessage(content="", tool_calls=[request]))],
            [MessageDone(message=AssistantMessage(content="done"))],
        )
        agent = _agent(model)

        events = list(agent.run_stream("say hi"))

        self.assertEqual(
            [event.type for event in events],
            ["tool_call", "tool_result", "done"],
        )
        started, finished = events[0], events[1]
        self.assertIsInstance(started, ToolCallStarted)
        self.assertEqual(started.tool_name, "echo")
        self.assertIsInstance(finished, ToolCallFinished)
        self.assertEqual(finished.content, "hi")
        self.assertEqual(
            [m.type for m in agent.history],
            ["system", "user", "assistant", "tool", "assistant"],
        )

    def test_non_streaming_model_falls_back(self) -> None:
        events = list(_agent(PlainModel()).run_stream("hi"))

        self.assertEqual([event.type for event in events], ["text", "done"])
        self.assertEqual(events[0].text, "plain")
        self.assertEqual(events[-1].message.content, "plain")

    def test_max_step_exceeded(self) -> None:
        request = ToolRequest(id="call_1", tool_name="echo", params={"text": "x"})
        model = ScriptedStreamModel(
            [MessageDone(message=AssistantMessage(content="", tool_calls=[request]))],
            [MessageDone(message=AssistantMessage(content="", tool_calls=[request]))],
        )

        with self.assertRaises(MaxStepsExceeded):
            list(_agent(model, max_step=2).run_stream("loop"))

    def test_events_are_json_serializable(self) -> None:
        request = ToolRequest(id="call_1", tool_name="echo", params={"text": "hi"})
        model = ScriptedStreamModel(
            [MessageDone(message=AssistantMessage(content="", tool_calls=[request]))],
            [MessageDone(message=AssistantMessage(content="done"))],
        )

        for event in _agent(model).run_stream("hi"):
            json.dumps(event.to_dict(), ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
