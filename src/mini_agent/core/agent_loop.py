"""Agent 的主循环与模型调用（从 agent.py 拆出的 mixin）。

包含 ``run`` / ``run_stream`` 的回合入口、事件守卫（回合级事务）、主事件循环、
``resume`` / ``notify`` 续跑入口，以及单次模型调用（流式 / 非流式）。
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterator, Sequence

from .cancel import Cancelled, CancelToken
from .errors import MiniAgentError
from .events import ReasoningDelta, RunEvent, RunFinished, TextDelta
from .messages import (
    AssistantMessage,
    ImageAttachment,
    NotificationMessage,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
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


class AgentLoopMixin:
    """Agent 主循环：run / run_stream 入口、事件守卫、续跑与模型调用。"""

    def run(
        self,
        message: str,
        attachments: Sequence[ImageAttachment] | None = None,
        cancel: CancelToken | None = None,
    ) -> AssistantMessage:
        """执行一轮对话，返回最终的 assistant 消息。

        循环到模型不再请求工具为止，不设步数上限；调用方通过中断
        （CLI 的 Ctrl+C、Web 的断开连接）随时终止。``attachments`` 为随该条
        用户消息一起发送的图片（多模态输入）；``cancel`` 用于即时中断。
        """
        for event in self._events(
            message, streaming=False, attachments=attachments, cancel=cancel
        ):
            if isinstance(event, RunFinished):
                return event.message
        raise RuntimeError("运行结束时没有产出 RunFinished")

    def run_stream(
        self,
        message: str,
        attachments: Sequence[ImageAttachment] | None = None,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        """流式执行一轮对话，产出文本增量与工具调用事件。

        ``RunFinished`` 是最后一个事件，其 ``message`` 与 :meth:`run` 的返回值
        一致。模型未实现 ``stream`` 时退化为一次性调用，事件序列保持不变。
        传入 ``cancel`` 后，主循环会在事件边界检查并在取消时抛 :class:`Cancelled`。
        """
        return self._events(
            message, streaming=True, attachments=attachments, cancel=cancel
        )

    def _events(
        self,
        message: str,
        *,
        streaming: bool,
        attachments: Sequence[ImageAttachment] | None = None,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        """主循环本体；``run`` 与 ``run_stream`` 共享同一套语义。"""
        if self._unanswered_tool_requests():
            raise MiniAgentError(
                "该会话有尚未应答的工具调用（挂起的后台任务回合未结束），"
                "请等待续跑完成后再发送消息。"
            )
        before_len = len(self._history)
        snapshot = self._context_usage_snapshot
        self._history.append(
            UserMessage(content=message, attachments=list(attachments or []))
        )
        yield from self._guarded_events(
            self._event_loop(streaming=streaming, cancel=cancel), before_len, snapshot
        )

    def _guarded_events(
        self,
        events: Iterator[RunEvent],
        before_len: int,
        snapshot: tuple[int, int] | None,
    ) -> Iterator[RunEvent]:
        """回合级事务边界：普通异常时把本回合追加的历史与用量快照回滚。

        ``Cancelled`` 是 BaseException，不进 ``except Exception`` —— 中断后的
        占位结果语义（``_handle_tool_requests`` 的 finally 已补齐）保持不变。
        """
        try:
            yield from events
        except Exception:
            del self._history[before_len:]
            self._context_usage_snapshot = snapshot
            raise

    def _event_loop(
        self, *, streaming: bool, cancel: CancelToken | None = None
    ) -> Iterator[RunEvent]:
        """从「调用模型」开始的循环；模型不再请求工具时结束。"""
        while True:
            if cancel is not None:
                cancel.raise_if_cancelled()
            response, usage = yield from self._call_model(
                streaming=streaming, cancel=cancel
            )
            self._history.append(response)
            if usage is not None:
                # prompt + completion 约等于下一步请求要发送的完整上下文规模。
                self._context_usage_snapshot = (
                    usage.prompt_tokens + usage.completion_tokens,
                    len(self._history),
                )
            if not response.tool_calls:
                yield RunFinished(message=response, usage=self.context_usage())
                return

            suspended = yield from self._handle_tool_requests(
                response.tool_calls, cancel=cancel
            )
            if suspended:
                return

    def resume(
        self,
        tool_call_id: str,
        content: str,
        *,
        streaming: bool = True,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        """续跑挂起的回合：补上挂起调用的 ToolResponse，再继续主循环。

        ``content`` 是后台任务完成后要回传给模型的工具结果；与 ``run_stream``
        一样产出 RunEvent（若再遇到挂起型调用，会再次以 TaskSuspended 结束）。
        """
        before_len = len(self._history)
        snapshot = self._context_usage_snapshot
        self._history.append(ToolResponse(content=content, tool_call_id=tool_call_id))
        return self._guarded_events(
            self._resume_events(streaming=streaming, cancel=cancel),
            before_len,
            snapshot,
        )

    def notify(
        self,
        content: str,
        *,
        streaming: bool = True,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        """以一条系统通知起一个新回合：追加 ``NotificationMessage``（无 user 消息）。

        用于后台任务完成后把结果交回模型：由新回合的模型决定下一步，而不是
        要求原回合（早已结束）的 tool_call 配对。
        """
        if self._unanswered_tool_requests():
            # 与 run_stream 同一条约束：未应答的 tool_call 后面直接接
            # NotificationMessage 是非法消息序列，provider 会 400。
            raise MiniAgentError(
                "该会话有尚未应答的工具调用（挂起的后台任务回合未结束），"
                "请等待续跑完成后再发送消息。"
            )
        before_len = len(self._history)
        snapshot = self._context_usage_snapshot
        self._history.append(NotificationMessage(content=content))
        return self._guarded_events(
            self._event_loop(streaming=streaming, cancel=cancel), before_len, snapshot
        )

    def _resume_events(
        self, *, streaming: bool, cancel: CancelToken | None = None
    ) -> Iterator[RunEvent]:
        while True:
            remaining = self._unanswered_tool_requests()
            if not remaining:
                break
            suspended = yield from self._handle_tool_requests(remaining, cancel=cancel)
            if suspended:
                return
        yield from self._event_loop(streaming=streaming, cancel=cancel)

    def has_unanswered_tool_requests(self) -> bool:
        """历史里是否有尚未应答的 tool_call（挂起型回合还没被 resume）。

        挂起期间（如 ``background_bash_wait``）该会话的新回合会被拒绝：若在
        未应答的 assistant tool_call 之后直接追加 ``UserMessage``，消息序列会变成
        `assistant(tool_calls) → user`，OpenAI 兼容接口会以 400 拒绝整个请求。
        """
        return bool(self._unanswered_tool_requests())

    def _unanswered_tool_requests(self) -> list[ToolRequest]:
        """最近一条带 tool_calls 的 assistant 消息里尚未被应答的调用。"""
        for index in range(len(self._history) - 1, -1, -1):
            message = self._history[index]
            if isinstance(message, AssistantMessage) and message.tool_calls:
                answered = {
                    item.tool_call_id
                    for item in self._history[index + 1 :]
                    if isinstance(item, ToolResponse)
                }
                return [tc for tc in message.tool_calls if tc.id not in answered]
        return []

    def _call_model(
        self, *, streaming: bool, cancel: CancelToken | None = None
    ) -> Generator[RunEvent, None, tuple[AssistantMessage, TokenUsage | None]]:
        """调用模型；流式实现同时产出增量事件。

        返回值是「完整消息 + 该次调用由 provider 报告的真实用量」，
        用量缺失时为 None，由 :meth:`context_usage` 退回启发式估算。
        """
        if streaming and isinstance(self.model, StreamingChatModel):
            return (yield from self._stream_model(cancel))

        message = self.model(self._history)
        if message.content:
            # 非流式模型退化：整段文本作为一个增量事件。
            yield TextDelta(text=message.content)
        return message, getattr(self.model, "last_usage", None)

    def _stream_model(
        self, cancel: CancelToken | None
    ) -> Generator[RunEvent, None, tuple[AssistantMessage, TokenUsage | None]]:
        """把流式模型的增量转成运行时事件；支持经 ``cancel`` 即时中断。"""
        response: AssistantMessage | None = None
        # 中断时关闭底层 HTTP 流，让阻塞在读取上的迭代尽快抛错退出。
        unregister: Callable[[], None] = _noop
        abort = getattr(self.model, "abort", None)
        if cancel is not None and callable(abort):
            unregister = cancel.register(abort)
        try:
            for chunk in self.model.stream(self._history):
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
        return response, getattr(self.model, "last_usage", None)
