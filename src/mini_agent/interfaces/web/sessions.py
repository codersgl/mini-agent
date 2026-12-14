"""Web 层的会话管理：一个 session_id 对应一个 Agent 和一把锁。

``Agent`` 持有可变历史，不能跨会话共享；同一会话的并发请求必须串行执行，
否则历史会交错。持久化由 :class:`SessionStore` 在 ``run`` 之外完成。

按职责拆成四个小服务（同目录），本模块的 :class:`SessionManager` 是薄 façade，
保持对外调用面不变：

- :class:`SessionRegistry`：``session_id`` → ``Session`` 的进程内缓存 + 锁
- :class:`WorkspaceService`：工作区 CRUD、会话根目录解析、目录浏览
- :class:`TitleService`：与会话解耦的标题生成
- :class:`ContinuationRunner`：挂起期间的消息排队与后台任务续跑
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from ...bootstrap import build_agent, build_model
from ...core.agent import Agent
from ...core.config import Settings
from ...core.errors import ConfigError
from ...core.history import SessionStore, SessionSummary, Workspace
from ...core.messages import ImageAttachment
from ...core.model import ChatModel
from ...core.tasks import TurnQueue
from ...tools import ToolRegistry
from .continuation import ContinuationRunner, QueuedMessage
from .session_registry import Session, SessionRegistry
from .tasks import SessionTaskPort
from .title_service import TitleService
from .turn_scheduler import TurnScheduler
from .workspace_service import DirectoryEntry, DirectoryListing, WorkspaceService

logger = logging.getLogger(__name__)

AgentFactory = Callable[..., Agent]
# (tools, provider_name, model_name) -> (model, context_window)
ModelBuilder = Callable[[ToolRegistry, str, str], tuple[ChatModel, int]]

__all__ = [
    "AgentFactory",
    "DirectoryEntry",
    "DirectoryListing",
    "ModelBuilder",
    "QueuedMessage",
    "Session",
    "SessionManager",
]


class SessionManager:
    """按 session_id 惰性创建并缓存 Agent 的薄 façade（实现见四个小服务）。"""

    def __init__(
        self,
        store: SessionStore,
        settings: Settings | None = None,
        factory: AgentFactory = build_agent,
        model_builder: ModelBuilder | None = None,
        default_workspace_root: Path | None = None,
        allowed_workspace_roots: Sequence[Path] | None = None,
        title_model: ChatModel | None = None,
    ) -> None:
        self._store = store
        self._settings = settings
        self._model_builder = model_builder
        self._workspaces = WorkspaceService(
            store,
            default_workspace_root=default_workspace_root,
            allowed_workspace_roots=allowed_workspace_roots,
        )
        self._registry = SessionRegistry(
            store,
            settings=settings,
            factory=factory,
            workspace_root=self._workspaces.workspace_root_for_session,
            task_port_factory=lambda session_id: SessionTaskPort(self, session_id),
        )
        self._continuations = ContinuationRunner(store, self._registry)
        self._turn_scheduler = TurnScheduler(store, self._registry)
        self._titles = TitleService(store, settings=settings, title_model=title_model)

    @property
    def turn_scheduler(self) -> TurnScheduler:
        """Phase 1 的 per-session turn 调度器（``start_continuation_loop`` 用）。"""
        return self._turn_scheduler

    @property
    def settings(self) -> Settings | None:
        """底层配置（可能为 None，例如测试注入的假模型）。"""
        return self._settings

    @property
    def store(self) -> SessionStore:
        """底层历史/任务存储（Web 侧任务端口与续跑逻辑共用）。"""
        return self._store

    def workspace_root_for_session(self, session_id: str) -> Path:
        """会话所属工作区的根目录（后台任务的工作目录）。"""
        return self._workspaces.workspace_root_for_session(session_id)

    def get(self, session_id: str) -> Session:
        """取会话；首次访问时从 store 恢复历史并构造 Agent。"""
        return self._registry.get(session_id)

    @contextmanager
    def locked(self, session_id: str) -> Iterator[Session]:
        """取会话并持有它的锁（与 ``with session.lock:`` 等价的统一入口）。"""
        with self._registry.locked(session_id) as session:
            yield session

    def save(self, session_id: str, agent: Agent) -> None:
        """覆盖写入历史；调用方需持有该会话的锁。"""
        self._registry.save(session_id, agent)

    def has_pending_continuation(self, session_id: str) -> bool:
        """该会话是否有挂起的后台任务回合（等待完成 / 正在续跑）。"""
        if self._continuations.has_pending_continuation(session_id):
            return True
        # Phase 1：session_state/session_turns 是新调度器的事实源（旧表迁移后为
        # migrated/pending 不再能代表）。用 ``TurnQueue`` 端口判定能力，不再试探属性。
        if isinstance(self._store, TurnQueue):
            if self._store.get_session_state(session_id).get("phase") in (
                "running",
                "suspended",
            ):
                return True
            if any(
                turn.get("state") == "queued"
                for turn in self._store.list_session_turns(session_id)
            ):
                return True
        return False

    def has_suspended_turn(self, session_id: str) -> bool:
        """该会话是否有未完成的挂起型（kind=resume）回合。"""
        if self._continuations.has_suspended_turn(session_id):
            return True
        if isinstance(self._store, TurnQueue):
            return self._store.get_session_state(session_id).get("phase") == "suspended"
        return False

    def queue_message(
        self,
        session_id: str,
        message: str,
        attachments: Sequence[ImageAttachment] = (),
    ) -> int:
        """把挂起期间收到的用户消息排队（按到达顺序），返回 1 起的排位。"""
        return self._continuations.queue_message(session_id, message, attachments)

    def queued_message_count(self, session_id: str) -> int:
        return self._continuations.queued_message_count(session_id)

    def process_task_continuations(
        self, limit: int | None = None, *, session_id: str | None = None
    ) -> int:
        return self._continuations.process_task_continuations(
            limit, session_id=session_id
        )

    def _build_model(
        self, tools: ToolRegistry, provider_name: str, model_name: str
    ) -> tuple[ChatModel, int]:
        if self._model_builder is not None:
            return self._model_builder(tools, provider_name, model_name)
        if self._settings is None:
            raise ConfigError("未提供服务端配置，无法切换模型")
        return build_model(self._settings, provider_name, model_name, tools)

    def change_model(
        self, session_id: str, provider_name: str, model_name: str
    ) -> Agent:
        """把会话切换到指定 provider / model，返回更新后的 ``Agent``。

        provider 不存在或缺 API key 时抛 :class:`ConfigError`。调用方应持有该会话
        的锁，避免与正在进行的生成交错。
        """
        agent = self.get(session_id).agent
        model, window = self._build_model(agent.tools, provider_name, model_name)
        agent.set_model(model, context_window=window)
        return agent

    def create(self, session_id: str, workspace_id: str | None = None) -> None:
        """持久化一个空会话，使其立刻出现在会话列表中。

        新建会话后、首个消息尚未产生前，若不落盘，``GET /sessions`` 就看不到它；
        此时一旦切换到别的会话，就再也回不到这个新会话（看起来“凭空消失”）。
        这里先写入一条空历史，保证新会话从创建那一刻起就可见、可切换。

        ``workspace_id`` 省略时归入默认工作区（首个工作区）。会话一旦创建就固定
        其工作区，工作区决定该会话文件/Shell 工具的根目录。
        """
        if workspace_id is None:
            workspace_id = self.default_workspace_id()
        self._store.save(session_id, [])
        if workspace_id is not None:
            self._store.set_session_workspace(session_id, workspace_id)

    # —— 工作区（委托 WorkspaceService）——

    def list_workspaces(self) -> list[Workspace]:
        return self._workspaces.list_workspaces()

    def get_workspace(self, workspace_id: str) -> Workspace | None:
        return self._workspaces.get_workspace(workspace_id)

    def get_session_workspace(self, session_id: str) -> str | None:
        return self._workspaces.get_session_workspace(session_id)

    def rename_workspace(self, workspace_id: str, name: str) -> bool:
        return self._workspaces.rename_workspace(workspace_id, name)

    def default_workspace_id(self) -> str:
        return self._workspaces.default_workspace_id()

    def bootstrap_workspaces(self) -> str:
        return self._workspaces.bootstrap_workspaces()

    def create_workspace(self, name: str, root: str | Path) -> Workspace:
        return self._workspaces.create_workspace(name, root)

    def browse_directories(self, path: str | Path | None = None) -> DirectoryListing:
        return self._workspaces.browse_directories(path)

    def delete_workspace(self, workspace_id: str) -> bool:
        """删除工作区及其下所有会话；返回工作区是否存在过。"""
        removed = self._workspaces.delete_workspace(workspace_id)
        if removed is None:
            return False
        self._registry.evict_many(removed)
        self._continuations.forget_many(removed)
        return True

    def discard_if_empty(self, session_id: str) -> bool:
        """若会话没有任何非 system 消息则删除它，返回是否真的删除。

        用于“新建对话”时顺手清理上一个从未使用过的空会话，避免侧栏堆积多条
        “未命名对话”。只要会话里出现过用户/助手/工具等消息就一律保留。
        """
        try:
            history = self._store.load(session_id)
        except Exception:
            logger.exception("检查会话是否为空时出错：session=%s", session_id)
            return False
        if any(getattr(message, "type", None) != "system" for message in history):
            return False
        self.delete(session_id)
        return True

    # —— 会话元数据与标题（委托 TitleService）——

    def get_title(self, session_id: str) -> str | None:
        """返回会话标题；未命名或会话不存在时返回 None。"""
        return self._titles.get_title(session_id)

    def has_session(self, session_id: str) -> bool:
        """会话是否存在（已有历史或标题）。"""
        return self._store.exists(session_id)

    def set_title(self, session_id: str, title: str | None) -> None:
        """手动设置（或清除）会话标题。"""
        self._titles.set_title(session_id, title)

    def list_sessions(self) -> list[SessionSummary]:
        """按最近更新时间倒序列出所有会话。"""
        return self._store.list_sessions()

    def regenerate_title(
        self,
        session_id: str,
        agent: Agent,
        *,
        max_chars: int | None = None,
    ) -> str | None:
        return self._titles.regenerate_title(
            session_id, agent, max_chars=max_chars
        )

    def schedule_title(self, session_id: str, first_user_text: str | None) -> None:
        self._titles.schedule_title(session_id, first_user_text)

    def ensure_title_isolated(
        self,
        session_id: str,
        first_user_text: str | None,
        *,
        max_chars: int | None = None,
        force: bool = False,
    ) -> str | None:
        return self._titles.ensure_title_isolated(
            session_id, first_user_text, max_chars=max_chars, force=force
        )

    def reset(self, session_id: str) -> None:
        self._registry.reset(session_id)

    def delete(self, session_id: str) -> bool:
        """删除会话（内存缓存 + 持久化）；返回是否确实存在过。"""
        self._continuations.forget(session_id)
        return self._registry.delete(session_id)
