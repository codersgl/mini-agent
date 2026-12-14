"""目录信任：决定某个工作目录里的 ``AGENTS.md``／项目指令是否加载。

仓库里的 ``AGENTS.md`` 属于**不可信输入**，只有你**显式信任**过的目录才会被载入
模型。信任表存在**用户私有目录** ``~/.mini-agent/trust.json``（目录 0700、文件
0600），**绝不来自被审计的仓库**。
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path


def _trust_file() -> Path:
    # 延迟导入，避免与 core.config 形成导入环。
    from .config import home_dir

    return home_dir() / "trust.json"


def _normalize(directory: str | Path) -> str:
    return str(Path(directory).expanduser().resolve())


def _load() -> dict[str, str]:
    path = _trust_file()
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, dict):
        return {}
    return {str(key): str(value) for key, value in projects.items()}


def _save(projects: dict[str, str]) -> None:
    path = _trust_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps({"projects": projects}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp, path)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)


def get_trust(directory: str | Path) -> bool | None:
    """返回 ``True``（受信任）／``False``（不受信任）／``None``（尚未决定）。"""
    value = _load().get(_normalize(directory))
    if value == "trusted":
        return True
    if value == "untrusted":
        return False
    return None


def set_trust(directory: str | Path, trusted: bool) -> None:
    """记录对某个目录的信任决定（写入用户私有 ``trust.json``）。"""
    projects = _load()
    projects[_normalize(directory)] = "trusted" if trusted else "untrusted"
    _save(projects)
