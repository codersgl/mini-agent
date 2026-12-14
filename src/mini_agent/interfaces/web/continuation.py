"""后台任务续跑：挂起期间的消息排队 + 「完成 → 续跑」的执行。"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field

from ...core.history import SessionStore
from ...core.messages import ImageAttachment
from .session_registry import SessionRegistry
from .tasks import continuation_content

logger = logging.getLogger(__name__)


@dataclass
class QueuedMessage:
    """挂起型回合期间接收、待续跑后自动送入的用户消息（兼容旧导出）。"""

    message: str
    attachments: list[ImageAttachment] = field(default_factory=list)


class ContinuationRunner:
    """原 SessionManager 里的消息排队与 ``process_task_continuations`` 部分。

    待发消息不再放进程内 dict，而是走 ``SessionStore`` 的 pending_messages 表：
    进程重启/切 worker 后排队消息仍在（排队回执不用作废）。
    """

    def __init__(self, store: SessionStore, registry: SessionRegistry) -> None:
        self._store = store
        self._registry = registry

    def has_pending_continuation(self, session_id: str) -> bool:
        """该会话是否有挂起的后台任务回合（等待完成 / 正在续跑）。"""
        return self._store.has_pending_continuation(session_id)

    def has_suspended_turn(self, session_id: str) -> bool:
        """该会话是否有未完成的挂起型（kind=resume）回合（显式持久化状态）。"""
        return self._store.has_suspended_turn(session_id)

    def _has_unanswered_tool_requests(self, session_id: str) -> bool:
        """该会话的历史里是否还有未应答的 tool_call（挂起型回合未收尾）。

        供 ``process_task_continuations`` 前置判断：有未应答调用时不能跑
        通知型续跑（会拼出非法消息序列）。
        """
        return self._registry.get(session_id).agent.has_unanswered_tool_requests()

    # —— 挂起回合期间的用户消息排队 ——

    def queue_message(
        self,
        session_id: str,
        message: str,
        attachments: Sequence[ImageAttachment] = (),
    ) -> int:
        """把挂起期间收到的用户消息排队（按到达顺序），返回 1 起的排位。"""
        payload = [item.to_dict() for item in attachments]
        return self._store.enqueue_pending_message(session_id, message, payload)

    def queued_message_count(self, session_id: str) -> int:
        return self._store.count_pending_messages(session_id)

    def forget(self, session_id: str) -> None:
        """清掉某会话的排队消息（删除会话 / 工作区时调用）。"""
        self._store.delete_pending_messages(session_id)

    def forget_many(self, session_ids: Sequence[str]) -> None:
        for session_id in session_ids:
            self._store.delete_pending_messages(session_id)

    def _drain_queued_messages(self, session_id: str) -> int:
        """续跑完成后，把该会话排队的用户消息逐条当作新回合跑掉。

        若其中某条又触发了挂起型工具调用，就把它之后的继续留在队列里，
        等下一次续跑完成后再送。
        """
        handled = 0
        session = self._registry.get(session_id)
        while True:
            pending = self._store.list_pending_messages(session_id)
            if not pending:
                break
            if session.agent.has_unanswered_tool_requests():
                break  # 上一轮又挂起了，等下一次续跑
            item = self._store.claim_pending_message(session_id)
            if item is None:
                break
            attachments = [
                ImageAttachment.from_dict(value)
                for value in item.get("attachments") or []
                if isinstance(value, dict)
            ]
            with self._registry.locked(session_id) as locked:
                try:
                    for _ in locked.agent.run_stream(
                        item["message"], attachments=attachments
                    ):
                        pass
                    self._registry.save(session_id, locked.agent)
                    handled += 1
                except Exception:
                    logger.exception("排队消息续跑失败：session=%s", session_id)
                    self._store.restore_pending_message(item)
                    break
                if locked.agent.has_unanswered_tool_requests():
                    break
        return handled

    def process_task_continuations(
        self, limit: int | None = None, *, session_id: str | None = None
    ) -> int:
        """把「任务已终态、等待续跑」的续跑项依次跑掉；返回处理条数。

        每条都先用 CAS（pending→resumed）抢到再进 ``session.lock`` 续跑，
        因此并发调用也只会有一个执行方。若续跑再次遇到挂起型工具调用，
        ``schedule`` 会建新的任务与续跑项，本方法下次再处理它们。
        传 ``session_id`` 时只处理该会话的续跑项。
        """
        processed = 0
        for item in self._store.list_ready_continuations():
            if session_id is not None and item["session_id"] != session_id:
                continue
            if limit is not None and processed >= limit:
                break
            task_id = item["task_id"]
            if item.get("kind") != "resume" and self._has_unanswered_tool_requests(
                item["session_id"]
            ):
                # 同会话还有未应答的挂起型 tool_call：先让 resume 续跑把这一轮
                # 收尾。此时若走 notify，NotificationMessage 会插在
                # assistant(tool_calls) 与它缺失的 ToolResponse 之间，provider
                # 会以 400 拒绝（"must be followed by tool messages..."）。
                continue
            if not self._store.claim_task_continuation(task_id):
                continue
            try:
                with self._registry.locked(item["session_id"]) as session:
                    text = continuation_content(item)
                    if item.get("kind") == "resume":
                        events = session.agent.resume(item["tool_call_id"], text)
                    else:
                        # 通知型：以 NotificationMessage 起一个新回合，不要求原
                        # 回合的 tool_call 配对（原回合早已结束）。
                        events = session.agent.notify(text)
                    for _ in events:  # 消费事件（续跑过程同样可能再挂起）
                        pass
                    self._registry.save(item["session_id"], session.agent)
                self._store.set_task_continuation_state(task_id, "continued")
                processed += 1
                # 续跑完成：把挂起期间排队的用户消息接着送出去。
                self._drain_queued_messages(item["session_id"])
            except Exception:
                logger.exception("后台任务续跑失败：task=%s", task_id)
                self._store.set_task_continuation_state(task_id, "pending")
        return processed
