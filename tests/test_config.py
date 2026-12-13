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
    "MINI_AGENT_MAX_STEP",
    "MINI_AGENT_SYSTEM_PROMPT",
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
    max_step = 3
    system_prompt = "hi"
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
    assert settings.agent.max_step == 3
    assert settings.agent.system_prompt == "hi"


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
    assert settings.agent.max_step == 3


def test_local_config_can_stand_alone(config_dir: Path) -> None:
    settings = _load_in_dir(config_dir, {"config.local.toml": CONFIG})

    assert settings.model.model_name == "test-model"


def test_no_config_at_all_raises_config_error(config_dir: Path) -> None:
    with pytest.raises(ConfigError):
        _load_in_dir(config_dir, {})
