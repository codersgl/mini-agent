"""mini-agent-web 入口：会话库默认落到私有目录并收紧权限。"""

import textwrap
from pathlib import Path

import pytest

import mini_agent.interfaces.web.__main__ as webmain


def _write_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text(
        textwrap.dedent(
            """
            [providers.test]
            api_key = "sk-test"

            [agent]
            provider = "test"
            model = "test-model"
            """
        ),
        encoding="utf-8",
    )
    return config


def test_web_main_creates_private_session_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("MINI_AGENT_HOME", str(home))
    config = _write_config(tmp_path)

    started: dict[str, object] = {}
    # 不打真实服务器：只验证入口的建库/权限/参数编排。
    monkeypatch.setattr(
        webmain.uvicorn,
        "run",
        lambda app, host, port: started.update(host=host, port=port),
    )

    rc = webmain.main(
        ["--config", str(config), "--host", "127.0.0.1", "--port", "8123"]
    )

    assert rc == 0
    assert started == {"host": "127.0.0.1", "port": 8123}
    db = home / "sessions.db"
    assert db.is_file()
    # 私有目录 0700、会话库 0600（同机他人不可读明文历史）。
    assert (home.stat().st_mode & 0o777) == 0o700
    assert (db.stat().st_mode & 0o777) == 0o600
