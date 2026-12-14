"""目录信任表（~/.mini-agent/trust.json）。"""

from pathlib import Path

from mini_agent.core.trust import get_trust, set_trust


def test_unknown_directory_returns_none(tmp_path: Path) -> None:
    assert get_trust(tmp_path) is None


def test_set_and_get_trust(tmp_path: Path) -> None:
    set_trust(tmp_path, True)
    assert get_trust(tmp_path) is True
    set_trust(tmp_path, False)
    assert get_trust(tmp_path) is False


def test_trust_normalizes_paths(tmp_path: Path) -> None:
    set_trust(tmp_path, True)
    # 相对/不同写法解析到同一绝对路径后应命中。
    assert get_trust(str(tmp_path) + "/.") is True


def test_trust_file_is_private(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("MINI_AGENT_HOME", str(home))
    target = tmp_path / "proj"
    target.mkdir()

    set_trust(target, True)

    trust_file = home / "trust.json"
    assert trust_file.is_file()
    assert (home.stat().st_mode & 0o777) == 0o700
    assert (trust_file.stat().st_mode & 0o777) == 0o600
    assert get_trust(target) is True
