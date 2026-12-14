import pytest

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    MiniAgentError,
    ToolRequest,
    UserMessage,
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


def _agent_with_history(model, history):
    return Agent(
        model=model,
        tools=default_registry(),
        config=AgentConfig(system_prompt="test"),
        history=history,
    )


def test_suggest_title_uses_first_user_message_and_cleans_output() -> None:
    model = FakeModel(AssistantMessage(content="  “项目结构概览。” "))
    agent = _agent_with_history(model, [UserMessage(content="看看项目结构")])

    title = agent.suggest_title()

    assert title == "项目结构概览"
    # 标题生成不改变会话历史。
    assert [message.type for message in agent.history] == ["system", "user"]
    # 只发一次模型调用，且提示里带上了首条用户消息。
    assert len(model.calls) == 1
    assert "看看项目结构" in model.calls[0][-1].content


def test_suggest_title_truncates_to_max_chars() -> None:
    model = FakeModel(AssistantMessage(content="一二三四五六七八九十甲乙丙"))
    agent = _agent_with_history(model, [UserMessage(content="聊点别的")])

    title = agent.suggest_title(max_chars=5)

    assert title == "一二三四五"


def test_suggest_title_without_user_message_raises() -> None:
    agent = _agent_with_history(FakeModel(), [])

    with pytest.raises(MiniAgentError):
        agent.suggest_title()


def test_suggest_title_empty_model_output_raises() -> None:
    model = FakeModel(AssistantMessage(content="   "))
    agent = _agent_with_history(model, [UserMessage(content="hi")])

    with pytest.raises(MiniAgentError):
        agent.suggest_title()


def test_suggest_title_truncates_long_first_message() -> None:
    long_message = "开始" + "字" * 5000
    model = FakeModel(AssistantMessage(content="标题"))
    agent = _agent_with_history(model, [UserMessage(content=long_message)])

    agent.suggest_title()

    sent = model.calls[0][-1].content
    # 超长首消息应被截断后再进入提示词，不会整段塞进去。
    assert "…" in sent
    assert len(sent) < len(long_message)


def test_suggest_title_uses_config_max_chars_by_default() -> None:
    model = FakeModel(AssistantMessage(content="一二三四五六七八九十甲乙丙"))
    agent = Agent(
        model=model,
        tools=default_registry(),
        config=AgentConfig(system_prompt="test", title_max_chars=5),
        history=[UserMessage(content="聊点别的")],
    )

    assert agent.suggest_title() == "一二三四五"


class _UsageModel:
    """一次性调用，报告固定的 provider 用量。"""

    def __init__(self, response, usage):
        self.response = response
        self.usage = usage
        self.last_usage = None

    def __call__(self, messages):
        self.last_usage = self.usage
        return self.response


def test_context_usage_prefers_provider_reported_tokens() -> None:
    from mini_agent import TokenUsage

    usage = TokenUsage(prompt_tokens=5000, completion_tokens=120, total_tokens=5120)
    agent = Agent(
        model=_UsageModel(AssistantMessage(content="ok"), usage),
        tools=default_registry(),
        config=AgentConfig(system_prompt="test", context_window=100000),
    )

    agent.run("hello")

    # prompt + completion 反映下一轮请求的完整规模，而不是字符估算。
    assert agent.context_usage().tokens == 5120


def test_context_usage_snapshot_is_a_single_tuple() -> None:
    """真实用量与历史长度存成一个 tuple，一次读，避免两个字段的撕裂读。"""
    from mini_agent import TokenUsage

    usage = TokenUsage(prompt_tokens=5000, completion_tokens=120, total_tokens=5120)
    agent = Agent(
        model=_UsageModel(AssistantMessage(content="ok"), usage),
        tools=default_registry(),
        config=AgentConfig(system_prompt="test", context_window=100000),
    )
    agent.run("hello")
    assert agent._context_usage_snapshot == (5120, len(agent.history))


