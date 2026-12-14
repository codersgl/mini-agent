from types import SimpleNamespace

from openai import Omit

from mini_agent import (
    AssistantMessage,
    ImageAttachment,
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
        _chunk(tool_calls=[_tool_delta(id="call_1", name="echo", arguments='{"text"')]),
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


def test_user_message_with_images_becomes_multimodal_parts() -> None:
    wire = _to_wire(
        [
            UserMessage(
                content="看图",
                attachments=[
                    ImageAttachment(media_type="image/png", data="AAAA"),
                    ImageAttachment(media_type="image/jpeg", data="BBBB"),
                ],
            )
        ]
    )

    assert wire[0]["role"] == "user"
    parts = wire[0]["content"]
    assert parts[0] == {"type": "text", "text": "看图"}
    assert parts[1] == {
        "type": "image_url",
        "image_url": {"url": "data:image/png;base64,AAAA"},
    }
    assert parts[2]["image_url"]["url"] == "data:image/jpeg;base64,BBBB"


def test_image_only_user_message_has_no_text_part() -> None:
    wire = _to_wire(
        [UserMessage(attachments=[ImageAttachment(media_type="image/webp", data="Q")])]
    )

    parts = wire[0]["content"]
    assert len(parts) == 1
    assert parts[0]["type"] == "image_url"


def test_plain_user_message_stays_a_string() -> None:
    wire = _to_wire([UserMessage(content="hi")])

    assert wire[0] == {"role": "user", "content": "hi"}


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


def _usage(prompt: int, completion: int) -> SimpleNamespace:
    return SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
    )


def test_stream_requests_and_captures_usage() -> None:
    chunks = [_chunk(content="ok"), SimpleNamespace(choices=[], usage=_usage(200, 10))]
    model = _model(chunks)

    list(model.stream([]))

    payload = model.client.chat.completions.payloads[-1]
    assert payload["stream_options"] == {"include_usage": True}
    assert model.last_usage is not None
    assert (model.last_usage.prompt_tokens, model.last_usage.completion_tokens) == (
        200,
        10,
    )


def test_stream_without_usage_leaves_last_usage_none() -> None:
    model = _model([_chunk(content="ok")])

    list(model.stream([]))

    assert model.last_usage is None


def test_call_captures_usage() -> None:
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content="ok", tool_calls=None, reasoning_content=None
                )
            )
        ],
        usage=_usage(123, 45),
    )
    model = _model([])
    model.client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **kwargs: response)
        )
    )

    message = model([UserMessage(content="hi")])

    assert message.content == "ok"
    assert model.last_usage is not None
    assert model.last_usage.total_tokens == 168


def test_extract_context_window_variants() -> None:
    from mini_agent.providers.openai import _extract_context_window

    assert _extract_context_window({"context_window": 1048576}) == 1048576
    assert _extract_context_window(SimpleNamespace(context_window=8192)) == 8192

    class WithDump:
        def model_dump(self):
            return {"context_window": 200000}

    assert _extract_context_window(WithDump()) == 200000
    assert _extract_context_window(SimpleNamespace(id="x")) is None
    assert _extract_context_window({"context_window": 0}) is None
    assert _extract_context_window(None) is None


def test_fetch_context_window_via_retrieve() -> None:
    model = _model([])
    model.client = SimpleNamespace(
        models=SimpleNamespace(
            retrieve=lambda model_id, **kw: SimpleNamespace(context_window=1048576),
            list=lambda **kw: SimpleNamespace(data=[]),
        )
    )

    assert model.fetch_context_window() == 1048576


def test_fetch_context_window_falls_back_to_list() -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("retrieve unsupported")

    model = _model([])
    model.client = SimpleNamespace(
        models=SimpleNamespace(
            retrieve=boom,
            list=lambda **kw: SimpleNamespace(
                data=[
                    SimpleNamespace(id="other", context_window=1),
                    SimpleNamespace(id="fake", context_window=65536),
                ]
            ),
        )
    )

    assert model.fetch_context_window() == 65536


def test_fetch_context_window_returns_none_when_unavailable() -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("nope")

    model = _model([])
    model.client = SimpleNamespace(models=SimpleNamespace(retrieve=boom, list=boom))

    assert model.fetch_context_window() is None


def test_extract_model_info_reads_deepseek_flash_metadata() -> None:
    from mini_agent.providers.openai import _extract_model_info

    info = {
        "id": "deepseek-flash",
        "name": "DeepSeek-V4.1-Flash",
        "context_window": 1048576,
        "max_output_tokens": 393216,
        "input_modalities": ["text", "image"],
        "output_modalities": ["text"],
        "effort": {
            "supported_levels": ["low", "high", "max"],
            "default_level": "high",
        },
    }
    parsed = _extract_model_info(info)

    assert parsed is not None
    assert parsed.context_window == 1048576
    assert parsed.max_output_tokens == 393216
    assert parsed.input_modalities == ("text", "image")
    assert parsed.output_modalities == ("text",)
    assert parsed.effort_levels == ("low", "high", "max")
    assert parsed.default_effort == "high"
    assert _extract_model_info(None) is None


def test_fetch_model_info_returns_all_metadata() -> None:
    record = SimpleNamespace(
        id="fake",
        context_window=1048576,
        max_output_tokens=393216,
        input_modalities=["text", "image"],
        output_modalities=["text"],
        effort=SimpleNamespace(
            supported_levels=["low", "high", "max"], default_level="high"
        ),
    )
    model = _model([])
    model.client = SimpleNamespace(
        models=SimpleNamespace(
            retrieve=lambda model_id, **kw: record,
            list=lambda **kw: SimpleNamespace(data=[]),
        )
    )

    info = model.fetch_model_info()

    assert info is not None
    assert info.context_window == 1048576
    assert info.max_output_tokens == 393216
    assert info.input_modalities == ("text", "image")
    assert info.effort_levels == ("low", "high", "max")
    assert info.default_effort == "high"


def test_extract_model_info_tolerates_model_dump_error() -> None:
    from mini_agent.providers.openai import _extract_model_info

    class BadDump:
        def model_dump(self):
            raise RuntimeError("boom")

    parsed = _extract_model_info(BadDump())

    assert parsed is not None
    assert parsed.context_window is None
