from __future__ import annotations

from pathlib import Path
from typing import Any

from .background import BackgroundBashTool, BackgroundBashWaitTool
from .base import CancellableTool, Tool, ToolRegistry
from .builtin import EchoTool
from .design_metrics import DesignMetricsTool, register_design_metrics
from .files import (
    EditFileTool,
    ListDirTool,
    ReadFileTool,
    WriteFileTool,
    register_files,
)
from .search import GlobTool, GrepTool, register_search
from .shell import BashTool, register_shell
from .websearch import (
    DeepSeekWebClient,
    FetchUrlTool,
    WebSearchTool,
    register_web,
)

__all__ = [
    "BackgroundBashTool",
    "BackgroundBashWaitTool",
    "BashTool",
    "CancellableTool",
    "DeepSeekWebClient",
    "DesignMetricsTool",
    "EchoTool",
    "EditFileTool",
    "FetchUrlTool",
    "GlobTool",
    "GrepTool",
    "ListDirTool",
    "ReadFileTool",
    "Tool",
    "ToolRegistry",
    "WebSearchTool",
    "WriteFileTool",
    "default_registry",
    "register_web",
]


def default_registry(
    env_policy: dict[str, Any] | None = None, root: Path | None = None
) -> ToolRegistry:
    """每次调用返回独立的注册表，避免跨会话共享可变状态。

    ``root`` 为文件类工具与 ``bash`` 的工作目录（工作区根目录）；省略时退回
    ``Path.cwd()``（工具自身的默认值）。``env_policy`` 为 bash 子进程环境策略
    （``shell_environment_policy``），透传给 ``BashTool``；为 ``None`` 时原样继承
    环境变量。
    """
    registry = ToolRegistry()
    registry.register(EchoTool())
    registry.register(BackgroundBashTool())
    registry.register(BackgroundBashWaitTool())
    register_files(registry, root=root)
    register_search(registry, root=root)
    register_shell(registry, env_policy=env_policy, root=root)
    register_design_metrics(registry, root=root)
    return registry
