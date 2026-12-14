"""SQLite 适配器：任务终态后的续跑状态机（``ContinuationStore`` 端口）。"""

from __future__ import annotations

from contextlib import closing
from typing import Any


class ContinuationMixin:
    """SQLite 适配器：任务终态后的续跑状态机（``ContinuationStore`` 端口）。"""

    def list_task_continuations(
        self, *, session_id: str | None = None, state: str | None = None
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT task_id, session_id, tool_call_id, state, kind, created_at, "
            "updated_at FROM task_continuations WHERE 1=1"
        )
        params: list[Any] = []
        if session_id is not None:
            query += " AND session_id = ?"
            params.append(session_id)
        if state is not None:
            query += " AND state = ?"
            params.append(state)
        query += " ORDER BY created_at ASC, task_id ASC"
        with closing(self._connect()) as conn:
            rows = conn.execute(query, params).fetchall()
        return [
            {
                "task_id": row[0],
                "session_id": row[1],
                "tool_call_id": row[2],
                "state": row[3],
                "kind": row[4],
                "created_at": row[5],
                "updated_at": row[6],
            }
            for row in rows
        ]

    def list_ready_continuations(self) -> list[dict[str, Any]]:
        """state=pending 且任务已到终态的续跑项（带任务的终态信息）。"""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT c.task_id, c.session_id, c.tool_call_id, c.state, c.kind,
                       t.status, t.exit_code, t.output_path, t.output_preview
                  FROM task_continuations c
                  JOIN background_tasks t ON t.task_id = c.task_id
                 WHERE c.state = 'pending'
                   AND t.status IN ('succeeded', 'failed', 'cancelled')
                 ORDER BY t.updated_at ASC, c.task_id ASC
                """
            ).fetchall()
        return [
            {
                "task_id": row[0],
                "session_id": row[1],
                "tool_call_id": row[2],
                "state": row[3],
                "kind": row[4],
                "task_status": row[5],
                "exit_code": row[6],
                "output_path": row[7],
                "output_preview": row[8],
            }
            for row in rows
        ]

    def claim_task_continuation(self, task_id: str) -> bool:
        """CAS：把续跑项从 pending 抢到 resumed，只有一个调用方能抢到。"""
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "UPDATE task_continuations SET state = 'resumed', "
                "updated_at = CURRENT_TIMESTAMP "
                "WHERE task_id = ? AND state = 'pending'",
                (task_id,),
            )
        return cur.rowcount == 1

    def set_task_continuation_state(self, task_id: str, state: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE task_continuations SET state = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE task_id = ?",
                (state, task_id),
            )

    def reset_resumed_continuations(self) -> int:
        """启动对账：上次已抢到 resumed 但没跑完的续跑项重新置回 pending。"""
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "UPDATE task_continuations SET state = 'pending' "
                "WHERE state = 'resumed'"
            )
        return cur.rowcount

    def has_pending_continuation(self, session_id: str) -> bool:
        """该会话是否有挂起中的回合（等待/正在续跑）。"""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM task_continuations WHERE session_id = ? "
                "AND state IN ('pending', 'resumed') LIMIT 1",
                (session_id,),
            ).fetchone()
        return row is not None

    def has_suspended_turn(self, session_id: str) -> bool:
        """该会话是否有未完成的挂起型（kind=resume）续跑项。"""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM task_continuations WHERE session_id = ? "
                "AND kind = 'resume' AND state IN ('pending', 'resumed') LIMIT 1",
                (session_id,),
            ).fetchone()
        return row is not None
