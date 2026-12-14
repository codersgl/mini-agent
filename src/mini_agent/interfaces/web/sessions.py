"""Web 层的会话管理：一个 session_id 对应一个 Agent 和一把锁。

``Agent`` 持有可变历史，不能跨会话共享；同一会话的并发请求必须串行执行，
否则历史会交错。持久化由 :class:`HistoryStore` 在 ``run`` 之外完成。
"""

from __future__ import annotations

import contextlib
import logging
import os
import threading
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ...bootstrap import build_agent, build_model
from ...core.agent import Agent, generate_title
from ...core.config import Settings
from ...core.errors import ConfigError, MiniAgentError
from ...core.history import HistoryStore, SessionSummary, Workspace
from ...core.messages import ImageAttachment
from ...core.model import ChatModel
from ...providers import OpenAICompatibleModel
from ...tools import ToolRegistry
from .tasks import SessionTaskPort, continuation_content

logger = logging.getLogger(__name__)

AgentFactory = Callable[..., Agent]
# (tools, provider_name, model_name) -> (model, context_window)
ModelBuilder = Callable[[ToolRegistry, str, str], tuple[ChatModel, int]]


@dataclass
class Session:
    agent: Agent
    # 非可重入锁：持有期间不要再调用会加锁的方法。
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass
class DirectoryEntry:
    """目录浏览项：一个子目录的名称与绝对路径。"""

    name: str
    path: str


@dataclass
class QueuedMessage:
    """挂起型回合期间接收、待续跑后自动送入的用户消息。"""

    message: str
    attachments: list[ImageAttachment] = field(default_factory=list)


@dataclass
class DirectoryListing:
    """一次目录浏览结果：当前目录、可返回的上级目录、子目录与快捷位置。"""

    path: str
    parent: str | None
    entries: list[DirectoryEntry]
    roots: list[DirectoryEntry]
    truncated: bool = False


# 单层目录最多返回的子目录数，避免目录异常大时把前端卡住。
_MAX_DIRECTORY_ENTRIES = 500


