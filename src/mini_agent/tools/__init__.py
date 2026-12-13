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


def default_registry() -> ToolRegistry:
    """每次调用返回独立的注册表，避免跨会话共享可变状态。"""
    registry = ToolRegistry()
    registry.register(EchoTool())
    register_files(registry)
    register_search(registry)
    register_shell(registry)
    return registry
