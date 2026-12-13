"""会话历史的存储端口与默认内存实现。

运行时（``Agent``）只持有内存中的历史；持久化由接口层在 ``run`` 之外通过
:class:`HistoryStore` 读写，避免核心循环依赖具体存储。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .messages import Context


@dataclass(frozen=True)
class SessionSummary:
    """会话在列表中的简要信息：标识、标题与最近更新时间。"""

    session_id: str
    title: str | None = None
    updated_at: str | None = None


@runtime_checkable
class HistoryStore(Protocol):
    """会话历史与元数据的读写端口，可替换为文件、数据库或远程服务。"""

    def load(self, session_id: str) -> list[Context]:
        """返回会话历史；会话不存在时返回空列表。"""
        ...

    def save(self, session_id: str, history: Sequence[Context]) -> None:
        """覆盖写入会话历史。"""
        ...

    def get_title(self, session_id: str) -> str | None:
        """返回会话标题；未命名或会话不存在时返回 None。"""
        ...

    def set_title(self, session_id: str, title: str | None) -> None:
        """写入（或清除）会话标题，不影响已存的历史消息。"""
        ...

    def exists(self, session_id: str) -> bool:
        """会话是否存在（已有历史或被赋予标题）。"""
        ...

    def list_sessions(self) -> list[SessionSummary]:
        """按最近更新时间倒序列出所有会话的简要信息。"""
        ...

    def delete(self, session_id: str) -> None:
        """删除会话的历史与元数据；会话不存在时为无操作。"""
        ...


class InMemoryHistoryStore:
    """进程内实现；进程退出即丢失，用于默认行为与测试。"""

    def __init__(self) -> None:
        self._sessions: dict[str, list[Context]] = {}
        self._titles: dict[str, str] = {}

    def load(self, session_id: str) -> list[Context]:
        return list(self._sessions.get(session_id, []))

    def save(self, session_id: str, history: Sequence[Context]) -> None:
        self._sessions[session_id] = list(history)

    def get_title(self, session_id: str) -> str | None:
        return self._titles.get(session_id)

    def set_title(self, session_id: str, title: str | None) -> None:
        if title:
            self._titles[session_id] = title
        else:
            self._titles.pop(session_id, None)

    def exists(self, session_id: str) -> bool:
        return session_id in self._sessions or session_id in self._titles

    def list_sessions(self) -> list[SessionSummary]:
        ids = list(dict.fromkeys([*self._sessions, *self._titles]))
        return [
            SessionSummary(session_id=sid, title=self._titles.get(sid))
            for sid in ids
        ]

    def delete(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)
        self._titles.pop(session_id, None)
