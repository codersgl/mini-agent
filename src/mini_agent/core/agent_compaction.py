"""Agent 的上下文压缩（从 agent.py 拆出的职责分片）。

包含 ``compact`` 及摘要调用所需的小工具：轮次切分（``_split_turns``）与
对话转写（``_render_transcript``）。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass

from .agent_state import AgentState
from .agent_usage import AgentContextUsage
from .errors import MiniAgentError
from .messages import (
    AssistantMessage,
    Context,
    NotificationMessage,
    SummaryMessage,
    SystemMessage,
    ToolResponse,
    UserMessage,
)
from .model import ToolControlModel
from .tokens import ContextUsage


@dataclass(kw_only=True)
class CompactResult:
    """一次上下文压缩的结果；``compacted`` 为 False 表示无需压缩。"""

    compacted: bool
    summarized_turns: int
    kept_turns: int
    before: ContextUsage
    after: ContextUsage
    summary: str = ""


COMPACT_SYSTEM_PROMPT = (
    "你是一个对话压缩器。你会收到一段对话记录，请把其中仍然有用的信息"
    "压缩成可供后续对话继续使用的摘要。"
)

COMPACT_INSTRUCTION = (
    "请将下面的历史对话压缩成简洁的摘要。要求：\n"
    "1. 保留用户的目标与偏好、已达成的结论、关键文件路径、执行过的命令及重要输出。\n"
    "2. 列出仍未完成的待办事项。\n"
    "3. 不要编造信息，不要寒暄，不要重复无关细节。\n"
    "4. 不要调用任何工具，直接输出摘要正文。"
)

SUMMARY_PREFIX = "以下是此前对话的压缩摘要，供继续对话参考："


def _split_turns(messages: Sequence[Context]) -> list[list[Context]]:
    """按用户消息/摘要边界切分轮次，保证工具调用与结果不被拆开。"""
    turns: list[list[Context]] = []
    for message in messages:
        if message.type in ("user", "summary", "notification") or not turns:
            turns.append([message])
        else:
            turns[-1].append(message)
    return turns


def _render_transcript(messages: Sequence[Context]) -> str:
    blocks: list[str] = []
    for message in messages:
        if isinstance(message, ToolResponse):
            blocks.append(f"[工具结果 {message.tool_call_id}]\n{message.content}")
        elif isinstance(message, AssistantMessage):
            if message.content:
                blocks.append(f"[助手]\n{message.content}")
            blocks.extend(
                f"[助手请求工具 {call.tool_name}] "
                f"{json.dumps(call.params, ensure_ascii=False)}"
                for call in message.tool_calls
            )
        elif isinstance(message, SummaryMessage):
            blocks.append(f"[历史摘要]\n{message.content}")
        elif isinstance(message, NotificationMessage):
            blocks.append(f"[系统通知]\n{message.content}")
        elif isinstance(message, UserMessage):
            blocks.append(f"[用户]\n{message.content}")
        else:
            blocks.append(f"[{message.type}]\n{message.content}")
    return "\n\n".join(blocks)


def plain_completion(state: AgentState, prompt: Sequence[Context]) -> AssistantMessage:
    """纯粹要文本的调用（摘要、标题）：支持时临时关闭工具。

    避免模型在生成摘要或标题时又发起工具调用。
    """
    tool_control = state.model if isinstance(state.model, ToolControlModel) else None
    if tool_control is not None:
        tool_control.set_tools_enabled(False)
    try:
        return state.model(prompt)
    finally:
        if tool_control is not None:
            tool_control.set_tools_enabled(True)


class AgentCompaction:
    """上下文压缩：按轮次摘要较早对话，保留最近若干轮原文。"""

    def __init__(self, state: AgentState, usage: AgentContextUsage) -> None:
        self._state = state
        self._usage = usage

    def compact(self, keep_recent: int | None = None) -> CompactResult:
        """用模型把较早的对话压缩成摘要，保留最近若干轮原文。

        轮次以用户消息为边界，避免把一次工具调用和它的结果拆开。
        摘要以 ``SummaryMessage`` 保存：既参与后续模型请求，也不会在界面上
        伪装成用户发言。
        """
        before = self._usage.context_usage()
        turns = _split_turns(self._state.history[1:])
        keep = max(1, keep_recent or self._state.config.compact_keep_recent)
        if len(turns) <= keep:
            return CompactResult(
                compacted=False,
                summarized_turns=0,
                kept_turns=len(turns),
                before=before,
                after=before,
            )

        older_turns = turns[:-keep]
        older = [message for turn in older_turns for message in turn]
        recent = [message for turn in turns[-keep:] for message in turn]
        summary = self._summarize(older)

        self._state.replace_history(
            [
                self._state.system_prompt,
                SummaryMessage(content=f"{SUMMARY_PREFIX}\n\n{summary}"),
                *recent,
            ]
        )
        self._state.context_usage_snapshot = None
        after = self._usage.context_usage()
        return CompactResult(
            compacted=True,
            summarized_turns=len(older_turns),
            kept_turns=keep,
            before=before,
            after=after,
            summary=summary,
        )

    def _summarize(self, messages: Sequence[Context]) -> str:
        transcript = _render_transcript(messages)
        prompt = [
            SystemMessage(content=COMPACT_SYSTEM_PROMPT),
            UserMessage(
                content=f"{COMPACT_INSTRUCTION}\n\n--- 对话记录 ---\n{transcript}"
            ),
        ]
        response = plain_completion(self._state, prompt)
        summary = (response.content or "").strip()
        if not summary:
            raise MiniAgentError("模型没有返回可用的摘要，上下文未压缩")
        return summary
