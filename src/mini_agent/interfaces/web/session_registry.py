"""会话注册表：``session_id`` → ``Session``（Agent + 锁）的进程内缓存。"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ...bootstrap import build_agent
from ...core.agent import Agent
from ...core.config import Settings
from ...core.errors import StaleSessionError
from ...core.history import SessionStore


@dataclass
class Session:
    agent: Agent
    # 非可重入锁：持有期间不要再调用会加锁的方法。
    lock: threading.Lock = field(default_factory=threading.Lock)
    # 读到的 history revision；每次 save 带它做 CAS（乐观并发）。
    revision: int = 0


class SessionRegistry:
    """按 session_id 惰性创建并缓存 Agent（原 SessionManager 的缓存 + 锁部分）。"""

    def __init__(
        self,
        store: SessionStore,
        settings: Settings | None = None,
        factory: Callable[..., Agent] = build_agent,
        *,
        workspace_root: Callable[[str], Path] | None = None,
        task_port_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self._store = store
        self._settings = settings
        self._factory = factory
        self._workspace_root = workspace_root or (lambda session_id: Path.cwd())
        self._task_port_factory = task_port_factory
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
                    workspace_root=self._workspace_root(session_id),
                )
                # 挂起型工具调用走这个会话绑定的调度端口（落库为后台任务）。
                if self._task_port_factory is not None:
                    agent.set_deferred_task_port(self._task_port_factory(session_id))
                session = self._sessions[session_id] = Session(
                    agent=agent, revision=self._store.get_revision(session_id)
                )
            return session

    def save(self, session_id: str, agent: Agent) -> None:
        """覆盖写入历史，并做乐观并发 CAS（revision 不匹配即失败）。

        调用方需持有该会话的锁。若缓存里没有这个 session（没 get 过），
        退回无条件写（调用方应保证只在这里做首次写入）。
        """
        with self._guard:
            session = self._sessions.get(session_id)
        if session is None:
            self._store.save(session_id, agent.history)
            return
        new_revision = self._store.save_if_revision(
            session_id, agent.history, session.revision
        )
        if new_revision is None:
            raise StaleSessionError(
                f"会话历史已被其他写者修改（session={session_id}），请刷新后重试"
            )
        session.revision = new_revision

    @contextmanager
    def locked(self, session_id: str) -> Iterator[Session]:
        """取会话并持有它的锁：对 Agent 的写操作统一经这里，不暴露裸锁。"""
        session = self.get(session_id)
        with session.lock:
            yield session

    def reset(self, session_id: str) -> None:
        with self.locked(session_id) as session:
            session.agent.reset()
            self.save(session_id, session.agent)

    def delete(self, session_id: str) -> bool:
        """删除会话的进程内缓存 + 持久化；返回是否确实存在过。"""
        existed = self._store.exists(session_id)
        with self._guard:
            self._sessions.pop(session_id, None)
        self._store.delete(session_id)
        return existed

    def evict(self, session_id: str) -> None:
        with self._guard:
            self._sessions.pop(session_id, None)

    def evict_many(self, session_ids: Sequence[str]) -> None:
        with self._guard:
            for session_id in session_ids:
                self._sessions.pop(session_id, None)
