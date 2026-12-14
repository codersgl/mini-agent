"""shell_environment_policy 的过滤逻辑。"""

from mini_agent.tools.shellenv import filter_env


def _env() -> dict[str, str]:
    return {
        "PATH": "/bin",
        "HOME": "/home/me",
        "LANG": "en_US.UTF-8",
        "DEEPSEEK_API_KEY": "sk-secret",
        "MY_TOKEN": "tok",
        "AWS_SECRET_ACCESS_KEY": "aws",
        "CUSTOM": "v",
    }


def test_no_policy_inherits_everything() -> None:
    env = _env()
    assert filter_env(env, None) == env
    assert filter_env(env, {}) == env


def test_default_excludes_dropped_when_enabled() -> None:
    out = filter_env(_env(), {"inherit": "all", "ignore_default_excludes": False})
    assert "DEEPSEEK_API_KEY" not in out
    assert "MY_TOKEN" not in out
    assert "AWS_SECRET_ACCESS_KEY" not in out
    assert out["PATH"] == "/bin"
    assert out["CUSTOM"] == "v"


def test_default_excludes_kept_by_default() -> None:
    out = filter_env(_env(), {"inherit": "all", "ignore_default_excludes": True})
    assert out["DEEPSEEK_API_KEY"] == "sk-secret"


def test_inherit_core_only() -> None:
    out = filter_env(_env(), {"inherit": "core"})
    assert {"PATH", "HOME", "LANG"} <= set(out)
    assert "DEEPSEEK_API_KEY" not in out
    assert "CUSTOM" not in out


def test_inherit_none_is_empty() -> None:
    assert filter_env(_env(), {"inherit": "none"}) == {}


def test_exclude_patterns_and_set() -> None:
    out = filter_env(
        _env(),
        {"inherit": "all", "exclude": ["CUSTOM"], "set": {"EXTRA": "1"}},
    )
    assert "CUSTOM" not in out
    assert out["EXTRA"] == "1"


def test_include_only_whitelist() -> None:
    out = filter_env(_env(), {"inherit": "all", "include_only": ["PATH", "LANG"]})
    assert set(out) == {"PATH", "LANG"}
