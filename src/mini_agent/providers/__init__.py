"""模型供应商适配器：core 定义端口，这里提供具体实现。

新增供应商时在此目录下实现同一个端口，由组合根按配置注入。
"""

from .openai import OpenAICompatibleModel

__all__ = ["OpenAICompatibleModel"]
