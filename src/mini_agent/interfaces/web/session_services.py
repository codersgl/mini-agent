"""``SessionManager`` 的服务装配（从 ``SessionManager.__init__`` 外提）。

一个组合根函数：把存储端口注入四个服务（``SessionRegistry`` / ``WorkspaceService`` /
``TitleService`` / ``TurnScheduler``）并装进 ``SessionServices``。``SessionManager``
只负责持有这个聚合对象并向调用方转发方法，不再知道服务怎么构造。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from ...bootstrap import build_agent
from ...core.agent import Agent
from ...core.config import Settings
from ...core.history import SessionStore
from ...core.model import ChatModel
from .session_registry import SessionRegistry
from .tasks import SessionTaskPort
from .title_service import TitleService
from .turn_scheduler import TurnScheduler
from .workspace_service import WorkspaceService

AgentFactory = Callable[..., Agent]
# (tools, provider_name, model_name) -> (model, context_window)
ModelBuilder = Callable[..., tuple[ChatModel, int]]


@dataclass(frozen=True, kw_only=True)
class SessionServices:
    """SessionManager 依赖的四个协作服务聚合。"""

    registry: SessionRegistry
    workspaces: WorkspaceService
    titles: TitleService
    turn_scheduler: TurnScheduler


def build_session_services(
    store: SessionStore,
    *,
    settings: Settings | None = None,
    factory: AgentFactory = build_agent,
    default_workspace_root: Path | None = None,
    allowed_workspace_roots: Sequence[Path] | None = None,
    title_model: ChatModel | None = None,
) -> SessionServices:
    """装配四个服务：workspace → registry（绑定 workspace 根）→ scheduler / titles。"""
    workspaces = WorkspaceService(
        store,
        default_workspace_root=default_workspace_root,
        allowed_workspace_roots=allowed_workspace_roots,
    )
    registry = SessionRegistry(
        store,
        settings=settings,
        factory=factory,
        workspace_root=workspaces.workspace_root_for_session,
        task_port_factory=lambda session_id: SessionTaskPort(
            store, session_id, workspaces.workspace_root_for_session
        ),
    )
    return SessionServices(
        registry=registry,
        workspaces=workspaces,
        titles=TitleService(store, settings=settings, title_model=title_model),
        turn_scheduler=TurnScheduler(store, registry),
    )
