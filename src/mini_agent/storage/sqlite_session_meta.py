"""SQLite 适配器：会话元数据（``SessionMetaStore`` 端口）。"""

from __future__ import annotations

from contextlib import closing

from ..core.history import SessionSummary


class SqliteSessionMetaPart:
    """SQLite 适配器：会话元数据（``SessionMetaStore`` 端口）。"""

    def get_title(self, session_id: str) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT title FROM session_history WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return row[0] if row else None

    def exists(self, session_id: str) -> bool:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM session_history WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return row is not None

    def set_title(self, session_id: str, title: str | None) -> None:
        # 标题独立于历史：仅更新 title 列，不覆盖已存的消息。
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO session_history (session_id, messages, title, updated_at)
                VALUES (?, '[]', ?, CURRENT_TIMESTAMP)
                ON CONFLICT(session_id) DO UPDATE SET
                    title = excluded.title,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (session_id, title),
            )

    def list_sessions(self) -> list[SessionSummary]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT session_id, title, updated_at, workspace_id
                FROM session_history
                ORDER BY updated_at DESC, session_id ASC
                """
            ).fetchall()
        return [
            SessionSummary(
                session_id=row[0],
                title=row[1],
                updated_at=row[2],
                workspace_id=row[3],
            )
            for row in rows
        ]

    def delete(self, session_id: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "DELETE FROM session_history WHERE session_id = ?",
                (session_id,),
            )
