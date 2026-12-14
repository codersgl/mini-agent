from __future__ import annotations

from typing import Any

from .base import Tool, ToolRegistry
from .builtin import EchoTool
from .files import (
    EditFileTool,
    ListDirTool,
    ReadFileTool,
    WriteFileTool,
    register_files,
)
from .search import GlobTool, GrepTool, register_search
from .shell import BashTool, register_shell

__all__ = [
    "BashTool",
    "EchoTool",
    "EditFileTool",
    "GlobTool",
    "GrepTool",
    "ListDirTool",
    "ReadFileTool",
    "Tool",
    "ToolRegistry",
    "WriteFileTool",
    "default_registry",
]


def default_registry(env_policy: dict[str, Any] | None = None) -> ToolRegistry:
    """每次调用返回独立的注册表，避免跨会话共享可变状态。

    ``env_policy`` 为 bash 子进程环境策略（``shell_environment_policy``），透传给
    ``BashTool``；为 ``None`` 时原样继承环境变量。
    """
    registry = ToolRegistry()
    registry.register(EchoTool())
    register_files(registry)
    register_search(registry)
    register_shell(registry, env_policy=env_policy)
    return registry
