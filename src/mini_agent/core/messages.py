"""与 UI、模型实现无关的对话消息结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ContextType = Literal["system", "user", "assistant", "tool", "summary"]


@dataclass(kw_only=True)
class Context:
    """对话上下文中的一条消息。"""

    content: str = ""
    type: ContextType = field(init=False, default="user")

    def to_dict(self) -> dict[str, Any]:
        """转换为可直接 JSON 序列化的字典，供持久化使用。"""
        data: dict[str, Any] = {"type": self.type, "content": self.content}
        if isinstance(self, AssistantMessage):
            if self.tool_calls:
                data["tool_calls"] = [
                    {"id": tc.id, "tool_name": tc.tool_name, "params": tc.params}
                    for tc in self.tool_calls
                ]
            if self.reasoning_content:
                data["reasoning_content"] = self.reasoning_content
        if isinstance(self, ToolResponse):
            data["tool_call_id"] = self.tool_call_id
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Context:
        """从 :meth:`to_dict` 的结果恢复消息；未知类型抛 ``ValueError``。"""
        kind = data.get("type", "user")
        message_cls = _MESSAGE_TYPES.get(kind)
        if message_cls is None:
            raise ValueError(f"未知消息类型: {kind!r}")

        content = str(data.get("content", ""))
        if message_cls is AssistantMessage:
            tool_calls = [
                ToolRequest(
                    id=call["id"],
                    tool_name=call["tool_name"],
                    params=dict(call.get("params") or {}),
                )
                for call in data.get("tool_calls") or []
            ]
            return AssistantMessage(
                content=content,
                tool_calls=tool_calls,
                reasoning_content=str(data.get("reasoning_content", "")),
            )
        if message_cls is ToolResponse:
            return ToolResponse(
                content=content, tool_call_id=str(data.get("tool_call_id", ""))
            )
        return message_cls(content=content)


@dataclass(kw_only=True)
class SystemMessage(Context):
    type: ContextType = field(init=False, default="system")


@dataclass(kw_only=True)
class UserMessage(Context):
    type: ContextType = field(init=False, default="user")


@dataclass(kw_only=True)
class ToolRequest:
    """模型发起的一次工具调用。"""

    id: str
    tool_name: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(kw_only=True)
class AssistantMessage(Context):
    type: ContextType = field(init=False, default="assistant")
    tool_calls: list[ToolRequest] = field(default_factory=list)
    # DeepSeek 等 provider 在带工具调用时要求把该字段回传；空字符串表示没有。
    reasoning_content: str = field(default="")


@dataclass(kw_only=True)
class ToolResponse(Context):
    """工具执行结果，tool_call_id 用于和请求配对。"""

    type: ContextType = field(init=False, default="tool")
    tool_call_id: str


@dataclass(kw_only=True)
class SummaryMessage(Context):
    """压缩后的历史摘要，只用于继续对话，不在聊天界面里当作用户消息展示。"""

    type: ContextType = field(init=False, default="summary")


_MESSAGE_TYPES: dict[ContextType, type[Context]] = {
    "system": SystemMessage,
    "user": UserMessage,
    "assistant": AssistantMessage,
    "tool": ToolResponse,
    "summary": SummaryMessage,
}
