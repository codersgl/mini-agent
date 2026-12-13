"""mini-agent：可复用的 Agent 核心与接口适配层。

这是唯一公开门面：核心实现位于 ``core/``，适配器位于 ``providers/``、
``storage/``、``tools/``，入口位于 ``interfaces/``。
"""

from .bootstrap import build_agent
from .core.agent import Agent
from .core.config import (
    AgentConfig,
    ModelConfig,
    ProviderConfig,
    Settings,
    load_settings,
)
from .core.errors import ConfigError, MaxStepsExceeded, MiniAgentError
from .core.events import (
    ReasoningDelta,
    RunEvent,
    RunFinished,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
)
from .core.history import HistoryStore, InMemoryHistoryStore
from .core.messages import (
    AssistantMessage,
    Context,
    SystemMessage,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
from .core.model import (
    ChatModel,
    MessageDone,
    ReasoningChunk,
    StreamingChatModel,
    TextChunk,
)
from .providers import OpenAICompatibleModel
from .storage import SqliteHistoryStore
from .tools import EchoTool, Tool, ToolRegistry, default_registry

__all__ = [
    "Agent",
    "AgentConfig",
    "AssistantMessage",
    "ChatModel",
    "ConfigError",
    "Context",
    "EchoTool",
    "HistoryStore",
    "InMemoryHistoryStore",
    "MaxStepsExceeded",
    "MessageDone",
    "MiniAgentError",
    "ModelConfig",
    "OpenAICompatibleModel",
    "ProviderConfig",
    "ReasoningChunk",
    "ReasoningDelta",
    "RunEvent",
    "RunFinished",
    "Settings",
    "SqliteHistoryStore",
    "StreamingChatModel",
    "SystemMessage",
    "TextChunk",
    "TextDelta",
    "Tool",
    "ToolCallFinished",
    "ToolCallStarted",
    "ToolRegistry",
    "ToolRequest",
    "ToolResponse",
    "UserMessage",
    "build_agent",
    "default_registry",
    "load_settings",
]
