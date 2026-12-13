"""OpenAI 兼容的模型客户端。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Protocol, cast

from openai import Omit, OpenAI
from openai.types.chat import (
    ChatCompletionMessageParam,
    ChatCompletionToolParam,
)

from .config import ModelConfig
from .messages import AssistantMessage, Context, ToolRequest, ToolResponse
from .tools import ToolRegistry


class ChatModel(Protocol):
    """Agent 依赖的最小模型接口，便于测试和替换实现。"""

    def __call__(self, messages: Sequence[Context]) -> AssistantMessage: ...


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
        self.tools = tools or ToolRegistry()
        self.client = OpenAI(
            base_url=config.provider.base_url,
            api_key=config.provider.api_key,
            timeout=config.provider.timeout,
            max_retries=config.provider.max_retries,
        )

    def __call__(self, messages: Sequence[Context]) -> AssistantMessage:
        schemas = cast(list[ChatCompletionToolParam], self.tools.schemas())
        resp = self.client.chat.completions.create(
            model=self.model_name,
            messages=cast(list[ChatCompletionMessageParam], _to_wire(messages)),
            tools=schemas if schemas else Omit(),
            tool_choice="auto" if schemas else Omit(),
        )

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
        return AssistantMessage(
            content=msg.content or "",
            tool_calls=tool_calls,
        )


def _to_wire(ctxs: Sequence[Context]) -> list[dict[str, Any]]:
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
            out.append(msg)
        else:
            out.append({"role": c.type, "content": c.content})
    return out
