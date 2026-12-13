"""文件类工具共用的路径解析与工作目录约束。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .base import Tool


def resolve_path(root: Path, raw: object) -> Path:
    """把模型传入的路径解析为绝对路径，并确保不逃逸出工作目录。"""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("path 必须是非空字符串")

    candidate = Path(raw).expanduser()
    base = root.expanduser().resolve()
    resolved = (candidate if candidate.is_absolute() else base / candidate).resolve()

    if resolved != base and not resolved.is_relative_to(base):
        raise ValueError(f"路径超出工作目录: {raw}")
    return resolved


@dataclass(kw_only=True)
class WorkspaceTool(Tool):
    """以工作目录为根的文件类工具基类。"""

    root: Path = field(default_factory=Path.cwd)

    def _resolve(self, raw: object) -> Path:
        return resolve_path(self.root, raw)

    def _display(self, path: Path) -> str:
        """尽量用相对工作目录的路径展示，便于模型理解。"""
        try:
            return path.relative_to(self.root.expanduser().resolve()).as_posix()
        except ValueError:
            return str(path)
