"""模型端口：Agent 依赖的最小接口，以及流式输出的事件类型。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .messages import AssistantMessage, Context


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
