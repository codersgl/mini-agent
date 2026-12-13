"""HistoryStore 的持久化适配器。

核心的 ``mini_agent.core.history`` 定义端口并自带零依赖的内存实现；需要落盘的
适配器放在这里，由接口层或组合根注入。
"""

from .sqlite import SqliteHistoryStore

__all__ = ["SqliteHistoryStore"]
