"""Agent 主循环：与具体 UI 无关，可被 CLI / Web / Desktop 复用。"""

from __future__ import annotations

import json
from collections.abc import Callable, Generator, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any, Protocol

from .cancel import Cancelled, CancelToken
from .config import AgentConfig, normalize_reasoning_effort
from .errors import MiniAgentError
from .events import (
    ReasoningDelta,
    RunEvent,
    RunFinished,
    TaskSubmitted,
    TaskSuspended,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
)
from .messages import (
    AssistantMessage,
    Context,
    ImageAttachment,
    NotificationMessage,
    SummaryMessage,
    SystemMessage,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
from .model import (
    ChatModel,
    MessageDone,
    ReasoningChunk,
    ReasoningEffortModel,
    StreamingChatModel,
    TextChunk,
    ToolControlModel,
)
from .tokens import (
    ContextUsage,
    TokenUsage,
    estimate_context_tokens,
    estimate_tokens,
)

INTERRUPTED_TOOL_RESULT = "工具调用被中断，未产生结果。"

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
# 生成标题时只取首条用户消息的前若干字符，避免超长首消息把标题提示词撑爆。
TITLE_INPUT_MAX_CHARS = 1000


@dataclass(kw_only=True)
class CompactResult:
    """一次上下文压缩的结果；``compacted`` 为 False 表示无需压缩。"""

    compacted: bool
    summarized_turns: int
    kept_turns: int
    before: ContextUsage
    after: ContextUsage
    summary: str = ""


class DeferredTaskPort(Protocol):
    """挂起型工具调用的调度端口（由接口层实现，core 不做 I/O）。

    ``schedule`` 负责把一次挂起调用登记成后台任务并返回 ``task_id``；
    Agent 会把这个 id 放进 :class:`TaskSuspended` 事件，并把该调的
    ``tool_call_id`` 留给之后的 ``resume`` 去配对 ``ToolResponse``。
    """

    def schedule(
        self, *, tool_call_id: str, tool_name: str, params: dict[str, Any]
    ) -> str: ...


class ToolLike(Protocol):
    """Agent 执行一次工具调用所需的最小形状（core 对工具的唯一依赖）。"""

    name: str

    def __call__(self, params: dict[str, Any]) -> str: ...

    def submitted_ack(self, task_id: str) -> str: ...


class ToolCatalog(Protocol):
    """Agent 需要的最小工具目录端口。

    core 只依赖这个结构化端口，不再 import ``tools.ToolRegistry`` 实现层；
    ``tools.base.ToolRegistry`` 天然满足它（结构类型）。
    """

    def get(self, name: str) -> ToolLike | None: ...

    def schemas(self) -> list[dict[str, Any]]: ...


class Agent:
    def __init__(
        self,
        model: ChatModel,
        tools: ToolCatalog,
        config: AgentConfig,
        history: Sequence[Context] | None = None,
        deferred: DeferredTaskPort | None = None,
    ) -> None:
        self.model = model
        self.tools = tools
        self._config = config
        # 挂起型工具调用（background_bash）的调度端口；None 时这类工具不可用。
        self._deferred_port: DeferredTaskPort | None = deferred
        self._system_prompt = SystemMessage(content=config.system_prompt)
        # 恢复历史时以当前配置的 system prompt 为准，丢弃旧的 system 消息。
        restored = [message for message in (history or []) if message.type != "system"]
        self._history: list[Context] = [self._system_prompt, *restored]
        self._reasoning_effort = normalize_reasoning_effort(config.reasoning_effort)
        self._apply_reasoning_effort()
        # 最近一次模型调用报告的真实上下文 tokens 与对应历史长度的不可变快照：
        # tuple(tokens, history_len) 一次赋值/一次读取，避免两个分字段被锁外读接口
        # 读到撕裂值。历史变化（新增/压缩/重置）即失效，回退启发式估算。
        self._context_usage_snapshot: tuple[int, int] | None = None
        # 工具 schema 的 token 开销是静态的，缓存一次即可，避免每次估算都重算。
        self._tool_schema_tokens_cache: int | None = None

    @property
    def history(self) -> list[Context]:
        """返回上下文快照，供接口层序列化或展示。"""
        return list(self._history)

    @property
    def context_window(self) -> int:
        """当前配置的上下文窗口大小（tokens）。"""
        return self._config.context_window

    @property
    def reasoning_effort(self) -> str | None:
        """当前思考强度；``None`` 表示使用模型默认行为。"""
        return self._reasoning_effort

    @property
    def model_name(self) -> str:
        """当前模型的名称（用于展示与设置回显）；未知时为空串。"""
        return str(getattr(self.model, "model_name", "") or "")

    @property
    def provider_name(self) -> str:
        """当前模型所属 provider 名称；未知时为空串。"""
        return str(getattr(self.model, "provider_name", "") or "")

    def set_deferred_task_port(self, port: DeferredTaskPort | None) -> None:
        """注入（或清除）挂起型工具调用的调度端口。"""
        self._deferred_port = port

    def set_reasoning_effort(self, effort: str | None) -> str | None:
        """设置思考强度并尽可能下传给模型，返回归一化后的值。"""
        normalized = normalize_reasoning_effort(effort)
        self._reasoning_effort = normalized
        self._apply_reasoning_effort()
        return normalized

    def set_model(self, model: ChatModel, *, context_window: int | None = None) -> None:
        """运行期替换底层模型（切换 provider / model 时用）。

        保留历史、工具与思考强度；可选地一并更新上下文窗口。替换后重置与旧模型
        相关的缓存（真实 token 用量、工具 schema 估算），避免用量显示错乱。
        """
        self.model = model
        if context_window is not None:
            self._config = replace(self._config, context_window=context_window)
        # 把当前思考强度同步给新模型（若其支持）。
        self._apply_reasoning_effort()
        self._context_usage_snapshot = None
        self._tool_schema_tokens_cache = None

    def context_usage(self) -> ContextUsage:
        """当前上下文占用的 tokens。

        优先采用模型返回的真实 ``usage``（prompt + completion，即下一轮请求
        大致要发送的规模）；拿不到时退回字符级估算，并把每次请求都会携带的
        工具 schema 一并计入，避免刚开始对话时严重低估。
        """
        return ContextUsage(
            tokens=self._current_context_tokens(),
            limit=self._config.context_window,
        )

    def _current_context_tokens(self) -> int:
        # 先取一次快照：读取可能在“生成进行中”被其它线程（锁外的读接口）调用，
        # 用快照保证不会读到正在被追加的半个列表。
        history = list(self._history)
        snapshot = self._context_usage_snapshot
        if snapshot is not None and snapshot[1] == len(history):
            return snapshot[0]
        return estimate_context_tokens(history) + self._tool_schema_tokens()

    def _tool_schema_tokens(self) -> int:
        """估算随每次请求发送的工具定义开销（没有工具时为 0）。结果静态，缓存一次。"""
        if self._tool_schema_tokens_cache is not None:
            return self._tool_schema_tokens_cache
        try:
            schemas = self.tools.schemas()
        except Exception:  # noqa: BLE001 - 估算失败不应影响主流程
            return 0
        self._tool_schema_tokens_cache = (
            estimate_tokens(json.dumps(schemas, ensure_ascii=False)) if schemas else 0
        )
        return self._tool_schema_tokens_cache

    def reset(self) -> None:
        self._history = [self._system_prompt]
        self._context_usage_snapshot = None

    def compact(self, keep_recent: int | None = None) -> CompactResult:
        """用模型把较早的对话压缩成摘要，保留最近若干轮原文。

        轮次以用户消息为边界，避免把一次工具调用和它的结果拆开。
        摘要以 ``SummaryMessage`` 保存：既参与后续模型请求，也不会在界面上
        伪装成用户发言。
        """
        before = self.context_usage()
        turns = _split_turns(self._history[1:])
        keep = max(1, keep_recent or self._config.compact_keep_recent)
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

        self._history = [
            self._system_prompt,
            SummaryMessage(content=f"{SUMMARY_PREFIX}\n\n{summary}"),
            *recent,
        ]
        self._context_usage_snapshot = None
        after = self.context_usage()
        return CompactResult(
            compacted=True,
            summarized_turns=len(older_turns),
            kept_turns=keep,
            before=before,
            after=after,
            summary=summary,
        )

    def first_user_text(self) -> str | None:
        """返回首条有内容的用户消息文本；没有则返回 ``None``。

        生成标题只需要这一条消息，单独抽出来便于在“锁外”用独立模型生成标题，
        无需触碰 Agent 的可变历史。
        """
        for message in self._history:
            if isinstance(message, UserMessage) and message.content.strip():
                return message.content.strip()
        return None

    def suggest_title(self, max_chars: int | None = None) -> str:
        """根据首条用户消息生成一个简短标题；不改变会话历史。

        复用当前模型（生成时临时关闭工具），失败时抛 :class:`MiniAgentError`，
        由接口层决定是否落盘或忽略。``max_chars`` 为空时使用配置项
        ``title_max_chars``。
        """
        limit = max_chars if max_chars is not None else self._config.title_max_chars
        first = self.first_user_text()
        if first is None:
            raise MiniAgentError("没有可用于生成标题的用户消息")

        prompt = build_title_prompt(first, limit)
        response = self._plain_completion(prompt)
        title = clean_title(response.content, limit)
        if not title:
            raise MiniAgentError("模型没有返回可用的标题")
        return title

    def run(
        self,
        message: str,
        attachments: Sequence[ImageAttachment] | None = None,
        cancel: CancelToken | None = None,
    ) -> AssistantMessage:
        """执行一轮对话，返回最终的 assistant 消息。

        循环到模型不再请求工具为止，不设步数上限；调用方通过中断
        （CLI 的 Ctrl+C、Web 的断开连接）随时终止。``attachments`` 为随该条
        用户消息一起发送的图片（多模态输入）；``cancel`` 用于即时中断。
        """
        for event in self._events(
            message, streaming=False, attachments=attachments, cancel=cancel
        ):
            if isinstance(event, RunFinished):
                return event.message
        raise RuntimeError("运行结束时没有产出 RunFinished")

    def run_stream(
        self,
        message: str,
        attachments: Sequence[ImageAttachment] | None = None,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        """流式执行一轮对话，产出文本增量与工具调用事件。

        ``RunFinished`` 是最后一个事件，其 ``message`` 与 :meth:`run` 的返回值
        一致。模型未实现 ``stream`` 时退化为一次性调用，事件序列保持不变。
        传入 ``cancel`` 后，主循环会在事件边界检查并在取消时抛 :class:`Cancelled`。
        """
        return self._events(
            message, streaming=True, attachments=attachments, cancel=cancel
        )

    def _events(
        self,
        message: str,
        *,
        streaming: bool,
        attachments: Sequence[ImageAttachment] | None = None,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        """主循环本体；``run`` 与 ``run_stream`` 共享同一套语义。"""
        if self._unanswered_tool_requests():
            raise MiniAgentError(
                "该会话有尚未应答的工具调用（挂起的后台任务回合未结束），"
                "请等待续跑完成后再发送消息。"
            )
        before_len = len(self._history)
        snapshot = self._context_usage_snapshot
        self._history.append(
            UserMessage(content=message, attachments=list(attachments or []))
        )
        yield from self._guarded_events(
            self._event_loop(streaming=streaming, cancel=cancel), before_len, snapshot
        )

    def _guarded_events(
        self,
        events: Iterator[RunEvent],
        before_len: int,
        snapshot: tuple[int, int] | None,
    ) -> Iterator[RunEvent]:
        """回合级事务边界：普通异常时把本回合追加的历史与用量快照回滚。

        ``Cancelled`` 是 BaseException，不进 ``except Exception`` —— 中断后的
        占位结果语义（``_handle_tool_requests`` 的 finally 已补齐）保持不变。
        """
        try:
            yield from events
        except Exception:
            del self._history[before_len:]
            self._context_usage_snapshot = snapshot
            raise

    def _event_loop(
        self, *, streaming: bool, cancel: CancelToken | None = None
    ) -> Iterator[RunEvent]:
        """从「调用模型」开始的循环；模型不再请求工具时结束。"""
        while True:
            if cancel is not None:
                cancel.raise_if_cancelled()
            response, usage = yield from self._call_model(
                streaming=streaming, cancel=cancel
            )
            self._history.append(response)
            if usage is not None:
                # prompt + completion 约等于下一步请求要发送的完整上下文规模。
                self._context_usage_snapshot = (
                    usage.prompt_tokens + usage.completion_tokens,
                    len(self._history),
                )
            if not response.tool_calls:
                yield RunFinished(message=response, usage=self.context_usage())
                return

            suspended = yield from self._handle_tool_requests(
                response.tool_calls, cancel=cancel
            )
            if suspended:
                return

    def _handle_tool_requests(
        self, requests: Sequence[ToolRequest], *, cancel: CancelToken | None = None
    ) -> Generator[RunEvent, None, bool]:
        """执行一批 tool_call；遇到挂起型工具则挂起并返回 True。

        挂起时不给该调用填 ToolResponse（留待 ``resume`` 用同一 ``tool_call_id``
        配对），也不给同批后续调用填占位结果——它们属于同一挂起回合的未完成部分。
        同一轮里的多个普通工具调用会并发执行（见 ``_can_run_parallel``）。
        """
        if self._can_run_parallel(requests):
            yield from self._handle_tool_requests_parallel(requests, cancel=cancel)
            return False
        answered = 0
        suspended = False
        try:
            for index, request in enumerate(requests):
                if cancel is not None:
                    cancel.raise_if_cancelled()
                yield ToolCallStarted(
                    id=request.id,
                    tool_name=request.tool_name,
                    params=request.params,
                )
                task_mode = self._task_mode(request.tool_name)
                if task_mode is not None:
                    try:
                        task_id = self._deferred_port.schedule(
                            tool_call_id=request.id,
                            tool_name=request.tool_name,
                            params=request.params,
                        )
                    except Exception as exc:  # noqa: BLE001 - 调度失败要回传给模型
                        result = ToolResponse(
                            content=f"Tool '{request.tool_name}' failed: {exc}",
                            tool_call_id=request.id,
                        )
                        self._history.append(result)
                        answered = index + 1
                        yield ToolCallFinished(id=request.id, content=result.content)
                        continue
                    if task_mode == "resume":
                        # 挂起型：本回合到此为止，任务完成后用同一 tool_call_id 续跑。
                        suspended = True
                        yield TaskSuspended(
                            task_id=task_id,
                            tool_call_id=request.id,
                            tool_name=request.tool_name,
                            params=request.params,
                        )
                        return True
                    # 通知型：提交即回执，任务完成后另起通知回合。
                    yield TaskSubmitted(
                        task_id=task_id,
                        tool_call_id=request.id,
                        tool_name=request.tool_name,
                        params=request.params,
                    )
                    task_tool = self.tools.get(request.tool_name)
                    ack = (
                        task_tool.submitted_ack(task_id)
                        if task_tool is not None
                        else f"已提交后台任务 {task_id}。"
                    )
                    result = ToolResponse(content=ack, tool_call_id=request.id)
                    self._history.append(result)
                    answered = index + 1
                    yield ToolCallFinished(id=request.id, content=result.content)
                    continue
                result = self._execute(request, cancel=cancel)
                self._history.append(result)
                answered = index + 1
                yield ToolCallFinished(id=request.id, content=result.content)
        finally:
            if not suspended:
                # 被中断时补齐占位结果，保证 tool_calls 与 tool 消息成对，
                # 历史仍可被后续请求正常复用。
                for request in requests[answered:]:
                    self._history.append(
                        ToolResponse(
                            content=INTERRUPTED_TOOL_RESULT,
                            tool_call_id=request.id,
                        )
                    )
        return False

    def _task_mode(self, tool_name: str) -> str | None:
        """统一的「后台任务工具」模式：None / "notify" / "resume"。

        优先读 ``Tool.task_mode``；同时兼容旧的 deferred / schedules_task 两个
        互斥 ClassVar（老代码仍按它们声明）。
        """
        if self._deferred_port is None:
            return None
        tool = self.tools.get(tool_name)
        if tool is None:
            return None
        mode = getattr(tool, "task_mode", None)
        if mode in ("notify", "resume"):
            return str(mode)
        if bool(getattr(tool, "deferred", False)):
            return "resume"
        if bool(getattr(tool, "schedules_task", False)):
            return "notify"
        return None

    def _is_deferred_tool(self, tool_name: str) -> bool:
        return self._task_mode(tool_name) == "resume"

    def _is_task_tool(self, tool_name: str) -> bool:
        return self._task_mode(tool_name) == "notify"

    def _can_run_parallel(self, requests: Sequence[ToolRequest]) -> bool:
        """这一批调用能否安全地并发执行：多个、且都不是调度型工具。

        挂起型 / 后台任务型工具带调度副作用（要按顺序落库、挂起即停），仍走
        原来的串行路径；其余普通工具互不依赖，可并发。
        """
        if len(requests) < 2:
            return False
        return not any(
            self._task_mode(request.tool_name) is not None for request in requests
        )

    def _handle_tool_requests_parallel(
        self, requests: Sequence[ToolRequest], *, cancel: CancelToken | None = None
    ) -> Generator[RunEvent]:
        """并发执行同一 assistant 消息里的多个普通 tool_call。

        新模型（DeepSeek-V4.1-Flash-1214 起）会在一轮回复里同时下发多个相互独立
        的 tool call 来减少等待；逐个串行执行会吃掉「并行工具调用」的时间收益。
        这里用线程池同时执行，但事件与写回历史的顺序仍与请求顺序一致，行为与
        串行路径一致（只有耗时不同）。
        """
        answered = 0
        try:
            for request in requests:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                yield ToolCallStarted(
                    id=request.id,
                    tool_name=request.tool_name,
                    params=request.params,
                )
            with ThreadPoolExecutor(max_workers=min(len(requests), 8)) as pool:
                futures = [
                    pool.submit(self._execute, request, cancel=cancel)
                    for request in requests
                ]
                results = [future.result() for future in futures]
            for index, (request, result) in enumerate(
                zip(requests, results, strict=True)
            ):
                self._history.append(result)
                answered = index + 1
                yield ToolCallFinished(id=request.id, content=result.content)
        finally:
            # 被中断时补齐占位结果，保证 tool_calls 与 tool 消息成对。
            for request in requests[answered:]:
                self._history.append(
                    ToolResponse(
                        content=INTERRUPTED_TOOL_RESULT,
                        tool_call_id=request.id,
                    )
                )

    def resume(
        self,
        tool_call_id: str,
        content: str,
        *,
        streaming: bool = True,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        """续跑挂起的回合：补上挂起调用的 ToolResponse，再继续主循环。

        ``content`` 是后台任务完成后要回传给模型的工具结果；与 ``run_stream``
        一样产出 RunEvent（若再遇到挂起型调用，会再次以 TaskSuspended 结束）。
        """
        before_len = len(self._history)
        snapshot = self._context_usage_snapshot
        self._history.append(ToolResponse(content=content, tool_call_id=tool_call_id))
        return self._guarded_events(
            self._resume_events(streaming=streaming, cancel=cancel),
            before_len,
            snapshot,
        )

    def notify(
        self,
        content: str,
        *,
        streaming: bool = True,
        cancel: CancelToken | None = None,
    ) -> Iterator[RunEvent]:
        """以一条系统通知起一个新回合：追加 ``NotificationMessage``（无 user 消息）。

        用于后台任务完成后把结果交回模型：由新回合的模型决定下一步，而不是
        要求原回合（早已结束）的 tool_call 配对。
        """
        if self._unanswered_tool_requests():
            # 与 run_stream 同一条约束：未应答的 tool_call 后面直接接
            # NotificationMessage 是非法消息序列，provider 会 400。
            raise MiniAgentError(
                "该会话有尚未应答的工具调用（挂起的后台任务回合未结束），"
                "请等待续跑完成后再发送消息。"
            )
        before_len = len(self._history)
        snapshot = self._context_usage_snapshot
        self._history.append(NotificationMessage(content=content))
        return self._guarded_events(
            self._event_loop(streaming=streaming, cancel=cancel), before_len, snapshot
        )

    def _resume_events(
        self, *, streaming: bool, cancel: CancelToken | None = None
    ) -> Iterator[RunEvent]:
        while True:
            remaining = self._unanswered_tool_requests()
            if not remaining:
                break
            suspended = yield from self._handle_tool_requests(remaining, cancel=cancel)
            if suspended:
                return
        yield from self._event_loop(streaming=streaming, cancel=cancel)

    def has_unanswered_tool_requests(self) -> bool:
        """历史里是否有尚未应答的 tool_call（挂起型回合还没被 resume）。

        挂起期间（如 ``background_bash_wait``）该会话的新回合会被拒绝：若在
        未应答的 assistant tool_call 之后直接追加 ``UserMessage``，消息序列会变成
        `assistant(tool_calls) → user`，OpenAI 兼容接口会以 400 拒绝整个请求。
        """
        return bool(self._unanswered_tool_requests())

    def _unanswered_tool_requests(self) -> list[ToolRequest]:
        """最近一条带 tool_calls 的 assistant 消息里尚未被应答的调用。"""
        for index in range(len(self._history) - 1, -1, -1):
            message = self._history[index]
            if isinstance(message, AssistantMessage) and message.tool_calls:
                answered = {
                    item.tool_call_id
                    for item in self._history[index + 1 :]
                    if isinstance(item, ToolResponse)
                }
                return [tc for tc in message.tool_calls if tc.id not in answered]
        return []

    def _call_model(
        self, *, streaming: bool, cancel: CancelToken | None = None
    ) -> Generator[RunEvent, None, tuple[AssistantMessage, TokenUsage | None]]:
        """调用模型；流式实现同时产出增量事件。

        返回值是「完整消息 + 该次调用由 provider 报告的真实用量」，
        用量缺失时为 None，由 :meth:`context_usage` 退回启发式估算。
        """
        if streaming and isinstance(self.model, StreamingChatModel):
            return (yield from self._stream_model(cancel))

        message = self.model(self._history)
        if message.content:
            # 非流式模型退化：整段文本作为一个增量事件。
            yield TextDelta(text=message.content)
        return message, getattr(self.model, "last_usage", None)

    def _stream_model(
        self, cancel: CancelToken | None
    ) -> Generator[RunEvent, None, tuple[AssistantMessage, TokenUsage | None]]:
        """把流式模型的增量转成运行时事件；支持经 ``cancel`` 即时中断。"""
        response: AssistantMessage | None = None
        # 中断时关闭底层 HTTP 流，让阻塞在读取上的迭代尽快抛错退出。
        unregister: Callable[[], None] = _noop
        abort = getattr(self.model, "abort", None)
        if cancel is not None and callable(abort):
            unregister = cancel.register(abort)
        try:
            for chunk in self.model.stream(self._history):
                if cancel is not None:
                    cancel.raise_if_cancelled()
                event = _chunk_to_event(chunk)
                if event is not None:
                    yield event
                if isinstance(chunk, MessageDone):
                    response = chunk.message
        except BaseException:
            # 因中断而关闭流导致的读取异常，统一转成 Cancelled。
            if cancel is not None and cancel.is_cancelled():
                raise Cancelled() from None
            raise
        finally:
            unregister()
        if cancel is not None:
            cancel.raise_if_cancelled()
        if response is None:
            raise RuntimeError("模型流在结束时没有给出完整消息")
        return response, getattr(self.model, "last_usage", None)

    def _execute(
        self, request: ToolRequest, *, cancel: CancelToken | None = None
    ) -> ToolResponse:
        if cancel is not None:
            cancel.raise_if_cancelled()
        tool = self.tools.get(request.tool_name)
        if tool is None:
            content = f"Unknown tool: {request.tool_name}"
        else:
            try:
                if cancel is not None and getattr(tool, "cancellable", False):
                    content = tool(request.params, cancel=cancel)
                else:
                    content = tool(request.params)
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - 工具错误需要回传给模型
                content = f"Tool '{request.tool_name}' failed: {exc}"

        return ToolResponse(content=content, tool_call_id=request.id)

    def _apply_reasoning_effort(self) -> None:
        if isinstance(self.model, ReasoningEffortModel):
            self.model.set_reasoning_effort(self._reasoning_effort)

    def _summarize(self, messages: Sequence[Context]) -> str:
        transcript = _render_transcript(messages)
        prompt = [
            SystemMessage(content=COMPACT_SYSTEM_PROMPT),
            UserMessage(
                content=f"{COMPACT_INSTRUCTION}\n\n--- 对话记录 ---\n{transcript}"
            ),
        ]
        response = self._plain_completion(prompt)
        summary = (response.content or "").strip()
        if not summary:
            raise MiniAgentError("模型没有返回可用的摘要，上下文未压缩")
        return summary

    def _plain_completion(self, prompt: Sequence[Context]) -> AssistantMessage:
        """纯粹要文本的调用（摘要、标题）：支持时临时关闭工具。

        避免模型在生成摘要或标题时又发起工具调用。
        """
        tool_control = self.model if isinstance(self.model, ToolControlModel) else None
        if tool_control is not None:
            tool_control.set_tools_enabled(False)
        try:
            return self.model(prompt)
        finally:
            if tool_control is not None:
                tool_control.set_tools_enabled(True)


def _noop() -> None:
    """空操作，用于把「未登记的中断回调」也当作可调用对象，省去判空分支。"""


def _chunk_to_event(chunk: object) -> RunEvent | None:
    """把模型流分片转成对应的运行时事件；空分片返回 None。"""
    if isinstance(chunk, TextChunk):
        return TextDelta(text=chunk.text) if chunk.text else None
    if isinstance(chunk, ReasoningChunk):
        return ReasoningDelta(text=chunk.text) if chunk.text else None
    return None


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
