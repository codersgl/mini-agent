"""后台任务队列与续跑状态的存储端口。

这两个端口原先是 ``core.history.HistoryStore`` 的一部分（28 个方法的大协议）。
拆出来后，队列/租约语义只由需要它的调用方（worker、Web 任务端口）依赖，
``HistoryStore`` 回到最小的 ``load`` / ``save``。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class TaskQueue(Protocol):
    """后台任务的租约队列端口：登记、领取、续租、终态与重试。"""

    def create_background_task(
        self,
        *,
        task_id: str,
        session_id: str,
        tool_call_id: str,
        command: str,
        cwd: str = "",
        timeout: float | None = None,
        kind: str = "notify",
    ) -> None:
        """登记一个 queued 任务。

        ``kind``（notify | resume）记入 task_kind，供 turn 调度器在任务终态后
        生成对应的 session turn。
        """
        ...

    def get_background_task(self, task_id: str) -> dict[str, Any] | None:
        """按 task_id 取任务；不存在时返回 None。"""
        ...

    def list_background_tasks(
        self, session_id: str | None = None
    ) -> list[dict[str, Any]]:
        """列出某会话（或全部）的后台任务。"""
        ...

    def claim_background_task(
        self, worker_id: str, lease_seconds: float = 30.0
    ) -> dict[str, Any] | None:
        """原子领取一条 queued 任务：置 running、attempt+1 并写租约。"""
        ...

    def renew_background_task_lease(
        self, task_id: str, worker_id: str, lease_seconds: float = 30.0
    ) -> bool:
        """续租；只有任务仍由该 worker 运行时成功。"""
        ...

    def finish_background_task(
        self,
        task_id: str,
        *,
        status: str,
        exit_code: int | None = None,
        output_path: str | None = None,
        output_preview: str | None = None,
    ) -> bool:
        """把任务写到终态（已 cancelled 的不可覆盖）。"""
        ...

    def cancel_background_task(self, task_id: str) -> bool:
        """把 queued/running 任务标为 cancelled。"""
        ...

    def requeue_expired_background_tasks(self, max_attempts: int = 3) -> list[str]:
        """租约过期的 running 任务：未超重试上限的重新入队，否则判 failed。"""
        ...


@runtime_checkable
class TurnQueue(Protocol):
    """per-session turn mailbox 端口（``session_turns`` / ``session_state``）。

    调度的最小单位是一次会话 turn（user / notify / resume）；``session_state.phase``
    为 idle / running / suspended，suspended 时只放行匹配的 resume。
    """

    def enqueue_session_turn(
        self,
        session_id: str,
        kind: str,
        payload: dict[str, Any] | None = None,
        *,
        turn_id: str | None = None,
    ) -> str: ...

    def get_session_turn(self, turn_id: str) -> dict[str, Any] | None: ...

    def list_session_turns(
        self, session_id: str | None = None, state: str | None = None
    ) -> list[dict[str, Any]]: ...

    def list_session_turn_sessions(self) -> list[str]: ...

    def get_session_turn_head(self, session_id: str) -> dict[str, Any] | None: ...

    def get_session_state(self, session_id: str) -> dict[str, Any]: ...

    def set_session_state(
        self,
        session_id: str,
        phase: str,
        *,
        active_turn_id: str | None = None,
        awaiting_tool_call_id: str | None = None,
    ) -> None: ...

    def claim_session_turn(
        self, turn_id: str, worker_id: str, lease_seconds: float = 30.0
    ) -> bool: ...

    def set_session_turn_state(
        self,
        turn_id: str,
        state: str,
        *,
        error: str | None = None,
        retry_delay_seconds: float | None = None,
    ) -> None: ...

    def commit_session_turn(
        self,
        session_id: str,
        turn_id: str,
        history: Sequence[Any],
        *,
        expected_revision: int,
        phase: str,
        awaiting_tool_call_id: str | None = None,
    ) -> bool: ...

    def requeue_expired_session_turns(self, max_attempts: int = 5) -> list[str]: ...

    def delete_session_turns(self, session_id: str) -> int:
        """删掉该会话的全部 turn 与 session_state（删除会话/工作区时调用）。"""
        ...
