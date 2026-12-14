"""SQLite 适配器：会话历史读写（``HistoryStore`` / ``VersionedHistoryStore`` 端口）。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from contextlib import closing

from ..core.messages import Context


class SqliteHistoryPart:
    """会话历史读写（``HistoryStore`` / ``VersionedHistoryStore`` 端口）。"""

    def load(self, session_id: str) -> list[Context]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT messages FROM session_history WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return []
        return [Context.from_dict(item) for item in json.loads(row[0])]

    def save(self, session_id: str, history: Sequence[Context]) -> None:
        payload = json.dumps(
            [message.to_dict() for message in history], ensure_ascii=False
        )
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO session_history
                    (session_id, messages, revision, updated_at)
                VALUES (?, ?, 1, CURRENT_TIMESTAMP)
                ON CONFLICT(session_id) DO UPDATE SET
                    messages = excluded.messages,
                    revision = session_history.revision + 1,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (session_id, payload),
            )

    def get_revision(self, session_id: str) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT revision FROM session_history WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def save_if_revision(
        self, session_id: str, history: Sequence[Context], expected_revision: int
    ) -> int | None:
        """CAS：只在 revision 仍等于 expected 时覆盖写，返回新 revision。"""
        payload = json.dumps(
            [message.to_dict() for message in history], ensure_ascii=False
        )
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                UPDATE session_history
                   SET messages = ?, revision = revision + 1,
                       updated_at = CURRENT_TIMESTAMP
                 WHERE session_id = ? AND revision = ?
                """,
                (payload, session_id, expected_revision),
            )
        if cur.rowcount != 1:
            return None
        return expected_revision + 1
