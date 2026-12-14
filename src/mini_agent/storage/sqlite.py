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

from ..core.history import SessionSummary
from ..core.messages import Context

_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_history (
    session_id TEXT PRIMARY KEY,
    messages TEXT NOT NULL,
    title TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


class SqliteHistoryStore:
    """把会话历史持久化到 SQLite 文件。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            # WAL：读写不互相阻塞，适合「一个 Web 进程 + 多个线程」的并发访问；
            # NORMAL 同步在 WAL 下兼顾性能与崩溃安全。
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute(_SCHEMA)
            self._migrate(conn)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        # 并发写冲突时最多等待，而不是立刻抛 "database is locked"。
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """兼容旧库：为已存在的表补上 title 列。"""
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(session_history)")
        }
        if "title" not in columns:
            conn.execute("ALTER TABLE session_history ADD COLUMN title TEXT")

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
                SELECT session_id, title, updated_at
                FROM session_history
                ORDER BY updated_at DESC, session_id ASC
                """
            ).fetchall()
        return [
            SessionSummary(session_id=row[0], title=row[1], updated_at=row[2])
            for row in rows
        ]

    def delete(self, session_id: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "DELETE FROM session_history WHERE session_id = ?",
                (session_id,),
            )
