"""SQLite 版 HistoryStore 适配器。

实现按端口拆成同一包里的若干 mixin（``sqlite_history`` / ``sqlite_session_meta`` /
``sqlite_workspace`` / ``sqlite_tasks`` / ``sqlite_continuations`` / ``sqlite_pending``
/ ``sqlite_turns``），本模块只负责连接与建表，并组合成 ``SqliteHistoryStore``。
每次读写使用短连接，避免跨线程共享 ``sqlite3.Connection``。
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from .sqlite_continuations import ContinuationMixin
from .sqlite_history import HistoryStoreMixin
from .sqlite_pending import PendingMessageMixin
from .sqlite_schema import _SCHEMA
from .sqlite_session_meta import SessionMetaMixin
from .sqlite_tasks import TaskQueueMixin
from .sqlite_turns import TurnQueueMixin
from .sqlite_workspace import WorkspaceMixin


class SqliteHistoryStore(
    HistoryStoreMixin,
    SessionMetaMixin,
    WorkspaceMixin,
    TaskQueueMixin,
    ContinuationMixin,
    PendingMessageMixin,
    TurnQueueMixin,
):
    """把会话历史、元数据、工作区与后台任务持久化到 SQLite 文件。"""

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
        if "revision" not in columns:
            conn.execute(
                "ALTER TABLE session_history "
                "ADD COLUMN revision INTEGER NOT NULL DEFAULT 0"
            )
        # 旧库的 task_continuations 没有 kind 列（notify=通知式, resume=挂起式）
        cont_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(task_continuations)")
        }
        if cont_columns and "kind" not in cont_columns:
            conn.execute(
                "ALTER TABLE task_continuations "
                "ADD COLUMN kind TEXT NOT NULL DEFAULT 'notify'"
            )