def test_context_usage_falls_back_after_history_changes() -> None:
    from mini_agent import TokenUsage

    usage = TokenUsage(prompt_tokens=5000, completion_tokens=120, total_tokens=5120)
    agent = Agent(
        model=_UsageModel(AssistantMessage(content="ok"), usage),
        tools=default_registry(),
        config=AgentConfig(system_prompt="test", context_window=100000),
    )
    agent.run("hello")
    assert agent.context_usage().tokens == 5120

    # 重置后真实用量应失效，回退到估算，且不再等于旧的 5120。
    agent.reset()
    assert agent.context_usage().tokens != 5120


def test_heuristic_fallback_counts_tool_schema_overhead() -> None:
    from mini_agent.tools import ToolRegistry

    def build(tools):
        return Agent(
            model=_UsageModel(AssistantMessage(content="ok"), None),
            tools=tools,
            config=AgentConfig(system_prompt="test", context_window=100000),
        )

    with_tools = build(default_registry())
    with_tools.run("hello")
    without_tools = build(ToolRegistry())
    without_tools.run("hello")

    # 每次请求都会携带工具 schema，估算应把它计入，明显高于无工具时。
    assert with_tools.context_usage().tokens > without_tools.context_usage().tokens


def test_parallel_tool_calls_run_concurrently() -> None:
    """同一 assistant 消息的多个普通 tool call 应并发执行（新模型的并行工具调用）。"""
    import threading

    from mini_agent.tools import ToolRegistry

    barrier = threading.Barrier(2, timeout=2)

    class BarrierTool:
        name = "barrier"
        description = "wait at barrier"

        def __init__(self):
            self.parameters = {"type": "object", "properties": {}}

        def __call__(self, params):
            barrier.wait()
            return params.get("text", "")

    registry = ToolRegistry()
    registry.register(BarrierTool())
    requests = [
        ToolRequest(id="c1", tool_name="barrier", params={"text": "a"}),
        ToolRequest(id="c2", tool_name="barrier", params={"text": "b"}),
    ]
    model = FakeModel(
        AssistantMessage(content="", tool_calls=requests),
        AssistantMessage(content="done"),
    )
    agent = Agent(model=model, tools=registry, config=AgentConfig(system_prompt="test"))

    response = agent.run("go")

    assert response.content == "done"
    tool_messages = [m for m in agent.history if m.type == "tool"]
    assert [m.tool_call_id for m in tool_messages] == ["c1", "c2"]
    assert [m.content for m in tool_messages] == ["a", "b"]


def test_parallel_tool_calls_honor_cancel_token() -> None:
    from mini_agent import Cancelled, CancelToken

    requests = [
        ToolRequest(id="c1", tool_name="echo", params={"text": "a"}),
        ToolRequest(id="c2", tool_name="echo", params={"text": "b"}),
    ]
    agent = _agent(FakeModel())
    token = CancelToken()
    token.cancel()

    with pytest.raises(Cancelled):
        list(
            agent._tool_execution.handle_tool_requests_parallel(requests, cancel=token)
        )

    # 被中断时也要给所有调用补上占位结果，历史保持可继续使用。
    tool_messages = [m for m in agent.history if m.type == "tool"]
    assert [m.tool_call_id for m in tool_messages] == ["c1", "c2"]


def test_exception_during_turn_rolls_back_history() -> None:
    """回合级事务：普通异常时把本回合追加的历史回滚，不留下残缺的半回合。"""

    class _BoomModel:
        def __call__(self, messages):
            raise RuntimeError("boom")

    agent = Agent(
        model=_BoomModel(),
        tools=default_registry(),
        config=AgentConfig(system_prompt="test", context_window=1000),
    )
    before = list(agent.history)

    with pytest.raises(RuntimeError):
        agent.run("hello")

    assert agent.history == before


def test_exception_in_resume_rolls_back_history() -> None:
    """resume / notify 的回合级事务边界同样生效。"""

    class _BoomModel:
        def __call__(self, messages):
            raise RuntimeError("boom")

    agent = Agent(
        model=_BoomModel(),
        tools=default_registry(),
        config=AgentConfig(system_prompt="test", context_window=1000),
    )
    before = list(agent.history)

    with pytest.raises(RuntimeError):
        list(agent.notify("系统通知"))

    assert agent.history == before
