"""SessionManager 拆成四个服务后的组合与委托测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from mini_agent import SqliteHistoryStore, StaleSessionError, UserMessage
from mini_agent.interfaces.web.continuation import ContinuationRunner
from mini_agent.interfaces.web.session_registry import SessionRegistry
from mini_agent.interfaces.web.sessions import SessionManager
from mini_agent.interfaces.web.title_service import TitleService
from mini_agent.interfaces.web.workspace_service import WorkspaceService


def test_session_manager_composes_the_four_services(tmp_path: Path) -> None:
    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        default_workspace_root=tmp_path,
    )
    assert isinstance(manager._registry, SessionRegistry)
    assert isinstance(manager._workspaces, WorkspaceService)
    assert isinstance(manager._titles, TitleService)
    assert isinstance(manager._continuations, ContinuationRunner)
    assert manager.workspace_root_for_session("none") == tmp_path


def test_session_manager_facade_delegates_to_services(tmp_path: Path) -> None:
    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        default_workspace_root=tmp_path,
    )
    workspace = manager.create_workspace("w", tmp_path)
    assert manager.get_workspace(workspace.id) is not None
    assert [item.id for item in manager.list_workspaces()] == [workspace.id]

    manager.queue_message("s1", "hi")
    assert manager.queued_message_count("s1") == 1
    manager.delete("s1")
    assert manager.queued_message_count("s1") == 0


def test_session_registry_save_detects_stale_revision(tmp_path: Path) -> None:
    """另一个写者先把 revision 推走了：老的 Session 再 save 必须失败（CAS）。"""
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.save("s1", [])
    manager = SessionManager(store=store, default_workspace_root=tmp_path)
    session = manager.get("s1")

    # 模拟另一个写者（例如另一个进程）改了历史。
    store.save("s1", [UserMessage(content="other writer")])

    with pytest.raises(StaleSessionError):
        manager.save("s1", session.agent)
