"""Web 层的会话管理：一个 session_id 对应一个 Agent 和一把锁。

``Agent`` 持有可变历史，不能跨会话共享；同一会话的并发请求必须串行执行，
否则历史会交错。持久化由 :class:`HistoryStore` 在 ``run`` 之外完成。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from ...bootstrap import build_agent
from ...core.agent import Agent
from ...core.config import Settings
from ...core.history import HistoryStore

AgentFactory = Callable[..., Agent]


@dataclass
class Session:
    agent: Agent
    # 非可重入锁：持有期间不要再调用会加锁的方法。
    lock: threading.Lock = field(default_factory=threading.Lock)


class SessionManager:
    """按 session_id 惰性创建并缓存 Agent。"""

    def __init__(
        self,
        store: HistoryStore,
        settings: Settings | None = None,
        factory: AgentFactory = build_agent,
    ) -> None:
        self._store = store
        self._settings = settings
        self._factory = factory
        self._sessions: dict[str, Session] = {}
        self._guard = threading.Lock()

    def get(self, session_id: str) -> Session:
        """取会话；首次访问时从 store 恢复历史并构造 Agent。"""
        with self._guard:
            session = self._sessions.get(session_id)
            if session is None:
                agent = self._factory(
                    settings=self._settings,
                    history=self._store.load(session_id),
                )
                session = self._sessions[session_id] = Session(agent=agent)
            return session

    def save(self, session_id: str, agent: Agent) -> None:
        """覆盖写入历史；调用方需持有该会话的锁。"""
        self._store.save(session_id, agent.history)

    def reset(self, session_id: str) -> None:
        session = self.get(session_id)
        with session.lock:
            session.agent.reset()
            self.save(session_id, session.agent)
