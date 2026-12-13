from types import SimpleNamespace

from mini_agent import (
    MessageDone,
    ModelConfig,
    OpenAICompatibleModel,
    ProviderConfig,
    ReasoningChunk,
    TextChunk,
)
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

    def create(self, **kwargs):
        return iter(self.chunks)


def _model(chunks) -> OpenAICompatibleModel:
    model = OpenAICompatibleModel(
        config=ModelConfig(
            model_name="fake",
            provider=ProviderConfig(api_key="test"),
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


def test_ignores_chunks_without_choices() -> None:
    chunks = [SimpleNamespace(choices=[]), _chunk(content="ok")]
    events = list(_model(chunks).stream([]))

    assert [e.text for e in events if isinstance(e, TextChunk)] == ["ok"]
