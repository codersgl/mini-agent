from types import SimpleNamespace

from openai import Omit

from mini_agent import (
    AssistantMessage,
    MessageDone,
    ModelConfig,
    OpenAICompatibleModel,
    ProviderConfig,
    ReasoningChunk,
    SummaryMessage,
    SystemMessage,
    TextChunk,
    UserMessage,
)
from mini_agent.providers.openai import _to_wire
from mini_agent.tools import default_registry


def _chunk(content=None, tool_calls=None, reasoning_content=None):
    delta = SimpleNamespace(
        content=content,
        tool_calls=tool_calls,
        reasoning_content=reasoning_content,
    )
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


def _tool_delta(index=0, id=None, name=None, arguments=None):
    return SimpleNamespace(
        index=index,
        id=id,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


class FakeCompletions:
    def __init__(self, chunks):
        self.chunks = chunks
        self.payloads: list[dict] = []

    def create(self, **kwargs):
        self.payloads.append(kwargs)
        return iter(self.chunks)


def _model(chunks, *, provider: str = "default") -> OpenAICompatibleModel:
    model = OpenAICompatibleModel(
        config=ModelConfig(
            model_name="fake",
            provider=ProviderConfig(name=provider, api_key="test"),
        ),
        tools=default_registry(),
    )
    model.client = SimpleNamespace(
        chat=SimpleNamespace(completions=FakeCompletions(chunks))
    )
    return model


def test_accumulates_text_and_tool_arguments() -> None:
    chunks = [
        _chunk(content="你"),
        _chunk(content="好"),
        _chunk(
            tool_calls=[_tool_delta(id="call_1", name="echo", arguments='{"text"')]
        ),
        _chunk(tool_calls=[_tool_delta(arguments=': "hi"}')]),
    ]
    events = list(_model(chunks).stream([]))

    text = "".join(e.text for e in events if isinstance(e, TextChunk))
    assert text == "你好"

    done = events[-1]
    assert isinstance(done, MessageDone)
    assert done.message.content == "你好"
    assert len(done.message.tool_calls) == 1
    assert done.message.tool_calls[0].id == "call_1"
    assert done.message.tool_calls[0].tool_name == "echo"
    assert done.message.tool_calls[0].params == {"text": "hi"}


def test_extracts_reasoning_content() -> None:
    chunks = [
        _chunk(reasoning_content="step 1"),
        _chunk(reasoning_content="step 2"),
        _chunk(content="answer"),
    ]
    events = list(_model(chunks).stream([]))

    reasoning = [e.text for e in events if isinstance(e, ReasoningChunk)]
    assert reasoning == ["step 1", "step 2"]
    assert [e.text for e in events if isinstance(e, TextChunk)] == ["answer"]

    done = events[-1]
    assert isinstance(done, MessageDone)
    assert done.message.reasoning_content == "step 1step 2"


def test_ignores_chunks_without_choices() -> None:
    chunks = [SimpleNamespace(choices=[]), _chunk(content="ok")]
    events = list(_model(chunks).stream([]))

    assert [e.text for e in events if isinstance(e, TextChunk)] == ["ok"]


def test_reasoning_effort_is_forwarded_when_set() -> None:
    model = _model([_chunk(content="ok")])
    model.set_reasoning_effort("high")

    list(model.stream([]))

    payload = model.client.chat.completions.payloads[-1]
    assert payload["reasoning_effort"] == "high"


def test_reasoning_effort_is_omitted_by_default() -> None:
    model = _model([_chunk(content="ok")])

    list(model.stream([]))

    payload = model.client.chat.completions.payloads[-1]
    assert "reasoning_effort" not in payload


def test_summary_message_is_merged_into_system_prompt() -> None:
    wire = _to_wire(
        [
            SystemMessage(content="sys"),
            SummaryMessage(content="summary"),
            UserMessage(content="hi"),
        ]
    )

    assert len(wire) == 2
    assert wire[0]["role"] == "system"
    assert "sys" in wire[0]["content"]
    assert "summary" in wire[0]["content"]
    assert wire[1] == {"role": "user", "content": "hi"}


def test_assistant_reasoning_content_is_sent_back() -> None:
    wire = _to_wire(
        [
            UserMessage(content="hi"),
            AssistantMessage(content="hello", reasoning_content="think"),
        ],
        include_reasoning=True,
    )

    assert wire[1]["reasoning_content"] == "think"


def test_assistant_reasoning_content_is_omitted_for_other_providers() -> None:
    wire = _to_wire(
        [
            UserMessage(content="hi"),
            AssistantMessage(content="hello", reasoning_content="think"),
        ]
    )

    assert "reasoning_content" not in wire[1]


def test_deepseek_effort_enables_thinking() -> None:
    model = _model([_chunk(content="ok")], provider="deepseek")
    model.set_reasoning_effort("high")

    list(model.stream([]))

    payload = model.client.chat.completions.payloads[-1]
    assert payload["reasoning_effort"] == "high"
    assert payload["extra_body"] == {"thinking": {"type": "enabled"}}


def test_deepseek_none_disables_thinking() -> None:
    model = _model([_chunk(content="ok")], provider="deepseek")
    model.set_reasoning_effort("none")

    list(model.stream([]))

    payload = model.client.chat.completions.payloads[-1]
    assert "reasoning_effort" not in payload
    assert payload["extra_body"] == {"thinking": {"type": "disabled"}}


def test_deepseek_payload_replays_reasoning_content() -> None:
    model = _model([_chunk(content="ok")], provider="deepseek")
    messages = [
        UserMessage(content="hi"),
        AssistantMessage(content="answer", reasoning_content="thought"),
    ]

    list(model.stream(messages))

    payload = model.client.chat.completions.payloads[-1]
    assert payload["messages"][1]["reasoning_content"] == "thought"


def test_tools_are_omitted_when_disabled() -> None:
    model = _model([_chunk(content="ok")])
    model.set_tools_enabled(False)

    list(model.stream([]))

    payload = model.client.chat.completions.payloads[-1]
    assert isinstance(payload["tools"], Omit)
    assert isinstance(payload["tool_choice"], Omit)
