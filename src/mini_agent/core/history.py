"""会话历史的存储端口与默认内存实现。

运行时（``Agent``）只持有内存中的历史；持久化由接口层在 ``run`` 之外通过
:class:`HistoryStore` 读写，避免核心循环依赖具体存储。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Protocol, runtime_checkable

from .messages import Context


@dataclass(frozen=True)
class SessionSummary:
    """会话在列表中的简要信息：标识、标题、最近更新时间与所属工作区。"""

    session_id: str
    title: str | None = None
    updated_at: str | None = None
    workspace_id: str | None = None


@dataclass(frozen=True)
class Workspace:
    """工作区：一组会话的逻辑分组，并作为其文件/Shell 工具的根目录。"""

    id: str
    name: str
    root: str
    created_at: str | None = None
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

    # —— 工作区（会话分组 + 工具根目录）——
    def list_workspaces(self) -> list[Workspace]:
        """按创建顺序列出所有工作区。"""
        ...

    def get_workspace(self, workspace_id: str) -> Workspace | None:
        """按 id 取工作区；不存在时返回 None。"""
        ...

    def create_workspace(self, workspace_id: str, name: str, root: str) -> Workspace:
        """新建工作区并返回它。"""
        ...

    def rename_workspace(self, workspace_id: str, name: str) -> None:
        """重命名工作区（不影响其会话）。"""
        ...

    def delete_workspace(self, workspace_id: str) -> list[str]:
        """删除工作区及其下所有会话，返回被删除的会话 id 列表。"""
        ...

    def get_session_workspace(self, session_id: str) -> str | None:
        """返回会话所属工作区 id；未知或未归属时返回 None。"""
        ...

    def set_session_workspace(self, session_id: str, workspace_id: str | None) -> None:
        """设置会话所属工作区（不影响已存历史）。"""
        ...


class InMemoryHistoryStore:
    """进程内实现；进程退出即丢失，用于默认行为与测试。"""

    def __init__(self) -> None:
        self._sessions: dict[str, list[Context]] = {}
        self._titles: dict[str, str] = {}
        self._workspaces: dict[str, Workspace] = {}
        self._session_workspace: dict[str, str] = {}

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
            SessionSummary(
                session_id=sid,
                title=self._titles.get(sid),
                workspace_id=self._session_workspace.get(sid),
            )
            for sid in ids
        ]

    def delete(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)
        self._titles.pop(session_id, None)
        self._session_workspace.pop(session_id, None)

    def list_workspaces(self) -> list[Workspace]:
        return list(self._workspaces.values())

    def get_workspace(self, workspace_id: str) -> Workspace | None:
        return self._workspaces.get(workspace_id)

    def create_workspace(self, workspace_id: str, name: str, root: str) -> Workspace:
        workspace = Workspace(id=workspace_id, name=name, root=root)
        self._workspaces[workspace_id] = workspace
        return workspace

    def rename_workspace(self, workspace_id: str, name: str) -> None:
        workspace = self._workspaces.get(workspace_id)
        if workspace is not None:
            self._workspaces[workspace_id] = replace(workspace, name=name)

    def delete_workspace(self, workspace_id: str) -> list[str]:
        removed = [
            sid for sid, ws in self._session_workspace.items() if ws == workspace_id
        ]
        for sid in removed:
            self.delete(sid)
        self._workspaces.pop(workspace_id, None)
        return removed

    def get_session_workspace(self, session_id: str) -> str | None:
        return self._session_workspace.get(session_id)

    def set_session_workspace(self, session_id: str, workspace_id: str | None) -> None:
        if workspace_id is None:
            self._session_workspace.pop(session_id, None)
        else:
            self._session_workspace[session_id] = workspace_id
