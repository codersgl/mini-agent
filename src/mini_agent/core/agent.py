"""Agent 主循环：与具体 UI 无关，可被 CLI / Web / Desktop 复用。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import replace

from .agent_compaction import AgentCompaction, CompactResult
from .agent_loop import AgentLoop
from .agent_model_call import AgentModelCall
from .agent_state import AgentState, DeferredTaskPort, ToolCatalog, ToolLike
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
    UserMessage,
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
    "DeferredTaskPort",
    "ToolCatalog",
    "ToolLike",
    "build_title_prompt",
    "clean_title",
    "generate_title",
]


class Agent:
    def __init__(
        self,
        model: ChatModel,
        tools: ToolCatalog,
        config: AgentConfig,
        history: Sequence[Context] | None = None,
        deferred: DeferredTaskPort | None = None,
    ) -> None:
        # 恢复历史时以当前配置的 system prompt 为准，丢弃旧的 system 消息。
        restored = [message for message in (history or []) if message.type != "system"]
        system_prompt = SystemMessage(content=config.system_prompt)
        # 六个职责分片共享这份 AgentState（字段有真实类型，写历史走 state 方法）。
        self._state = AgentState(
            model=model,
            tools=tools,
            config=config,
            system_prompt=system_prompt,
            history=[system_prompt, *restored],
            deferred_port=deferred,
        )
        self._reasoning_effort = normalize_reasoning_effort(config.reasoning_effort)
        self._context_usage = AgentContextUsage(self._state)
        self._model_call = AgentModelCall(self._state)
        self._tool_execution = AgentToolExecution(self._state)
        self._compaction = AgentCompaction(self._state, self._context_usage)
        self._title = AgentTitle(self._state)
        self._loop = AgentLoop(
            self._state, self._model_call, self._tool_execution, self._context_usage
        )
        self._apply_reasoning_effort()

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

    @property
    def model(self) -> ChatModel:
        return self._state.model

    @model.setter
    def model(self, value: ChatModel) -> None:
        self._state.model = value

    @property
    def tools(self) -> ToolCatalog:
        return self._state.tools

    @property
    def history(self) -> list[Context]:
        """返回上下文快照，供接口层序列化或展示。"""
        return list(self._state.history)

    @property
    def context_window(self) -> int:
        """当前配置的上下文窗口大小（tokens）。"""
        return self._state.config.context_window

    @property
    def reasoning_effort(self) -> str | None:
        """当前思考强度；``None`` 表示使用模型默认行为。"""
        return self._reasoning_effort

    @property
    def model_name(self) -> str:
        """当前模型的名称（用于展示与设置回显）；未知时为空串。"""
        return str(getattr(self._state.model, "model_name", "") or "")

    @property
    def provider_name(self) -> str:
        """当前模型所属 provider 名称；未知时为空串。"""
        return str(getattr(self._state.model, "provider_name", "") or "")

    @property
    def _context_usage_snapshot(self) -> tuple[int, int] | None:
        """最近一次模型调用报告的真实用量快照（测试/内部读用）。"""
        return self._state.context_usage_snapshot

    def set_deferred_task_port(self, port: DeferredTaskPort | None) -> None:
        """注入（或清除）挂起型工具调用的调度端口。"""
        self._state.deferred_port = port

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
        self._state.model = model
        if context_window is not None:
            self._state.config = replace(
                self._state.config, context_window=context_window
            )
        # 把当前思考强度同步给新模型（若其支持）。
        self._apply_reasoning_effort()
        self._state.context_usage_snapshot = None
        self._state.tool_schema_tokens_cache = None

    def reset(self) -> None:
        self._state.replace_history([self._state.system_prompt])
        self._state.context_usage_snapshot = None

    def rewind_to_last_user_message(self) -> UserMessage | None:
        """回退到最后一条用户消息之前（丢弃该消息及其后的全部历史）。

        用于「重新生成」与「编辑后重发」：调用方拿到被移除的用户消息后，可
        用其原文（或改写后的文本）再次调用 :meth:`run_stream`。没有用户消息
        时返回 ``None``，历史不变。
        """
        for index in range(len(self._state.history) - 1, -1, -1):
            message = self._state.history[index]
            if isinstance(message, UserMessage):
                self._state.truncate_history(index)
                self._state.context_usage_snapshot = None
                return message
        return None

    def restore_history(self, messages: Sequence[Context]) -> None:
        """把历史恢复为给定快照（重新生成失败时的回滚用）。"""
        self._state.replace_history(list(messages))
        self._state.context_usage_snapshot = None

    def _apply_reasoning_effort(self) -> None:
        if isinstance(self._state.model, ReasoningEffortModel):
            self._state.model.set_reasoning_effort(self._reasoning_effort)
