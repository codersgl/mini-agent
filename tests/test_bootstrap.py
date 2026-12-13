from mini_agent.bootstrap import effective_context_window
from mini_agent.core.config import AgentConfig, ModelConfig, Settings


def _settings(*, context_window=131072, explicit=False):
    return Settings(
        model=ModelConfig(model_name="deepseek-flash"),
        agent=AgentConfig(system_prompt="t", context_window=context_window),
        context_window_explicit=explicit,
    )


def test_explicit_config_wins_over_detection() -> None:
    settings = _settings(context_window=32000, explicit=True)

    assert effective_context_window(settings, detected=1048576) == 32000


def test_detected_value_used_when_not_explicit() -> None:
    settings = _settings(context_window=131072, explicit=False)

    assert effective_context_window(settings, detected=1048576) == 1048576


def test_falls_back_to_config_when_detection_missing() -> None:
    settings = _settings(context_window=131072, explicit=False)

    assert effective_context_window(settings, detected=None) == 131072
