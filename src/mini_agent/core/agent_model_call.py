"""Agent 的单次模型调用（从 agent_loop.py 拆出的职责分片）。

``call_model`` 负责非流式 / 流式分派，``_stream_model`` 把模型流增量转成
``RunEvent`` 并支持 ``cancel`` 即时中断。只依赖 :class:`AgentState` 的
``model`` / ``history`` 字段。
"""

from __future__ import annotations

from collections.abc import Callable, Generator

from .agent_state import AgentState
from .cancel import Cancelled, CancelToken
from .events import ReasoningDelta, RunEvent, TextDelta
from .messages import AssistantMessage
from .model import MessageDone, ReasoningChunk, StreamingChatModel, TextChunk
from .tokens import TokenUsage


def _noop() -> None:
    """空操作，用于把「未登记的中断回调」也当作可调用对象，省去判空分支。"""


def _chunk_to_event(chunk: object) -> RunEvent | None:
    """把模型流分片转成对应的运行时事件；空分片返回 None。"""
    if isinstance(chunk, TextChunk):
        return TextDelta(text=chunk.text) if chunk.text else None
    if isinstance(chunk, ReasoningChunk):
        return ReasoningDelta(text=chunk.text) if chunk.text else None
    return None


class AgentModelCall:
    """单次模型调用：流式 / 非流式 + 取消。"""

    def __init__(self, state: AgentState) -> None:
        self._state = state

    def call_model(
        self, *, streaming: bool, cancel: CancelToken | None = None
    ) -> Generator[RunEvent, None, tuple[AssistantMessage, TokenUsage | None]]:
        """调用模型；流式实现同时产出增量事件。

        返回值是「完整消息 + 该次调用由 provider 报告的真实用量」，
        用量缺失时为 None，由 :meth:`context_usage` 退回启发式估算。
        """
        if streaming and isinstance(self._state.model, StreamingChatModel):
            return (yield from self._stream_model(cancel))

        message = self._state.model(self._state.history)
        if message.content:
            # 非流式模型退化：整段文本作为一个增量事件。
            yield TextDelta(text=message.content)
        return message, getattr(self._state.model, "last_usage", None)

    def _stream_model(
        self, cancel: CancelToken | None
    ) -> Generator[RunEvent, None, tuple[AssistantMessage, TokenUsage | None]]:
        """把流式模型的增量转成运行时事件；支持经 ``cancel`` 即时中断。"""
        response: AssistantMessage | None = None
        # 中断时关闭底层 HTTP 流，让阻塞在读取上的迭代尽快抛错退出。
        unregister: Callable[[], None] = _noop
        abort = getattr(self._state.model, "abort", None)
        if cancel is not None and callable(abort):
            unregister = cancel.register(abort)
        try:
            for chunk in self._state.model.stream(self._state.history):
                if cancel is not None:
                    cancel.raise_if_cancelled()
                event = _chunk_to_event(chunk)
                if event is not None:
                    yield event
                if isinstance(chunk, MessageDone):
                    response = chunk.message
        except BaseException:
            # 因中断而关闭流导致的读取异常，统一转成 Cancelled。
            if cancel is not None and cancel.is_cancelled():
                raise Cancelled() from None
            raise
        finally:
            unregister()
        if cancel is not None:
            cancel.raise_if_cancelled()
        if response is None:
            raise RuntimeError("模型流在结束时没有给出完整消息")
        return response, getattr(self._state.model, "last_usage", None)
