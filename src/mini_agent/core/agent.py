"""Agent 主循环：与具体 UI 无关，可被 CLI / Web / Desktop 复用。"""

from __future__ import annotations

from collections.abc import Generator, Iterator, Sequence

from ..tools import ToolRegistry
from .config import AgentConfig
from .events import (
    ReasoningDelta,
    RunEvent,
    RunFinished,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
)
from .messages import (
    AssistantMessage,
    Context,
    SystemMessage,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
from .model import (
    ChatModel,
    MessageDone,
    ReasoningChunk,
    StreamingChatModel,
    TextChunk,
)

INTERRUPTED_TOOL_RESULT = "工具调用被中断，未产生结果。"


class Agent:
    def __init__(
        self,
        model: ChatModel,
        tools: ToolRegistry,
        config: AgentConfig,
        history: Sequence[Context] | None = None,
    ) -> None:
        self.model = model
        self.tools = tools
        self._system_prompt = SystemMessage(content=config.system_prompt)
        # 恢复历史时以当前配置的 system prompt 为准，丢弃旧的 system 消息。
        restored = [message for message in (history or []) if message.type != "system"]
        self._history: list[Context] = [self._system_prompt, *restored]

    @property
    def history(self) -> list[Context]:
        """返回上下文快照，供接口层序列化或展示。"""
        return list(self._history)

    def reset(self) -> None:
        self._history = [self._system_prompt]

    def run(self, message: str) -> AssistantMessage:
        """执行一轮对话，返回最终的 assistant 消息。

        循环到模型不再请求工具为止，不设步数上限；调用方通过中断
        （CLI 的 Ctrl+C、Web 的断开连接）随时终止。
        """
        for event in self._events(message, streaming=False):
            if isinstance(event, RunFinished):
                return event.message
        raise RuntimeError("运行结束时没有产出 RunFinished")

    def run_stream(self, message: str) -> Iterator[RunEvent]:
        """流式执行一轮对话，产出文本增量与工具调用事件。

        ``RunFinished`` 是最后一个事件，其 ``message`` 与 :meth:`run` 的返回值
        一致。模型未实现 ``stream`` 时退化为一次性调用，事件序列保持不变。
        """
        return self._events(message, streaming=True)

    def _events(self, message: str, *, streaming: bool) -> Iterator[RunEvent]:
        """主循环本体；``run`` 与 ``run_stream`` 共享同一套语义。"""
        self._history.append(UserMessage(content=message))

        while True:
            response = yield from self._call_model(streaming=streaming)
            self._history.append(response)
            if not response.tool_calls:
                yield RunFinished(message=response)
                return

            requests = response.tool_calls
            answered = 0
            try:
                for index, request in enumerate(requests):
                    yield ToolCallStarted(
                        id=request.id,
                        tool_name=request.tool_name,
                        params=request.params,
                    )
                    result = self._execute(request)
                    self._history.append(result)
                    answered = index + 1
                    yield ToolCallFinished(id=request.id, content=result.content)
            finally:
                # 被中断时补齐占位结果，保证 tool_calls 与 tool 消息成对，
                # 历史仍可被后续请求正常复用。
                for request in requests[answered:]:
                    self._history.append(
                        ToolResponse(
                            content=INTERRUPTED_TOOL_RESULT,
                            tool_call_id=request.id,
                        )
                    )

    def _call_model(
        self, *, streaming: bool
    ) -> Generator[RunEvent, None, AssistantMessage]:
        """调用模型；流式实现同时产出增量事件，返回值是完整消息。"""
        if streaming and isinstance(self.model, StreamingChatModel):
            response: AssistantMessage | None = None
            for chunk in self.model.stream(self._history):
                if isinstance(chunk, TextChunk):
                    if chunk.text:
                        yield TextDelta(text=chunk.text)
                elif isinstance(chunk, ReasoningChunk):
                    if chunk.text:
                        yield ReasoningDelta(text=chunk.text)
                elif isinstance(chunk, MessageDone):
                    response = chunk.message
            if response is None:
                raise RuntimeError("模型流在结束时没有给出完整消息")
            return response

        message = self.model(self._history)
        if message.content:
            # 非流式模型退化：整段文本作为一个增量事件。
            yield TextDelta(text=message.content)
        return message

    def _execute(self, request: ToolRequest) -> ToolResponse:
        tool = self.tools.get(request.tool_name)
        if tool is None:
            content = f"Unknown tool: {request.tool_name}"
        else:
            try:
                content = tool(request.params)
            except Exception as exc:  # noqa: BLE001 - 工具错误需要回传给模型
                content = f"Tool '{request.tool_name}' failed: {exc}"

        return ToolResponse(content=content, tool_call_id=request.id)
