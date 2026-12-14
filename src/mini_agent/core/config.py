from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .trust import get_trust

DEFAULT_CONFIG_FILENAME = "config.toml"
LOCAL_CONFIG_FILENAME = "config.local.toml"
AGENTS_FILENAME = "AGENTS.md"
DEFAULT_API_KEY_ENV = "OPENAI_API_KEY"
DEFAULT_SYSTEM_PROMPT = "You are a helpful assistant."
DEFAULT_CONTEXT_WINDOW = 131_072
DEFAULT_COMPACT_KEEP_RECENT = 4
DEFAULT_TITLE_MAX_CHARS = 20
DEFAULT_WEB_TIMEOUT = 20.0
DEFAULT_WEB_COUNT = 5
DEFAULT_WEB_MAX_CONTENT_CHARS = 20_000
DEFAULT_WEB_MAX_FETCH_CHARS = 50_000


def home_dir() -> Path:
    """mini-agent 的用户级私有目录（会话库、用户级配置、钩子）。

    默认 ``~/.mini-agent``；可用 ``MINI_AGENT_HOME`` 覆盖（测试与容器常用）。
    该目录用于存放**不属于仓库**的用户数据，绝不该放进被审计的工作目录。
    """
    override = os.getenv("MINI_AGENT_HOME")
    return Path(override).expanduser() if override else Path.home() / ".mini-agent"


# 已知模型的上下文窗口（tokens），用于在未显式配置 ``context_window`` 时
# 按模型自动推断，避免把过小的默认值当作真实窗口导致用量显示失真。
MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    "deepseek-flash": 1_048_576,
    "deepseek-v4-pro": 1_048_576,
    "deepseek-chat": 131_072,
    "deepseek-reasoner": 131_072,
    "gpt-4o": 128_000,
    "gpt-4o-mini": 128_000,
}


def default_context_window(model_name: str) -> int:
    """按模型名推断上下文窗口；未知模型退回 ``DEFAULT_CONTEXT_WINDOW``。"""
    return MODEL_CONTEXT_WINDOWS.get(model_name, DEFAULT_CONTEXT_WINDOW)


# 与 OpenAI 兼容接口的 ``reasoning_effort`` 取值保持一致。
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_REASONING_ALIASES = {
    "off": "none",
    "disabled": "none",
    "auto": None,
    "default": None,
}


def normalize_reasoning_effort(value: str | None) -> str | None:
    """把配置/接口传入的思考强度归一化为 ``reasoning_effort`` 取值。

    空值、``auto`` 与 ``default`` 表示使用模型默认行为，返回 ``None``；
    其余非法值抛出 :class:`ConfigError`，由接口层映射为 400。
    """
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text in _REASONING_ALIASES:
        return _REASONING_ALIASES[text]
    if text not in REASONING_EFFORTS:
        allowed = ", ".join(REASONING_EFFORTS)
        raise ConfigError(f"非法思考强度 {value!r}，可选值: {allowed}")
    return text


def _positive_int(value: Any, name: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} 必须是正整数，收到 {value!r}") from exc
    if number < 1:
        raise ConfigError(f"{name} 必须是正整数，收到 {value!r}")
    return number


@dataclass
class ProviderConfig:
    name: str = "default"
    base_url: str | None = None
    api_key: str = ""
    timeout: float = 60.0
    max_retries: int = 2


@dataclass
class ModelConfig:
    model_name: str = "deepseek-flash"
    provider: ProviderConfig = field(default_factory=ProviderConfig)


@dataclass
class AgentConfig:
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    # 思考强度；None 表示交给模型默认行为。
    reasoning_effort: str | None = None
    # 上下文窗口大小（tokens），用于用量显示与压缩提示。未显式配置时由
    # load_settings 按模型名推断（见 MODEL_CONTEXT_WINDOWS）。
    context_window: int = DEFAULT_CONTEXT_WINDOW
    # 压缩上下文时保留的最近对话轮数。
    compact_keep_recent: int = DEFAULT_COMPACT_KEEP_RECENT
    # 会话自动命名标题的最大字符数。
    title_max_chars: int = DEFAULT_TITLE_MAX_CHARS


