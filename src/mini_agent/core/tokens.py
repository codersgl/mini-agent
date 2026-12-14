"""上下文用量估算：不依赖分词库的近似实现。

真实 token 数取决于具体模型的 tokenizer；这里用字符级启发式给出稳定、
可解释的估算值，作为拿不到 provider 实际用量时的兜底。展示用量时
``Agent`` 会优先采用模型返回的真实 token 数（见 ``TokenUsage``）。
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

from .messages import (
    AssistantMessage,
    Context,
    SummaryMessage,
    ToolResponse,
    UserMessage,
)

# 每条消息除内容外的角色/分隔符开销。
_MESSAGE_OVERHEAD = 4

# 一张图片的近似 token 开销。真实值取决于分辨率与模型，这里取一个稳定的
# 经验常量，避免把庞大的 base64 字符按文本分词而严重高估上下文用量。
_IMAGE_TOKENS = 800

# 按字符类别批量计价（用 C 层正则扫描，避免逐字符 Python 循环，长文本快数倍）：
# - CJK / 假名 / 韩文 / 全角符号大致 1 token/字；
# - 换行、制表符按 0.5 计；
# - ASCII 字母、数字与空格约 1 token/4 字符（0.25）；
# - 其余（ASCII 标点、符号、emoji 等）约 0.5 token/字，贴近真实分词、避免低估代码/JSON。
_CJK_RE = re.compile(
    "[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7a3\uf900-\ufaff\uff00-\uffef]"
)
_WHITESPACE_RE = re.compile(r"[\n\r\t]")
_ASCII_WORD_RE = re.compile(r"[0-9A-Za-z ]")


def estimate_tokens(text: str | None) -> int:
    """估算一段文本的 token 数（见上方字符类别说明）。"""
    if not text:
        return 0
    length = len(text)
    cjk = len(_CJK_RE.findall(text))
    whitespace = len(_WHITESPACE_RE.findall(text))
    ascii_word = len(_ASCII_WORD_RE.findall(text))
    other = length - cjk - whitespace - ascii_word
    total = cjk * 1.0 + whitespace * 0.5 + ascii_word * 0.25 + other * 0.5
    return max(1, math.ceil(total))


def _message_tokens(message: Context) -> int:
    tokens = estimate_tokens(message.content) + _MESSAGE_OVERHEAD
    if isinstance(message, UserMessage) and message.attachments:
        tokens += _IMAGE_TOKENS * len(message.attachments)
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
