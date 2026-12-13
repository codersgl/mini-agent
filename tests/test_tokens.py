from mini_agent import (
    AssistantMessage,
    ContextUsage,
    SummaryMessage,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
from mini_agent.core.tokens import estimate_context_tokens, estimate_tokens


def test_estimate_tokens_handles_empty_and_cjk() -> None:
    assert estimate_tokens(None) == 0
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("你好") == 2
    assert estimate_tokens("hello 世界") == 4


def test_context_usage_percent_and_remaining() -> None:
    usage = ContextUsage(tokens=250, limit=1000)

    assert usage.percent == 25.0
    assert usage.remaining == 750
    assert usage.to_dict() == {"tokens": 250, "limit": 1000, "percent": 25.0}


def test_context_usage_clamps_overflow() -> None:
    usage = ContextUsage(tokens=1500, limit=1000)

    assert usage.percent == 100.0
    assert usage.remaining == 0


def test_context_usage_handles_zero_limit() -> None:
    usage = ContextUsage(tokens=5, limit=0)

    assert usage.percent == 0.0
    assert usage.remaining == 0


def test_context_tokens_include_tool_metadata() -> None:
    messages = [
        UserMessage(content="hello"),
        AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(id="call_1", tool_name="echo", params={"text": "hi"})
            ],
        ),
        ToolResponse(content="hi", tool_call_id="call_1"),
        SummaryMessage(content="summary"),
    ]

    total = estimate_context_tokens(messages)

    assert estimate_context_tokens([]) == 0
    assert total > estimate_context_tokens(messages[:2])
    assert total > 0
