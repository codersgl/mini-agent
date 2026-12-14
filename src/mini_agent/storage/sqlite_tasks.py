"""SQLite 适配器：后台任务租约队列（``TaskQueue`` 端口）。"""

from __future__ import annotations

from contextlib import closing
from typing import Any

from .sqlite_schema import _TASK_SELECT, _task_row


class TaskQueueMixin:
    """SQLite 适配器：后台任务租约队列（``TaskQueue`` 端口）。"""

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
        """登记一个排队中的后台任务及其待续跑项（同一个事务）。

        ``kind``: ``notify`` = 完成时以 NotificationMessage 起新回合（默认）；
        ``resume`` = 挂起型（用同一 tool_call_id 的 ToolResponse 续跑）。
        """
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO background_tasks
                    (task_id, session_id, tool_call_id, command, cwd, timeout, status)
                VALUES (?, ?, ?, ?, ?, ?, 'queued')
                """,
                (task_id, session_id, tool_call_id, command, cwd, timeout),
            )
            conn.execute(
                """
                INSERT INTO task_continuations
                    (task_id, session_id, tool_call_id, kind)
                VALUES (?, ?, ?, ?)
                """,
                (task_id, session_id, tool_call_id, kind),
            )

    def get_background_task(self, task_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                f"SELECT {_TASK_SELECT} FROM background_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        return _task_row(row) if row is not None else None

    def list_background_tasks(
        self, session_id: str | None = None
    ) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            if session_id is None:
                rows = conn.execute(
                    f"SELECT {_TASK_SELECT} FROM background_tasks "
                    "ORDER BY created_at ASC, task_id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT {_TASK_SELECT} FROM background_tasks "
                    "WHERE session_id = ? ORDER BY created_at ASC, task_id ASC",
                    (session_id,),
                ).fetchall()
        return [_task_row(row) for row in rows]

    def claim_background_task(
        self, worker_id: str, lease_seconds: float = 30.0
    ) -> dict[str, Any] | None:
        """原子领取一条 queued 任务：置 running 并续上租约。没有则返回 None。"""
        lease = f"+{int(lease_seconds)} seconds"
        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                f"""
                UPDATE background_tasks
                   SET status = 'running', worker_id = ?, attempt = attempt + 1,
                       lease_until = datetime('now', ?), updated_at = CURRENT_TIMESTAMP
                 WHERE task_id = (
                       SELECT task_id FROM background_tasks
                        WHERE status = 'queued'
                        ORDER BY created_at ASC, task_id ASC LIMIT 1
                 )
                RETURNING {_TASK_SELECT}
                """,
                (worker_id, lease),
            ).fetchone()
        return _task_row(row) if row is not None else None

    def renew_background_task_lease(
        self, task_id: str, worker_id: str, lease_seconds: float = 30.0
    ) -> bool:
        lease = f"+{int(lease_seconds)} seconds"
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                UPDATE background_tasks SET lease_until = datetime('now', ?),
                       updated_at = CURRENT_TIMESTAMP
                 WHERE task_id = ? AND worker_id = ? AND status = 'running'
                """,
                (lease, task_id, worker_id),
            )
        return cur.rowcount == 1

    def finish_background_task(
        self,
        task_id: str,
        *,
        status: str,
        exit_code: int | None = None,
        output_path: str | None = None,
        output_preview: str | None = None,
    ) -> bool:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                UPDATE background_tasks
                   SET status = ?, exit_code = COALESCE(?, exit_code),
                       output_path = COALESCE(?, output_path),
                       output_preview = COALESCE(?, output_preview),
                       updated_at = CURRENT_TIMESTAMP
                 WHERE task_id = ? AND status != 'cancelled'
                """,
                (status, exit_code, output_path, output_preview, task_id),
            )
        return cur.rowcount == 1

    def cancel_background_task(self, task_id: str) -> bool:
        """把 queued/running 的任务标 cancelled；不存在或已终态返回 False。"""
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                UPDATE background_tasks SET status = 'cancelled',
                       updated_at = CURRENT_TIMESTAMP
                 WHERE task_id = ? AND status IN ('queued', 'running')
                """,
                (task_id,),
            )
        return cur.rowcount == 1

    def requeue_expired_background_tasks(self, max_attempts: int = 3) -> list[str]:
        """租约过期的 running 任务：attempt 未超限的重新入队，否则判 failed。"""
        with closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT task_id, attempt FROM background_tasks "
                "WHERE status = 'running' AND lease_until < datetime('now')"
            ).fetchall()
            changed: list[str] = []
            for task_id, attempt in rows:
                if attempt >= max_attempts:
                    conn.execute(
                        "UPDATE background_tasks SET status = 'failed', "
                        "output_preview = COALESCE(output_preview, '租约过期判定失败') "
                        "WHERE task_id = ?",
                        (task_id,),
                    )
                else:
                    conn.execute(
                        "UPDATE background_tasks SET status = 'queued', "
                        "worker_id = NULL, lease_until = NULL, "
                        "updated_at = CURRENT_TIMESTAMP WHERE task_id = ?",
                        (task_id,),
                    )
                changed.append(task_id)
        return changed
