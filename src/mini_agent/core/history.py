"""会话历史的存储端口与默认内存实现。

运行时（``Agent``）只持有内存中的历史；持久化由接口层在 ``run`` 之外通过
:class:`HistoryStore` 读写，避免核心循环依赖具体存储。
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol, runtime_checkable

from .messages import Context
from .tasks import TaskQueue, TurnQueue


@dataclass(frozen=True)
class SessionSummary:
    """会话在列表中的简要信息：标识、标题、最近更新时间与所属工作区。"""

    session_id: str
    title: str | None = None
    updated_at: str | None = None
    workspace_id: str | None = None


@dataclass(frozen=True)
class Workspace:
    """工作区：一组会话的逻辑分组，并作为其文件/Shell 工具的根目录。"""

    id: str
    name: str
    root: str
    created_at: str | None = None
    updated_at: str | None = None


@runtime_checkable
class HistoryStore(Protocol):
    """会话历史的最小读写端口（可替换为文件、数据库或远程服务）。

    只包含 ``load`` / ``save``。会话元数据、工作区与后台任务分别由
    ``SessionMetaStore`` / ``WorkspaceStore`` 与 ``core.tasks`` 的
    ``TaskQueue`` 承载——调用方按需依赖窄端口。
    """

    def load(self, session_id: str) -> list[Context]:
        """返回会话历史；会话不存在时返回空列表。"""
        ...

    def save(self, session_id: str, history: Sequence[Context]) -> None:
        """覆盖写入会话历史。"""
        ...


@runtime_checkable
class VersionedHistoryStore(Protocol):
    """给历史存储加的可选 revision 端口（乐观并发 CAS 用）。

    ``save`` 每次成功都会把 revision 加一；``save_if_revision`` 只在当前
    revision 等于 expected 时写入，否则返回 None（说明别的写者先改了）。
    """

    def get_revision(self, session_id: str) -> int:
        """返回当前 revision（还没有会话时为 0）。"""
        ...

    def save_if_revision(
        self, session_id: str, history: Sequence[Context], expected_revision: int
    ) -> int | None:
        """CAS：revision 匹配才覆盖写，返回新 revision；不匹配返回 None。"""
        ...


@runtime_checkable
class SessionMetaStore(Protocol):
    """会话元数据端口：标题、存在性、列表与删除。"""

    def get_title(self, session_id: str) -> str | None:
        """返回会话标题；未命名或会话不存在时返回 None。"""
        ...

    def set_title(self, session_id: str, title: str | None) -> None:
        """写入（或清除）会话标题，不影响已存的历史消息。"""
        ...

    def exists(self, session_id: str) -> bool:
        """会话是否存在（已有历史或被赋予标题）。"""
        ...

    def list_sessions(self) -> list[SessionSummary]:
        """按最近更新时间倒序列出所有会话的简要信息。"""
        ...

    def delete(self, session_id: str) -> None:
        """删除会话的历史与元数据；会话不存在时为无操作。"""
        ...


@runtime_checkable
class WorkspaceStore(Protocol):
    """工作区端口：会话分组 + 工具根目录。"""

    def list_workspaces(self) -> list[Workspace]:
        """按创建顺序列出所有工作区。"""
        ...

    def get_workspace(self, workspace_id: str) -> Workspace | None:
        """按 id 取工作区；不存在时返回 None。"""
        ...

    def create_workspace(self, workspace_id: str, name: str, root: str) -> Workspace:
        """新建工作区并返回它。"""
        ...

    def rename_workspace(self, workspace_id: str, name: str) -> None:
        """重命名工作区（不影响其会话）。"""
        ...

    def delete_workspace(self, workspace_id: str) -> list[str]:
        """删除工作区及其下所有会话，返回被删除的会话 id 列表。"""
        ...

    def get_session_workspace(self, session_id: str) -> str | None:
        """返回会话所属工作区 id；未知或未归属时返回 None。"""
        ...

    def set_session_workspace(self, session_id: str, workspace_id: str | None) -> None:
        """设置会话所属工作区（不影响已存历史）。"""
        ...


@runtime_checkable
class SessionStore(
    HistoryStore,
    SessionMetaStore,
    WorkspaceStore,
    TaskQueue,
    TurnQueue,
    VersionedHistoryStore,
    Protocol,
):
    """组合端口：``SessionManager`` 目前需要的全部存储能力（过渡期别名）。

    新代码应按需依赖上面的窄端口，不要依赖这个组合类型。
    """


class InMemoryHistoryStore:
    """进程内实现；进程退出即丢失，用于默认行为与测试。"""

    def __init__(self) -> None:
        self._sessions: dict[str, list[Context]] = {}
        self._titles: dict[str, str] = {}
        self._workspaces: dict[str, Workspace] = {}
        self._session_workspace: dict[str, str] = {}
        self._tasks: dict[str, dict] = {}
        self._revisions: dict[str, int] = {}
        self._turns: dict[str, dict] = {}
        self._turn_seq: dict[str, int] = {}
        self._turn_state: dict[str, dict] = {}

    def load(self, session_id: str) -> list[Context]:
        return list(self._sessions.get(session_id, []))

    def save(self, session_id: str, history: Sequence[Context]) -> None:
        self._sessions[session_id] = list(history)
        self._revisions[session_id] = self._revisions.get(session_id, 0) + 1

    def get_revision(self, session_id: str) -> int:
        return self._revisions.get(session_id, 0)

    def save_if_revision(
        self, session_id: str, history: Sequence[Context], expected_revision: int
    ) -> int | None:
        if self.get_revision(session_id) != expected_revision:
            return None
        self.save(session_id, history)
        return self.get_revision(session_id)

    def get_title(self, session_id: str) -> str | None:
        return self._titles.get(session_id)

    def set_title(self, session_id: str, title: str | None) -> None:
        if title:
            self._titles[session_id] = title
        else:
            self._titles.pop(session_id, None)

    def exists(self, session_id: str) -> bool:
        return session_id in self._sessions or session_id in self._titles

    def list_sessions(self) -> list[SessionSummary]:
        ids = list(dict.fromkeys([*self._sessions, *self._titles]))
        return [
            SessionSummary(
                session_id=sid,
                title=self._titles.get(sid),
                workspace_id=self._session_workspace.get(sid),
            )
            for sid in ids
        ]

    def delete(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)
        self._titles.pop(session_id, None)
        self._session_workspace.pop(session_id, None)
        self._revisions.pop(session_id, None)

    def list_workspaces(self) -> list[Workspace]:
        return list(self._workspaces.values())

    def get_workspace(self, workspace_id: str) -> Workspace | None:
        return self._workspaces.get(workspace_id)

    def create_workspace(self, workspace_id: str, name: str, root: str) -> Workspace:
        workspace = Workspace(id=workspace_id, name=name, root=root)
        self._workspaces[workspace_id] = workspace
        return workspace

    def rename_workspace(self, workspace_id: str, name: str) -> None:
        workspace = self._workspaces.get(workspace_id)
        if workspace is not None:
            self._workspaces[workspace_id] = replace(workspace, name=name)

    def delete_workspace(self, workspace_id: str) -> list[str]:
        removed = [
            sid for sid, ws in self._session_workspace.items() if ws == workspace_id
        ]
        for sid in removed:
            self.delete(sid)
        self._workspaces.pop(workspace_id, None)
        return removed

    def get_session_workspace(self, session_id: str) -> str | None:
        return self._session_workspace.get(session_id)

    def set_session_workspace(self, session_id: str, workspace_id: str | None) -> None:
        if workspace_id is None:
            self._session_workspace.pop(session_id, None)
        else:
            self._session_workspace[session_id] = workspace_id

    # —— 后台任务（内存实现，测试用；字段与 SQLite 版一致）——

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
        self._tasks[task_id] = {
            "task_id": task_id,
            "session_id": session_id,
            "tool_call_id": tool_call_id,
            "command": command,
            "cwd": cwd,
            "timeout": timeout,
            "task_kind": kind,
            "status": "queued",
            "attempt": 0,
            "worker_id": None,
            "lease_until": 0.0,
            "exit_code": None,
            "output_path": None,
            "output_preview": None,
        }

    def get_background_task(self, task_id: str) -> dict | None:
        return self._tasks.get(task_id)

    def list_background_tasks(self, session_id: str | None = None) -> list[dict]:
        return [
            task
            for task in self._tasks.values()
            if session_id is None or task["session_id"] == session_id
        ]

    def claim_background_task(self, worker_id: str, lease_seconds: float = 30.0):
        for task in self._tasks.values():
            if task["status"] == "queued":
                task["status"] = "running"
                task["attempt"] = int(task.get("attempt", 0)) + 1
                task["worker_id"] = worker_id
                task["lease_until"] = time.monotonic() + lease_seconds
                return task
        return None

    def renew_background_task_lease(
        self, task_id: str, worker_id: str, lease_seconds: float = 30.0
    ) -> bool:
        task = self._tasks.get(task_id)
        if (
            task is None
            or task["status"] != "running"
            or task.get("worker_id") != worker_id
        ):
            return False
        task["lease_until"] = time.monotonic() + lease_seconds
        return True

    def requeue_expired_background_tasks(self, max_attempts: int = 3) -> list[str]:
        now = time.monotonic()
        changed: list[str] = []
        for task in self._tasks.values():
            if task["status"] != "running" or task["lease_until"] >= now:
                continue
            if int(task.get("attempt", 0)) >= max_attempts:
                task["status"] = "failed"
                task["output_preview"] = (
                    task.get("output_preview") or "租约过期判定失败"
                )
            else:
                task["status"] = "queued"
                task["worker_id"] = None
                task["lease_until"] = 0.0
            changed.append(task["task_id"])
        return changed

    def finish_background_task(
        self,
        task_id: str,
        *,
        status: str,
        exit_code: int | None = None,
        output_path: str | None = None,
        output_preview: str | None = None,
    ) -> bool:
        task = self._tasks.get(task_id)
        if task is None or task["status"] == "cancelled":
            return False
        task.update(
            status=status,
            exit_code=exit_code,
            output_path=output_path,
            output_preview=output_preview,
        )
        return True

    def cancel_background_task(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None or task["status"] not in ("queued", "running"):
            return False
        task["status"] = "cancelled"
        return True

    # —— per-session turn mailbox（内存实现，语义与 SQLite 版一致）——

    def enqueue_session_turn(
        self,
        session_id: str,
        kind: str,
        payload: dict[str, Any] | None = None,
        *,
        turn_id: str | None = None,
    ) -> str:
        turn_id = turn_id or uuid.uuid4().hex
        seq = self._turn_seq.get(session_id, 0) + 1
        self._turn_seq[session_id] = seq
        self._turns[turn_id] = {
            "turn_id": turn_id,
            "session_id": session_id,
            "seq": seq,
            "kind": kind,
            "payload": dict(payload or {}),
            "state": "queued",
            "attempts": 0,
            "base_revision": 0,
            "available_at": 0.0,
            "lease_owner": None,
            "lease_until": 0.0,
            "last_error": None,
        }
        return turn_id

    def get_session_turn(self, turn_id: str) -> dict | None:
        turn = self._turns.get(turn_id)
        return dict(turn) if turn is not None else None

    def list_session_turns(
        self, session_id: str | None = None, state: str | None = None
    ) -> list[dict]:
        turns = [
            dict(turn)
            for turn in self._turns.values()
            if (session_id is None or turn["session_id"] == session_id)
            and (state is None or turn["state"] == state)
        ]
        return sorted(turns, key=lambda item: (item["session_id"], item["seq"]))

    def list_session_turn_sessions(self) -> list[str]:
        return sorted(
            {t["session_id"] for t in self._turns.values() if t["state"] == "queued"}
        )

    def get_session_turn_head(self, session_id: str) -> dict | None:
        queued = [
            turn
            for turn in self._turns.values()
            if turn["session_id"] == session_id and turn["state"] == "queued"
        ]
        if not queued:
            return None
        return dict(min(queued, key=lambda item: item["seq"]))

    def get_session_state(self, session_id: str) -> dict:
        state = self._turn_state.get(session_id)
        if state is None:
            return {
                "session_id": session_id,
                "phase": "idle",
                "active_turn_id": None,
                "awaiting_tool_call_id": None,
                "updated_at": None,
            }
        return dict(state)

    def set_session_state(
        self,
        session_id: str,
        phase: str,
        *,
        active_turn_id: str | None = None,
        awaiting_tool_call_id: str | None = None,
    ) -> None:
        self._turn_state[session_id] = {
            "session_id": session_id,
            "phase": phase,
            "active_turn_id": active_turn_id,
            "awaiting_tool_call_id": awaiting_tool_call_id,
            "updated_at": None,
        }

    def claim_session_turn(
        self, turn_id: str, worker_id: str, lease_seconds: float = 30.0
    ) -> bool:
        turn = self._turns.get(turn_id)
        if turn is None or turn["state"] != "queued":
            return False
        if turn["available_at"] > time.monotonic():
            return False
        turn["state"] = "running"
        turn["attempts"] = int(turn.get("attempts", 0)) + 1
        if not turn.get("base_revision"):
            turn["base_revision"] = self.get_revision(turn["session_id"])
        turn["lease_owner"] = worker_id
        turn["lease_until"] = time.monotonic() + lease_seconds
        return True

    def set_session_turn_state(
        self,
        turn_id: str,
        state: str,
        *,
        error: str | None = None,
        retry_delay_seconds: float | None = None,
    ) -> None:
        turn = self._turns.get(turn_id)
        if turn is None:
            return
        turn["state"] = state
        if error is not None:
            turn["last_error"] = error
        if state == "queued" and retry_delay_seconds is not None:
            turn["available_at"] = time.monotonic() + retry_delay_seconds
        turn["lease_owner"] = None
        turn["lease_until"] = 0.0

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
        if self.get_revision(session_id) != expected_revision:
            return False
        self._sessions[session_id] = list(history)
        self._revisions[session_id] = expected_revision + 1
        turn = self._turns.get(turn_id)
        if turn is not None:
            turn["state"] = "done"
            turn["last_error"] = None
            turn["lease_owner"] = None
            turn["lease_until"] = 0.0
        self.set_session_state(
            session_id, phase, awaiting_tool_call_id=awaiting_tool_call_id
        )
        return True

    def requeue_expired_session_turns(self, max_attempts: int = 5) -> list[str]:
        now = time.monotonic()
        changed: list[str] = []
        for turn in self._turns.values():
            if turn["state"] != "running" or turn["lease_until"] >= now:
                continue
            if int(turn.get("attempts", 0)) >= max_attempts:
                turn["state"] = "failed"
                turn["last_error"] = turn.get("last_error") or "租约过期判定失败"
            else:
                turn["state"] = "queued"
                turn["lease_owner"] = None
                turn["lease_until"] = 0.0
            changed.append(turn["turn_id"])
        return changed

    def delete_session_turns(self, session_id: str) -> int:
        ids = [
            tid for tid, turn in self._turns.items() if turn["session_id"] == session_id
        ]
        for tid in ids:
            del self._turns[tid]
        self._turn_state.pop(session_id, None)
        return len(ids)
