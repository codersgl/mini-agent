"""Agent 主循环：与具体 UI 无关，可被 CLI / Web / Desktop 复用。"""

from __future__ import annotations

from collections.abc import Sequence

from .config import AgentConfig
from .errors import MaxStepsExceeded
from .messages import (
    AssistantMessage,
    Context,
    SystemMessage,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
from .model import ChatModel
from .tools import ToolRegistry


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