@dataclass
class WebSearchConfig:
    """网页搜索/抓取（``[web_search]``）的配置。

    DeepSeek 的 Search/Fetch 接口与模型使用同一套 Bearer 鉴权，因此默认复用
    ``provider`` 所指的 ``[providers.*]`` 的 ``api_key`` 与 ``base_url``；只有在该
    provider 配了 key 时才会注册网页工具。
    """

    # 复用哪个 provider 的 api_key / base_url（默认 deepseek）。
    provider: str = "deepseek"
    # 覆盖 provider 的 base_url（一般留空；如网关地址不同再填）。
    base_url: str | None = None
    timeout: float = DEFAULT_WEB_TIMEOUT
    # web_search 默认返回条数（1-50，count 不影响计费）。
    default_count: int = DEFAULT_WEB_COUNT
    # 单条结果正文 / 单页 fetch 正文的截断上限，避免撑爆上下文。
    max_content_chars: int = DEFAULT_WEB_MAX_CONTENT_CHARS
    max_fetch_chars: int = DEFAULT_WEB_MAX_FETCH_CHARS


@dataclass
class Settings:
    model: ModelConfig = field(default_factory=ModelConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    # 配置里声明的全部 provider（name -> 配置），供运行期切换模型时枚举/校验。
    # 仅在后端使用，接口层只暴露 name / base_url / 是否有 key，绝不外泄 api_key。
    available_providers: dict[str, ProviderConfig] = field(default_factory=dict)
    # ``context_window`` 是否由用户显式指定。为 False 时允许组合根向 provider
    # 探测模型的真实窗口（见 bootstrap.build_agent）。
    context_window_explicit: bool = False
    # bash 子进程环境策略（``[shell_environment_policy]``）。空 dict 表示不脱敏。
    shell_env_policy: dict[str, Any] = field(default_factory=dict)
    # 网页搜索/抓取的配置（``[web_search]``）。
    web: WebSearchConfig = field(default_factory=WebSearchConfig)
    # 允许创建为工作区的父目录白名单（``[workspace] allowed_roots``）。
    # 为空表示不限制（任意已存在目录都能作为工作区，适合本地单人使用）。
    workspace_allowed_roots: list[Path] = field(default_factory=list)


def _parse_shell_env_policy(raw: Any) -> dict[str, Any]:
    """把 ``[shell_environment_policy]`` 归一化成 filter_env 可消费的 dict。

    容忍缺省与非法类型：缺省时不脱敏（``inherit=all`` 且保留默认排除为关）。
    """
    if not isinstance(raw, dict):
        return {}
    policy: dict[str, Any] = {}
    inherit = str(raw.get("inherit", "all")).strip().lower()
    policy["inherit"] = inherit if inherit in ("all", "core", "none") else "all"
    policy["ignore_default_excludes"] = bool(raw.get("ignore_default_excludes", True))
    exclude = raw.get("exclude")
    if isinstance(exclude, list):
        policy["exclude"] = [str(item) for item in exclude if isinstance(item, str)]
    include_only = raw.get("include_only")
    if isinstance(include_only, list):
        policy["include_only"] = [
            str(item) for item in include_only if isinstance(item, str)
        ]
    extra = raw.get("set")
    if isinstance(extra, dict):
        policy["set"] = {
            str(key): str(value) for key, value in extra.items() if value is not None
        }
    return policy


def _parse_web_search(raw: Any) -> WebSearchConfig:
    """把 ``[web_search]`` 解析成 :class:`WebSearchConfig`。

    容忍缺省；对非法数值抛 :class:`ConfigError`，便于启动期尽早暴露配置错误。
    """
    config = WebSearchConfig()
    if not isinstance(raw, dict):
        return config
    _apply_web_strings(config, raw)
    _apply_web_numbers(config, raw)
    return config


def _parse_workspace_allowed_roots(raw: Any) -> list[Path]:
    """解析 ``[workspace] allowed_roots`` 为路径列表；缺省/非法项目忽略。"""
    if not isinstance(raw, dict):
        return []
    roots = raw.get("allowed_roots")
    if not isinstance(roots, list):
        return []
    return [
        Path(str(item)).expanduser()
        for item in roots
        if isinstance(item, str) and item.strip()
    ]


def _apply_web_strings(config: WebSearchConfig, raw: dict[str, Any]) -> None:
    provider = raw.get("provider")
    if isinstance(provider, str) and provider.strip():
        config.provider = provider.strip()
    base_url = raw.get("base_url")
    if isinstance(base_url, str) and base_url.strip():
        config.base_url = base_url.strip()


def _apply_web_numbers(config: WebSearchConfig, raw: dict[str, Any]) -> None:
    if (timeout := raw.get("timeout")) is not None:
        config.timeout = _web_timeout(timeout)
    if (count := raw.get("default_count")) is not None:
        config.default_count = _web_count(count)
    if (chars := raw.get("max_content_chars")) is not None:
        config.max_content_chars = _positive_int(chars, "web_search.max_content_chars")
    if (chars := raw.get("max_fetch_chars")) is not None:
        config.max_fetch_chars = _positive_int(chars, "web_search.max_fetch_chars")


def _web_timeout(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"web_search.timeout 必须是数字，收到 {value!r}") from exc
    if number <= 0:
        raise ConfigError("web_search.timeout 必须大于 0")
    return number


def _web_count(value: Any) -> int:
    number = _positive_int(value, "web_search.default_count")
    if number > 50:
        raise ConfigError("web_search.default_count 不能超过 50")
    return number


def _bundled_default_config() -> Path | None:
    """返回随包分发的默认配置（``pip install`` 后可用）。

    源码检出 / editable 安装时该文件不存在（仓库根直接放 ``config.toml``），
    此时返回 ``None``，仍按当前目录查找用户配置。
    """
    candidate = Path(__file__).resolve().parent.parent / "default_config.toml"
    return candidate if candidate.is_file() else None


def resolve_config_paths(path: str | Path | None = None) -> list[Path]:
    """按「显式参数 > 环境变量 > 当前目录 > 包内默认」定位配置。

    默认先读 config.toml，再用 config.local.toml 覆盖（后者通常被 gitignore）。
    若当前目录没有任何用户配置，则回退到随包分发的默认配置，使 ``pip install``
    后无需先手写配置文件即可运行。
    """
    if path is not None:
        return [Path(path)]
    if env_path := os.getenv("MINI_AGENT_CONFIG"):
        return [Path(env_path)]

    base = Path.cwd()
    cwd_paths = [base / DEFAULT_CONFIG_FILENAME, base / LOCAL_CONFIG_FILENAME]
    if any(candidate.exists() for candidate in cwd_paths):
        return cwd_paths
    if bundled := _bundled_default_config():
        return [bundled]
    return cwd_paths


def load_agents_prompt(
    directory: Path | None = None, *, trusted: bool | None = None
) -> str | None:
    """读取启动目录下的 ``AGENTS.md`` 作为项目级系统提示词。

    按目录信任：**只有受信任目录**才加载。``trusted`` 为 ``None`` 时查用户级信任表
    （见 :mod:`mini_agent.core.trust`）；未决定一律按不受信任处理。
    文件不存在、内容为空、或目录不受信任时返回 ``None``。
    """
    target = directory or Path.cwd()
    path = target / AGENTS_FILENAME
    if not path.is_file():
        return None
    if trusted is None:
        trusted = get_trust(target) is True
    if not trusted:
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


def _provider_config(name: str, raw: dict[str, Any]) -> ProviderConfig:
    """把单个 provider 的原始配置解析成 :class:`ProviderConfig`（不校验 key）。

    与 :func:`_resolve_provider` 的区别：缺 key 不抛错，供枚举「可切换的 provider
    列表」使用；真正切换到某个 provider 时再校验 key 是否存在。
    """
    api_key_env = raw.get("api_key_env", DEFAULT_API_KEY_ENV)
    api_key = os.getenv(api_key_env) or raw.get("api_key", "")
    return ProviderConfig(
        name=name,
        base_url=raw.get("base_url"),
        api_key=api_key,
        timeout=float(raw.get("timeout", 60)),
        max_retries=int(raw.get("max_retries", 2)),
    )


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
            f"provider {provider_name!r} 缺少 API key，请设置环境变量 {api_key_env}"
        )

    return ProviderConfig(
        name=provider_name,
        base_url=os.getenv("MINI_AGENT_BASE_URL") or p.get("base_url"),
        api_key=api_key,
        timeout=float(os.getenv("MINI_AGENT_TIMEOUT") or p.get("timeout", 60)),
        max_retries=int(os.getenv("MINI_AGENT_MAX_RETRIES") or p.get("max_retries", 2)),
    )


