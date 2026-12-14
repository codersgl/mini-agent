"""用户级生命周期钩子（``[hooks]``）。仅用标准库。

允许你在**用户级配置**（``$MINI_AGENT_HOME/config.toml`` 或
``~/.mini-agent/config.toml``，**绝不来自被审计的仓库**）里挂钩子，用来做通知、
审计日志或命令前的策略检查，而不必改工具或提示词。

目前支持 ``pre_bash``（阻塞：非零退出即拒绝该命令，理由回传给模型）与 ``post_bash``
（观察：命令执行后运行，不影响结果）。每个钩子从 stdin 收到一段 JSON 事件。

配置示意（``~/.mini-agent/config.toml``）::

    [hooks]
    pre_bash = [{ command = "~/.mini-agent/hooks/check.sh", timeout_s = 10 }]
    post_bash = ["~/.mini-agent/hooks/log.sh"]
"""

from __future__ import annotations

import json
import subprocess
import tomllib
from typing import Any

from ..core.config import home_dir

EVENTS = ("pre_bash", "post_bash")
DEFAULT_TIMEOUT_S = 15.0
MAX_TIMEOUT_S = 120.0
# 理由截断，避免超长 stderr 撑爆回传内容。
MAX_REASON_CHARS = 4096


def _load_hooks() -> dict[str, Any]:
    """从用户级配置读取 ``[hooks]``；不存在或解析失败时返回空。"""
    path = home_dir() / "config.toml"
    try:
        if not path.is_file():
            return {}
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    hooks = data.get("hooks")
    return hooks if isinstance(hooks, dict) else {}


def _specs(event: str) -> list[dict[str, Any]]:
    raw = _load_hooks().get(event)
    if isinstance(raw, (str, dict)):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append({"command": item.strip(), "timeout_s": DEFAULT_TIMEOUT_S})
        elif (
            isinstance(item, dict)
            and isinstance(item.get("command"), str)
            and item["command"].strip()
        ):
            try:
                timeout = float(item.get("timeout_s", DEFAULT_TIMEOUT_S))
            except (TypeError, ValueError):
                timeout = DEFAULT_TIMEOUT_S
            out.append(
                {
                    "command": item["command"].strip(),
                    "timeout_s": max(1.0, min(timeout, MAX_TIMEOUT_S)),
                }
            )
    return out


def has_hooks(event: str) -> bool:
    return bool(_specs(event))


def run_event(event: str, payload: dict[str, Any]) -> tuple[bool, str]:
    """运行某事件的钩子。返回 ``(ok, reason)``。

    ``pre_bash`` 下任一钩子非零退出即 ``ok=False``，``reason`` 为其 stderr/stdout；
    ``post_bash`` 为观察性质，恒返回 ``ok=True``。
    """
    for spec in _specs(event):
        try:
            proc = subprocess.run(
                spec["command"],
                shell=True,
                check=False,
                cwd=None,
                capture_output=True,
                text=True,
                timeout=spec["timeout_s"],
                input=json.dumps(payload, ensure_ascii=False),
            )
        except subprocess.TimeoutExpired:
            if event == "pre_bash":
                return False, f"pre_bash 钩子超时：{spec['command']}"
            continue
        except OSError as exc:
            if event == "pre_bash":
                return False, f"pre_bash 钩子执行失败：{exc}"
            continue
        if proc.returncode != 0 and event == "pre_bash":
            reason = (proc.stderr or proc.stdout or "").strip()
            reason = reason[:MAX_REASON_CHARS] or (
                f"被 pre_bash 钩子拒绝（退出码 {proc.returncode}）"
            )
            return False, reason
    return True, ""
