"""Agent 主循环：与具体 UI 无关，可被 CLI / Web / Desktop 复用。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import replace
from typing import Any, Protocol

from .agent_compaction import AgentCompaction, CompactResult
from .agent_loop import AgentLoop
from .agent_model_call import AgentModelCall
from .agent_title import (
    TITLE_SYSTEM_PROMPT,
    AgentTitle,
    build_title_prompt,
    clean_title,
    generate_title,
)
from .agent_tool_exec import INTERRUPTED_TOOL_RESULT, AgentToolExecution
from .agent_usage import AgentContextUsage
from .cancel import CancelToken
from .config import AgentConfig, normalize_reasoning_effort
from .events import RunEvent
from .messages import (
    AssistantMessage,
    Context,
    ImageAttachment,
    SystemMessage,
    ToolRequest,
)
from .model import (
    ChatModel,
    ReasoningEffortModel,
)
from .tokens import ContextUsage

__all__ = [
    "INTERRUPTED_TOOL_RESULT",
    "TITLE_SYSTEM_PROMPT",
    "Agent",
    "CompactResult",
    "build_title_prompt",
    "clean_title",
    "generate_title",
]


class DeferredTaskPort(Protocol):
    """挂起型工具调用的调度端口（由接口层实现，core 不做 I/O）。

    ``schedule`` 负责把一次挂起调用登记成后台任务并返回 ``task_id``；
    Agent 会把这个 id 放进 :class:`TaskSuspended` 事件，并把该调的
    ``tool_call_id`` 留给之后的 ``resume`` 去配对 ``ToolResponse``。
    """

    def schedule(
        self, *, tool_call_id: str, tool_name: str, params: dict[str, Any]
    ) -> str: ...


class ToolLike(Protocol):
    """Agent 执行一次工具调用所需的最小形状（core 对工具的唯一依赖）。"""

    name: str

    def __call__(self, params: dict[str, Any]) -> str: ...

    def submitted_ack(self, task_id: str) -> str: ...


class ToolCatalog(Protocol):
    """Agent 需要的最小工具目录端口。

    core 只依赖这个结构化端口，不再 import ``tools.ToolRegistry`` 实现层；
    ``tools.base.ToolRegistry`` 天然满足它（结构类型）。
    """

    def get(self, name: str) -> ToolLike | None: ...

    def schemas(self) -> list[dict[str, Any]]: ...


class Agent:
    def __init__(
        self,
        model: ChatModel,
        tools: ToolCatalog,
        config: AgentConfig,
        history: Sequence[Context] | None = None,
        deferred: DeferredTaskPort | None = None,
    ) -> None:
        self.model = model
        self.tools = tools
        self._config = config
        # 挂起型工具调用（background_bash）的调度端口；None 时这类工具不可用。
        self._deferred_port: DeferredTaskPort | None = deferred
        self._system_prompt = SystemMessage(content=config.system_prompt)
        # 恢复历史时以当前配置的 system prompt 为准，丢弃旧的 system 消息。
        restored = [message for message in (history or []) if message.type != "system"]
        self._history: list[Context] = [self._system_prompt, *restored]
        self._reasoning_effort = normalize_reasoning_effort(config.reasoning_effort)
        self._apply_reasoning_effort()
        # 最近一次模型调用报告的真实上下文 tokens 与对应历史长度的不可变快照：
        # tuple(tokens, history_len) 一次赋值/一次读取，避免两个分字段被锁外读接口
        # 读到撕裂值。历史变化（新增/压缩/重置）即失效，回退启发式估算。
        self._context_usage_snapshot: tuple[int, int] | None = None
        # 工具 schema 的 token 开销是静态的，缓存一次即可，避免每次估算都重算。
        self._tool_schema_tokens_cache: int | None = None
        # 六个职责分片持有同一个 Agent 宿主引用（组合，不再多重继承）。
        self._context_usage = AgentContextUsage(self)
        self._compaction = AgentCompaction(self)
        self._title = AgentTitle(self)
        self._tool_execution = AgentToolExecution(self)
        self._model_call = AgentModelCall(self)
        self._loop = AgentLoop(self)

    # —— 职责分片的公开入口（委托，不改调用面）——

    def context_usage(self) -> ContextUsage:
        return self._context_usage.context_usage()

    def compact(self, keep_recent: int | None = None) -> CompactResult:
        return self._compaction.compact(keep_recent)

    def first_user_text(self) -> str | None:
        return self._title.first_user_text()

    def suggest_title(self, max_chars: int | None = None) -> str:
        return self._title.suggest_title(max_chars)

    def run(
        self,
        message: str,
        attachments: Sequence[ImageAttachment] | None = None,
        cancel: CancelToken | None = None,
    ) -> AssistantMessage:
        return self._loop.run(message, attachments, cancel)

    def run_stream(
        self,
        message: str,
        attachments: Sequence[ImageAttachment] | None = None,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        return self._loop.run_stream(message, attachments, cancel)

    def resume(
        self,
        tool_call_id: str,
        content: str,
        *,
        streaming: bool = True,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        return self._loop.resume(
            tool_call_id, content, streaming=streaming, cancel=cancel
        )

    def notify(
        self,
        content: str,
        *,
        streaming: bool = True,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        return self._loop.notify(content, streaming=streaming, cancel=cancel)

    def has_unanswered_tool_requests(self) -> bool:
        return self._loop.has_unanswered_tool_requests()

    def _task_mode(self, tool_name: str) -> str | None:
        return self._tool_execution._task_mode(tool_name)

    def _call_model(self, *, streaming: bool, cancel: CancelToken | None = None) -> Any:
        return self._model_call._call_model(streaming=streaming, cancel=cancel)

    def _handle_tool_requests(
        self, requests: Sequence[ToolRequest], *, cancel: CancelToken | None = None
    ) -> Any:
        return self._tool_execution._handle_tool_requests(requests, cancel=cancel)

    def _plain_completion(self, prompt: Sequence[Context]) -> AssistantMessage:
        return self._compaction._plain_completion(prompt)

    def _handle_tool_requests_parallel(
        self, requests: Sequence[ToolRequest], *, cancel: CancelToken | None = None
    ) -> Iterator[RunEvent]:
        return self._tool_execution._handle_tool_requests_parallel(
            requests, cancel=cancel
        )

    @property
    def history(self) -> list[Context]:
        """返回上下文快照，供接口层序列化或展示。"""
        return list(self._history)

    @property
    def context_window(self) -> int:
        """当前配置的上下文窗口大小（tokens）。"""
        return self._config.context_window

    @property
    def reasoning_effort(self) -> str | None:
        """当前思考强度；``None`` 表示使用模型默认行为。"""
        return self._reasoning_effort

    @property
    def model_name(self) -> str:
        """当前模型的名称（用于展示与设置回显）；未知时为空串。"""
        return str(getattr(self.model, "model_name", "") or "")

    @property
    def provider_name(self) -> str:
        """当前模型所属 provider 名称；未知时为空串。"""
        return str(getattr(self.model, "provider_name", "") or "")

    def set_deferred_task_port(self, port: DeferredTaskPort | None) -> None:
        """注入（或清除）挂起型工具调用的调度端口。"""
        self._deferred_port = port

    def set_reasoning_effort(self, effort: str | None) -> str | None:
        """设置思考强度并尽可能下传给模型，返回归一化后的值。"""
        normalized = normalize_reasoning_effort(effort)
        self._reasoning_effort = normalized
        self._apply_reasoning_effort()
        return normalized

    def set_model(self, model: ChatModel, *, context_window: int | None = None) -> None:
        """运行期替换底层模型（切换 provider / model 时用）。

        保留历史、工具与思考强度；可选地一并更新上下文窗口。替换后重置与旧模型
        相关的缓存（真实 token 用量、工具 schema 估算），避免用量显示错乱。
        """
        self.model = model
        if context_window is not None:
            self._config = replace(self._config, context_window=context_window)
        # 把当前思考强度同步给新模型（若其支持）。
        self._apply_reasoning_effort()
        self._context_usage_snapshot = None
        self._tool_schema_tokens_cache = None

    def reset(self) -> None:
        self._history = [self._system_prompt]
        self._context_usage_snapshot = None

    def _apply_reasoning_effort(self) -> None:
        if isinstance(self.model, ReasoningEffortModel):
            self.model.set_reasoning_effort(self._reasoning_effort)
