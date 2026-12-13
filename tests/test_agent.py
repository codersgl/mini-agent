from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    ToolRequest,
)
from mini_agent.tools import default_registry


class FakeModel:
    """按顺序返回预设响应，并记录每次收到的上下文。"""

    def __init__(self, *responses: AssistantMessage) -> None:
        self.responses = list(responses)
        self.calls: list[list] = []

    def __call__(self, messages):
        self.calls.append(list(messages))
        return self.responses.pop(0)


class EffortModel(FakeModel):
    def __init__(self, *responses: AssistantMessage) -> None:
        super().__init__(*responses)
        self.effort: str | None = "unset"

    def set_reasoning_effort(self, effort: str | None) -> None:
        self.effort = effort


def _agent(model: FakeModel) -> Agent:
    return Agent(
        model=model,
        tools=default_registry(),
        config=AgentConfig(system_prompt="test"),
    )


def test_tool_call_round_trip() -> None:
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

    assert response.content == "done"
    tool_messages = [m for m in agent.history if m.type == "tool"]
    assert len(tool_messages) == 1
    assert tool_messages[0].content == "hi"
    assert tool_messages[0].tool_call_id == "call_1"


def test_unknown_tool_is_reported_to_model() -> None:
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
    assert tool_messages[0].content == "Unknown tool: nope"


def test_history_is_reset_but_system_prompt_is_kept() -> None:
    model = FakeModel(AssistantMessage(content="first"))
    agent = _agent(model)
    agent.run("hello")

    agent.reset()

    assert len(agent.history) == 1
    assert agent.history[0].type == "system"


def test_loops_until_model_stops_calling_tools() -> None:
    rounds = [
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(
                    id=f"call_{index}",
                    tool_name="echo",
                    params={"text": str(index)},
                )
            ],
        )
        for index in range(12)
    ]
    model = FakeModel(*rounds, AssistantMessage(content="done"))
    agent = _agent(model)

    response = agent.run("many rounds")

    assert response.content == "done"
    tool_messages = [m for m in agent.history if m.type == "tool"]
    assert len(tool_messages) == 12


def test_reasoning_effort_is_applied_to_model() -> None:
    model = EffortModel(AssistantMessage(content="ok"))
    agent = Agent(
        model=model,
        tools=default_registry(),
        config=AgentConfig(system_prompt="test", reasoning_effort="low"),
    )

    assert agent.reasoning_effort == "low"
    assert model.effort == "low"

    assert agent.set_reasoning_effort("off") == "none"
    assert model.effort == "none"

    assert agent.set_reasoning_effort(None) is None
    assert model.effort is None


def test_context_usage_reflects_history_and_limit() -> None:
    model = FakeModel(AssistantMessage(content="done"))
    agent = Agent(
        model=model,
        tools=default_registry(),
        config=AgentConfig(system_prompt="test", context_window=1000),
    )

    agent.run("hello")

    usage = agent.context_usage()
    assert usage.limit == 1000
    assert usage.tokens > 0
    assert usage.percent > 0
