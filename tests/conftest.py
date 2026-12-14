from pathlib import Path

import pytest
from helpers import Workspace


@pytest.fixture(autouse=True)
def _isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """把用户级目录（hooks / sessions.db）隔离到临时目录，测试不受真实 ~ 影响。"""
    monkeypatch.setenv("MINI_AGENT_HOME", str(tmp_path / ".mini-agent"))


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)
