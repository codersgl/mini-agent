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

from ..core.history import SessionSummary, Workspace
from ..core.messages import Context

_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_history (
    session_id TEXT PRIMARY KEY,
    messages TEXT NOT NULL,
    title TEXT,
    workspace_id TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    root TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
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
            conn.executescript(_SCHEMA)
            self._migrate(conn)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        # 并发写冲突时最多等待，而不是立刻抛 "database is locked"。
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """兼容旧库：补齐 title / workspace_id 列（workspaces 表由 _SCHEMA 建好）。"""
        columns = {row[1] for row in conn.execute("PRAGMA table_info(session_history)")}
        if "title" not in columns:
            conn.execute("ALTER TABLE session_history ADD COLUMN title TEXT")
        if "workspace_id" not in columns:
            conn.execute("ALTER TABLE session_history ADD COLUMN workspace_id TEXT")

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

    # —— 工作区 ——
    def list_workspaces(self) -> list[Workspace]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT id, name, root, created_at, updated_at
                FROM workspaces
                ORDER BY rowid ASC
                """
            ).fetchall()
        return [self._workspace_from_row(row) for row in rows]

    def get_workspace(self, workspace_id: str) -> Workspace | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT id, name, root, created_at, updated_at
                FROM workspaces WHERE id = ?
                """,
                (workspace_id,),
            ).fetchone()
        return self._workspace_from_row(row) if row is not None else None

    def create_workspace(self, workspace_id: str, name: str, root: str) -> Workspace:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO workspaces (id, name, root, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (workspace_id, name, root),
            )
        return Workspace(id=workspace_id, name=name, root=root)

    def rename_workspace(self, workspace_id: str, name: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                UPDATE workspaces
                SET name = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (name, workspace_id),
            )

    def delete_workspace(self, workspace_id: str) -> list[str]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT session_id FROM session_history WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchall()
        removed = [row[0] for row in rows]
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "DELETE FROM session_history WHERE workspace_id = ?",
                (workspace_id,),
            )
            conn.execute("DELETE FROM workspaces WHERE id = ?", (workspace_id,))
        return removed

    def get_session_workspace(self, session_id: str) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT workspace_id FROM session_history WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return row[0] if row is not None else None

    def set_session_workspace(self, session_id: str, workspace_id: str | None) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO session_history
                    (session_id, messages, workspace_id, updated_at)
                VALUES (?, '[]', ?, CURRENT_TIMESTAMP)
                ON CONFLICT(session_id) DO UPDATE SET
                    workspace_id = excluded.workspace_id
                """,
                (session_id, workspace_id),
            )

    @staticmethod
    def _workspace_from_row(row: object) -> Workspace:
        id_, name, root, created_at, updated_at = row  # type: ignore[misc]
        return Workspace(
            id=id_,
            name=name,
            root=root,
            created_at=created_at,
            updated_at=updated_at,
        )
