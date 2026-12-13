from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigError

DEFAULT_CONFIG_FILENAME = "config.toml"
LOCAL_CONFIG_FILENAME = "config.local.toml"
AGENTS_FILENAME = "AGENTS.md"
DEFAULT_API_KEY_ENV = "OPENAI_API_KEY"
DEFAULT_SYSTEM_PROMPT = "You are a helpful assistant."


@dataclass
class ProviderConfig:
    name: str = "default"
    base_url: str | None = None
    api_key: str = ""
    timeout: float = 60.0
    max_retries: int = 2


@dataclass
class ModelConfig:
    model_name: str = "deepseek-chat"
    provider: ProviderConfig = field(default_factory=ProviderConfig)


@dataclass
class AgentConfig:
    max_step: int = 8
    system_prompt: str = DEFAULT_SYSTEM_PROMPT


@dataclass
class Settings:
    model: ModelConfig = field(default_factory=ModelConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)


def resolve_config_paths(path: str | Path | None = None) -> list[Path]:
    """按「显式参数 > 环境变量 > 当前目录」定位配置，返回按优先级排列的文件。

    默认先读 config.toml，再用 config.local.toml 覆盖（后者通常被 gitignore）。
    """
    if path is not None:
        return [Path(path)]
    if env_path := os.getenv("MINI_AGENT_CONFIG"):
        return [Path(env_path)]

    base = Path.cwd()
    return [base / DEFAULT_CONFIG_FILENAME, base / LOCAL_CONFIG_FILENAME]


def load_agents_prompt(directory: Path | None = None) -> str | None:
    """读取启动目录下的 AGENTS.md，作为项目级系统提示词。

    文件不存在或内容为空时返回 None。
    """
    path = (directory or Path.cwd()) / AGENTS_FILENAME
    if not path.is_file():
        return None
    content = path.read_text(encoding="utf-8").strip()
    return content or None


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def _resolve_provider(
    provider_name: str, providers_raw: dict[str, Any]
) -> ProviderConfig:
    if provider_name not in providers_raw:
        available = ", ".join(sorted(providers_raw)) or "(未配置)"
        raise ConfigError(
            f"未知 provider {provider_name!r}，可用的 provider: {available}"
        )

    p = providers_raw[provider_name]
    api_key_env = p.get("api_key_env", DEFAULT_API_KEY_ENV)
    api_key = os.getenv(api_key_env) or p.get("api_key", "")
    if not api_key:
        raise ConfigError(
            f"provider {provider_name!r} 缺少 API key，"
            f"请设置环境变量 {api_key_env}"
        )

    return ProviderConfig(
        name=provider_name,
        base_url=os.getenv("MINI_AGENT_BASE_URL") or p.get("base_url"),
        api_key=api_key,
        timeout=float(os.getenv("MINI_AGENT_TIMEOUT") or p.get("timeout", 60)),
        max_retries=int(
            os.getenv("MINI_AGENT_MAX_RETRIES") or p.get("max_retries", 2)
        ),
    )


def load_settings(path: str | Path | None = None) -> Settings:
    config_paths = resolve_config_paths(path)
    existing = [p for p in config_paths if p.exists()]
    if not existing:
        candidates = "、".join(str(p) for p in config_paths)
        raise ConfigError(
            f"找不到配置文件（已尝试 {candidates}），"
            "可通过 --config 或 MINI_AGENT_CONFIG 指定"
        )

    raw: dict[str, Any] = {}
    for config_path in existing:
        _deep_merge(raw, tomllib.loads(config_path.read_text(encoding="utf-8")))

    providers_raw: dict[str, Any] = raw.get("providers", {})
    agent_raw: dict[str, Any] = raw.get("agent", {})

    provider_name = (
        os.getenv("MINI_AGENT_PROVIDER") or agent_raw.get("provider", "deepseek")
    )
    provider = _resolve_provider(provider_name, providers_raw)

    max_step = int(os.getenv("MINI_AGENT_MAX_STEP") or agent_raw.get("max_step", 8))
    if max_step <= 0:
        raise ConfigError("max_step 必须大于 0")

    # 启动目录下的 AGENTS.md 作为项目级指令，追加到配置的基础系统提示词之后。
    system_prompt = os.getenv("MINI_AGENT_SYSTEM_PROMPT") or agent_raw.get(
        "system_prompt", DEFAULT_SYSTEM_PROMPT
    )
    if agents_prompt := load_agents_prompt():
        system_prompt = f"{system_prompt}\n\n{agents_prompt}"

    return Settings(
        model=ModelConfig(
            model_name=os.getenv("MINI_AGENT_MODEL")
            or agent_raw.get("model", "deepseek-chat"),
            provider=provider,
        ),
        agent=AgentConfig(max_step=max_step, system_prompt=system_prompt),
    )
