"""对外可见的错误类型，供各接口层统一捕获。"""


class MiniAgentError(Exception):
    """所有可预期错误的基类。"""


class ConfigError(MiniAgentError):
    """配置缺失或非法。"""


class MaxStepsExceeded(MiniAgentError):
    """Agent 在最大步数内没有收敛。"""
