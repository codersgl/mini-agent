"""Agent 的协作宿主协议（职责分片通过它与 Agent 交互）。

职责分片（``AgentContextUsage`` 等）不再继承 ``Agent``，而是持有一个
``AgentHost``（``Agent`` 自身）引用，通过这里声明的「小协议」读写共享状态、
调用其它分片。只列各分片实际用到的成员，保持最小。
"""

from __future__ import annotations

from typing import Any, Protocol


class AgentHost(Protocol):
    """职责分片对 Agent 的最小依赖面。"""

    model: Any
    tools: Any
    _config: Any
    _history: list[Any]
    _system_prompt: Any
    _context_usage_snapshot: tuple[int, int] | None
    _tool_schema_tokens_cache: int | None
    _deferred_port: Any

    def context_usage(self) -> Any: ...

    def _call_model(self, *, streaming: bool, cancel: Any = None) -> Any: ...

    def _handle_tool_requests(self, requests: Any, *, cancel: Any = None) -> Any: ...

    def _plain_completion(self, prompt: Any) -> Any: ...
