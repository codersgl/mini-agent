import textwrap
from pathlib import Path

import pytest

from mini_agent import ConfigError, load_settings

ENV_KEYS = [
    "MINI_AGENT_CONFIG",
    "MINI_AGENT_PROVIDER",
    "MINI_AGENT_MODEL",
    "MINI_AGENT_BASE_URL",
    "MINI_AGENT_TIMEOUT",
    "MINI_AGENT_MAX_RETRIES",
    "MINI_AGENT_SYSTEM_PROMPT",
    "MINI_AGENT_REASONING_EFFORT",
    "MINI_AGENT_CONTEXT_WINDOW",
    "MINI_AGENT_COMPACT_KEEP_RECENT",
]

CONFIG = textwrap.dedent(
    """
    [providers.test]
    base_url = "https://example.com"
    api_key = "sk-test"
    timeout = 5
    max_retries = 1

    [agent]
    provider = "test"
    model = "test-model"
    system_prompt = "hi"
    reasoning_effort = "low"
    context_window = 32000
    compact_keep_recent = 3
    """
)

LOCAL_CONFIG = textwrap.dedent(
    """
    [providers.test]
    timeout = 9

    [agent]
    model = "local-model"
    """
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ENV_KEYS:
        monkeypatch.setenv(key, "")


@pytest.fixture
def config_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_env: None
) -> Path:
    monkeypatch.chdir(tmp_path)
    # AGENTS.md 现在只有在受信任目录才加载；默认信任本测试目录，保持既有用例语义。
    from mini_agent.core.trust import set_trust

    set_trust(tmp_path, True)
    return tmp_path


def _write_config(root: Path, content: str) -> Path:
    path = root / "config.toml"
    path.write_text(content, encoding="utf-8")
    return path


def _load_in_dir(directory: Path, files: dict[str, str]):
    for name, content in files.items():
        (directory / name).write_text(content, encoding="utf-8")
    return load_settings()


def test_loads_provider_and_agent_settings(tmp_path: Path) -> None:
    settings = load_settings(_write_config(tmp_path, CONFIG))

    assert settings.model.model_name == "test-model"
    assert settings.model.provider.base_url == "https://example.com"
    assert settings.model.provider.api_key == "sk-test"
    assert settings.agent.system_prompt == "hi"


def test_available_providers_lists_all_configured(tmp_path: Path) -> None:
    config = CONFIG + textwrap.dedent(
        """
        [providers.extra]
        base_url = "https://extra.example.com"
        api_key = "sk-extra"
        """
    )

    settings = load_settings(_write_config(tmp_path, config))

    assert set(settings.available_providers) == {"test", "extra"}
    # active provider 携带环境变量解析后的值
    assert settings.available_providers["test"].api_key == "sk-test"
    assert settings.available_providers["extra"].base_url == "https://extra.example.com"


def test_missing_file_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_settings(tmp_path / "mini-agent-nope.toml")


def test_unknown_provider_raises_config_error(tmp_path: Path) -> None:
    config = _write_config(
        tmp_path, CONFIG.replace('provider = "test"', 'provider = "x"')
    )

    with pytest.raises(ConfigError):
        load_settings(config)


def test_local_config_overrides_default(config_dir: Path) -> None:
    settings = _load_in_dir(
        config_dir, {"config.toml": CONFIG, "config.local.toml": LOCAL_CONFIG}
    )

    assert settings.model.model_name == "local-model"
    assert settings.model.provider.timeout == 9
    # 未被覆盖的字段保留基础配置
    assert settings.model.provider.base_url == "https://example.com"


def test_local_config_can_stand_alone(config_dir: Path) -> None:
    settings = _load_in_dir(config_dir, {"config.local.toml": CONFIG})

    assert settings.model.model_name == "test-model"


def test_no_config_at_all_raises_config_error(config_dir: Path) -> None:
    with pytest.raises(ConfigError):
        _load_in_dir(config_dir, {})


def test_agents_md_is_appended_to_system_prompt(config_dir: Path) -> None:
    settings = _load_in_dir(
        config_dir,
        {"config.toml": CONFIG, "AGENTS.md": "# 项目规则\n\n始终用中文回答。"},
    )

    assert settings.agent.system_prompt == "hi\n\n# 项目规则\n\n始终用中文回答。"


