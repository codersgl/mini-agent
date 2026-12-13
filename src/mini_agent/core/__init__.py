"""Agent 核心：纯领域模型与主循环，不依赖第三方 SDK，不做 I/O 展示。

对外公开的入口统一由 ``mini_agent`` 包门面导出；这里不做 re-export，
避免出现 ``mini_agent.core.X`` 与 ``mini_agent.X`` 两套公开路径。
"""
