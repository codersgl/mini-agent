"""工作区服务：会话分组 + 工具根目录，以及给前端用的目录浏览。"""

from __future__ import annotations

import contextlib
import os
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ...core.errors import ConfigError
from ...core.history import SessionStore, Workspace


@dataclass
class DirectoryEntry:
    """目录浏览项：一个子目录的名称与绝对路径。"""

    name: str
    path: str


@dataclass
class DirectoryListing:
    """一次目录浏览结果：当前目录、可返回的上级目录、子目录与快捷位置。"""

    path: str
    parent: str | None
    entries: list[DirectoryEntry]
    roots: list[DirectoryEntry]
    truncated: bool = False


@dataclass
class FileEntry:
    """`@` 文件提及的一个候选：相对工作区根目录的 POSIX 路径与文件名。"""

    path: str
    name: str


@dataclass
class FileSearchResult:
    """工作区文件搜索结果；``truncated`` 表示还有更多结果未返回。"""

    entries: list[FileEntry]
    truncated: bool = False


# 单层目录最多返回的子目录数，避免目录异常大时把前端卡住。
_MAX_DIRECTORY_ENTRIES = 500
# `@` 文件提及：默认最多返回的候选数，以及单次搜索最多扫描的文件数。
_MAX_FILE_SUGGESTIONS = 50
_MAX_FILE_SCAN = 20000
# 遍历时跳过的目录：依赖、缓存、VCS 与构建产物等噪音，避免拖慢搜索。
_SKIPPED_FILE_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".idea",
        ".vscode",
        "dist",
        "build",
    }
)


def _is_subsequence(needle: str, haystack: str) -> bool:
    """``needle`` 是否为 ``haystack`` 的子序列（如 ``agpy`` → ``agent.py``）。"""
    iterator = iter(haystack)
    return all(char in iterator for char in needle)


def _file_match_score(path: str, query: str) -> int | None:
    """`@` 文件搜索的匹配度：数值越小越靠前；不匹配时返回 ``None``。"""
    term = query.strip().lower()
    lowered = path.lower()
    if not term:
        return 0
    name = lowered.rsplit("/", 1)[-1]
    if name == term or lowered == term:
        return 0
    if name.startswith(term):
        return 1
    if term in name:
        return 2
    if lowered.startswith(term):
        return 3
    if term in lowered:
        return 4
    if _is_subsequence(term, lowered):
        return 5
    return None


