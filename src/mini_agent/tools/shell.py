"""Shell 命令执行工具。"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from .base import Tool, ToolRegistry
from .hooks import run_event
from .shellenv import filter_env

if TYPE_CHECKING:
    from ..core.cancel import CancelToken

DEFAULT_TIMEOUT = 120.0
MAX_OUTPUT = 30_000


def check_pre_bash(command: str, cwd: Path | str) -> None:
    """跑 pre_bash 钩子；被拒绝时抛 ``PermissionError``。

    与 ``BashTool`` 共用，保证后台任务等其它执行入口也走同一套钩子策略。
    """
    ok, reason = run_event(
        "pre_bash",
        {"event": "pre_bash", "command": command, "cwd": str(cwd)},
    )
    if not ok:
        raise PermissionError(f"命令被 pre_bash 钩子拒绝：{reason}")


def notify_post_bash(command: str, cwd: Path | str, exit_code: int) -> None:
    """跑 post_bash 钩子（观察性质，不影响结果）。"""
    run_event(
        "post_bash",
        {
            "event": "post_bash",
            "command": command,
            "cwd": str(cwd),
            "exit_code": exit_code,
        },
    )


def build_shell_env(env_policy: dict[str, Any] | None) -> dict[str, str] | None:
    """按 ``shell_environment_policy`` 生成子进程环境；未配置返回 None（原样继承）。"""
    return filter_env(os.environ, env_policy) if env_policy else None


@dataclass(kw_only=True)
class BashTool(Tool):
    cancellable: ClassVar[bool] = True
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

    def __call__(
        self, params: dict[str, Any], *, cancel: CancelToken | None = None
    ) -> str:
        command = params.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError("缺少参数: command")

        timeout = params.get("timeout", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise TypeError("timeout 必须是数字")
        if timeout <= 0:
            raise ValueError("timeout 必须大于 0")

        # pre_bash 钩子：用户级配置的策略检查，非零退出即拒绝该命令。
        check_pre_bash(command, self.root)

        env = build_shell_env(self.env_policy)

        # 用 Popen 而非 subprocess.run：用户中断时可从其它线程杀掉整个进程组，
        # 立刻解除 communicate() 的阻塞，而不是干等命令跑完。
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            start_new_session=(os.name == "posix"),
        )
        unregister = (
            cancel.register(lambda: terminate_process(proc))
            if cancel is not None
            else None
        )
        try:
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                terminate_process(proc)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.communicate(timeout=5)
                raise TimeoutError(f"命令超时（>{timeout:g}s）: {command}") from exc
        finally:
            if unregister is not None:
                unregister()

        if cancel is not None:
            cancel.raise_if_cancelled()

        completed = subprocess.CompletedProcess(
            args=command,
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
        )
        # post_bash 钩子：观察性质（审计/通知），不影响结果。
        notify_post_bash(command, self.root, completed.returncode)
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


def terminate_process(proc: subprocess.Popen[str]) -> None:
    """尽力杀掉子进程及其整个进程组（用于超时或用户中断）。"""
    if proc.poll() is not None:
        return
    if os.name == "posix":
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            return
        except (ProcessLookupError, PermissionError):
            pass
    with contextlib.suppress(ProcessLookupError, PermissionError):
        proc.kill()


def register_shell(
    registry: ToolRegistry,
    env_policy: dict[str, Any] | None = None,
    root: Path | None = None,
) -> None:
    kwargs: dict[str, Any] = {"env_policy": env_policy}
    if root is not None:
        kwargs["root"] = root
    registry.register(BashTool(**kwargs))
