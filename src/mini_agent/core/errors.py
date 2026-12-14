"""对外可见的错误类型，供各接口层统一捕获。"""


class MiniAgentError(Exception):
    """所有可预期错误的基类。"""


class ConfigError(MiniAgentError):
    """配置缺失或非法。"""


class StaleSessionError(MiniAgentError):
    """保存会话历史时发现 revision 已变（乐观并发校验失败）。"""
