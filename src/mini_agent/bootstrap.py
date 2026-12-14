"""组合根：把配置、模型、工具装配成 Agent。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from .core.agent import Agent
from .core.config import (
    ModelConfig,
    ProviderConfig,
    Settings,
    default_context_window,
    load_agents_prompt,
    load_settings,
)
from .core.errors import ConfigError
from .core.messages import Context
from .providers import OpenAICompatibleModel
from .tools import ToolRegistry, default_registry
from .tools.websearch import register_web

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
    model: OpenAICompatibleModel, base_url: str | None, model_name: str
) -> int | None:
    key = (base_url, model_name)
    if key not in _context_window_cache:
        fetch = getattr(model, "fetch_context_window", None)
        try:
            value = fetch() if callable(fetch) else None
        except Exception:  # noqa: BLE001 - 探测失败不阻塞启动
            value = None
        _context_window_cache[key] = value
    return _context_window_cache[key]


def _context_window_for(
    settings: Settings,
    model: OpenAICompatibleModel,
    provider: ProviderConfig,
    model_name: str,
) -> int:
    """按 settings 的窗口策略，为指定 provider/model 决定上下文窗口。"""
    if settings.context_window_explicit:
        return settings.agent.context_window
    detected = _detected_context_window(model, provider.base_url, model_name)
    return detected if detected and detected > 0 else default_context_window(model_name)


def build_model(
    settings: Settings,
    provider_name: str,
    model_name: str,
    tools: ToolRegistry,
    *,
    detect_window: bool = True,
) -> tuple[OpenAICompatibleModel, int]:
    """为指定 provider/model 构造模型适配器并解析上下文窗口。

    供运行期「切换模型」使用：校验 provider 存在且具备 API key，缺一即抛
    :class:`ConfigError`（接口层映射为 400），绝不回退到静默换用其它 provider。
    ``detect_window=False`` 时跳过 ``/models`` 窗口探测（标题等不需要窗口的
    辅助模型用，避免一次多余网络请求）。
    """
    provider = settings.available_providers.get(provider_name)
    if provider is None:
        available = ", ".join(sorted(settings.available_providers)) or "(未配置)"
        raise ConfigError(
            f"未知 provider {provider_name!r}，可用的 provider: {available}"
        )
    if not provider.api_key:
        raise ConfigError(f"provider {provider_name!r} 缺少 API key，无法切换")

    model = OpenAICompatibleModel(
        config=ModelConfig(model_name=model_name, provider=provider),
        tools=tools,
    )
    window = (
        _context_window_for(settings, model, provider, model_name)
        if detect_window
        else settings.agent.context_window
    )
    return model, window


def _register_web_tools(tools: ToolRegistry, settings: Settings) -> None:
    """按 ``[web_search]`` 配置注册网页搜索/抓取工具。

    复用 ``web.provider`` 所指 provider 的 api_key / base_url（默认 deepseek）；
    该 provider 没有 key 时 ``register_web`` 会静默跳过，不注册任何工具。
    """
    web = settings.web
    provider = settings.available_providers.get(web.provider)
    base_url = (
        web.base_url
        or (provider.base_url if provider is not None else None)
        or "https://api.deepseek.com"
    )
    register_web(
        tools,
        api_key=provider.api_key if provider is not None else "",
        base_url=base_url,
        timeout=web.timeout,
        default_count=web.default_count,
        max_content_chars=web.max_content_chars,
        max_fetch_chars=web.max_fetch_chars,
    )


def _workspace_agents_prompt(workspace_root: Path | None) -> str | None:
    """读取某工作区根目录下的 ``AGENTS.md``（按目录信任，非交互默认不加载）。

    启动目录（``cwd``）的 ``AGENTS.md`` 已由 :func:`load_settings` 合入基础提示词，
    这里对与 ``cwd`` 相同的工作区直接跳过，避免重复追加。
    """
    root = (workspace_root or Path.cwd()).expanduser().resolve()
    if root == Path.cwd().resolve():
        return None
    return load_agents_prompt(root, trusted=None)


def build_agent(
    settings: Settings | None = None,
    *,
    history: Sequence[Context] | None = None,
    workspace_root: Path | None = None,
) -> Agent:
    settings = settings or load_settings()
    tools = default_registry(env_policy=settings.shell_env_policy, root=workspace_root)
    _register_web_tools(tools, settings)
    model = OpenAICompatibleModel(config=settings.model, tools=tools)

    agent_config = settings.agent
    # 每个工作区各自加载其 AGENTS.md（受信任目录才加载），实现项目级指令隔离。
    if agents_prompt := _workspace_agents_prompt(workspace_root):
        agent_config = replace(
            agent_config,
            system_prompt=f"{agent_config.system_prompt}\n\n{agents_prompt}",
        )
    detected = (
        None
        if settings.context_window_explicit
        else _detected_context_window(
            model, settings.model.provider.base_url, settings.model.model_name
        )
    )
    window = effective_context_window(settings, detected)
    if window != agent_config.context_window:
        agent_config = replace(agent_config, context_window=window)

    return Agent(
        model=model,
        tools=tools,
        config=agent_config,
        history=history,
    )
