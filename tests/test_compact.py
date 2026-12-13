import pytest

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    MiniAgentError,
    SummaryMessage,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
from mini_agent.tools import default_registry


class SummaryModel:
    """普通调用返回回复；压缩提示词返回固定摘要。"""

    def __init__(self, summary: str = "压缩后的摘要") -> None:
        self.summary = summary
        self.prompts: list[list] = []

    def __call__(self, messages):
        transcript = "".join(message.content for message in messages)
        if "对话记录" in transcript:
            self.prompts.append(list(messages))
            return AssistantMessage(content=self.summary)
        return AssistantMessage(content="reply")


class ToolAwareModel(SummaryModel):
    """记录压缩期间工具开关的模型。"""

    def __init__(self) -> None:
        super().__init__()
        self.tools_enabled = True
        self.tool_states: list[bool] = []
        self.tools_during_summary: bool | None = None

    def set_tools_enabled(self, enabled: bool) -> None:
        self.tools_enabled = enabled
        self.tool_states.append(enabled)

    def __call__(self, messages):
        transcript = "".join(message.content for message in messages)
        if "对话记录" in transcript:
            self.tools_during_summary = self.tools_enabled
        return super().__call__(messages)


def _agent(history, *, keep_recent: int = 2) -> Agent:
    return Agent(
        model=SummaryModel(),
        tools=default_registry(),
        config=AgentConfig(system_prompt="sys", compact_keep_recent=keep_recent),
        history=history,
    )


def _turns(count: int) -> list:
    messages = []
    for index in range(count):
        messages.append(UserMessage(content=f"u{index}"))
        messages.append(AssistantMessage(content=f"a{index}"))
    return messages


def test_compact_replaces_older_turns_with_summary() -> None:
    agent = _agent(_turns(3))

    result = agent.compact()

    assert result.compacted
    assert result.summarized_turns == 1
    assert result.kept_turns == 2
    assert result.summary == "压缩后的摘要"
    assert result.after.tokens > 0

    assert isinstance(agent.history[1], SummaryMessage)
    assert agent.history[1].content.endswith("压缩后的摘要")
    assert [message.content for message in agent.history[2:]] == [
        "u1",
        "a1",
        "u2",
        "a2",
    ]


def test_compact_is_noop_with_few_turns() -> None:
    agent = _agent(_turns(2))

    result = agent.compact()

    assert not result.compacted
    assert result.summarized_turns == 0
    assert result.kept_turns == 2
    assert not isinstance(agent.history[1], SummaryMessage)


def test_compact_does_not_split_tool_calls_from_results() -> None:
    history = [
        UserMessage(content="u0"),
        AssistantMessage(content="a0"),
        UserMessage(content="u1"),
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(id="call_1", tool_name="echo", params={"text": "hi"})
            ],
        ),
        ToolResponse(content="hi", tool_call_id="call_1"),
        AssistantMessage(content="done"),
        UserMessage(content="u2"),
        AssistantMessage(content="a2"),
    ]
    agent = _agent(history)

    agent.compact()

    # 保留最近两轮时，工具调用与结果都应完整留在 recent 部分。
    assert [message.type for message in agent.history[2:]] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "user",
        "assistant",
    ]


def test_compact_raises_when_model_returns_empty_summary() -> None:
    agent = Agent(
        model=SummaryModel(summary=""),
        tools=default_registry(),
        config=AgentConfig(system_prompt="sys", compact_keep_recent=1),
        history=_turns(2),
    )

    with pytest.raises(MiniAgentError):
        agent.compact()

    # 失败时历史保持原样。
    assert not isinstance(agent.history[1], SummaryMessage)


def test_compact_instruction_contains_older_messages_only() -> None:
    model = SummaryModel()
    agent = Agent(
        model=model,
        tools=default_registry(),
        config=AgentConfig(system_prompt="sys", compact_keep_recent=1),
        history=_turns(2),
    )

    agent.compact()

    transcript = "".join(message.content for message in model.prompts[0])
    assert "u0" in transcript
    assert "u1" not in transcript


def test_compact_disables_tools_during_summary() -> None:
    model = ToolAwareModel()
    agent = Agent(
        model=model,
        tools=default_registry(),
        config=AgentConfig(system_prompt="sys", compact_keep_recent=1),
        history=_turns(2),
    )

    agent.compact()

    assert model.tools_during_summary is False
    assert model.tool_states == [False, True]
    assert model.tools_enabled is True
