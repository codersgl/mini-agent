"""上下文用量估算：不依赖分词库的近似实现。

真实 token 数取决于具体模型的 tokenizer；这里用字符级启发式给出稳定、
可解释的估算值，作为拿不到 provider 实际用量时的兜底。展示用量时
``Agent`` 会优先采用模型返回的真实 token 数（见 ``TokenUsage``）。
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass

from .messages import AssistantMessage, Context, SummaryMessage, ToolResponse

# 每条消息除内容外的角色/分隔符开销。
_MESSAGE_OVERHEAD = 4


def _char_cost(character: str) -> float:
    """单字符的 token 估算成本。

    - CJK / 全角字符大致 1 token/字；
    - ASCII 字母、数字与空格约 1 token/4 字符；
    - ASCII 标点与符号（代码、JSON 里很密集）约占 0.5 token/字，
      更接近真实分词，避免低估代码/JSON；
    - 换行、制表符按 0.5 计。
    """
    code = ord(character)
    if (
        0x3040 <= code <= 0x30FF  # 日文假名
        or 0x3400 <= code <= 0x4DBF  # CJK 扩展 A
        or 0x4E00 <= code <= 0x9FFF  # CJK 基本区
        or 0xAC00 <= code <= 0xD7A3  # 韩文
        or 0xF900 <= code <= 0xFAFF  # CJK 兼容
        or 0xFF00 <= code <= 0xFFEF  # 全角符号
    ):
        return 1.0
    if character in "\n\r\t":
        return 0.5
    if character.isascii() and (character.isalnum() or character == " "):
        return 0.25
    # ASCII 标点/符号，以及少量非 ASCII 符号（如 emoji 之外的重音字母）。
    return 0.5


def estimate_tokens(text: str | None) -> int:
    """估算一段文本的 token 数。"""
    if not text:
        return 0
    total = sum(_char_cost(character) for character in text)
    # 换行、空白也按少量开销计入，避免超长单行被低估。
    return max(1, math.ceil(total))


def _message_tokens(message: Context) -> int:
    tokens = estimate_tokens(message.content) + _MESSAGE_OVERHEAD
    if isinstance(message, AssistantMessage):
        tokens += estimate_tokens(message.reasoning_content)
        for call in message.tool_calls:
            tokens += estimate_tokens(call.tool_name)
            tokens += estimate_tokens(
                json.dumps(call.params, ensure_ascii=False, sort_keys=True)
            )
    elif isinstance(message, (ToolResponse, SummaryMessage)):
        # tool_call_id / 摘要标记等元数据的固定开销。
        tokens += _MESSAGE_OVERHEAD
    return tokens


def estimate_context_tokens(messages: Sequence[Context]) -> int:
    """估算整段上下文的 token 数。"""
    return sum(_message_tokens(message) for message in messages)


@dataclass(kw_only=True)
class TokenUsage:
    """provider 返回的一次调用真实用量（OpenAI 兼容 ``usage`` 字段）。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(kw_only=True)
class ContextUsage:
    """一次上下文用量快照，``to_dict`` 可直接 JSON 化。"""

    tokens: int
    limit: int

    @property
    def percent(self) -> float:
        if self.limit <= 0:
            return 0.0
        return round(min(100.0, self.tokens / self.limit * 100), 1)

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.tokens)

    def to_dict(self) -> dict[str, float | int]:
        return {"tokens": self.tokens, "limit": self.limit, "percent": self.percent}
