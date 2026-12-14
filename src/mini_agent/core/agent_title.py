"""Agent 的标题生成（从 agent.py 拆出的职责分片）。

``suggest_title`` 复用当前模型（临时关闭工具）生成标题；``generate_title`` 是
与会话解耦的纯函数入口，供接口层在锁外用独立模型复用同一套提示词。
"""

from __future__ import annotations

from .agent_compaction import plain_completion
from .agent_state import AgentState
from .errors import MiniAgentError
from .messages import Context, SystemMessage, UserMessage
from .model import ChatModel

TITLE_SYSTEM_PROMPT = (
    "你是一个对话命名助手。请根据用户的第一条消息，为这次对话取一个简短的标题。"
)
TITLE_INSTRUCTION = (
    "请为下面这条用户消息生成一个标题。要求：\n"
    "1. 概括对话主题，简洁、具体，让人一眼看出在聊什么。\n"
    "2. 不超过 {max_chars} 个字符，不要以标点结尾。\n"
    "3. 只输出标题本身，不要加引号、解释或任何多余内容。\n"
    "4. 不要调用任何工具。\n\n"
    "用户消息：\n{message}"
)
TITLE_INPUT_MAX_CHARS = 1000
_QUOTE_CHARS = "\"'`“”‘’《》「」"
_TRAILING_PUNCT = "。．.！!？?；;，,、 "


def _truncate_text(text: str, limit: int) -> str:
    """把过长文本截断到 ``limit`` 个字符，超出时追加省略号。"""
    if limit > 0 and len(text) > limit:
        return text[:limit].rstrip() + "…"
    return text


def build_title_prompt(first_user_text: str, max_chars: int) -> list[Context]:
    """构造“生成标题”的提示词；首条消息过长时先截断再喂给模型。

    抽成独立函数，便于在会话锁之外用**独立模型**生成标题时复用同一套提示词，
    不依赖 Agent 实例的可变状态。
    """
    snippet = _truncate_text(first_user_text.strip(), TITLE_INPUT_MAX_CHARS)
    return [
        SystemMessage(content=TITLE_SYSTEM_PROMPT),
        UserMessage(
            content=TITLE_INSTRUCTION.format(max_chars=max_chars, message=snippet)
        ),
    ]


def clean_title(raw: str, max_chars: int) -> str:
    """清洗模型返回的标题：去引号、折叠空白、去掉结尾标点并限长。"""
    text = (raw or "").strip()
    text = text.strip(_QUOTE_CHARS).strip()
    text = " ".join(text.split())
    text = text.rstrip(_TRAILING_PUNCT).strip()
    chars = list(text)
    if max_chars > 0 and len(chars) > max_chars:
        text = "".join(chars[:max_chars]).strip()
    return text


def generate_title(model: ChatModel, first_user_text: str, max_chars: int) -> str:
    """仅凭「首条用户消息 + 一个模型」生成标题（与会话/历史/锁无关的纯函数）。

    这是标题生成与“会话”解耦后的核心入口：调用方自己决定用哪个模型、负责把
    结果落盘；本函数不读取任何 Agent 状态。模型应不带工具（标题无需工具）。
    空标题抛 :class:`MiniAgentError`，由调用方决定是否忽略。
    """
    response = model(build_title_prompt(first_user_text, max_chars))
    title = clean_title(getattr(response, "content", "") or "", max_chars)
    if not title:
        raise MiniAgentError("模型没有返回可用的标题")
    return title


class AgentTitle:
    """会话标题：从首条用户消息生成简短标题（不改历史）。"""

    def __init__(self, state: AgentState) -> None:
        self._state = state

    def first_user_text(self) -> str | None:
        """返回首条有内容的用户消息文本；没有则返回 ``None``。

        生成标题只需要这一条消息，单独抽出来便于在“锁外”用独立模型生成标题，
        无需触碰 Agent 的可变历史。
        """
        for message in self._state.history:
            if isinstance(message, UserMessage) and message.content.strip():
                return message.content.strip()
        return None

    def suggest_title(self, max_chars: int | None = None) -> str:
        """根据首条用户消息生成一个简短标题；不改变会话历史。

        复用当前模型（生成时临时关闭工具），失败时抛 :class:`MiniAgentError`，
        由接口层决定是否落盘或忽略。``max_chars`` 为空时使用配置项
        ``title_max_chars``。
        """
        limit = (
            max_chars if max_chars is not None else self._state.config.title_max_chars
        )
        first = self.first_user_text()
        if first is None:
            raise MiniAgentError("没有可用于生成标题的用户消息")

        prompt = build_title_prompt(first, limit)
        response = plain_completion(self._state, prompt)
        title = clean_title(response.content, limit)
        if not title:
            raise MiniAgentError("模型没有返回可用的标题")
        return title
