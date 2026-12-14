"""OpenAI 兼容的模型适配器：把 ChatModel 端口映射到 openai SDK。"""

from __future__ import annotations

import contextlib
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
    NotificationMessage,
    SummaryMessage,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
from ..core.model import MessageDone, ModelEvent, ModelInfo, ReasoningChunk, TextChunk
from ..core.tokens import TokenUsage
from ..tools import ToolRegistry


def _parse_args(raw: str) -> dict[str, Any]:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"__error__": f"invalid JSON arguments: {raw[:200]}"}


def _token_usage(raw: Any) -> TokenUsage | None:
    """把 SDK 的 ``usage`` 对象转成 :class:`TokenUsage`；缺失时返回 None。"""
    if raw is None:
        return None
    prompt = int(getattr(raw, "prompt_tokens", 0) or 0)
    completion = int(getattr(raw, "completion_tokens", 0) or 0)
    total = int(getattr(raw, "total_tokens", 0) or (prompt + completion))
    if prompt <= 0 and completion <= 0 and total <= 0:
        return None
    return TokenUsage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
    )


def _model_field(info: Any, name: str) -> Any:
    """从 ``/models`` 返回的单个模型对象里读字段（属性 / dict / model_dump 均可）。"""
    if isinstance(info, dict):
        return info.get(name)
    value = getattr(info, name, None)
    if value is not None:
        return value
    dump = getattr(info, "model_dump", None)
    if callable(dump):
        try:
            return dump().get(name)
        except Exception:  # noqa: BLE001 - 探测失败按未知处理
            return None
    return None


