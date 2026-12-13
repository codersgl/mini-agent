"""组合根：把配置、模型、工具装配成 Agent。"""

from __future__ import annotations

from collections.abc import Sequence

from .core.agent import Agent
from .core.config import Settings, load_settings
from .core.messages import Context
from .providers import OpenAICompatibleModel
from .tools import default_registry


def build_agent(
    settings: Settings | None = None,
    *,
    history: Sequence[Context] | None = None,
) -> Agent:
    settings = settings or load_settings()
    tools = default_registry()
    model = OpenAICompatibleModel(config=settings.model, tools=tools)
    return Agent(
        model=model,
        tools=tools,
        config=settings.agent,
        history=history,
    )
