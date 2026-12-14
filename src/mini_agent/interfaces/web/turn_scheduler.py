"""会话 turn 调度器：per-session mailbox + 显式状态机。

被调度的单位是 turn（一次会话推进：user / notify / resume），不是 task，也不是
消息。`session_state.phase` 只有三种：``idle`` / ``running`` / ``suspended``。
``suspended`` 时只允许匹配 ``awaiting_tool_call_id`` 的 ``resume`` 出队。

这个模块只做调度与执行编排；所有状态读写都在 ``SqliteHistoryStore`` 的
``session_turns`` / ``session_state`` 表上。
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Protocol

from ...core.events import TaskSuspended
from ...core.history import VersionedHistoryStore
from ...core.messages import ImageAttachment
from ...core.tasks import TaskQueue, TurnQueue
from .session_registry import SessionRegistry
from .tasks import continuation_content

logger = logging.getLogger(__name__)


class TurnSchedulerStore(TurnQueue, TaskQueue, VersionedHistoryStore, Protocol):
    """``TurnScheduler`` 依赖的存储面（结构化端口，不绑定 SqliteHistoryStore）。

    ``session_turns`` / ``session_state`` 端口（``TurnQueue``）+ 终态任务扫描
    （``TaskQueue``）+ revision（``VersionedHistoryStore``，幂等重放用）。
    """


class TurnScheduler:
    """per-session mailbox 的调度器：会话内串行、跨会话可并行。"""

    def __init__(
        self,
        store: TurnSchedulerStore,
        registry: SessionRegistry,
        *,
        worker_id: str | None = None,
        lease_seconds: float = 30.0,
        max_attempts: int = 5,
        backoff_base: float = 0.5,
        backoff_max: float = 30.0,
        max_concurrent_sessions: int = 8,
    ) -> None:
        self._store = store
        self._registry = registry
        self._worker_id = worker_id or f"turn-{uuid.uuid4().hex[:8]}"
        self._lease_seconds = lease_seconds
        self._max_attempts = max_attempts
        self._backoff_base = backoff_base
        self._backoff_max = backoff_max
        self._max_concurrent_sessions = max_concurrent_sessions

    # —— 终态任务 → session turn（唯一入口）——

    @staticmethod
    def _is_terminal(status: Any) -> bool:
        return status in ("succeeded", "failed", "cancelled")

    def materialize_finished_tasks(self) -> int:
        """把已到终态、还没生成 turn 的后台任务物化成 ``session_turns``。

        ``task_kind``（notify | resume）决定 turn 的 kind；``turn_id`` 直接沿用
        task_id，所以重复调用是幂等的。resume 任务把会话置回 suspended，
        等 ``awaiting_tool_call_id`` 匹配。返回新建条数。
        """
        created = 0
        for task in self._store.list_background_tasks():
            if not self._is_terminal(task.get("status")):
                continue
            turn_id = str(task["task_id"])
            if self._store.get_session_turn(turn_id) is not None:
                continue
            kind = "resume" if task.get("task_kind") == "resume" else "notify"
            payload: dict[str, Any] = {
                "content": continuation_content(task),
                "source_task_id": turn_id,
            }
            if kind == "resume":
                payload["tool_call_id"] = task["tool_call_id"]
                self._store.set_session_state(
                    task["session_id"],
                    "suspended",
                    awaiting_tool_call_id=task["tool_call_id"],
                )
            self._store.enqueue_session_turn(
                task["session_id"], kind, payload, turn_id=turn_id
            )
            created += 1
        return created

    # —— 挂起期间的用户消息（直接进 mailbox 的 user turn）——

    def queue_message(
        self,
        session_id: str,
        message: str,
        attachments: Sequence[ImageAttachment] = (),
    ) -> int:
        """挂起期间收到的用户消息 -> 一条 ``user`` turn；返回 1 起的排队位次。"""
        self._store.enqueue_session_turn(
            session_id,
            "user",
            {
                "message": message,
                "attachments": [item.to_dict() for item in attachments],
            },
        )
        return self.queued_message_count(session_id)

    def queued_message_count(self, session_id: str) -> int:
        """该会话 mailbox 里还在排队的 user turn 数。"""
        return sum(
            1
            for turn in self._store.list_session_turns(session_id, state="queued")
            if turn.get("kind") == "user"
        )

    def forget(self, session_id: str) -> None:
        self._store.delete_session_turns(session_id)

    def forget_many(self, session_ids: Sequence[str]) -> None:
        for session_id in session_ids:
            self._store.delete_session_turns(session_id)

    # —— eligibility ——

    @staticmethod
    def _pick_eligible(
        state: dict[str, Any], queued: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """在 session 的 queued turn 里挑一条现在可以执行的。

        - ``idle``：user / notify 可以出队（按 seq 先到先得）。
        - ``suspended``：只找第一条 kind=resume 且 tool_call_id 匹配的，别的项干等。
        - ``running``：一条也不取。
        """
        phase = state.get("phase", "idle")
        if phase == "idle":
            for turn in queued:
                if turn.get("kind") in ("user", "notify"):
                    return turn
            return None
        if phase == "suspended":
            awaiting = state.get("awaiting_tool_call_id")
            for turn in queued:
                if (
                    turn.get("kind") == "resume"
                    and (turn.get("payload") or {}).get("tool_call_id") == awaiting
                ):
                    return turn
            return None
        return None

    # —— 调度 ——

    def run_once(
        self, limit: int | None = None, *, session_id: str | None = None
    ) -> int:
        """跑一轮调度：把每个可跑会话的「当前可执行 turn」claim 并执行。

        返回本轮处理条数（含失败重试的）。每个会话最多一个 turn；**不同会话之间
        并行执行**（线程池），一个会话的长 turn 不会挡住别的会话。
        传 ``session_id`` 时只处理该会话（``POST .../tasks/continue`` 用）。
        """
        self.materialize_finished_tasks()
        self._store.requeue_expired_session_turns(self._max_attempts)
        jobs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for sid in self._store.list_session_turn_sessions():
            if session_id is not None and sid != session_id:
                continue
            if limit is not None and len(jobs) >= limit:
                break
            state = self._store.get_session_state(sid)
            queued = self._store.list_session_turns(sid, state="queued")
            turn = self._pick_eligible(state, queued)
            if turn is None:
                continue
            if not self._store.claim_session_turn(
                turn["turn_id"], self._worker_id, self._lease_seconds
            ):
                continue
            self._store.set_session_state(
                sid, "running", active_turn_id=turn["turn_id"]
            )
            jobs.append((turn, state))
        if len(jobs) == 1:
            turn, state = jobs[0]
            self._execute_turn(turn, previous_state=state)
        elif jobs:
            workers = min(len(jobs), self._max_concurrent_sessions)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [
                    pool.submit(self._execute_turn, turn, previous_state=state)
                    for turn, state in jobs
                ]
                for future in futures:
                    future.result()
        return len(jobs)

    # —— 执行一条 turn ——

    def _execute_turn(
        self, turn: dict[str, Any], *, previous_state: dict[str, Any]
    ) -> None:
        session_id = turn["session_id"]
        payload = turn.get("payload") or {}
        current = self._store.get_session_turn(turn["turn_id"])
        attempts = int((current or {}).get("attempts") or 1)
        base_revision = int((current or {}).get("base_revision") or 0)
        if self._store.get_revision(session_id) != base_revision:
            # 上一次尝试已经把 history 提交了（崩溃在置 done 之前）：幂等收尾。
            self._store.set_session_turn_state(turn["turn_id"], "done")
            return
        try:
            suspended: TaskSuspended | None = None
            expected_revision = int((current or {}).get("base_revision") or 0)
            with self._registry.locked(session_id) as session:
                events = self._events_for(session.agent, turn, payload)
                for event in events:
                    if isinstance(event, TaskSuspended):
                        suspended = event
                unanswered = session.agent.has_unanswered_tool_requests()
                if suspended is not None:
                    phase = "suspended"
                    awaiting = suspended.tool_call_id
                elif unanswered:
                    # 极少数：没有 TaskSuspended 事件但历史里仍有余下的未应答调用。
                    phase = "suspended"
                    awaiting = None
                else:
                    phase = "idle"
                    awaiting = None
                # 单事务：history（revision CAS）+ turn done + session_state。
                committed = self._store.commit_session_turn(
                    session_id,
                    turn["turn_id"],
                    session.agent.history,
                    expected_revision=expected_revision,
                    phase=phase,
                    awaiting_tool_call_id=awaiting,
                )
                if not committed:
                    raise RuntimeError(
                        "session history revision 冲突：另一个写者先改了"
                    )
                session.revision = expected_revision + 1
        except Exception as exc:
            logger.exception("session turn 执行失败：turn=%s", turn["turn_id"])
            delay = min(
                self._backoff_max, self._backoff_base * (2 ** max(0, attempts - 1))
            )
            # 回滚 session 状态到 claim 之前（多半是 idle/suspended）。
            self._store.set_session_state(
                session_id,
                previous_state.get("phase", "idle"),
                active_turn_id=previous_state.get("active_turn_id"),
                awaiting_tool_call_id=previous_state.get("awaiting_tool_call_id"),
            )
            if attempts >= self._max_attempts:
                self._store.set_session_turn_state(
                    turn["turn_id"], "failed", error=str(exc)
                )
            else:
                self._store.set_session_turn_state(
                    turn["turn_id"],
                    "queued",
                    error=str(exc),
                    retry_delay_seconds=delay,
                )

    @staticmethod
    def _events_for(agent: Any, turn: dict[str, Any], payload: dict[str, Any]):
        kind = turn.get("kind")
        if kind == "resume":
            return agent.resume(
                str(payload.get("tool_call_id", "")),
                str(payload.get("content", "")),
            )
        if kind == "notify":
            return agent.notify(str(payload.get("content", "")))
        attachments = [
            ImageAttachment.from_dict(item)
            for item in payload.get("attachments") or []
            if isinstance(item, dict)
        ]
        return agent.run_stream(
            str(payload.get("message", "")), attachments=attachments
        )
