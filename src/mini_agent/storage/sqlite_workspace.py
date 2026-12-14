"""SQLite 适配器：工作区（``WorkspaceStore`` 端口）。"""

from __future__ import annotations

from contextlib import closing

from ..core.history import Workspace


class SqliteWorkspacePart:
    """SQLite 适配器：工作区（``WorkspaceStore`` 端口）。"""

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
