import unittest

from mini_agent import Agent, AgentConfig
from mini_agent.errors import MaxStepsExceeded
from mini_agent.messages import AssistantMessage, ToolRequest
from mini_agent.tools import default_registry


class FakeModel:
    """按顺序返回预设响应，并记录每次收到的上下文。"""

    def __init__(self, *responses: AssistantMessage) -> None:
        self.responses = list(responses)
        self.calls: list[list] = []

    def __call__(self, messages):
        self.calls.append(list(messages))
        return self.responses.pop(0)


def _agent(model: FakeModel, max_step: int = 4) -> Agent:
    return Agent(
        model=model,
        tools=default_registry(),
        config=AgentConfig(max_step=max_step, system_prompt="test"),
    )


class AgentLoopTest(unittest.TestCase):
    def test_tool_call_round_trip(self) -> None:
        model = FakeModel(
            AssistantMessage(
                content="",
                tool_calls=[
                    ToolRequest(id="call_1", tool_name="echo", params={"text": "hi"})
                ],
            ),
            AssistantMessage(content="done"),
        )
        agent = _agent(model)

        response = agent.run("say hi")

        self.assertEqual(response.content, "done")
        tool_messages = [m for m in agent.history if m.type == "tool"]
        self.assertEqual(len(tool_messages), 1)
        self.assertEqual(tool_messages[0].content, "hi")
        self.assertEqual(tool_messages[0].tool_call_id, "call_1")

    def test_unknown_tool_is_reported_to_model(self) -> None:
        model = FakeModel(
            AssistantMessage(
                content="",
                tool_calls=[ToolRequest(id="call_1", tool_name="nope")],
            ),
            AssistantMessage(content="ok"),
        )
        agent = _agent(model)

        agent.run("use nope")

        tool_messages = [m for m in agent.history if m.type == "tool"]
        self.assertEqual(tool_messages[0].content, "Unknown tool: nope")

    def test_history_is_reset_but_system_prompt_is_kept(self) -> None:
        model = FakeModel(AssistantMessage(content="first"))
        agent = _agent(model)
        agent.run("hello")

        agent.reset()

        self.assertEqual(len(agent.history), 1)
        self.assertEqual(agent.history[0].type, "system")

    def test_raises_when_max_step_exceeded(self) -> None:
        loop = AssistantMessage(
            content="",
            tool_calls=[ToolRequest(id="call_1", tool_name="echo", params={})],
        )
        agent = _agent(FakeModel(loop, loop), max_step=2)

        with self.assertRaises(MaxStepsExceeded):
            agent.run("loop forever")


if __name__ == "__main__":
    unittest.main()
