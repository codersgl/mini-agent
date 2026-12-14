"""SQLite 适配器：per-session turn mailbox（``TurnQueue`` 端口）。"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from contextlib import closing
from typing import Any

from .sqlite_schema import _TURN_SELECT, _turn_row


class SqliteTurnQueuePart:
    """SQLite 适配器：per-session turn mailbox（``TurnQueue`` 端口）。"""

    def enqueue_session_turn(
        self,
        session_id: str,
        kind: str,
        payload: dict[str, Any] | None = None,
        *,
        turn_id: str | None = None,
    ) -> str:
        """向该会话的 mailbox 追加一个 turn（按 seq FIFO），返回 turn_id。

        ``turn_id`` 可显式指定（回填旧记录时用它做幂等键）；省略则随机生成。
        """
        turn_id = turn_id or uuid.uuid4().hex
        data = json.dumps(payload or {}, ensure_ascii=False)
        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM session_turns "
                "WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            seq = int(row[0]) if row else 1
            conn.execute(
                "INSERT INTO session_turns "
                "(turn_id, session_id, seq, kind, payload, state) "
                "VALUES (?, ?, ?, ?, ?, 'queued')",
                (turn_id, session_id, seq, kind, data),
            )
        return turn_id

    def get_session_turn(self, turn_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                f"SELECT {_TURN_SELECT} FROM session_turns WHERE turn_id = ?",
                (turn_id,),
            ).fetchone()
        return _turn_row(row) if row is not None else None

    def list_session_turns(
        self, session_id: str | None = None, state: str | None = None
    ) -> list[dict[str, Any]]:
        query = f"SELECT {_TURN_SELECT} FROM session_turns WHERE 1=1"
        params: list[Any] = []
        if session_id is not None:
            query += " AND session_id = ?"
            params.append(session_id)
        if state is not None:
            query += " AND state = ?"
            params.append(state)
        query += " ORDER BY session_id ASC, seq ASC"
        with closing(self._connect()) as conn:
            rows = conn.execute(query, params).fetchall()
        return [_turn_row(row) for row in rows]

    def list_session_turn_sessions(self) -> list[str]:
        """有 queued turn 的会话（调度器候选集）。"""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT DISTINCT session_id FROM session_turns "
                "WHERE state = 'queued' ORDER BY session_id"
            ).fetchall()
        return [row[0] for row in rows]

    def get_session_turn_head(self, session_id: str) -> dict[str, Any] | None:
        """该会话 mailbox 的队首 queued turn（不越过队首取后面的项）。"""
        with closing(self._connect()) as conn:
            row = conn.execute(
                f"SELECT {_TURN_SELECT} FROM session_turns "
                "WHERE session_id = ? AND state = 'queued' "
                "ORDER BY seq ASC LIMIT 1",
                (session_id,),
            ).fetchone()
        return _turn_row(row) if row is not None else None

    def get_session_state(self, session_id: str) -> dict[str, Any]:
        """会话调度状态；没有记录时视为 idle。"""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT session_id, phase, active_turn_id, awaiting_tool_call_id, "
                "updated_at FROM session_state WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return {
                "session_id": session_id,
                "phase": "idle",
                "active_turn_id": None,
                "awaiting_tool_call_id": None,
                "updated_at": None,
            }
        return {
            "session_id": row[0],
            "phase": row[1],
            "active_turn_id": row[2],
            "awaiting_tool_call_id": row[3],
            "updated_at": row[4],
        }

    def set_session_state(
        self,
        session_id: str,
        phase: str,
        *,
        active_turn_id: str | None = None,
        awaiting_tool_call_id: str | None = None,
    ) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO session_state "
                "(session_id, phase, active_turn_id, awaiting_tool_call_id) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET "
                "phase = excluded.phase, "
                "active_turn_id = excluded.active_turn_id, "
                "awaiting_tool_call_id = excluded.awaiting_tool_call_id, "
                "updated_at = CURRENT_TIMESTAMP",
                (session_id, phase, active_turn_id, awaiting_tool_call_id),
            )

    def claim_session_turn(
        self, turn_id: str, worker_id: str, lease_seconds: float = 30.0
    ) -> bool:
        """CAS：queued → running，attempts+1 并写租约。

        同时记下 history 的 base revision，供提交时做 revision CAS。
        """
        lease = f"+{int(lease_seconds)} seconds"
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "UPDATE session_turns SET state = 'running', attempts = attempts + 1, "
                "base_revision = CASE WHEN base_revision = 0 THEN COALESCE("
                "(SELECT revision FROM session_history "
                "WHERE session_id = session_turns.session_id), 0) "
                "ELSE base_revision END, "
                "lease_owner = ?, lease_until = datetime('now', ?), "
                "updated_at = CURRENT_TIMESTAMP "
                "WHERE turn_id = ? AND state = 'queued' "
                "AND available_at <= datetime('now')",
                (worker_id, lease, turn_id),
            )
        return cur.rowcount == 1

    def commit_session_turn(
        self,
        session_id: str,
        turn_id: str,
        history: Sequence[Any],
        *,
        expected_revision: int,
        phase: str,
        awaiting_tool_call_id: str | None = None,
    ) -> bool:
        """成功提交一次 turn：history 带 revision CAS + turn 置 done + session_state。

        三笔写在同一 SQLite 事务里（要么全成要么全不成），避免 ``save`` 与状态
        更新之间的崩溃窗口造成的重复续跑。返回 False 表示 revision 不匹配（别的
        写者先改了），调用方按失败重试。
        """
        payload = json.dumps(
            [message.to_dict() for message in history], ensure_ascii=False
        )
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "UPDATE session_history SET messages = ?, revision = revision + 1, "
                "updated_at = CURRENT_TIMESTAMP "
                "WHERE session_id = ? AND revision = ?",
                (payload, session_id, expected_revision),
            )
            if cur.rowcount != 1:
                return False
            conn.execute(
                "UPDATE session_turns SET state = 'done', last_error = NULL, "
                "lease_owner = NULL, lease_until = NULL, "
                "updated_at = CURRENT_TIMESTAMP WHERE turn_id = ?",
                (turn_id,),
            )
            conn.execute(
                "INSERT INTO session_state "
                "(session_id, phase, active_turn_id, awaiting_tool_call_id) "
                "VALUES (?, ?, NULL, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET "
                "phase = excluded.phase, active_turn_id = NULL, "
                "awaiting_tool_call_id = excluded.awaiting_tool_call_id, "
                "updated_at = CURRENT_TIMESTAMP",
                (session_id, phase, awaiting_tool_call_id),
            )
        return True

    def set_session_turn_state(
        self,
        turn_id: str,
        state: str,
        *,
        error: str | None = None,
        retry_delay_seconds: float | None = None,
    ) -> None:
        """落 turn 的结果态：done / failed，或回 queued 等待退避重试。"""
        with closing(self._connect()) as conn, conn:
            if state == "queued" and retry_delay_seconds is not None:
                delay = f"+{retry_delay_seconds} seconds"
                conn.execute(
                    "UPDATE session_turns SET state = 'queued', last_error = ?, "
                    "available_at = datetime('now', ?), lease_owner = NULL, "
                    "lease_until = NULL, updated_at = CURRENT_TIMESTAMP "
                    "WHERE turn_id = ?",
                    (error, delay, turn_id),
                )
            else:
                conn.execute(
                    "UPDATE session_turns SET state = ?, "
                    "last_error = COALESCE(?, last_error), "
                    "lease_owner = NULL, lease_until = NULL, "
                    "updated_at = CURRENT_TIMESTAMP WHERE turn_id = ?",
                    (state, error, turn_id),
                )

    def delete_session_turns(self, session_id: str) -> int:
        """删该会话的全部 session_turn，并清掉 session_state 行。"""
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM session_turns WHERE session_id = ?", (session_id,)
            )
            conn.execute(
                "DELETE FROM session_state WHERE session_id = ?", (session_id,)
            )
        return cur.rowcount

    def requeue_expired_session_turns(self, max_attempts: int = 5) -> list[str]:
        """租约过期的 running turn：未超重试上限的重新入队，否则判 failed。"""
        with closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT turn_id, attempts FROM session_turns "
                "WHERE state = 'running' AND lease_until < datetime('now')"
            ).fetchall()
            changed: list[str] = []
            for turn_id, attempts in rows:
                if attempts >= max_attempts:
                    conn.execute(
                        "UPDATE session_turns SET state = 'failed', "
                        "last_error = COALESCE(last_error, '租约过期判定失败'), "
                        "updated_at = CURRENT_TIMESTAMP WHERE turn_id = ?",
                        (turn_id,),
                    )
                else:
                    conn.execute(
                        "UPDATE session_turns SET state = 'queued', "
                        "lease_owner = NULL, lease_until = NULL, "
                        "updated_at = CURRENT_TIMESTAMP WHERE turn_id = ?",
                        (turn_id,),
                    )
                changed.append(turn_id)
        return changed
