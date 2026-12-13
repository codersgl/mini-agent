"""文件搜索工具：按路径匹配与按内容正则匹配。"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path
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
        matches = sorted(
            path
            for path in base.glob(pattern)
            if path.is_file() and not _has_skipped_part(path)
        )
        if not matches:
            return "未找到匹配的文件"
        lines = [self._display(path) for path in matches[:limit]]
        if len(matches) > limit:
            lines.append(f"...（共 {len(matches)} 项，已截断到 {limit} 项）")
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
        for path in _iter_files(base):
            relative = self._display(path)
            if include and not (
                fnmatch.fnmatch(path.name, include)
                or fnmatch.fnmatch(relative, include)
            ):
                continue
            text = _read_text(path)
            if text is None:
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                if regex.search(line):
                    total += 1
                    if len(results) < limit:
                        results.append(f"{relative}:{number}: {line}")

        if not results:
            return "未找到匹配内容"
        if total > limit:
            results.append(f"...（共 {total} 行匹配，已截断到 {limit} 行）")
        return "\n".join(results)


def _has_skipped_part(path: Path) -> bool:
    return any(part in SKIP_DIRS for part in path.parts)


def _iter_files(base: Path):
    if base.is_file():
        yield base
        return
    for path in base.rglob("*"):
        if _has_skipped_part(path):
            continue
        if path.is_file():
            yield path


def _max_results(value: object) -> int:
    if value is None:
        return DEFAULT_MAX_RESULTS
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("max_results 必须是整数")
    if value < 1:
        raise ValueError("max_results 必须大于 0")
    return value


def _read_text(path: Path) -> str | None:
    """读取文本文件；遇到二进制内容返回 None。"""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:4096]:
        return None
    return data.decode("utf-8", errors="replace")


def register_search(registry: ToolRegistry) -> None:
    registry.register(GlobTool())
    registry.register(GrepTool())
