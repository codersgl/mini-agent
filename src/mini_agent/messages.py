"""与 UI、模型实现无关的对话消息结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ContextType = Literal["system", "user", "assistant", "tool"]


@dataclass(kw_only=True)
class Context:
    """对话上下文中的一条消息。"""

    content: str = ""
    type: ContextType = field(init=False, default="user")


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


@dataclass(kw_only=True)
class ToolResponse(Context):
    """工具执行结果，tool_call_id 用于和请求配对。"""

    type: ContextType = field(init=False, default="tool")
    tool_call_id: str
