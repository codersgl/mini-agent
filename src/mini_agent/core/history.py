"""会话历史的存储端口与默认内存实现。

运行时（``Agent``）只持有内存中的历史；持久化由接口层在 ``run`` 之外通过
:class:`HistoryStore` 读写，避免核心循环依赖具体存储。
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol, runtime_checkable

from .messages import Context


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
    """会话历史与元数据的读写端口，可替换为文件、数据库或远程服务。"""

    def load(self, session_id: str) -> list[Context]:
        """返回会话历史；会话不存在时返回空列表。"""
        ...

    def save(self, session_id: str, history: Sequence[Context]) -> None:
        """覆盖写入会话历史。"""
        ...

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

    # —— 工作区（会话分组 + 工具根目录）——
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

    # —— 后台任务（background_tasks / task_continuations）——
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
        """登记一个 queued 任务及其 pending 续跑项（kind: notify | resume）。"""
        ...

    def get_background_task(self, task_id: str) -> dict[str, Any] | None:
        """按 task_id 取任务；不存在时返回 None。"""
        ...

    def list_background_tasks(
        self, session_id: str | None = None
    ) -> list[dict[str, Any]]:
        """列出某会话（或全部）的后台任务。"""
        ...

    def claim_background_task(
        self, worker_id: str, lease_seconds: float = 30.0
    ) -> dict[str, Any] | None:
        """原子领取一条 queued 任务：置 running、attempt+1 并写租约。"""
        ...

    def renew_background_task_lease(
        self, task_id: str, worker_id: str, lease_seconds: float = 30.0
    ) -> bool:
        """续租；只有任务仍由该 worker 运行时成功。"""
        ...

    def finish_background_task(
        self,
        task_id: str,
        *,
        status: str,
        exit_code: int | None = None,
        output_path: str | None = None,
        output_preview: str | None = None,
    ) -> bool:
        """把任务写到终态（已 cancelled 的不可覆盖）。"""
        ...

    def cancel_background_task(self, task_id: str) -> bool:
        """把 queued/running 任务标为 cancelled。"""
        ...

    def requeue_expired_background_tasks(self, max_attempts: int = 3) -> list[str]:
        """租约过期的 running 任务：未超重试上限的重新入队，否则判 failed。"""
        ...

    def list_task_continuations(
        self, *, session_id: str | None = None, state: str | None = None
    ) -> list[dict[str, Any]]:
        """列出续跑项（可按 session / state 过滤）。"""
        ...

    def list_ready_continuations(self) -> list[dict[str, Any]]:
        """state=pending 且任务已到终态的续跑项（附带任务终态信息与 kind）。"""
        ...

    def claim_task_continuation(self, task_id: str) -> bool:
        """CAS：把续跑项从 pending 抢到 resumed。"""
        ...

    def set_task_continuation_state(self, task_id: str, state: str) -> None:
        """设置续跑项状态（resumed / continued / pending）。"""
        ...

    def reset_resumed_continuations(self) -> int:
        """启动对账：把上次未跑完的 resumed 续跑项重置回 pending。"""
        ...

    def has_pending_continuation(self, session_id: str) -> bool:
        """该会话是否有等待 / 正在续跑的后台任务回合。"""
        ...


class InMemoryHistoryStore:
    """进程内实现；进程退出即丢失，用于默认行为与测试。"""

    def __init__(self) -> None:
        self._sessions: dict[str, list[Context]] = {}
        self._titles: dict[str, str] = {}
        self._workspaces: dict[str, Workspace] = {}
        self._session_workspace: dict[str, str] = {}
        self._tasks: dict[str, dict] = {}
        self._continuations: dict[str, dict] = {}

    def load(self, session_id: str) -> list[Context]:
        return list(self._sessions.get(session_id, []))

    def save(self, session_id: str, history: Sequence[Context]) -> None:
        self._sessions[session_id] = list(history)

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
            "status": "queued",
            "attempt": 0,
            "worker_id": None,
            "lease_until": 0.0,
            "exit_code": None,
            "output_path": None,
            "output_preview": None,
        }
        self._continuations[task_id] = {
            "task_id": task_id,
            "session_id": session_id,
            "tool_call_id": tool_call_id,
            "state": "pending",
            "kind": kind,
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

    def list_task_continuations(
        self, *, session_id: str | None = None, state: str | None = None
    ) -> list[dict]:
        return [
            dict(cont)
            for cont in self._continuations.values()
            if (session_id is None or cont["session_id"] == session_id)
            and (state is None or cont["state"] == state)
        ]

    def list_ready_continuations(self) -> list[dict]:
        ready = []
        for task_id, cont in self._continuations.items():
            task = self._tasks.get(task_id)
            if (
                cont["state"] == "pending"
                and task
                and task["status"]
                in (
                    "succeeded",
                    "failed",
                    "cancelled",
                )
            ):
                ready.append(
                    {
                        **cont,
                        "task_status": task["status"],
                        "exit_code": task.get("exit_code"),
                        "output_path": task.get("output_path"),
                        "output_preview": task.get("output_preview"),
                    }
                )
        return ready

    def claim_task_continuation(self, task_id: str) -> bool:
        cont = self._continuations.get(task_id)
        if cont is None or cont["state"] != "pending":
            return False
        cont["state"] = "resumed"
        return True

    def set_task_continuation_state(self, task_id: str, state: str) -> None:
        if task_id in self._continuations:
            self._continuations[task_id]["state"] = state

    def reset_resumed_continuations(self) -> int:
        count = 0
        for cont in self._continuations.values():
            if cont["state"] == "resumed":
                cont["state"] = "pending"
                count += 1
        return count

    def has_pending_continuation(self, session_id: str) -> bool:
        return any(
            cont["session_id"] == session_id and cont["state"] in ("pending", "resumed")
            for cont in self._continuations.values()
        )
