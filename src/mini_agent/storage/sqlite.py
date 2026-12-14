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
from typing import Any

from ..core.history import SessionSummary, Workspace
from ..core.messages import Context

_TASK_FIELDS = (
    "task_id",
    "session_id",
    "tool_call_id",
    "command",
    "cwd",
    "timeout",
    "status",
    "attempt",
    "worker_id",
    "lease_until",
    "exit_code",
    "output_path",
    "output_preview",
    "created_at",
    "updated_at",
)
_TASK_SELECT = ", ".join(_TASK_FIELDS)


def _task_row(row: tuple[Any, ...]) -> dict[str, Any]:
    return dict(zip(_TASK_FIELDS, row, strict=True))


_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_history (
    session_id TEXT PRIMARY KEY,
    messages TEXT NOT NULL,
    title TEXT,
    workspace_id TEXT,
    revision INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    root TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS background_tasks (
    task_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    tool_call_id TEXT NOT NULL,
    command TEXT NOT NULL,
    cwd TEXT NOT NULL DEFAULT '',
    timeout REAL,
    status TEXT NOT NULL DEFAULT 'queued',
    attempt INTEGER NOT NULL DEFAULT 0,
    worker_id TEXT,
    lease_until TEXT,
    exit_code INTEGER,
    output_path TEXT,
    output_preview TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS task_continuations (
    task_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    tool_call_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    kind TEXT NOT NULL DEFAULT 'notify',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS pending_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    message TEXT NOT NULL,
    attachments TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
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

    # —— 后台任务（挂起型工具调用）——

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

    # —— 任务续跑（完成 → agent 自动续跑）——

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

    # —— 挂起期间待发消息（落库队列，重启不丢）——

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
