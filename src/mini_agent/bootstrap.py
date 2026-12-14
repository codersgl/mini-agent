"""组合根：把配置、模型、工具装配成 Agent。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from .core.agent import Agent
from .core.config import Settings, load_settings
from .core.messages import Context
from .providers import OpenAICompatibleModel
from .tools import default_registry

# 同一 provider base_url + 模型名的窗口探测结果缓存，避免每个会话都请求一次。
# 组合根允许持有进程级状态，核心层不涉及网络。
_context_window_cache: dict[tuple[str | None, str], int | None] = {}


def effective_context_window(settings: Settings, detected: int | None) -> int:
    """决定最终使用的上下文窗口。

    优先级：显式配置 > provider 探测到的真实值 > 配置里的默认/表值。
    """
    if getattr(settings, "context_window_explicit", False):
        return settings.agent.context_window
    if detected is not None and detected > 0:
        return detected
    return settings.agent.context_window


def _detected_context_window(
    model: OpenAICompatibleModel, settings: Settings
) -> int | None:
    key = (settings.model.provider.base_url, settings.model.model_name)
    if key not in _context_window_cache:
        fetch = getattr(model, "fetch_context_window", None)
        try:
            value = fetch() if callable(fetch) else None
        except Exception:  # noqa: BLE001 - 探测失败不阻塞启动
            value = None
        _context_window_cache[key] = value
    return _context_window_cache[key]


def build_agent(
    settings: Settings | None = None,
    *,
    history: Sequence[Context] | None = None,
) -> Agent:
    settings = settings or load_settings()
    tools = default_registry(env_policy=settings.shell_env_policy)
    model = OpenAICompatibleModel(config=settings.model, tools=tools)

    agent_config = settings.agent
    detected = _detected_context_window(model, settings)
    window = effective_context_window(settings, detected)
    if window != agent_config.context_window:
        agent_config = replace(agent_config, context_window=window)

    return Agent(
        model=model,
        tools=tools,
        config=agent_config,
        history=history,
    )
