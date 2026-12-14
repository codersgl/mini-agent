"""后台 bash 工具：「提交即回执 + 完成通知」为主，另留一个挂起等待的变体。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar

from .base import Tool

# 后台任务的默认超时（秒）：比同步 bash 的 120s 宽松得多。
DEFAULT_TIMEOUT = 3600.0


@dataclass(kw_only=True)
class BackgroundBashTool(Tool):
    """提交长命令后立即返回 task_id（不挂起回合）；完成时另起通知回合。"""

    task_mode: ClassVar[str] = "notify"
    schedules_task: ClassVar[bool] = True
    name: str = "background_bash"
    description: str = (
        "Submit a long-running shell command as a background task and return a task "
        "id immediately. When the task finishes, its result is delivered back as a "
        "system notification and the conversation continues automatically. Use for "
        "long builds, tests, or batch file processing. Commands run in the workspace "
        "root. You can submit several tasks and keep working meanwhile."
    )
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "The shell command to execute",
                },
                "timeout": {
                    "type": "number",
                    "description": "Timeout in seconds",
                    "default": DEFAULT_TIMEOUT,
                },
            },
            "required": ["command"],
        }
    )

    def __call__(self, params: dict[str, Any]) -> str:
        raise RuntimeError(
            "background_bash 需由 Agent 的 task 调度端口处理（当前未启用）"
        )

    def submitted_ack(self, task_id: str) -> str:
        """提交成功后回给模型的 ToolResponse 文本。"""
        return (
            f"已提交后台任务 {task_id}。任务完成后会收到一条系统通知；"
            "在此之前可以继续做其它事情，也可以再提交更多后台任务。"
        )


@dataclass(kw_only=True)
class BackgroundBashWaitTool(BackgroundBashTool):
    """挂起型变体：提交后挂起本回合，完成后用同一 tool_call_id 的 ToolResponse 续跑。"""

    task_mode: ClassVar[str] = "resume"
    deferred: ClassVar[bool] = True
    schedules_task: ClassVar[bool] = False
    name: str = "background_bash_wait"
    description: str = (
        "Run a long-running shell command and wait for it: suspends the current turn "
        "until the task finishes, then the result is delivered as this tool's result "
        "and the conversation resumes. Use when you must have the result before "
        "doing anything else."
    )

    def __call__(self, params: dict[str, Any]) -> str:
        raise RuntimeError(
            "background_bash_wait 需由 Agent 的 DeferredTaskPort 调度（当前未启用）"
        )


def parse_background_request(params: dict[str, Any]) -> tuple[str, float]:
    """校验并解析 background_bash 的参数，返回 (command, timeout)。"""
    command = params.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("缺少参数: command")
    timeout = params.get("timeout", DEFAULT_TIMEOUT)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise TypeError("timeout 必须是数字")
    if timeout <= 0:
        raise ValueError("timeout 必须大于 0")
    return command, float(timeout)
