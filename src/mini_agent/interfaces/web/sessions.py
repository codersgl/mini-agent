"""Web 层的会话管理：一个 session_id 对应一个 Agent 和一把锁。

``Agent`` 持有可变历史，不能跨会话共享；同一会话的并发请求必须串行执行，
否则历史会交错。持久化由 :class:`HistoryStore` 在 ``run`` 之外完成。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from ...bootstrap import build_agent, build_model
from ...core.agent import Agent
from ...core.config import Settings
from ...core.errors import ConfigError, MiniAgentError
from ...core.history import HistoryStore, SessionSummary
from ...core.model import ChatModel
from ...tools import ToolRegistry

logger = logging.getLogger(__name__)

AgentFactory = Callable[..., Agent]
# (tools, provider_name, model_name) -> (model, context_window)
ModelBuilder = Callable[[ToolRegistry, str, str], tuple[ChatModel, int]]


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
        model_builder: ModelBuilder | None = None,
    ) -> None:
        self._store = store
        self._settings = settings
        self._factory = factory
        self._model_builder = model_builder
        self._sessions: dict[str, Session] = {}
        self._guard = threading.Lock()

    @property
    def settings(self) -> Settings | None:
        """底层配置（可能为 None，例如测试注入的假模型）。"""
        return self._settings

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

    def create(self, session_id: str) -> None:
        """持久化一个空会话，使其立刻出现在会话列表中。

        新建会话后、首个消息尚未产生前，若不落盘，``GET /sessions`` 就看不到它；
        此时一旦切换到别的会话，就再也回不到这个新会话（看起来“凭空消失”）。
        这里先写入一条空历史，保证新会话从创建那一刻起就可见、可切换。
        """
        self._store.save(session_id, [])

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

    def ensure_title(
        self,
        session_id: str,
        agent: Agent,
        *,
        max_chars: int | None = None,
    ) -> str | None:
        """已有标题则直接返回，否则根据首条用户消息生成并落盘。

        调用方需持有该会话的锁。返回 None 表示暂无法生成（如还没有用户消息，
        或模型出错）——标题属于附加信息，失败不影响主流程。
        """
        try:
            existing = self._store.get_title(session_id)
        except Exception:  # 标题读取失败也不能影响主流程
            logger.exception("读取会话标题时出错：session=%s", session_id)
            existing = None
        if existing:
            return existing
        return self.regenerate_title(session_id, agent, max_chars=max_chars)

    def regenerate_title(
        self,
        session_id: str,
        agent: Agent,
        *,
        max_chars: int | None = None,
    ) -> str | None:
        """强制根据首条用户消息重新生成标题并落盘；失败时返回 None。"""
        try:
            title = agent.suggest_title(max_chars=max_chars)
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
