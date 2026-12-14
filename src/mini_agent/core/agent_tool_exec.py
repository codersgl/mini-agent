"""Agent 的工具调用执行（从 agent.py 拆出的职责分片）。

``_handle_tool_requests`` 的统一调度路径（普通 / notify / resume）、并行工具调用
与单个工具的执行（含异常转 ToolResponse）。只依赖 ``self._host`` 的
``_history`` / ``tools`` / ``_deferred_port`` 等字段。
"""

from __future__ import annotations

from collections.abc import Generator, Sequence
from concurrent.futures import ThreadPoolExecutor

from .agent_host import AgentHost
from .cancel import Cancelled, CancelToken
from .events import (
    RunEvent,
    TaskSubmitted,
    TaskSuspended,
    ToolCallFinished,
    ToolCallStarted,
)
from .messages import ToolRequest, ToolResponse

INTERRUPTED_TOOL_RESULT = "工具调用被中断，未产生结果。"


class AgentToolExecution:
    """工具调用执行：串行/并行、挂起型与通知型后台任务的统一处理。"""

    def __init__(self, host: AgentHost) -> None:
        self._host = host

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
                        task_id = self._host._deferred_port.schedule(
                            tool_call_id=request.id,
                            tool_name=request.tool_name,
                            params=request.params,
                        )
                    except Exception as exc:  # noqa: BLE001 - 调度失败要回传给模型
                        result = ToolResponse(
                            content=f"Tool '{request.tool_name}' failed: {exc}",
                            tool_call_id=request.id,
                        )
                        self._host._history.append(result)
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
                    task_tool = self._host.tools.get(request.tool_name)
                    ack = (
                        task_tool.submitted_ack(task_id)
                        if task_tool is not None
                        else f"已提交后台任务 {task_id}。"
                    )
                    result = ToolResponse(content=ack, tool_call_id=request.id)
                    self._host._history.append(result)
                    answered = index + 1
                    yield ToolCallFinished(id=request.id, content=result.content)
                    continue
                result = self._execute(request, cancel=cancel)
                self._host._history.append(result)
                answered = index + 1
                yield ToolCallFinished(id=request.id, content=result.content)
        finally:
            if not suspended:
                # 被中断时补齐占位结果，保证 tool_calls 与 tool 消息成对，
                # 历史仍可被后续请求正常复用。
                for request in requests[answered:]:
                    self._host._history.append(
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
        if self._host._deferred_port is None:
            return None
        tool = self._host.tools.get(tool_name)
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
                self._host._history.append(result)
                answered = index + 1
                yield ToolCallFinished(id=request.id, content=result.content)
        finally:
            # 被中断时补齐占位结果，保证 tool_calls 与 tool 消息成对。
            for request in requests[answered:]:
                self._host._history.append(
                    ToolResponse(
                        content=INTERRUPTED_TOOL_RESULT,
                        tool_call_id=request.id,
                    )
                )

    def _execute(
        self, request: ToolRequest, *, cancel: CancelToken | None = None
    ) -> ToolResponse:
        if cancel is not None:
            cancel.raise_if_cancelled()
        tool = self._host.tools.get(request.tool_name)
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
