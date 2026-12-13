"""Agent 主循环：与具体 UI 无关，可被 CLI / Web / Desktop 复用。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from ..tools import ToolRegistry
from .config import AgentConfig
from .errors import MaxStepsExceeded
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
        self.max_step = config.max_step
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
        self._history.append(UserMessage(content=message))

        for _ in range(self.max_step):
            response = self.model(self._history)
            self._history.append(response)
            if not response.tool_calls:
                return response

            for request in response.tool_calls:
                self._history.append(self._execute(request))

        raise MaxStepsExceeded(f"超过最大步数 {self.max_step}，对话未收敛")

    def run_stream(self, message: str) -> Iterator[RunEvent]:
        """流式执行一轮对话，产出文本增量与工具调用事件。

        ``RunFinished`` 是最后一个事件，其 ``message`` 与 :meth:`run` 的返回值
        一致。模型未实现 ``stream`` 时退化为一次性调用，事件序列保持不变。
        """
        self._history.append(UserMessage(content=message))

        for _ in range(self.max_step):
            response: AssistantMessage | None = None
            if isinstance(self.model, StreamingChatModel):
                for chunk in self.model.stream(self._history):
                    if isinstance(chunk, TextChunk):
                        if chunk.text:
                            yield TextDelta(text=chunk.text)
                    elif isinstance(chunk, ReasoningChunk):
                        if chunk.text:
                            yield ReasoningDelta(text=chunk.text)
                    elif isinstance(chunk, MessageDone):
                        response = chunk.message
            else:
                # 非流式模型退化：整段文本作为一个增量事件。
                response = self.model(self._history)
                if response.content:
                    yield TextDelta(text=response.content)

            if response is None:
                raise RuntimeError("模型流在结束时没有给出完整消息")

            self._history.append(response)
            if not response.tool_calls:
                yield RunFinished(message=response)
                return

            for request in response.tool_calls:
                yield ToolCallStarted(
                    id=request.id,
                    tool_name=request.tool_name,
                    params=request.params,
                )
                result = self._execute(request)
                self._history.append(result)
                yield ToolCallFinished(id=request.id, content=result.content)

        raise MaxStepsExceeded(f"超过最大步数 {self.max_step}，对话未收敛")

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
