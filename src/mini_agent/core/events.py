"""Agent 运行时事件：流式接口层的统一输出格式（与框架无关）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .messages import AssistantMessage
from .tokens import ContextUsage


@dataclass(kw_only=True)
class RunEvent:
    """所有运行时事件的基类，``type`` 用于区分具体类型。"""

    type: str = field(init=False, default="event")

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type}


@dataclass(kw_only=True)
class TextDelta(RunEvent):
    """模型输出的增量文本，拼接后即完整回复。"""

    type: str = field(init=False, default="text")
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "text": self.text}


@dataclass(kw_only=True)
class ReasoningDelta(RunEvent):
    """模型输出的增量思考过程，不写入最终回复。"""

    type: str = field(init=False, default="reasoning")
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "text": self.text}


@dataclass(kw_only=True)
class ToolCallStarted(RunEvent):
    """开始执行一次工具调用。"""

    type: str = field(init=False, default="tool_call")
    id: str
    tool_name: str
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "id": self.id,
            "tool_name": self.tool_name,
            "params": self.params,
        }


@dataclass(kw_only=True)
class ToolCallFinished(RunEvent):
    """工具执行结束，``content`` 是回传给模型的结果。"""

    type: str = field(init=False, default="tool_result")
    id: str
    content: str

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "id": self.id, "content": self.content}


@dataclass(kw_only=True)
class TaskSubmitted(RunEvent):
    """已把一次调用提交为后台任务（立即返回 ack，任务完成后另起通知回合）。"""

    type: str = field(init=False, default="task_submitted")
    task_id: str
    tool_call_id: str
    tool_name: str = ""
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "task_id": self.task_id,
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "params": self.params,
        }


@dataclass(kw_only=True)
class TaskSuspended(RunEvent):
    """一次挂起型工具调用：本回合就此挂起，任务完成后用同一 tool_call_id 续跑。"""

    type: str = field(init=False, default="task_suspended")
    task_id: str
    tool_call_id: str
    tool_name: str = ""
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "task_id": self.task_id,
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "params": self.params,
        }


@dataclass(kw_only=True)
class RunFinished(RunEvent):
    """一轮对话结束，携带最终 assistant 消息与当前上下文用量。"""

    type: str = field(init=False, default="done")
    message: AssistantMessage
    usage: ContextUsage | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"type": self.type, "message": self.message.to_dict()}
        if self.usage is not None:
            data["usage"] = self.usage.to_dict()
        return data
