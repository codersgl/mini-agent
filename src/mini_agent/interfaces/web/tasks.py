"""Web 侧的挂起型后台任务：调度端口、任务队列与「完成 → 续跑」。

只负责 Web/worker 两端的胶水；任务表与续跑表的读写都在
:class:`~mini_agent.storage.sqlite.SqliteHistoryStore`。
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ...core.config import home_dir
from ...core.tasks import TaskQueue
from ...tools.background import parse_background_request

logger = logging.getLogger(__name__)


def default_tasks_dir() -> Path:
    """后台任务全量输出的落盘目录（默认 ``~/.mini-agent/tasks``）。"""
    path = home_dir() / "tasks"
    path.mkdir(parents=True, exist_ok=True)
    return path


class SessionTaskPort:
    """绑定到一个会话的 task 调度端口：把一次 background 调用登记成后台任务。"""

    def __init__(
        self,
        store: TaskQueue,
        session_id: str,
        workspace_root_for_session: Callable[[str], Path],
    ) -> None:
        self._store = store
        self._session_id = session_id
        self._workspace_root_for_session = workspace_root_for_session

    def schedule(
        self, *, tool_call_id: str, tool_name: str, params: dict[str, Any]
    ) -> str:
        """校验参数并落库（任务 + task_kind），返回 ``task_id``。"""
        command, timeout = parse_background_request(params)
        task_id = uuid.uuid4().hex
        # 挂起型变体（background_bash_wait）走 resume；普通 background_bash 走通知。
        kind = "resume" if tool_name.endswith("_wait") else "notify"
        self._store.create_background_task(
            task_id=task_id,
            session_id=self._session_id,
            tool_call_id=tool_call_id,
            command=command,
            cwd=str(self._workspace_root_for_session(self._session_id)),
            timeout=timeout,
            kind=kind,
        )
        return task_id


def continuation_content(task: dict[str, Any]) -> str:
    """把一条终态任务格式化成要回填的文本（通知式回合的 NotificationMessage 内容）。"""
    status = task.get("task_status") or task.get("status") or "unknown"
    lines = [f"[系统通知] 后台任务 {task.get('task_id')} 已结束：{status}"]
    exit_code = task.get("exit_code")
    if exit_code is not None:
        lines.append(f"exit code: {exit_code}")
    preview = (task.get("output_preview") or "").strip()
    if preview:
        lines.append(preview)
    output_path = task.get("output_path")
    if output_path:
        lines.append(f"（完整输出见 {output_path}，可用 read_file 查看）")
    lines.append("请根据以上结果继续。")
    return "\n".join(lines)


def start_continuation_loop(manager: Any, *, interval: float = 0.5) -> threading.Event:
    """在 web 进程里起一个守护线程：轮询 session turn mailbox 并触发执行。

    返回一个 ``threading.Event``，置位即可停止。调度统一走
    :class:`~mini_agent.interfaces.web.turn_scheduler.TurnScheduler`
    （``SessionManager.turn_scheduler``）：按会话显式状态机推进，启动对账
    （租约过期回收）由 ``TurnScheduler.run_once`` 自己完成。
    """
    scheduler = manager.turn_scheduler
    stop = threading.Event()

    def _loop() -> None:
        while not stop.wait(interval):
            try:
                scheduler.run_once()
            except Exception:
                logger.exception("处理后台任务续跑时出错")

    threading.Thread(
        target=_loop,
        name="mini-agent-turn-scheduler",
        daemon=True,
    ).start()
    return stop
