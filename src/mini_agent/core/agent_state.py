"""Agent 的共享状态与端口。

六个职责分片不再持有整个 ``Agent`` 的 ``AgentHost`` 协议（8 个 ``Any`` 属性），
而是显式拿到这份 :class:`AgentState`：字段都有真实类型，历史写入统一走
:meth:`AgentState.append_message` / :meth:`AgentState.truncate_history`。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from .config import AgentConfig
from .messages import Context, SystemMessage
from .model import ChatModel


class DeferredTaskPort(Protocol):
    """挂起型工具调用的调度端口（由接口层实现，core 不做 I/O）。

    ``schedule`` 负责把一次挂起调用登记成后台任务并返回 ``task_id``；
    Agent 会把这个 id 放进 :class:`TaskSuspended` 事件，并把该调的
    ``tool_call_id`` 留给之后的 ``resume`` 去配对 ``ToolResponse``。
    """

    def schedule(
        self, *, tool_call_id: str, tool_name: str, params: dict[str, Any]
    ) -> str: ...


class ToolLike(Protocol):
    """Agent 执行一次工具调用所需的最小形状（core 对工具的唯一依赖）。"""

    name: str

    def __call__(self, params: dict[str, Any]) -> str: ...

    def submitted_ack(self, task_id: str) -> str: ...


class ToolCatalog(Protocol):
    """Agent 需要的最小工具目录端口。

    core 只依赖这个结构化端口，不再 import ``tools.ToolRegistry`` 实现层；
    ``tools.base.ToolRegistry`` 天然满足它（结构类型）。
    """

    def get(self, name: str) -> ToolLike | None: ...

    def schemas(self) -> list[dict[str, Any]]: ...


@dataclass(kw_only=True)
class AgentState:
    """六个职责分片共享的 Agent 状态（唯一可变对象）。"""

    model: ChatModel
    tools: ToolCatalog
    config: AgentConfig
    system_prompt: SystemMessage
    history: list[Context]
    context_usage_snapshot: tuple[int, int] | None = None
    tool_schema_tokens_cache: int | None = None
    deferred_port: DeferredTaskPort | None = None

    def append_message(self, message: Context) -> None:
        """向历史追加一条消息（分片写历史的统一入口）。"""
        self.history.append(message)

    def truncate_history(self, length: int) -> None:
        """把历史截回 ``length`` 条（回合级回滚用）。"""
        del self.history[length:]

    def replace_history(self, messages: list[Context]) -> None:
        """整体替换历史（压缩 / 重置用）。"""
        self.history = messages
