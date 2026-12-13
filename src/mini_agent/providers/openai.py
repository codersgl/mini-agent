"""OpenAI 兼容的模型适配器：把 ChatModel 端口映射到 openai SDK。"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from typing import Any, cast

from openai import Omit, OpenAI
from openai.types.chat import (
    ChatCompletionMessageParam,
    ChatCompletionToolParam,
)

from ..core.config import ModelConfig
from ..core.messages import (
    AssistantMessage,
    Context,
    SummaryMessage,
    ToolRequest,
    ToolResponse,
)
from ..core.model import MessageDone, ModelEvent, ReasoningChunk, TextChunk
from ..tools import ToolRegistry


def _parse_args(raw: str) -> dict[str, Any]:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"__error__": f"invalid JSON arguments: {raw[:200]}"}


class OpenAICompatibleModel:
    def __init__(
        self,
        config: ModelConfig,
        tools: ToolRegistry | None = None,
    ) -> None:
        self.model_name = config.model_name
        self.provider_name = config.provider.name
        self.tools = tools or ToolRegistry()
        self.reasoning_effort: str | None = None
        self._tools_enabled = True
        self.client = OpenAI(
            base_url=config.provider.base_url,
            api_key=config.provider.api_key,
            timeout=config.provider.timeout,
            max_retries=config.provider.max_retries,
        )

    def set_reasoning_effort(self, effort: str | None) -> None:
        """运行期调整思考强度；``None`` 表示不传该参数、沿用模型默认。"""
        self.reasoning_effort = effort

    def set_tools_enabled(self, enabled: bool) -> None:
        """临时关闭/恢复工具；上下文压缩时只需要纯文本摘要。"""
        self._tools_enabled = enabled

    def __call__(self, messages: Sequence[Context]) -> AssistantMessage:
        resp = self.client.chat.completions.create(**self._payload(messages))

        msg = resp.choices[0].message
        tool_calls = [
            ToolRequest(
                id=tc.id,
                tool_name=tc.function.name,
                params=_parse_args(tc.function.arguments or "{}"),
            )
            for tc in (msg.tool_calls or [])
            if tc.type == "function"
        ]
        reasoning = getattr(msg, "reasoning_content", None)
        return AssistantMessage(
            content=msg.content or "",
            tool_calls=tool_calls,
            reasoning_content=reasoning if isinstance(reasoning, str) else "",
        )

    def stream(self, messages: Sequence[Context]) -> Iterator[ModelEvent]:
        """增量输出文本，最后给出带工具调用的完整消息。"""
        stream = self.client.chat.completions.create(
            **self._payload(messages), stream=True
        )
        parts: list[str] = []
        reasoning_parts: list[str] = []
        pending: dict[int, dict[str, str]] = {}

        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            reasoning = getattr(delta, "reasoning_content", None) or getattr(
                delta, "reasoning", None
            )
            if isinstance(reasoning, str) and reasoning:
                reasoning_parts.append(reasoning)
                yield ReasoningChunk(text=reasoning)
            if delta.content:
                parts.append(delta.content)
                yield TextChunk(text=delta.content)

            for call in delta.tool_calls or []:
                slot = pending.setdefault(
                    call.index or 0, {"id": "", "name": "", "arguments": ""}
                )
                if call.id:
                    slot["id"] = call.id
                if call.function is not None:
                    if call.function.name:
                        slot["name"] = call.function.name
                    if call.function.arguments:
                        slot["arguments"] += call.function.arguments

        tool_calls = [
            ToolRequest(
                id=slot["id"],
                tool_name=slot["name"],
                params=_parse_args(slot["arguments"]),
            )
            for _, slot in sorted(pending.items())
            if slot["name"]
        ]
        yield MessageDone(
            message=AssistantMessage(
                content="".join(parts),
                tool_calls=tool_calls,
                reasoning_content="".join(reasoning_parts),
            )
        )

    def _payload(self, messages: Sequence[Context]) -> dict[str, Any]:
        schemas = (
            cast(list[ChatCompletionToolParam], self.tools.schemas())
            if self._tools_enabled
            else []
        )
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": cast(
                list[ChatCompletionMessageParam],
                _to_wire(messages, include_reasoning=self.provider_name == "deepseek"),
            ),
            "tools": schemas if schemas else Omit(),
            "tool_choice": "auto" if schemas else Omit(),
        }
        if self.reasoning_effort:
            payload.update(self._reasoning_payload())
        return payload

    def _reasoning_payload(self) -> dict[str, Any]:
        """把统一的思考强度映射为 provider 参数。

        DeepSeek 的 OpenAI 格式用 ``thinking`` 开关关闭思考，思考强度则用
        ``reasoning_effort``；两者通过 ``extra_body`` 与顶层参数组合。
        """
        effort = self.reasoning_effort
        if not effort:
            return {}

        if self.provider_name == "deepseek":
            if effort == "none":
                return {"extra_body": {"thinking": {"type": "disabled"}}}
            return {
                "reasoning_effort": effort,
                "extra_body": {"thinking": {"type": "enabled"}},
            }

        return {"reasoning_effort": effort}


def _to_wire(
    ctxs: Sequence[Context], *, include_reasoning: bool = False
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in ctxs:
        if isinstance(c, ToolResponse):
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": c.tool_call_id,
                    "content": c.content,
                }
            )
        elif isinstance(c, AssistantMessage):
            msg: dict[str, Any] = {"role": "assistant", "content": c.content}
            if c.tool_calls:
                msg["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.tool_name,
                            "arguments": json.dumps(tc.params),
                        },
                    }
                    for tc in c.tool_calls
                ]
            if include_reasoning and c.reasoning_content:
                # DeepSeek 在请求携带 tools 时要求回传上一轮的思考内容。
                msg["reasoning_content"] = c.reasoning_content
            out.append(msg)
        elif isinstance(c, SummaryMessage):
            # 摘要并入 system 消息：部分 OpenAI 兼容 provider 只接受一条 system。
            if out and out[-1]["role"] == "system":
                out[-1]["content"] = f"{out[-1]['content']}\n\n{c.content}"
            else:
                out.append({"role": "system", "content": c.content})
        else:
            out.append({"role": c.type, "content": c.content})
    return out
