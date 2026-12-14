"""Agent 的上下文用量（从 agent.py 拆出的职责分片）。

``Agent`` 的上下文用量估算：优先用模型返回的真实 usage 快照，缺失时退回
``core.tokens`` 的字符级估算（含工具 schema 开销）。只依赖 :class:`AgentState`
的 ``history`` / ``context_usage_snapshot`` / ``tools`` 等字段。
"""

from __future__ import annotations

import json

from .agent_state import AgentState
from .tokens import ContextUsage, estimate_context_tokens, estimate_tokens


class AgentContextUsage:
    """上下文用量估算（真实用量快照优先，否则启发式）。"""

    def __init__(self, state: AgentState) -> None:
        self._state = state

    def context_usage(self) -> ContextUsage:
        """当前上下文占用的 tokens。

        优先采用模型返回的真实 ``usage``（prompt + completion，即下一轮请求
        大致要发送的规模）；拿不到时退回字符级估算，并把每次请求都会携带的
        工具 schema 一并计入，避免刚开始对话时严重低估。
        """
        return ContextUsage(
            tokens=self._current_context_tokens(),
            limit=self._state.config.context_window,
        )

    def _current_context_tokens(self) -> int:
        # 先取一次快照：读取可能在“生成进行中”被其它线程（锁外的读接口）调用，
        # 用快照保证不会读到正在被追加的半个列表。
        history = list(self._state.history)
        snapshot = self._state.context_usage_snapshot
        if snapshot is not None and snapshot[1] == len(history):
            return snapshot[0]
        return estimate_context_tokens(history) + self._tool_schema_tokens()

    def _tool_schema_tokens(self) -> int:
        """估算随每次请求发送的工具定义开销（没有工具时为 0）。结果静态，缓存一次。"""
        if self._state.tool_schema_tokens_cache is not None:
            return self._state.tool_schema_tokens_cache
        try:
            schemas = self._state.tools.schemas()
        except Exception:  # noqa: BLE001 - 估算失败不应影响主流程
            return 0
        self._state.tool_schema_tokens_cache = (
            estimate_tokens(json.dumps(schemas, ensure_ascii=False)) if schemas else 0
        )
        return self._state.tool_schema_tokens_cache
