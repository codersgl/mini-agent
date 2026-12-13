from .base import Tool, ToolRegistry
from .builtin import EchoTool

__all__ = ["EchoTool", "Tool", "ToolRegistry", "default_registry"]


def default_registry() -> ToolRegistry:
    """每次调用返回独立的注册表，避免跨会话共享可变状态。"""
    registry = ToolRegistry()
    registry.register(EchoTool())
    return registry