def _positive_int_or_none(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _string_tuple(value: Any) -> tuple[str, ...]:
    if isinstance(value, (list, tuple)):
        return tuple(item for item in value if isinstance(item, str))
    return ()


def _extract_model_info(info: Any) -> ModelInfo | None:
    """把 ``/models`` 的模型元数据解析成 :class:`ModelInfo`。

    除 ``context_window`` 外，DeepSeek 新模型（DeepSeek-V4.1-Flash-1214 起）的
    元数据还带 ``max_output_tokens``、``input_modalities`` 与 ``effort`` 档位。
    不同网关字段形态不一：可能是对象属性、``model_dump()`` 或普通 dict；
    缺字段时对应值留空。
    """
    if info is None:
        return None
    effort = _model_field(info, "effort")
    default_effort = _model_field(effort, "default_level")
    return ModelInfo(
        context_window=_positive_int_or_none(_model_field(info, "context_window")),
        max_output_tokens=_positive_int_or_none(
            _model_field(info, "max_output_tokens")
        ),
        input_modalities=_string_tuple(_model_field(info, "input_modalities")),
        output_modalities=_string_tuple(_model_field(info, "output_modalities")),
        effort_levels=_string_tuple(_model_field(effort, "supported_levels")),
        default_effort=default_effort if isinstance(default_effort, str) else None,
    )


def _extract_context_window(info: Any) -> int | None:
    """从 ``/models`` 返回的模型信息里取出 ``context_window``。"""
    parsed = _extract_model_info(info)
    return parsed.context_window if parsed is not None else None


def _delta_reasoning(delta: Any) -> str:
    """从流式增量里取出思考文本（DeepSeek/部分网关字段命名不一）。"""
    reasoning = getattr(delta, "reasoning_content", None) or getattr(
        delta, "reasoning", None
    )
    return reasoning if isinstance(reasoning, str) else ""


def _accumulate_tool_calls(pending: dict[int, dict[str, str]], calls: Any) -> None:
    """把流式分片里的工具调用增量合并到 ``pending``（按 index 归并分片）。"""
    for call in calls or []:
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
        # 最近一次调用的真实 token 用量；provider 未返回时为 None。
        self.last_usage: TokenUsage | None = None
        # 正在迭代的底层流对象，供 :meth:`abort` 从其它线程关闭以解除阻塞。
        self._active_stream: Any = None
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

    def abort(self) -> None:
        """从其它线程强制关闭当前正在读取的流，用于用户中断。

        关闭底层 HTTP 响应会让阻塞在 ``for chunk in stream`` 上的调用尽快抛错，
        从而让主循环得以退出，而不是干等到下一个分片。
        """
        stream = self._active_stream
        if stream is not None:
            # 关闭竞态（已关闭/已结束）可忽略。
            with contextlib.suppress(Exception):
                stream.close()

    def _fetch_model_record(self) -> Any:
        """向 provider 的 ``/models`` 取当前模型的原始记录；取不到返回 None。"""
        client = self.client
        with_options = getattr(client, "with_options", None)
        if callable(with_options):
            # 用较短的超时探测元数据，避免网络异常时拖慢启动。
            try:
                client = with_options(timeout=10.0, max_retries=0)
            except Exception:  # noqa: BLE001 - 保持原 client
                client = self.client

        info: Any = None
        try:
            info = client.models.retrieve(self.model_name)
        except Exception:  # noqa: BLE001 - 尝试 list 兜底
            info = None
        if info is None:
            try:
                listing = client.models.list()
            except Exception:  # noqa: BLE001 - 无法探测，交给上层回退
                return None
            info = next(
                (
                    item
                    for item in getattr(listing, "data", []) or []
                    if getattr(item, "id", None) == self.model_name
                ),
                None,
            )
        return info

    def fetch_model_info(self) -> ModelInfo | None:
        """向 provider 查询当前模型的元数据。

        优先 ``models.retrieve``，失败再退回 ``models.list`` 中查找。DeepSeek
        的 ``/models`` 会返回 ``context_window``、``max_output_tokens``、
        ``input_modalities`` 与 ``effort`` 档位等能力声明（如 V4.1-Flash-1214）。
        部分网关不返回元数据或接口不可用时返回 None，交由上层回退。
        """
        return _extract_model_info(self._fetch_model_record())

    def fetch_context_window(self) -> int | None:
        """向 provider 查询当前模型的上下文窗口（tokens）。"""
        info = self.fetch_model_info()
        return info.context_window if info is not None else None

    def __call__(self, messages: Sequence[Context]) -> AssistantMessage:
        self.last_usage = None
        resp = self.client.chat.completions.create(**self._payload(messages))
        self.last_usage = _token_usage(getattr(resp, "usage", None))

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
        self.last_usage = None
        stream = self.client.chat.completions.create(
            **self._payload(messages),
            stream=True,
            # OpenAI / DeepSeek 兼容：附带真实 usage，用于准确统计上下文用量。
            stream_options={"include_usage": True},
        )
        self._active_stream = stream
        parts: list[str] = []
        reasoning_parts: list[str] = []
        pending: dict[int, dict[str, str]] = {}

        try:
            for chunk in stream:
                # usage 通常出现在 choices 为空的最后一个分块上，需先于 choices 判断。
                usage = _token_usage(getattr(chunk, "usage", None))
                if usage is not None:
                    self.last_usage = usage
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                reasoning = _delta_reasoning(delta)
                if reasoning:
                    reasoning_parts.append(reasoning)
                    yield ReasoningChunk(text=reasoning)
                if delta.content:
                    parts.append(delta.content)
                    yield TextChunk(text=delta.content)
                _accumulate_tool_calls(pending, delta.tool_calls)
        finally:
            self._active_stream = None
            with contextlib.suppress(Exception):
                stream.close()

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
        elif isinstance(c, UserMessage):
            out.append({"role": "user", "content": _user_content(c)})
        elif isinstance(c, NotificationMessage):
            # 系统通知以带前缀的 user 角色下发给模型（OpenAI 只有固定几种 role）。
            out.append({"role": "user", "content": f"[系统通知]\n{c.content}"})
        else:
            out.append({"role": c.type, "content": c.content})
    return out


def _image_url_part(media_type: str, data: str) -> dict[str, Any]:
    return {
        "type": "image_url",
        "image_url": {"url": f"data:{media_type};base64,{data}"},
    }


def _user_content(message: UserMessage) -> str | list[dict[str, Any]]:
    """纯文本用户消息保持字符串；带图片时构造 OpenAI 多模态 parts 列表。"""
    if not message.attachments:
        return message.content
    parts: list[dict[str, Any]] = []
    if message.content:
        parts.append({"type": "text", "text": message.content})
    parts.extend(
        _image_url_part(image.media_type, image.data) for image in message.attachments
    )
    return parts
