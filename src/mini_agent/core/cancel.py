"""协作式中断：把「停止按钮 / Ctrl+C」从接口层传到模型与工具。

一个 :class:`CancelToken` 由接口层创建，随 ``run`` / ``run_stream`` 一路下传。
它解决两类问题：

1. **主动放弃**：主循环在每个事件边界、每次工具调用前检查 ``is_cancelled``，
   已取消就抛 :class:`Cancelled` 立刻收尾。
2. **打断正在阻塞的调用**：模型流、子进程这类阻塞在 I/O 上的调用，光靠轮询标志
   检查不到。为此提供 ``register``，让持有底层资源的组件登记一个「强制解除阻塞」
   的回调（例如关闭 HTTP 流、杀掉子进程）。``cancel()`` 被调用时会立即执行它们，
   让阻塞线程尽快抛错退出。

``Cancelled`` 继承 :class:`BaseException`，从而绕过各处的 ``except Exception``
（工具错误本应回传给模型，但「用户主动中断」不应被当成工具失败吞掉）。
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable


class Cancelled(BaseException):
    """用户主动中断一次运行时抛出，用于快速解栈。"""


class CancelToken:
    """线程安全的中断令牌，支持登记「强制解除阻塞」的回调。"""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[], None]] = []

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise Cancelled()

    def cancel(self) -> None:
        """标记已取消，并立即执行所有已登记的解除阻塞回调（幂等）。"""
        with self._lock:
            if self._event.is_set():
                return
            self._event.set()
            callbacks = list(self._callbacks)
            self._callbacks.clear()
        for callback in callbacks:
            # 清理回调失败不应影响取消流程。
            with contextlib.suppress(Exception):
                callback()

    def register(self, callback: Callable[[], None]) -> Callable[[], None]:
        """登记一个解除阻塞回调，返回「注销」函数。

        若登记时令牌已取消，则立即执行该回调（并返回空的注销函数），避免竞态。
        """
        with self._lock:
            if not self._event.is_set():
                self._callbacks.append(callback)

                def unregister() -> None:
                    with self._lock, contextlib.suppress(ValueError):
                        self._callbacks.remove(callback)

                return unregister
        with contextlib.suppress(Exception):
            callback()
        return lambda: None