def load_settings(
    path: str | Path | None = None, *, agents_trust: bool | None = None
) -> Settings:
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

    provider_name = os.getenv("MINI_AGENT_PROVIDER") or agent_raw.get(
        "provider", "deepseek"
    )
    provider = _resolve_provider(provider_name, providers_raw)

    model_name = os.getenv("MINI_AGENT_MODEL") or agent_raw.get(
        "model", "deepseek-flash"
    )

    # 启动目录下的 AGENTS.md 作为项目级指令，追加到配置的基础系统提示词之后。
    system_prompt = os.getenv("MINI_AGENT_SYSTEM_PROMPT") or agent_raw.get(
        "system_prompt", DEFAULT_SYSTEM_PROMPT
    )
    if agents_prompt := load_agents_prompt(trusted=agents_trust):
        system_prompt = f"{system_prompt}\n\n{agents_prompt}"

    reasoning_effort = normalize_reasoning_effort(
        os.getenv("MINI_AGENT_REASONING_EFFORT") or agent_raw.get("reasoning_effort")
    )
    # 显式配置（环境变量或配置文件）优先；未配置时按模型名推断真实窗口，
    # 而不是用固定的默认值，避免 deepseek-flash 这类大窗口模型显示失真。
    context_window_raw = os.getenv("MINI_AGENT_CONTEXT_WINDOW") or agent_raw.get(
        "context_window"
    )
    context_window_explicit = context_window_raw is not None
    context_window = (
        default_context_window(model_name)
        if context_window_raw is None
        else _positive_int(context_window_raw, "context_window")
    )
    compact_keep_recent = _positive_int(
        os.getenv("MINI_AGENT_COMPACT_KEEP_RECENT")
        or agent_raw.get("compact_keep_recent", DEFAULT_COMPACT_KEEP_RECENT),
        "compact_keep_recent",
    )
    title_max_chars = _positive_int(
        os.getenv("MINI_AGENT_TITLE_MAX_CHARS")
        or agent_raw.get("title_max_chars", DEFAULT_TITLE_MAX_CHARS),
        "title_max_chars",
    )

    # 枚举全部 provider（缺 key 不报错），并用解析后的 active provider（可能带环境
    # 变量覆盖）覆盖同名的那个，保证“当前模型”与“可切换列表”一致。
    available_providers = {
        name: _provider_config(name, raw_provider)
        for name, raw_provider in providers_raw.items()
        if isinstance(raw_provider, dict)
    }
    available_providers[provider_name] = provider

    return Settings(
        model=ModelConfig(
            model_name=model_name,
            provider=provider,
        ),
        agent=AgentConfig(
            system_prompt=system_prompt,
            reasoning_effort=reasoning_effort,
            context_window=context_window,
            compact_keep_recent=compact_keep_recent,
            title_max_chars=title_max_chars,
        ),
        available_providers=available_providers,
        context_window_explicit=context_window_explicit,
        shell_env_policy=_parse_shell_env_policy(raw.get("shell_environment_policy")),
        web=_parse_web_search(raw.get("web_search")),
        workspace_allowed_roots=_parse_workspace_allowed_roots(raw.get("workspace")),
    )
