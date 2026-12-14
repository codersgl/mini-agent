"""会话标题服务：与会话解耦的标题生成（独立无工具模型 + 锁外执行）。"""

from __future__ import annotations

import logging
import threading

from ...bootstrap import build_model
from ...core.agent import Agent, generate_title
from ...core.config import Settings
from ...core.errors import MiniAgentError
from ...core.history import SessionStore
from ...core.model import ChatModel
from ...tools import ToolRegistry

logger = logging.getLogger(__name__)


class TitleService:
    """会话标题的读取/写入与生成（原 SessionManager 的标题部分）。"""

    def __init__(
        self,
        store: SessionStore,
        settings: Settings | None = None,
        title_model: ChatModel | None = None,
    ) -> None:
        self._store = store
        self._settings = settings
        # 标题生成与具体会话解耦：只需要「首条用户消息 + 一个模型」。
        # 优先用注入的独立模型（测试用）；否则用应用默认配置构造一个不带工具的
        # 独立模型（与主 Agent 不共享可变状态，如工具开关）。惰性构造并缓存。
        self._injected_title_model = title_model
        self._title_model: ChatModel | None = None
        self._title_model_built = False
        self._title_guard = threading.Lock()

    def get_title(self, session_id: str) -> str | None:
        """返回会话标题；未命名或会话不存在时返回 None。"""
        return self._store.get_title(session_id)

    def set_title(self, session_id: str, title: str | None) -> None:
        """手动设置（或清除）会话标题。"""
        self._store.set_title(session_id, title)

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
                # 走组合根的 build_model：provider 校验与主模型同一条路径；
                # detect_window=False 跳过 /models 窗口探测（标题不需要窗口信息）。
                model, _ = build_model(
                    self._settings,
                    self._settings.model.provider.name,
                    self._settings.model.model_name,
                    ToolRegistry(),
                    detect_window=False,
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