class WorkspaceService:
    """工作区 CRUD、会话→工作区根目录的解析与目录浏览。"""

    def __init__(
        self,
        store: SessionStore,
        *,
        default_workspace_root: Path | None = None,
        allowed_workspace_roots: Sequence[Path] | None = None,
    ) -> None:
        self._store = store
        self._default_root = Path(default_workspace_root or Path.cwd())
        self._allowed_roots = [Path(p) for p in (allowed_workspace_roots or [])]

    def workspace_root_for_session(self, session_id: str) -> Path:
        """会话所属工作区的根目录（后台任务的工作目录）。"""
        workspace_id = self._store.get_session_workspace(session_id)
        if workspace_id:
            workspace = self._store.get_workspace(workspace_id)
            if workspace is not None:
                return Path(workspace.root)
        return self._default_root

    def list_workspaces(self) -> list[Workspace]:
        return self._store.list_workspaces()

    def get_workspace(self, workspace_id: str) -> Workspace | None:
        return self._store.get_workspace(workspace_id)

    def get_session_workspace(self, session_id: str) -> str | None:
        return self._store.get_session_workspace(session_id)

    def rename_workspace(self, workspace_id: str, name: str) -> bool:
        cleaned = (name or "").strip()
        if not cleaned or self._store.get_workspace(workspace_id) is None:
            return False
        self._store.rename_workspace(workspace_id, cleaned)
        return True

    def _default_workspace_name(self) -> str:
        """默认工作区按目录名命名（比“默认工作区”更贴近实际项目）。"""
        return self._default_root.resolve().name or "默认工作区"

    def default_workspace_id(self) -> str:
        """首个工作区即默认工作区；一个都没有时按默认根目录补建。"""
        workspaces = self._store.list_workspaces()
        if workspaces:
            return workspaces[0].id
        default = self._create_workspace_record(
            self._default_workspace_name(), self._default_root.resolve()
        )
        return default.id

    def bootstrap_workspaces(self) -> str:
        """确保至少有一个工作区，并把历史遗留（无所属）会话迁入默认工作区。

        在服务启动时调用：旧库升级后 ``workspace_id`` 为空的行会归到默认工作区，
        从而新前端能按工作区分组显示它们。若库中已有一个早先自动创建、仍叫
        “默认工作区”且根目录等于启动目录的工作区，则顺带按目录名重命名，避免
        前端一直显示无意义的“默认工作区”。
        """
        workspaces = self._store.list_workspaces()
        if workspaces:
            default = workspaces[0]
            # 早先版本自动创建的工作区被写死叫“默认工作区”。这里按它**自身根目录**
            # 的目录名重命名（不绑定服务器启动目录，避免从别处启动时改名失败）。
            if len(workspaces) == 1 and default.name == "默认工作区":
                name = Path(default.root).resolve().name or "默认工作区"
                if name != default.name:
                    self._store.rename_workspace(default.id, name)
                    default = self._store.get_workspace(default.id) or default
        else:
            default = self._create_workspace_record(
                self._default_workspace_name(), self._default_root.resolve()
            )
        for summary in self._store.list_sessions():
            if summary.workspace_id is None:
                self._store.set_session_workspace(summary.session_id, default.id)
        return default.id

    def create_workspace(self, name: str, root: str | Path) -> Workspace:
        """新建工作区：校验目录存在且（如配置了白名单）在白名单内。"""
        cleaned = (name or "").strip() or "未命名工作区"
        path = Path(str(root)).expanduser()
        if not path.is_absolute():
            path = self._default_root / path
        path = path.resolve()
        if not path.exists() or not path.is_dir():
            raise ConfigError(f"工作区目录不存在或不是目录: {root}")
        if self._allowed_roots and not any(
            path == allowed or path.is_relative_to(allowed)
            for allowed in self._allowed_roots
        ):
            allowed = "、".join(str(item) for item in self._allowed_roots)
            raise ConfigError(f"工作区目录必须位于允许范围内: {allowed}")
        return self._create_workspace_record(cleaned, path)

    # ------------------------------------------------------------------
    # 目录浏览：给前端「新建工作区」提供可视化选择目录的能力，免去手输绝对路径。
    # ------------------------------------------------------------------

    def _boundary_roots(self) -> list[Path]:
        """可用于校验的工作区根目录：配置了白名单则用白名单，否则用默认根目录。"""
        if self._allowed_roots:
            return [Path(item).expanduser().resolve() for item in self._allowed_roots]
        return [self._default_root.expanduser().resolve()]

    def _quick_locations(self) -> list[Path]:
        """前端「快速位置」列表：白名单，或默认根目录 + 用户主目录（去重）。"""
        if self._allowed_roots:
            return self._boundary_roots()
        locations = [self._default_root.expanduser().resolve()]
        with contextlib.suppress(OSError, RuntimeError):
            home = Path.home().resolve()
            if home not in locations:
                locations.append(home)
        return locations

    @staticmethod
    def _is_within(path: Path, roots: Sequence[Path]) -> bool:
        return any(path == root or path.is_relative_to(root) for root in roots)

    def _resolve_browse_target(
        self, path: str | Path | None, boundary: Sequence[Path]
    ) -> Path:
        if path is None or str(path).strip() == "":
            return boundary[0]
        raw = Path(str(path)).expanduser()
        if not raw.is_absolute():
            raw = boundary[0] / raw
        return raw.resolve()

    def _browse_parent(self, target: Path, boundary: Sequence[Path]) -> Path | None:
        """计算可返回的上级目录；白名单内不越过所在根目录。"""
        if not self._allowed_roots:
            return None if target.parent == target else target.parent
        if not self._is_within(target, boundary):
            joined = "、".join(str(item) for item in boundary)
            raise ConfigError(f"目录必须位于允许范围内: {joined}")
        containing = [root for root in boundary if self._is_within(target, [root])]
        edge = max(containing, key=lambda item: len(item.parts))
        return None if target == edge else target.parent

    def _directory_entry(
        self, item: os.DirEntry[str], boundary: Sequence[Path]
    ) -> DirectoryEntry | None:
        try:
            if not item.is_dir():
                return None
        except OSError:
            return None
        item_path = Path(item.path)
        # 白名单内，跳过指向范围外的符号链接等，避免“看得到却进不去”。
        if self._allowed_roots and not self._is_within(item_path.resolve(), boundary):
            return None
        return DirectoryEntry(name=item.name, path=str(item_path))

    def _list_subdirectories(
        self, target: Path, boundary: Sequence[Path]
    ) -> tuple[list[DirectoryEntry], bool]:
        entries: list[DirectoryEntry] = []
        try:
            with os.scandir(target) as iterator:
                for item in iterator:
                    entry = self._directory_entry(item, boundary)
                    if entry is not None:
                        entries.append(entry)
        except OSError as exc:
            raise ConfigError(f"无法读取目录: {exc}") from exc
        entries.sort(key=lambda entry: entry.name.lower())
        truncated = len(entries) > _MAX_DIRECTORY_ENTRIES
        return entries[:_MAX_DIRECTORY_ENTRIES], truncated

    def browse_directories(self, path: str | Path | None = None) -> DirectoryListing:
        """列出某个目录下的子目录，供前端可视化选择工作区目录。

        - ``path`` 为空时从可选的根目录开始（白名单首个，或默认根目录）；
        - 若配置了 ``allowed_roots``，只允许浏览白名单内的目录，且不允许向上越过
          所在的白名单根目录；
        - 只返回子目录（不含文件），按名称排序，单层最多 ``_MAX_DIRECTORY_ENTRIES`` 项。
        """
        boundary = self._boundary_roots()
        target = self._resolve_browse_target(path, boundary)
        if not target.exists() or not target.is_dir():
            raise ConfigError(f"目录不存在或不是目录: {path}")
        parent = self._browse_parent(target, boundary)
        entries, truncated = self._list_subdirectories(target, boundary)
        return DirectoryListing(
            path=str(target),
            parent=str(parent) if parent is not None else None,
            entries=entries,
            roots=[
                DirectoryEntry(name=root.name or str(root), path=str(root))
                for root in self._quick_locations()
            ],
            truncated=truncated,
        )

    # ------------------------------------------------------------------
    # `@` 文件提及：在会话工作区内按路径片段搜索文件，供前端输入框补全。
    # ------------------------------------------------------------------

    def search_files(
        self,
        session_id: str,
        query: str = "",
        limit: int = _MAX_FILE_SUGGESTIONS,
    ) -> FileSearchResult:
        """在会话所属工作区根目录下按路径片段搜索文件（供前端 ``@`` 提及）。

        - 只在工作区 root 内遍历，返回的 ``path`` 是相对 root 的 POSIX 路径；
        - ``query`` 为空时列出文件（浅层优先），否则不区分大小写按
          文件名精确/前缀/包含、整条路径包含、子序列匹配排序；
        - 最多返回 ``limit`` 条，超过时 ``truncated=True``；扫描超过
          ``_MAX_FILE_SCAN`` 个文件时提前停止并标记 truncated。
        """
        root = self.workspace_root_for_session(session_id)
        try:
            root = root.resolve()
        except OSError:
            return FileSearchResult(entries=[])
        if not root.is_dir():
            return FileSearchResult(entries=[])
        limit = max(1, min(int(limit), _MAX_FILE_SUGGESTIONS))

        matches: list[tuple[int, str]] = []
        scanned = 0
        truncated = False
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(
                name for name in dirnames if name not in _SKIPPED_FILE_DIRS
            )
            for filename in filenames:
                scanned += 1
                if scanned > _MAX_FILE_SCAN:
                    truncated = True
                    break
                rel = (Path(dirpath) / filename).relative_to(root).as_posix()
                score = _file_match_score(rel, query)
                if score is not None:
                    matches.append((score, rel))
            if truncated:
                break

        matches.sort(key=lambda item: (item[0], len(item[1]), item[1]))
        entries = [
            FileEntry(path=rel, name=Path(rel).name) for _, rel in matches[:limit]
        ]
        return FileSearchResult(
            entries=entries, truncated=truncated or len(matches) > limit
        )

    def _create_workspace_record(self, name: str, path: Path) -> Workspace:
        workspace_id = uuid.uuid4().hex
        return self._store.create_workspace(workspace_id, name, str(path))

    def delete_workspace(self, workspace_id: str) -> list[str] | None:
        """删除工作区及其下所有会话；工作区不存在时返回 None，否则返回被删会话 id。"""
        if self._store.get_workspace(workspace_id) is None:
            return None
        return self._store.delete_workspace(workspace_id)
