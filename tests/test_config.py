import contextlib
import os
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from mini_agent.config import load_settings
from mini_agent.errors import ConfigError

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


class LoadSettingsTest(unittest.TestCase):
    def _write_config(self, content: str) -> Path:
        fd, name = tempfile.mkstemp(suffix=".toml", text=True)
        os.close(fd)
        path = Path(name)
        path.write_text(content, encoding="utf-8")
        self.addCleanup(path.unlink)
        return path

    def test_loads_provider_and_agent_settings(self) -> None:
        settings = load_settings(self._write_config(CONFIG))

        self.assertEqual(settings.model.model_name, "test-model")
        self.assertEqual(settings.model.provider.base_url, "https://example.com")
        self.assertEqual(settings.model.provider.api_key, "sk-test")
        self.assertEqual(settings.agent.max_step, 3)
        self.assertEqual(settings.agent.system_prompt, "hi")

    def test_missing_file_raises_config_error(self) -> None:
        with self.assertRaises(ConfigError):
            load_settings(Path(tempfile.gettempdir()) / "mini-agent-nope.toml")

    def test_unknown_provider_raises_config_error(self) -> None:
        config = self._write_config(
            CONFIG.replace('provider = "test"', 'provider = "x"')
        )

        with self.assertRaises(ConfigError):
            load_settings(config)


class LayeredConfigTest(unittest.TestCase):
    LOCAL_CONFIG = textwrap.dedent(
        """
        [providers.test]
        timeout = 9

        [agent]
        model = "local-model"
        """
    )

    def _load_in_dir(self, files: dict[str, str]):
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.chdir(tmp),
            mock.patch.dict(os.environ, {key: "" for key in ENV_KEYS}),
        ):
            for name, content in files.items():
                Path(name).write_text(content, encoding="utf-8")
            return load_settings()

    def test_local_config_overrides_default(self) -> None:
        settings = self._load_in_dir(
            {"config.toml": CONFIG, "config.local.toml": self.LOCAL_CONFIG}
        )

        self.assertEqual(settings.model.model_name, "local-model")
        self.assertEqual(settings.model.provider.timeout, 9)
        # 未被覆盖的字段保留基础配置
        self.assertEqual(settings.model.provider.base_url, "https://example.com")
        self.assertEqual(settings.agent.max_step, 3)

    def test_local_config_can_stand_alone(self) -> None:
        settings = self._load_in_dir({"config.local.toml": CONFIG})

        self.assertEqual(settings.model.model_name, "test-model")

    def test_no_config_at_all_raises_config_error(self) -> None:
        with self.assertRaises(ConfigError):
            self._load_in_dir({})


if __name__ == "__main__":
    unittest.main()