class SessionManager:
    """按 session_id 惰性创建并缓存 Agent。"""

    def __init__(
        self,
        store: HistoryStore,
        settings: Settings | None = None,
        factory: AgentFactory = build_agent,
        model_builder: ModelBuilder | None = None,
        default_workspace_root: Path | None = None,
        allowed_workspace_roots: Sequence[Path] | None = None,
        title_model: ChatModel | None = None,
    ) -> None:
        self._store = store
        self._settings = settings
        self._factory = factory
        self._model_builder = model_builder
        self._sessions: dict[str, Session] = {}
        self._guard = threading.Lock()
        # 挂起回合期间收到的用户消息：按会话排队，续跑完成后自动逐条送出。
        self._queued_messages: dict[str, list[QueuedMessage]] = {}
        self._default_root = Path(default_workspace_root or Path.cwd())
        self._allowed_roots = [Path(p) for p in (allowed_workspace_roots or [])]
        # 标题生成与具体会话解耦：只需要「首条用户消息 + 一个模型」。
        # 优先用注入的独立模型（测试用）；否则用应用默认配置构造一个不带工具的
        # 独立模型（与主 Agent 不共享可变状态，如工具开关）。惰性构造并缓存。
        self._injected_title_model = title_model
        self._title_model: ChatModel | None = None
        self._title_model_built = False
        self._title_guard = threading.Lock()

    @property
    def settings(self) -> Settings | None:
        """底层配置（可能为 None，例如测试注入的假模型）。"""
        return self._settings

    @property
    def store(self) -> HistoryStore:
        """底层历史/任务存储（Web 侧任务端口与续跑逻辑共用）。"""
        return self._store

    def workspace_root_for_session(self, session_id: str) -> Path:
        """会话所属工作区的根目录（后台任务的工作目录）。"""
        return self._workspace_root_for_session(session_id)

    def get(self, session_id: str) -> Session:
        """取会话；首次访问时从 store 恢复历史并构造 Agent。"""
        with self._guard:
            session = self._sessions.get(session_id)
            if session is None:
                agent = self._factory(
                    settings=self._settings,
                    history=self._store.load(session_id),
                    workspace_root=self._workspace_root_for_session(session_id),
                )
                # 挂起型工具调用走这个会话绑定的调度端口（落库为后台任务）。
                agent.set_deferred_task_port(SessionTaskPort(self, session_id))
                session = self._sessions[session_id] = Session(agent=agent)
            return session

    def save(self, session_id: str, agent: Agent) -> None:
        """覆盖写入历史；调用方需持有该会话的锁。"""
        self._store.save(session_id, agent.history)

    def has_pending_continuation(self, session_id: str) -> bool:
        """该会话是否有挂起的后台任务回合（等待完成 / 正在续跑）。"""
        return self._store.has_pending_continuation(session_id)

    # —— 挂起回合期间的用户消息排队 ——

    def queue_message(
        self,
        session_id: str,
        message: str,
        attachments: Sequence[ImageAttachment] = (),
    ) -> int:
        """把挂起期间收到的用户消息排队（按到达顺序），返回 1 起的排位。"""
        with self._guard:
            queue = self._queued_messages.setdefault(session_id, [])
            queue.append(
                QueuedMessage(message=message, attachments=list(attachments))
            )
            return len(queue)

    def queued_message_count(self, session_id: str) -> int:
        with self._guard:
            return len(self._queued_messages.get(session_id, ()))

    def _drain_queued_messages(self, session_id: str) -> int:
        """续跑完成后，把该会话排队的用户消息逐条当作新回合跑掉。

        若其中某条又触发了挂起型工具调用，就把它之后的继续留在队列里，
        等下一次续跑完成后再送。
        """
        handled = 0
        session = self.get(session_id)
        while True:
            with self._guard:
                queue = self._queued_messages.get(session_id) or []
                if not queue:
                    break
                item = queue[0]
                if session.agent.has_unanswered_tool_requests():
                    break  # 上一轮又挂起了，等下一次续跑
                queue.pop(0)
            with session.lock:
                try:
                    for _ in session.agent.run_stream(
                        item.message, attachments=item.attachments
                    ):
                        pass
                    self.save(session_id, session.agent)
                    handled += 1
                except Exception:
                    logger.exception("排队消息续跑失败：session=%s", session_id)
                    with self._guard:
                        self._queued_messages.setdefault(session_id, []).insert(0, item)
                    break
                if session.agent.has_unanswered_tool_requests():
                    break
            with self._guard:
                if not self._queued_messages.get(session_id):
                    break
        return handled

    def process_task_continuations(self, limit: int | None = None) -> int:
        """把「任务已终态、等待续跑」的续跑项依次跑掉；返回处理条数。

        每条都先用 CAS（pending→resumed）抢到再进 ``session.lock`` 续跑，
        因此并发调用也只会有一个执行方。若续跑再次遇到挂起型工具调用，
        ``schedule`` 会建新的任务与续跑项，本方法下次再处理它们。
        """
        processed = 0
        for item in self._store.list_ready_continuations():
            if limit is not None and processed >= limit:
                break
            task_id = item["task_id"]
            if not self._store.claim_task_continuation(task_id):
                continue
            session = self.get(item["session_id"])
            try:
                with session.lock:
                    text = continuation_content(item)
                    if item.get("kind") == "resume":
                        events = session.agent.resume(item["tool_call_id"], text)
                    else:
                        # 通知型：以 NotificationMessage 起一个新回合，不要求原
                        # 回合的 tool_call 配对（原回合早已结束）。
                        events = session.agent.notify(text)
                    for _ in events:  # 消费事件（续跑过程同样可能再挂起）
                        pass
                    self.save(item["session_id"], session.agent)
                self._store.set_task_continuation_state(task_id, "continued")
                processed += 1
                # 续跑完成：把挂起期间排队的用户消息接着送出去。
                self._drain_queued_messages(item["session_id"])
            except Exception:
                logger.exception("后台任务续跑失败：task=%s", task_id)
                self._store.set_task_continuation_state(task_id, "pending")
        return processed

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

    # —— 工作区（会话分组 + 工具根目录）——

    def _workspace_root_for_session(self, session_id: str) -> Path:
        workspace_id = self._store.get_session_workspace(session_id)
        if workspace_id:
            workspace = self._store.get_workspace(workspace_id)
            if workspace is not None:
                return Path(workspace.root)
        return self._default_root

    def list_workspaces(self) -> list[Workspace]:
        return self._store.list_workspaces()

    def get_workspace(self, workspace_id: str) -> Workspace | None:
        return self._store.get_workspace(workspace_id)

    def get_session_workspace(self, session_id: str) -> str | None:
        return self._store.get_session_workspace(session_id)

    def rename_workspace(self, workspace_id: str, name: str) -> bool:
        cleaned = (name or "").strip()
        if not cleaned or self._store.get_workspace(workspace_id) is None:
            return False
        self._store.rename_workspace(workspace_id, cleaned)
        return True

    def _default_workspace_name(self) -> str:
        """默认工作区按目录名命名（比“默认工作区”更贴近实际项目）。"""
        return self._default_root.resolve().name or "默认工作区"

    def default_workspace_id(self) -> str:
        """首个工作区即默认工作区；一个都没有时按默认根目录补建。"""
        workspaces = self._store.list_workspaces()
        if workspaces:
            return workspaces[0].id
        default = self._create_workspace_record(
            self._default_workspace_name(), self._default_root.resolve()
        )
        return default.id

    def bootstrap_workspaces(self) -> str:
        """确保至少有一个工作区，并把历史遗留（无所属）会话迁入默认工作区。

        在服务启动时调用：旧库升级后 ``workspace_id`` 为空的行会归到默认工作区，
        从而新前端能按工作区分组显示它们。若库中已有一个早先自动创建、仍叫
        “默认工作区”且根目录等于启动目录的工作区，则顺带按目录名重命名，避免
        前端一直显示无意义的“默认工作区”。
        """
        workspaces = self._store.list_workspaces()
        if workspaces:
            default = workspaces[0]
            # 早先版本自动创建的工作区被写死叫“默认工作区”。这里按它**自身根目录**
            # 的目录名重命名（不绑定服务器启动目录，避免从别处启动时改名失败）。
            if len(workspaces) == 1 and default.name == "默认工作区":
                name = Path(default.root).resolve().name or "默认工作区"
                if name != default.name:
                    self._store.rename_workspace(default.id, name)
                    default = self._store.get_workspace(default.id) or default
        else:
            default = self._create_workspace_record(
                self._default_workspace_name(), self._default_root.resolve()
            )
        for summary in self._store.list_sessions():
            if summary.workspace_id is None:
                self._store.set_session_workspace(summary.session_id, default.id)
        return default.id

    def create_workspace(self, name: str, root: str | Path) -> Workspace:
        """新建工作区：校验目录存在且（如配置了白名单）在白名单内。"""
        cleaned = (name or "").strip() or "未命名工作区"
        path = Path(str(root)).expanduser()
        if not path.is_absolute():
            path = self._default_root / path
        path = path.resolve()
        if not path.exists() or not path.is_dir():
            raise ConfigError(f"工作区目录不存在或不是目录: {root}")
        if self._allowed_roots and not any(
            path == allowed or path.is_relative_to(allowed)
            for allowed in self._allowed_roots
        ):
            allowed = "、".join(str(item) for item in self._allowed_roots)
            raise ConfigError(f"工作区目录必须位于允许范围内: {allowed}")
        return self._create_workspace_record(cleaned, path)

    # ------------------------------------------------------------------
    # 目录浏览：给前端「新建工作区」提供可视化选择目录的能力，免去手输绝对路径。
    # ------------------------------------------------------------------

    def _boundary_roots(self) -> list[Path]:
        """可用于校验的工作区根目录：配置了白名单则用白名单，否则用默认根目录。"""
        if self._allowed_roots:
            return [Path(item).expanduser().resolve() for item in self._allowed_roots]
        return [self._default_root.expanduser().resolve()]

    def _quick_locations(self) -> list[Path]:
        """前端「快速位置」列表：白名单，或默认根目录 + 用户主目录（去重）。"""
        if self._allowed_roots:
            return self._boundary_roots()
        locations = [self._default_root.expanduser().resolve()]
        with contextlib.suppress(OSError, RuntimeError):
            home = Path.home().resolve()
            if home not in locations:
                locations.append(home)
        return locations

    @staticmethod
    def _is_within(path: Path, roots: Sequence[Path]) -> bool:
        return any(path == root or path.is_relative_to(root) for root in roots)

    def _resolve_browse_target(
        self, path: str | Path | None, boundary: Sequence[Path]
    ) -> Path:
        if path is None or str(path).strip() == "":
            return boundary[0]
        raw = Path(str(path)).expanduser()
        if not raw.is_absolute():
            raw = boundary[0] / raw
        return raw.resolve()

    def _browse_parent(self, target: Path, boundary: Sequence[Path]) -> Path | None:
        """计算可返回的上级目录；白名单内不越过所在根目录。"""
        if not self._allowed_roots:
            return None if target.parent == target else target.parent
        if not self._is_within(target, boundary):
            joined = "、".join(str(item) for item in boundary)
            raise ConfigError(f"目录必须位于允许范围内: {joined}")
        containing = [root for root in boundary if self._is_within(target, [root])]
        edge = max(containing, key=lambda item: len(item.parts))
        return None if target == edge else target.parent

    def _directory_entry(
        self, item: os.DirEntry[str], boundary: Sequence[Path]
    ) -> DirectoryEntry | None:
        try:
            if not item.is_dir():
                return None
        except OSError:
            return None
        item_path = Path(item.path)
        # 白名单内，跳过指向范围外的符号链接等，避免“看得到却进不去”。
        if self._allowed_roots and not self._is_within(item_path.resolve(), boundary):
            return None
        return DirectoryEntry(name=item.name, path=str(item_path))

    def _list_subdirectories(
        self, target: Path, boundary: Sequence[Path]
    ) -> tuple[list[DirectoryEntry], bool]:
        entries: list[DirectoryEntry] = []
        try:
            with os.scandir(target) as iterator:
                for item in iterator:
                    entry = self._directory_entry(item, boundary)
                    if entry is not None:
                        entries.append(entry)
        except OSError as exc:
            raise ConfigError(f"无法读取目录: {exc}") from exc
        entries.sort(key=lambda entry: entry.name.lower())
        truncated = len(entries) > _MAX_DIRECTORY_ENTRIES
        return entries[:_MAX_DIRECTORY_ENTRIES], truncated

    def browse_directories(self, path: str | Path | None = None) -> DirectoryListing:
        """列出某个目录下的子目录，供前端可视化选择工作区目录。

        - ``path`` 为空时从可选的根目录开始（白名单首个，或默认根目录）；
        - 若配置了 ``allowed_roots``，只允许浏览白名单内的目录，且不允许向上越过
          所在的白名单根目录；
        - 只返回子目录（不含文件），按名称排序，单层最多 ``_MAX_DIRECTORY_ENTRIES`` 项。
        """
        boundary = self._boundary_roots()
        target = self._resolve_browse_target(path, boundary)
        if not target.exists() or not target.is_dir():
            raise ConfigError(f"目录不存在或不是目录: {path}")
        parent = self._browse_parent(target, boundary)
        entries, truncated = self._list_subdirectories(target, boundary)
        return DirectoryListing(
            path=str(target),
            parent=str(parent) if parent is not None else None,
            entries=entries,
            roots=[
                DirectoryEntry(name=root.name or str(root), path=str(root))
                for root in self._quick_locations()
            ],
            truncated=truncated,
        )

    def _create_workspace_record(self, name: str, path: Path) -> Workspace:
        workspace_id = uuid.uuid4().hex
        return self._store.create_workspace(workspace_id, name, str(path))

    def delete_workspace(self, workspace_id: str) -> bool:
        """删除工作区及其下所有会话；返回工作区是否存在过。"""
        if self._store.get_workspace(workspace_id) is None:
            return False
        with self._guard:
            removed = self._store.delete_workspace(workspace_id)
            for session_id in removed:
                self._sessions.pop(session_id, None)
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

    def get_title(self, session_id: str) -> str | None:
        """返回会话标题；未命名或会话不存在时返回 None。"""
        return self._store.get_title(session_id)

    def has_session(self, session_id: str) -> bool:
        """会话是否存在（已有历史或标题）。"""
        return self._store.exists(session_id)

    def set_title(self, session_id: str, title: str | None) -> None:
        """手动设置（或清除）会话标题。"""
        self._store.set_title(session_id, title)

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
        """强制根据首条用户消息重新生成标题并落盘；失败时返回 None。

        与自动命名走同一条**与会话解耦**的路径：只取 ``agent.first_user_text()``，
        用独立标题模型生成，不依赖 ``agent`` 的模型。调用方（``POST /title``）持有
        会话锁，保证读到稳定的首条用户消息。
        """
        return self.ensure_title_isolated(
            session_id,
            agent.first_user_text(),
            max_chars=max_chars,
            force=True,
        )

    def schedule_title(self, session_id: str, first_user_text: str | None) -> None:
        """在后台线程生成标题（不阻塞本次请求/SSE 流、不占会话锁）。

        标题与会话解耦，只依赖 ``first_user_text``；生成完成后写入该会话的标题列。
        失败静默（标题属附加信息）。
        """
        if not first_user_text or not first_user_text.strip():
            return
        threading.Thread(
            target=self._background_title,
            args=(session_id, first_user_text),
            name=f"mini-agent-title-{session_id[:8]}",
            daemon=True,
        ).start()

    def _background_title(self, session_id: str, first_user_text: str) -> None:
        try:
            self.ensure_title_isolated(session_id, first_user_text)
        except Exception:  # 后台任务失败不影响主流程
            logger.exception("后台生成会话标题失败：session=%s", session_id)

    def _get_title_model(self) -> ChatModel | None:
        """返回一个用于生成标题的**独立、不带工具**的模型（惰性构造并缓存）。

        该模型与任何会话的 Agent 都不共享可变状态（如工具开关），且固定取自应用级
        默认配置（``settings.model``），因此标题生成与“会话”完全解耦——不随某个会话
        运行期切换模型而变。无法构造时（如测试注入环境既无 settings 又未注入模型）
        返回 None，此时不生成标题。
        """
        with self._title_guard:
            if self._title_model_built:
                return self._title_model

        model: ChatModel | None = self._injected_title_model
        if model is None and self._settings is not None:
            try:
                # 直接构造，跳过 /models 窗口探测（标题不需要窗口信息）。
                model = OpenAICompatibleModel(
                    config=self._settings.model, tools=ToolRegistry()
                )
            except Exception:  # 构造失败则不生成标题
                logger.exception("构造标题模型失败")
                model = None

        with self._title_guard:
            self._title_model = model
            self._title_model_built = True
        return model

    def ensure_title_isolated(
        self,
        session_id: str,
        first_user_text: str | None,
        *,
        max_chars: int | None = None,
        force: bool = False,
    ) -> str | None:
        """仅凭首条用户消息生成标题并落盘，返回标题或 None。

        标题生成与具体会话解耦：用独立的无工具模型、只消费 ``first_user_text``，
        **不读取 Agent、不占用会话锁**，因此可以在流式回合结束后、锁外安全执行，
        既不拖住同会话的后续请求，也不会与下一轮生成竞态。会话在这里只出现两次：
        读取/写入该 ``session_id`` 的标题列（持久化）。``force=True`` 时忽略已有标题
        强制重新生成（供“重新生成标题”使用）。
        """
        if not force:
            try:
                existing = self._store.get_title(session_id)
            except Exception:  # 标题读取失败也不能影响主流程
                logger.exception("读取会话标题时出错：session=%s", session_id)
                existing = None
            if existing:
                return existing

        if not first_user_text or not first_user_text.strip():
            return None

        limit = (
            max_chars
            if max_chars is not None
            else (self._settings.agent.title_max_chars if self._settings else 20)
        )
        model = self._get_title_model()
        if model is None:
            return None
        try:
            title = generate_title(model, first_user_text, limit)
        except MiniAgentError:
            return None
        except Exception:  # 标题生成失败不能影响主流程
            logger.exception("生成会话标题时出错：session=%s", session_id)
            return None
        try:
            self._store.set_title(session_id, title)
        except Exception:  # 落盘失败也不能影响主流程
            logger.exception("保存会话标题时出错：session=%s", session_id)
            return None
        return title

    def reset(self, session_id: str) -> None:
        session = self.get(session_id)
        with session.lock:
            session.agent.reset()
            self.save(session_id, session.agent)

    def delete(self, session_id: str) -> bool:
        """删除会话（内存缓存 + 持久化）；返回是否确实存在过。"""
        existed = self.has_session(session_id)
        with self._guard:
            self._sessions.pop(session_id, None)
        self._store.delete(session_id)
        return existed
