"""mini-agent：可复用的 Agent 核心与接口适配层。

这是唯一公开门面：核心实现位于 ``core/``，适配器位于 ``providers/``、
``storage/``、``tools/``，入口位于 ``interfaces/``。
"""

from .bootstrap import build_agent
from .core.agent import Agent, CompactResult
from .core.cancel import Cancelled, CancelToken
from .core.config import (
    AgentConfig,
    ModelConfig,
    ProviderConfig,
    Settings,
    load_settings,
    normalize_reasoning_effort,
)
from .core.errors import ConfigError, MiniAgentError, StaleSessionError
from .core.events import (
    ReasoningDelta,
    RunEvent,
    RunFinished,
    TaskSubmitted,
    TaskSuspended,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
)
from .core.history import (
    HistoryStore,
    InMemoryHistoryStore,
    SessionMetaStore,
    SessionStore,
    SessionSummary,
    VersionedHistoryStore,
    Workspace,
    WorkspaceStore,
)
from .core.messages import (
    AssistantMessage,
    Context,
    ImageAttachment,
    NotificationMessage,
    SummaryMessage,
    SystemMessage,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
from .core.model import (
    ChatModel,
    MessageDone,
    ModelInfo,
    ReasoningChunk,
    ReasoningEffortModel,
    StreamingChatModel,
    TextChunk,
    ToolControlModel,
)
from .core.tasks import ContinuationStore, PendingMessageStore, TaskQueue, TurnQueue
from .core.tokens import ContextUsage, TokenUsage
from .providers import OpenAICompatibleModel
from .storage import SqliteHistoryStore
from .tools import CancellableTool, EchoTool, Tool, ToolRegistry, default_registry

__all__ = [
    "Agent",
    "AgentConfig",
    "AssistantMessage",
    "CancelToken",
    "CancellableTool",
    "Cancelled",
    "ChatModel",
    "CompactResult",
    "ConfigError",
    "Context",
    "ContextUsage",
    "ContinuationStore",
    "EchoTool",
    "HistoryStore",
    "ImageAttachment",
    "InMemoryHistoryStore",
    "MessageDone",
    "MiniAgentError",
    "ModelConfig",
    "ModelInfo",
    "NotificationMessage",
    "OpenAICompatibleModel",
    "PendingMessageStore",
    "ProviderConfig",
    "ReasoningChunk",
    "ReasoningDelta",
    "ReasoningEffortModel",
    "RunEvent",
    "RunFinished",
    "SessionMetaStore",
    "SessionStore",
    "SessionSummary",
    "Settings",
    "SqliteHistoryStore",
    "StaleSessionError",
    "StreamingChatModel",
    "SummaryMessage",
    "SystemMessage",
    "TaskQueue",
    "TaskSubmitted",
    "TaskSuspended",
    "TextChunk",
    "TextDelta",
    "TokenUsage",
    "Tool",
    "ToolCallFinished",
    "ToolCallStarted",
    "ToolControlModel",
    "ToolRegistry",
    "ToolRequest",
    "ToolResponse",
    "TurnQueue",
    "UserMessage",
    "VersionedHistoryStore",
    "Workspace",
    "WorkspaceStore",
    "build_agent",
    "default_registry",
    "load_settings",
    "normalize_reasoning_effort",
]
