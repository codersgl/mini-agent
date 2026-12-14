"""文件读写、编辑与目录浏览工具。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .base import ToolRegistry
from .paths import WorkspaceTool

# 单次 read_file 允许读入的字节上限；超过时要求用 offset/limit 分段读。
DEFAULT_MAX_BYTES = 2_000_000


@dataclass(kw_only=True)
class ReadFileTool(WorkspaceTool):
    name: str = "read_file"
    description: str = (
        "Read a UTF-8 text file and return its contents. Use offset/limit "
        "to read a portion of large files."
    )
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path, relative to the workspace root",
                },
                "offset": {
                    "type": "integer",
                    "description": "1-based line number to start reading from",
                    "minimum": 1,
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of lines to read",
                    "minimum": 1,
                },
            },
            "required": ["path"],
        }
    )
    # 不指定 limit 时，文件超过此字节上限则拒绝，提示用 offset/limit 分段读。
    max_bytes: int = DEFAULT_MAX_BYTES

    def __call__(self, params: dict[str, Any]) -> str:
        path = self._resolve(params.get("path"))
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {params.get('path')}")
        if path.is_dir():
            raise IsADirectoryError(f"这是一个目录而不是文件: {params.get('path')}")

        offset = _as_positive_int(params.get("offset"), "offset", default=1)
        raw_limit = params.get("limit")
        limit = None if raw_limit is None else _as_positive_int(raw_limit, "limit")

        size = path.stat().st_size
        if limit is None and size > self.max_bytes:
            raise ValueError(
                f"文件过大（{size} 字节，上限 {self.max_bytes}），"
                "请用 offset/limit 分段读取"
            )

        # 按行流式读取，避免把大文件整段读入内存。
        selected: list[str] = []
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for number, raw in enumerate(handle, start=1):
                if number < offset:
                    continue
                if limit is not None and (number - offset) >= limit:
                    break
                selected.append(raw.rstrip("\n"))

        if not selected:
            return f"{self._display(path)} 在该范围内没有内容"
        return "\n".join(selected)


@dataclass(kw_only=True)
class WriteFileTool(WorkspaceTool):
    name: str = "write_file"
    description: str = (
        "Create or overwrite a text file with the given content. "
        "Parent directories are created automatically."
    )
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path, relative to the workspace root",
                },
                "content": {
                    "type": "string",
                    "description": "The full text content to write",
                },
            },
            "required": ["path", "content"],
        }
    )

    def __call__(self, params: dict[str, Any]) -> str:
        path = self._resolve(params.get("path"))
        content = params.get("content")
        if content is None:
            raise ValueError("缺少参数: content")
        if not isinstance(content, str):
            raise TypeError("参数 content 必须是字符串")

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return f"已写入 {len(content)} 个字符到 {self._display(path)}"


@dataclass(kw_only=True)
class EditFileTool(WorkspaceTool):
    name: str = "edit_file"
    description: str = (
        "Replace exact text in a file. old_string must match the file exactly; "
        "set replace_all to replace every occurrence."
    )
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path, relative to the workspace root",
                },
                "old_string": {
                    "type": "string",
                    "description": "Exact text to find",
                },
                "new_string": {
                    "type": "string",
                    "description": "Replacement text",
                },
                "replace_all": {
                    "type": "boolean",
                    "description": "Replace all occurrences instead of exactly one",
                    "default": False,
                },
            },
            "required": ["path", "old_string", "new_string"],
        }
    )

    def __call__(self, params: dict[str, Any]) -> str:
        path = self._resolve(params.get("path"))
        old = params.get("old_string")
        new = params.get("new_string")
        if old is None:
            raise ValueError("缺少参数: old_string")
        if not isinstance(old, str):
            raise TypeError("参数 old_string 必须是字符串")
        if not old:
            raise ValueError("参数 old_string 不能为空")
        if new is None:
            raise ValueError("缺少参数: new_string")
        if not isinstance(new, str):
            raise TypeError("参数 new_string 必须是字符串")
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {params.get('path')}")
        if path.is_dir():
            raise IsADirectoryError(f"这是一个目录而不是文件: {params.get('path')}")

        text = path.read_text(encoding="utf-8")
        count = text.count(old)
        if count == 0:
            raise ValueError(f"文件 {self._display(path)} 中未找到要替换的内容")
        if count > 1 and not params.get("replace_all", False):
            raise ValueError(
                f"找到 {count} 处匹配，请提供更精确的 old_string，"
                "或设置 replace_all=true"
            )

        replace_all = bool(params.get("replace_all", False))
        updated = text.replace(old, new) if replace_all else text.replace(old, new, 1)
        path.write_text(updated, encoding="utf-8")
        replaced = count if replace_all else 1
        return f"已在 {self._display(path)} 中替换 {replaced} 处"


@dataclass(kw_only=True)
class ListDirTool(WorkspaceTool):
    name: str = "list_dir"
    description: str = (
        "List files and subdirectories in a directory. Directory names end "
        "with a trailing slash."
    )
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Directory path relative to the workspace root",
                    "default": ".",
                },
            },
        }
    )

    def __call__(self, params: dict[str, Any]) -> str:
        path = self._resolve(params.get("path", "."))
        if not path.exists():
            raise FileNotFoundError(f"目录不存在: {params.get('path', '.')}")
        if not path.is_dir():
            raise NotADirectoryError(f"这不是一个目录: {params.get('path', '.')}")

        entries = sorted(
            path.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())
        )
        if not entries:
            return "(空目录)"
        lines = [
            f"{entry.name}/" if entry.is_dir() else entry.name for entry in entries
        ]
        return "\n".join(lines)


def _as_positive_int(value: object, name: str, default: int | None = None) -> int:
    if value is None:
        if default is None:
            raise ValueError(f"缺少参数: {name}")
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} 必须是整数")
    if value < 1:
        raise ValueError(f"{name} 必须大于 0")
    return value


def register_files(registry: ToolRegistry, root: Path | None = None) -> None:
    registry.register(ReadFileTool(root=root) if root else ReadFileTool())
    registry.register(WriteFileTool(root=root) if root else WriteFileTool())
    registry.register(EditFileTool(root=root) if root else EditFileTool())
    registry.register(ListDirTool(root=root) if root else ListDirTool())
