"""工具协议与注册表。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Protocol

if TYPE_CHECKING:
    from ..core.cancel import CancelToken


@dataclass(kw_only=True)
class Tool:
    # 是否配合 ``CancelToken`` 做即时中断（见 :class:`CancellableTool`）。
    # 用显式标记而非 isinstance 协议判定：Tool 都带 ``__call__``，结构化协议会误判。
    cancellable: ClassVar[bool] = False
    # 后台任务工具的统一模式：None=普通工具；"notify"=提交即回执，任务完成后
    # 另起通知回合把结果交回模型（不挂起当前回合）；"resume"=挂起型，完成任务
    # 后用同一 tool_call_id 的 ToolResponse 续跑。新工具只需声明这一个 ClassVar。
    task_mode: ClassVar[str | None] = None
    # 兼容旧写法（与 task_mode 等价）：deferred 即 task_mode == "resume"，
    # schedules_task 即 task_mode == "notify"。新代码请用 task_mode。
    deferred: ClassVar[bool] = False
    schedules_task: ClassVar[bool] = False

    name: str
    description: str
    parameters: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )

    def __call__(self, params: dict[str, Any]) -> str:
        raise NotImplementedError

    def submitted_ack(self, task_id: str) -> str:
        """``schedules_task`` 工具提交成功后的回执文本（可覆写）。"""
        return f"已提交后台任务 {task_id}。"

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class CancellableTool(Protocol):
    """可选协议：工具愿意配合 ``CancelToken`` 做即时中断时实现它。

    实现类需把类属性 ``cancellable`` 置为 ``True`` 并使用带 ``cancel`` 的
    ``__call__`` 签名；``Agent`` 会据此优先以关键字参数 ``cancel`` 调用它，工具
    可把阻塞中的 I/O（子进程、网络请求等）登记到令牌上，在用户中断时立即解除阻塞。
    """

    def __call__(
        self, params: dict[str, Any], *, cancel: CancelToken | None = None
    ) -> str: ...


class ToolRegistry:
    """显式持有的工具集合，避免模块级全局状态。"""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if not tool.name:
            raise ValueError("tool.name 不能为空")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self._tools.values()]

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __iter__(self) -> Iterator[Tool]:
        return iter(self._tools.values())

    def __len__(self) -> int:
        return len(self._tools)