def test_missing_agents_md_keeps_system_prompt(config_dir: Path) -> None:
    settings = _load_in_dir(config_dir, {"config.toml": CONFIG})

    assert settings.agent.system_prompt == "hi"


def test_empty_agents_md_is_ignored(config_dir: Path) -> None:
    settings = _load_in_dir(config_dir, {"config.toml": CONFIG, "AGENTS.md": "  \n"})

    assert settings.agent.system_prompt == "hi"


def test_env_prompt_overrides_base_but_agents_md_still_applies(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINI_AGENT_SYSTEM_PROMPT", "env")
    settings = _load_in_dir(config_dir, {"config.toml": CONFIG, "AGENTS.md": "rules"})

    assert settings.agent.system_prompt == "env\n\nrules"


def test_loads_reasoning_and_context_settings(tmp_path: Path) -> None:
    settings = load_settings(_write_config(tmp_path, CONFIG))

    assert settings.agent.reasoning_effort == "low"
    assert settings.agent.context_window == 32000
    assert settings.agent.compact_keep_recent == 3


def test_reasoning_effort_is_normalized(tmp_path: Path) -> None:
    config = _write_config(
        tmp_path,
        CONFIG.replace('reasoning_effort = "low"', 'reasoning_effort = "HIGH"'),
    )

    assert load_settings(config).agent.reasoning_effort == "high"


def test_reasoning_effort_can_use_off_alias(tmp_path: Path) -> None:
    config = _write_config(
        tmp_path, CONFIG.replace('reasoning_effort = "low"', 'reasoning_effort = "off"')
    )

    assert load_settings(config).agent.reasoning_effort == "none"


def test_invalid_reasoning_effort_raises(tmp_path: Path) -> None:
    config = _write_config(
        tmp_path,
        CONFIG.replace('reasoning_effort = "low"', 'reasoning_effort = "extreme"'),
    )

    with pytest.raises(ConfigError):
        load_settings(config)


def test_invalid_context_window_raises(tmp_path: Path) -> None:
    config = _write_config(
        tmp_path, CONFIG.replace("context_window = 32000", "context_window = 0")
    )

    with pytest.raises(ConfigError):
        load_settings(config)


def test_env_overrides_reasoning_and_context(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINI_AGENT_REASONING_EFFORT", "high")
    monkeypatch.setenv("MINI_AGENT_CONTEXT_WINDOW", "4000")
    monkeypatch.setenv("MINI_AGENT_COMPACT_KEEP_RECENT", "2")

    settings = _load_in_dir(config_dir, {"config.toml": CONFIG})

    assert settings.agent.reasoning_effort == "high"
    assert settings.agent.context_window == 4000
    assert settings.agent.compact_keep_recent == 2


def test_default_context_window_lookup() -> None:
    from mini_agent.core.config import (
        DEFAULT_CONTEXT_WINDOW,
        default_context_window,
    )

    assert default_context_window("deepseek-flash") == 1_048_576
    assert default_context_window("deepseek-v4-pro") == 1_048_576
    assert default_context_window("unknown-model") == DEFAULT_CONTEXT_WINDOW


def test_context_window_derived_from_model_when_omitted(tmp_path: Path) -> None:
    config = CONFIG.replace('model = "test-model"', 'model = "deepseek-flash"').replace(
        "context_window = 32000\n", ""
    )
    settings = load_settings(_write_config(tmp_path, config))

    assert settings.agent.context_window == 1_048_576


def test_context_window_falls_back_to_default_for_unknown_model(
    tmp_path: Path,
) -> None:
    from mini_agent.core.config import DEFAULT_CONTEXT_WINDOW

    config = CONFIG.replace("context_window = 32000\n", "")
    settings = load_settings(_write_config(tmp_path, config))

    assert settings.agent.context_window == DEFAULT_CONTEXT_WINDOW


def test_context_window_explicit_flag(tmp_path: Path) -> None:
    explicit = load_settings(_write_config(tmp_path, CONFIG))
    assert explicit.context_window_explicit is True

    omitted = CONFIG.replace("context_window = 32000\n", "")
    inferred = load_settings(_write_config(tmp_path, omitted))
    assert inferred.context_window_explicit is False


def test_falls_back_to_bundled_default_config(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 模拟 `pip install` 后的情况：当前目录没有 config，但包内带默认配置。
    bundled = config_dir / "default_config.toml"
    bundled.write_text(CONFIG, encoding="utf-8")
    monkeypatch.setattr(
        "mini_agent.core.config._bundled_default_config", lambda: bundled
    )

    settings = load_settings()

    assert settings.model.model_name == "test-model"


def test_user_config_wins_over_bundled_default(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundled = config_dir / "default_config.toml"
    bundled.write_text(
        CONFIG.replace('model = "test-model"', 'model = "bundled-model"'),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "mini_agent.core.config._bundled_default_config", lambda: bundled
    )
    (config_dir / "config.toml").write_text(CONFIG, encoding="utf-8")

    settings = load_settings()

    assert settings.model.model_name == "test-model"


def test_shell_environment_policy_defaults_empty(tmp_path: Path) -> None:
    settings = load_settings(_write_config(tmp_path, CONFIG))
    assert settings.shell_env_policy == {}


def test_shell_environment_policy_is_parsed(tmp_path: Path) -> None:
    config = CONFIG + textwrap.dedent(
        """
        [shell_environment_policy]
        inherit = "core"
        ignore_default_excludes = false
        exclude = ["*_PASSWORD*"]
        include_only = ["PATH", "HOME"]
        set = { EXTRA = "1" }
        """
    )
    settings = load_settings(_write_config(tmp_path, config))

    policy = settings.shell_env_policy
    assert policy["inherit"] == "core"
    assert policy["ignore_default_excludes"] is False
    assert "*_PASSWORD*" in policy["exclude"]
    assert policy["include_only"] == ["PATH", "HOME"]
    assert policy["set"] == {"EXTRA": "1"}


def test_web_search_defaults() -> None:
    from mini_agent.core.config import WebSearchConfig

    config = WebSearchConfig()
    assert config.provider == "deepseek"
    assert config.default_count == 5
    assert config.base_url is None


def test_web_search_is_parsed(tmp_path: Path) -> None:
    config = CONFIG + textwrap.dedent(
        """
        [web_search]
        provider = "deepseek"
        timeout = 12
        default_count = 8
        max_content_chars = 5000
        max_fetch_chars = 8000
        """
    )
    web = load_settings(_write_config(tmp_path, config)).web
    assert web.provider == "deepseek"
    assert web.timeout == 12
    assert web.default_count == 8
    assert web.max_content_chars == 5000
    assert web.max_fetch_chars == 8000


def test_home_dir_respects_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from mini_agent.core.config import home_dir

    monkeypatch.setenv("MINI_AGENT_HOME", str(tmp_path / "custom"))
    assert home_dir() == tmp_path / "custom"


def test_home_dir_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from mini_agent.core.config import home_dir

    monkeypatch.delenv("MINI_AGENT_HOME", raising=False)
    assert home_dir() == Path.home() / ".mini-agent"


def test_agents_md_skipped_when_untrusted(config_dir: Path) -> None:
    from mini_agent.core.trust import set_trust

    set_trust(config_dir, False)
    settings = _load_in_dir(
        config_dir, {"config.toml": CONFIG, "AGENTS.md": "秘密规则"}
    )
    assert settings.agent.system_prompt == "hi"


def test_agents_md_skipped_when_unknown(monkeypatch, tmp_path: Path) -> None:
    from mini_agent.core.config import load_agents_prompt

    # 未知信任状态（从未决定）一律不加载。
    (tmp_path / "AGENTS.md").write_text("rules", encoding="utf-8")
    assert load_agents_prompt(tmp_path) is None


def test_agents_md_trusted_param_overrides_store(tmp_path: Path) -> None:
    from mini_agent.core.config import load_agents_prompt

    (tmp_path / "AGENTS.md").write_text("rules", encoding="utf-8")
    # 显式 trusted=True 时即使 store 未记录也加载。
    assert load_agents_prompt(tmp_path, trusted=True) == "rules"
    assert load_agents_prompt(tmp_path, trusted=False) is None
