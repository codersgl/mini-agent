"""Shell 命令执行工具。"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .base import Tool, ToolRegistry
from .hooks import run_event
from .shellenv import filter_env

DEFAULT_TIMEOUT = 120.0
MAX_OUTPUT = 30_000


@dataclass(kw_only=True)
class BashTool(Tool):
    name: str = "bash"
    description: str = (
        "Run a shell command and return its combined stdout/stderr with the "
        "exit code. Commands run in the workspace root. Use for builds, "
        "tests, git, and other CLI tasks."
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
    root: Path = field(default_factory=Path.cwd)
    max_output: int = MAX_OUTPUT
    # ``shell_environment_policy``（见 config）。为空表示原样继承环境变量。
    env_policy: dict[str, Any] | None = None

    def __call__(self, params: dict[str, Any]) -> str:
        command = params.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError("缺少参数: command")

        timeout = params.get("timeout", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise TypeError("timeout 必须是数字")
        if timeout <= 0:
            raise ValueError("timeout 必须大于 0")

        # pre_bash 钩子：用户级配置的策略检查，非零退出即拒绝该命令。
        ok, reason = run_event(
            "pre_bash",
            {"event": "pre_bash", "command": command, "cwd": str(self.root)},
        )
        if not ok:
            raise PermissionError(f"命令被 pre_bash 钩子拒绝：{reason}")

        env = filter_env(os.environ, self.env_policy) if self.env_policy else None

        try:
            completed = subprocess.run(
                command,
                shell=True,
                check=False,
                cwd=self.root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f"命令超时（>{timeout:g}s）: {command}") from exc

        # post_bash 钩子：观察性质（审计/通知），不影响结果。
        run_event(
            "post_bash",
            {
                "event": "post_bash",
                "command": command,
                "cwd": str(self.root),
                "exit_code": completed.returncode,
            },
        )
        return self._format(command, completed)

    def _format(self, command: str, completed: subprocess.CompletedProcess[str]) -> str:
        chunks: list[str] = [f"$ {command}"]
        if completed.stdout:
            chunks.append(completed.stdout.rstrip("\n"))
        if completed.stderr:
            chunks.append("[stderr]\n" + completed.stderr.rstrip("\n"))
        if len(chunks) == 1:
            chunks.append("(无输出)")

        body = "\n".join(chunks)
        if len(body) > self.max_output:
            body = body[: self.max_output] + "\n...（输出已截断）"
        return f"{body}\n\n[exit code: {completed.returncode}]"


def register_shell(
    registry: ToolRegistry, env_policy: dict[str, Any] | None = None
) -> None:
    registry.register(BashTool(env_policy=env_policy))
