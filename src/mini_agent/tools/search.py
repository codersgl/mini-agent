"""文件搜索工具：按路径匹配与按内容正则匹配。"""

from __future__ import annotations

import fnmatch
import os
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from .base import ToolRegistry
from .paths import WorkspaceTool

# 遍历时跳过的常见重型目录，避免搜索整个虚拟环境或版本库。
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".ruff_cache",
    ".mypy_cache",
    ".pytest_cache",
    "node_modules",
    "dist",
    "build",
}

DEFAULT_MAX_RESULTS = 200
# grep 单文件读取上限与整次搜索的时间预算，避免超大文件 / 灾难性正则拖死进程。
GREP_MAX_BYTES = 2_000_000
GREP_DEADLINE_SECONDS = 15.0
# glob 单次扫描的文件数量上限，避免在巨型目录树上构建超大列表。
GLOB_MAX_SCAN = 20_000


@dataclass(kw_only=True)
class GlobTool(WorkspaceTool):
    name: str = "glob"
    description: str = (
        "Find files by glob pattern, e.g. '**/*.py' or 'src/**/*.toml'. "
        "Results are relative to the workspace root."
    )
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Glob pattern, supports '**' for recursion",
                },
                "path": {
                    "type": "string",
                    "description": "Base directory to search from",
                    "default": ".",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of paths to return",
                    "minimum": 1,
                    "default": DEFAULT_MAX_RESULTS,
                },
            },
            "required": ["pattern"],
        }
    )

    def __call__(self, params: dict[str, Any]) -> str:
        pattern = params.get("pattern")
        if not isinstance(pattern, str) or not pattern.strip():
            raise ValueError("缺少参数: pattern")
        base = self._resolve(params.get("path", "."))
        if not base.exists():
            raise FileNotFoundError(f"路径不存在: {params.get('path', '.')}")
        if not base.is_dir():
            raise NotADirectoryError(f"这不是一个目录: {params.get('path', '.')}")

        limit = _max_results(params.get("max_results"))
        matches: list[Path] = []
        capped = False
        for path in _iter_matches(base, pattern):
            matches.append(path)
            if len(matches) >= GLOB_MAX_SCAN:
                capped = True
                break
        matches.sort()
        if not matches:
            return "未找到匹配的文件"
        lines = [self._display(path) for path in matches[:limit]]
        if len(matches) > limit or capped:
            shown = len(matches) if not capped else f"≥{len(matches)}"
            lines.append(f"...（共 {shown} 项，已截断到 {limit} 项）")
        return "\n".join(lines)


@dataclass(kw_only=True)
class GrepTool(WorkspaceTool):
    name: str = "grep"
    description: str = (
        "Search file contents with a regular expression and return matching "
        "lines as 'path:line: text'. Optionally filter files with include."
    )
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Python regular expression to search for",
                },
                "path": {
                    "type": "string",
                    "description": "File or directory to search",
                    "default": ".",
                },
                "include": {
                    "type": "string",
                    "description": "Only search files matching this glob, "
                    "e.g. '*.py'",
                },
                "ignore_case": {
                    "type": "boolean",
                    "description": "Case-insensitive matching",
                    "default": False,
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of matching lines to return",
                    "minimum": 1,
                    "default": DEFAULT_MAX_RESULTS,
                },
            },
            "required": ["pattern"],
        }
    )
    # 单文件读取上限与整次搜索时间预算。
    max_bytes: int = GREP_MAX_BYTES
    deadline_seconds: float = GREP_DEADLINE_SECONDS

    def __call__(self, params: dict[str, Any]) -> str:
        pattern = params.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            raise ValueError("缺少参数: pattern")
        flags = re.IGNORECASE if params.get("ignore_case", False) else 0
        try:
            regex = re.compile(pattern, flags)
        except re.error as exc:
            raise ValueError(f"无效的正则表达式: {exc}") from exc

        base = self._resolve(params.get("path", "."))
        if not base.exists():
            raise FileNotFoundError(f"路径不存在: {params.get('path', '.')}")

        include = params.get("include")
        if include is not None and not isinstance(include, str):
            raise ValueError("include 必须是字符串")
        limit = _max_results(params.get("max_results"))

        results: list[str] = []
        total = 0
        deadline = time.monotonic() + max(0.0, self.deadline_seconds)
        timed_out = False
        for path in _iter_files(base):
            if time.monotonic() > deadline:
                timed_out = True
                break
            relative = self._display(path)
            if include and not (
                fnmatch.fnmatch(path.name, include)
                or fnmatch.fnmatch(relative, include)
            ):
                continue
            text = _read_text(path, self.max_bytes)
            if text is None:
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                if regex.search(line):
                    total += 1
                    if len(results) < limit:
                        results.append(f"{relative}:{number}: {line}")

        if not results:
            return "未找到匹配内容" if not timed_out else "未找到匹配内容（搜索已超时）"
        if total > limit:
            results.append(f"...（共 {total} 行匹配，已截断到 {limit} 行）")
        if timed_out:
            results.append("...（搜索超时，结果可能不完整）")
        return "\n".join(results)


def _iter_matches(base: Path, pattern: str) -> Iterator[Path]:
    """遍历目录并按 glob 模式产出**文件**路径，同时剪枝 :data:`SKIP_DIRS`。

    与 ``base.glob(pattern)`` 的区别在于：遍历改用 ``os.walk`` 并**在进入重型目录
    （``.git`` / ``.venv`` / ``node_modules`` 等）之前就从 ``dirnames`` 里剔除它们**，
    从而避免白走整棵依赖树；匹配用 ``PurePath.full_match``（3.13+）复刻 ``Path.glob``
    的相对路径语义（``**`` 匹配零或多层目录、``*.py`` 不匹配子目录）。
    """
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [name for name in dirnames if name not in SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            relative = path.relative_to(base).as_posix()
            if PurePosixPath(relative).full_match(pattern):
                yield path


def _iter_files(base: Path) -> Iterator[Path]:
    """遍历 ``base`` 下的所有文件，剪枝 :data:`SKIP_DIRS`（不进入重型目录）。"""
    if base.is_file():
        yield base
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [name for name in dirnames if name not in SKIP_DIRS]
        for name in filenames:
            yield Path(dirpath) / name


def _max_results(value: object) -> int:
    if value is None:
        return DEFAULT_MAX_RESULTS
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("max_results 必须是整数")
    if value < 1:
        raise ValueError("max_results 必须大于 0")
    return value


def _read_text(path: Path, max_bytes: int | None = None) -> str | None:
    """读取文本文件；超过大小上限或遇到二进制内容返回 None。"""
    try:
        if max_bytes is not None and path.stat().st_size > max_bytes:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:4096]:
        return None
    return data.decode("utf-8", errors="replace")


def register_search(registry: ToolRegistry) -> None:
    registry.register(GlobTool())
    registry.register(GrepTool())
