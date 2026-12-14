"""SQLite 适配器：挂起回合期间的待发消息队列（``PendingMessageStore`` 端口）。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from contextlib import closing
from typing import Any


class PendingMessageMixin:
    """SQLite 适配器：挂起回合期间的待发消息队列（``PendingMessageStore`` 端口）。"""

    @staticmethod
    def _pending_row(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "id": row[0],
            "session_id": row[1],
            "message": row[2],
            "attachments": json.loads(row[3] or "[]"),
        }

    def enqueue_pending_message(
        self,
        session_id: str,
        message: str,
        attachments: Sequence[dict[str, str]] = (),
    ) -> int:
        payload = json.dumps(list(attachments), ensure_ascii=False)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO pending_messages (session_id, message, attachments) "
                "VALUES (?, ?, ?)",
                (session_id, message, payload),
            )
            row = conn.execute(
                "SELECT COUNT(*) FROM pending_messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return int(row[0]) if row else 0

    def list_pending_messages(self, session_id: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, session_id, message, attachments FROM pending_messages "
                "WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        return [self._pending_row(row) for row in rows]

    def count_pending_messages(self, session_id: str) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM pending_messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return int(row[0]) if row else 0

    def list_pending_message_sessions(self) -> list[str]:
        """有 pending message 的会话 id（迁移回填时用）。"""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT DISTINCT session_id FROM pending_messages ORDER BY session_id"
            ).fetchall()
        return [row[0] for row in rows]

    def claim_pending_message(self, session_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                """
                DELETE FROM pending_messages
                 WHERE id = (
                       SELECT id FROM pending_messages
                        WHERE session_id = ? ORDER BY id ASC LIMIT 1
                 )
                RETURNING id, session_id, message, attachments
                """,
                (session_id,),
            ).fetchone()
        return self._pending_row(row) if row is not None else None

    def restore_pending_message(self, item: dict[str, Any]) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO pending_messages "
                "(id, session_id, message, attachments) VALUES (?, ?, ?, ?)",
                (
                    item["id"],
                    item["session_id"],
                    item["message"],
                    json.dumps(item.get("attachments") or [], ensure_ascii=False),
                ),
            )

    def delete_pending_messages(self, session_id: str) -> int:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM pending_messages WHERE session_id = ?", (session_id,)
            )
        return cur.rowcount
