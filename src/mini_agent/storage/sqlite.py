"""SQLite 版 HistoryStore 适配器。

会话历史整体序列化为 JSON 存入单表；``save`` 为覆盖语义，与端口约定一致。
每次读写使用短连接，避免跨线程共享 ``sqlite3.Connection``。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from ..core.messages import Context

_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_history (
    session_id TEXT PRIMARY KEY,
    messages TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


class SqliteHistoryStore:
    """把会话历史持久化到 SQLite 文件。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.execute(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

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
                INSERT INTO session_history (session_id, messages, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(session_id) DO UPDATE SET
                    messages = excluded.messages,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (session_id, payload),
            )
