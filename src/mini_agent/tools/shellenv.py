"""bash 子进程环境策略（``shell_environment_policy``）。仅用标准库。

**这不是安全边界**：mini-agent 不做沙箱，命令仍能读文件、读 ``~/.mini-agent``。
它的作用是：在你开启脱敏时，把 API Key、Secret、Token 这类环境变量挡在子进程之外，
避免模型在命令输出里"顺手"看到它们。
"""

from __future__ import annotations

import fnmatch
from collections.abc import Mapping
from typing import Any

# ``inherit = "core"`` 时保留的基础变量。
CORE_ENV = frozenset(
    {
        "HOME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "LOGNAME",
        "PATH",
        "PWD",
        "SHELL",
        "TERM",
        "TMPDIR",
        "USER",
        "TZ",
    }
)

DEFAULT_ENV_EXCLUDES = ("*KEY*", "*SECRET*", "*TOKEN*")


def filter_env(env: Mapping[str, str], policy: dict[str, Any] | None) -> dict[str, str]:
    """按 ``shell_environment_policy`` 过滤子进程环境。

    缺省（``policy`` 为空）时原样继承。设置 ``ignore_default_excludes=false`` 时丢弃
    匹配 ``*KEY*`` / ``*SECRET*`` / ``*TOKEN*``（大小写不敏感）的变量。
    """
    if not policy:
        return dict(env)

    inherit = str(policy.get("inherit", "all")).strip().lower()
    if inherit == "none":
        out: dict[str, str] = {}
    elif inherit == "core":
        out = {key: value for key, value in env.items() if key in CORE_ENV}
    else:
        out = dict(env)

    ignore_defaults = policy.get("ignore_default_excludes", True)
    excludes = list(DEFAULT_ENV_EXCLUDES) if ignore_defaults is False else []
    excludes += [
        str(pat) for pat in (policy.get("exclude") or []) if isinstance(pat, str)
    ]
    if excludes:
        patterns = [pat.upper() for pat in excludes]
        out = {
            key: value
            for key, value in out.items()
            if not any(fnmatch.fnmatchcase(key.upper(), pat) for pat in patterns)
        }

    only = [
        str(pat).upper()
        for pat in (policy.get("include_only") or [])
        if isinstance(pat, str)
    ]
    if only:
        out = {
            key: value
            for key, value in out.items()
            if any(fnmatch.fnmatchcase(key.upper(), pat) for pat in only)
        }

    for key, value in (policy.get("set") or {}).items():
        if isinstance(key, str) and value is not None:
            out[key] = str(value)
    return out
