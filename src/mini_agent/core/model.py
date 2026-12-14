"""模型端口：Agent 依赖的最小接口，以及流式输出的事件类型。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from .messages import AssistantMessage, Context


@dataclass(kw_only=True)
class ModelInfo:
    """从 provider ``/models`` 元数据解析出的模型能力（不可得的字段留空）。

    DeepSeek 的 ``/models`` 会给出 ``context_window``、``max_output_tokens``、
    ``input_modalities`` 与 ``effort.supported_levels`` / ``default_level`` 等
    机器可读的能力声明（如 DeepSeek-V4.1-Flash-1214）。
    """

    context_window: int | None = None
    max_output_tokens: int | None = None
    input_modalities: tuple[str, ...] = field(default_factory=tuple)
    output_modalities: tuple[str, ...] = field(default_factory=tuple)
    effort_levels: tuple[str, ...] = field(default_factory=tuple)
    default_effort: str | None = None


class ChatModel(Protocol):
    """Agent 依赖的最小模型接口，便于测试和替换实现。"""

    def __call__(self, messages: Sequence[Context]) -> AssistantMessage: ...


@dataclass(kw_only=True)
class TextChunk:
    """模型流中的增量文本。"""

    text: str


@dataclass(kw_only=True)
class ReasoningChunk:
    """模型流中的增量思考过程；部分 OpenAI 兼容 provider 会返回。"""

    text: str


@dataclass(kw_only=True)
class MessageDone:
    """模型流结束，携带完整消息。"""

    message: AssistantMessage


ModelEvent = TextChunk | ReasoningChunk | MessageDone


@runtime_checkable
class StreamingChatModel(Protocol):
    """在一次性调用之外额外提供流式接口；Agent 会在流式模式下优先使用。"""

    def stream(self, messages: Sequence[Context]) -> Iterator[ModelEvent]: ...


@runtime_checkable
class ReasoningEffortModel(Protocol):
    """可选接口：运行期调整思考强度。

    不实现该接口的模型仍可正常使用，``Agent`` 只会记录设置值而不下传。
    """

    def set_reasoning_effort(self, effort: str | None) -> None: ...


@runtime_checkable
class ToolControlModel(Protocol):
    """可选接口：临时关闭工具（如上下文压缩时只想要纯文本摘要）。"""

    def set_tools_enabled(self, enabled: bool) -> None: ...
