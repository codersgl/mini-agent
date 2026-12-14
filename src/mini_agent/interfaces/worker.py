"""mini-agent-worker：本地后台任务执行进程（领取 SQLite 队列里的任务并执行）。"""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from ..core.config import home_dir, load_settings
from ..core.errors import ConfigError
from ..core.tasks import TaskQueue
from ..storage import SqliteHistoryStore
from ..tools.background import DEFAULT_TIMEOUT
from ..tools.shell import (
    build_shell_env,
    check_pre_bash,
    notify_post_bash,
    terminate_process,
)

logger = logging.getLogger(__name__)


class BackgroundTaskWorker:
    """从 SQLite 的 background_tasks 队列领任务、跑子进程、写回结果。"""

    def __init__(
        self,
        store: TaskQueue,
        *,
        worker_id: str | None = None,
        lease_seconds: float = 30.0,
        poll_interval: float = 1.0,
        tasks_dir: Path | None = None,
        max_output_chars: int = 30_000,
        max_attempts: int = 3,
        env_policy: dict[str, Any] | None = None,
    ) -> None:
        self.store = store
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.lease_seconds = lease_seconds
        self.poll_interval = poll_interval
        self.tasks_dir = Path(tasks_dir) if tasks_dir else home_dir() / "tasks"
        self.tasks_dir.mkdir(parents=True, exist_ok=True)
        self.max_output_chars = max_output_chars
        self.max_attempts = max_attempts
        # 与 BashTool 相同的 shell_environment_policy；None 表示原样继承环境。
        self.env_policy = env_policy

    def reconcile(self) -> list[str]:
        """启动对账：把租约过期的 running 任务重新入队（或判 failed）。"""
        return self.store.requeue_expired_background_tasks(self.max_attempts)

    def run_once(self) -> bool:
        """领取并执行一个任务；没有可领取的返回 False。"""
        task = self.store.claim_background_task(self.worker_id, self.lease_seconds)
        if task is None:
            return False
        self._run_task(task)
        return True

    def run_forever(self, stop: Any = None) -> None:
        while not (stop is not None and stop.is_set()):
            with contextlib.suppress(Exception):
                self.reconcile()
            while self.run_once():
                pass
            if stop is not None:
                stop.wait(self.poll_interval)
            else:
                time.sleep(self.poll_interval)

    # —— 执行一个任务 ——

    def _run_task(self, task: dict[str, Any]) -> None:
        task_id = task["task_id"]
        command = task["command"]
        timeout = task.get("timeout") or DEFAULT_TIMEOUT
        output_path = self.tasks_dir / f"{task_id}.log"
        deadline = time.monotonic() + float(timeout)
        cwd = task.get("cwd") or str(Path.cwd())
        timed_out = False
        cancelled = False

        # 与 BashTool 共用同一套 pre_bash 钩子（非零退出即拒绝）。
        try:
            check_pre_bash(command, cwd)
        except PermissionError as exc:
            self.store.finish_background_task(
                task_id, status="failed", output_preview=str(exc)
            )
            return

        try:
            with open(output_path, "w", encoding="utf-8", errors="replace") as out:
                proc = subprocess.Popen(
                    command,
                    shell=True,
                    cwd=cwd,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    text=True,
                    env=build_shell_env(self.env_policy),
                    start_new_session=(os.name == "posix"),
                )
                last_beat = time.monotonic()
                while proc.poll() is None:
                    now = time.monotonic()
                    if now > deadline:
                        timed_out = True
                        terminate_process(proc)
                        break
                    current = self.store.get_background_task(task_id)
                    if current is not None and current.get("status") == "cancelled":
                        cancelled = True
                        terminate_process(proc)
                        break
                    if now - last_beat >= max(1.0, self.lease_seconds / 3):
                        self.store.renew_background_task_lease(
                            task_id, self.worker_id, self.lease_seconds
                        )
                        last_beat = now
                    time.sleep(0.05)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=5)
        except Exception as exc:
            logger.exception("后台任务执行出错：task=%s", task_id)
            self.store.finish_background_task(
                task_id, status="failed", output_preview=f"执行出错：{exc}"
            )
            return

        if cancelled:
            return  # 状态已由 cancel_background_task 置为 cancelled

        text = ""
        with contextlib.suppress(OSError):
            text = output_path.read_text(encoding="utf-8", errors="replace")
        preview = text[: self.max_output_chars]
        if timed_out:
            self.store.finish_background_task(
                task_id,
                status="failed",
                exit_code=None,
                output_path=str(output_path),
                output_preview=f"命令超时（>{timeout:g}s）\n{preview}",
            )
            return
        exit_code = proc.returncode
        # 与 BashTool 共用的 post_bash 钩子（观察性质，不影响结果）。
        notify_post_bash(command, cwd, exit_code)
        self.store.finish_background_task(
            task_id,
            status="succeeded" if exit_code == 0 else "failed",
            exit_code=exit_code,
            output_path=str(output_path),
            output_preview=preview,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mini-agent-worker",
        description="mini-agent 的后台任务执行进程（与 mini-agent-web 共用同一个库）",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="会话/任务库（默认 ~/.mini-agent/sessions.db）",
    )
    parser.add_argument("--task-dir", type=Path, default=None, help="任务输出目录")
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--lease-seconds", type=float, default=30.0)
    parser.add_argument(
        "--once", action="store_true", help="跑一个任务就退出（测试用）"
    )
    args = parser.parse_args(argv)

    db_path = args.db or (home_dir() / "sessions.db")
    store = SqliteHistoryStore(db_path)
    # 与 web 侧 BashTool 用同一份 shell_environment_policy；没有配置时原样继承。
    try:
        env_policy = load_settings().shell_env_policy
    except ConfigError:
        env_policy = None
    worker = BackgroundTaskWorker(
        store,
        lease_seconds=args.lease_seconds,
        poll_interval=args.poll_interval,
        tasks_dir=args.task_dir,
        env_policy=env_policy,
    )
    if args.once:
        worker.reconcile()
        worker.run_once()
        return 0
    with contextlib.suppress(KeyboardInterrupt):
        worker.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
