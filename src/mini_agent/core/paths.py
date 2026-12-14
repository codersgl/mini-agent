"""用户级私有目录（``~/.mini-agent``）的定位。

放在最底层的小模块：``core.config`` 与 ``core.trust`` 都要用它，谁依赖谁都会
形成函数内延迟 import 的暗环（``config -> trust -> config``）。把它提到两者
都能无环 import 的底层即可。
"""

from __future__ import annotations

import os
from pathlib import Path


def home_dir() -> Path:
    """mini-agent 的用户级私有目录（会话库、用户级配置、钩子）。

    默认 ``~/.mini-agent``；可用 ``MINI_AGENT_HOME`` 覆盖（测试与容器常用）。
    该目录用于存放**不属于仓库**的用户数据，绝不该放进被审计的工作目录。
    """
    override = os.getenv("MINI_AGENT_HOME")
    return Path(override).expanduser() if override else Path.home() / ".mini-agent"
