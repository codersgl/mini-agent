"""架构约束测试（A7）：用测试把分层依赖方向钉住。

只解析 AST，不 import 模块，不需要额外依赖。
规则来自 ``src/mini_agent/README.md`` 的分层约定：``interfaces → bootstrap → core``，
``providers`` / ``storage`` 实现 ``core`` 的端口。

``core`` 不再有任何跨层例外：它与工具之间只通过 ``core.agent.ToolCatalog``
这个结构化端口耦合（``tools.base.ToolRegistry`` 结构满足它）。
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "mini_agent"

# 每层允许 import 的顶级层（越层即违规）。facade（包的 __init__.py 等）不在表里，放行。
# interfaces 不直接 import providers：模型一律经组合根 bootstrap.build_model 构造。
_ALLOWED_LAYER_TARGETS = {
    "core": {"core"},
    "tools": {"tools", "core"},
    "providers": {"providers", "core", "tools"},
    "storage": {"storage", "core"},
    "bootstrap": {"bootstrap", "core", "providers", "tools"},
    "interfaces": {"interfaces", "bootstrap", "core", "storage", "tools"},
}


def _package_name(path: Path) -> str:
    rel = path.relative_to(ROOT).parent
    return "mini_agent" if rel == Path(".") else ".".join(["mini_agent", *rel.parts])


def _module_name(path: Path) -> str:
    pkg = _package_name(path)
    return pkg if path.name == "__init__.py" else f"{pkg}.{path.stem}"


def _imported_modules(node: ast.AST, package: str) -> set[str]:
    """一个 import 节点（相对导入已解析）指向的 mini_agent 内模块全名。"""
    out: set[str] = set()
    if isinstance(node, ast.ImportFrom):
        if node.level:
            name = "." * node.level + (node.module or "")
            module = importlib.util.resolve_name(name, package)
        else:
            module = node.module or ""
        if module.startswith("mini_agent"):
            out.add(module)
    elif isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name.startswith("mini_agent"):
                out.add(alias.name)
    return out


def _internal_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    package = _package_name(path)
    out: set[str] = set()
    for node in ast.walk(tree):
        out |= _imported_modules(node, package)
    return out


def _top_level_internal_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    package = _package_name(path)
    out: set[str] = set()
    for node in tree.body:  # 只看模块顶层（函数内延迟 import 不算静态依赖）
        out |= _imported_modules(node, package)
    return out


def _all_py_files() -> list[Path]:
    return sorted(p for p in ROOT.rglob("*.py") if "__pycache__" not in p.parts)


def test_layer_dependencies_only_point_inward() -> None:
    violations: list[str] = []
    for path in _all_py_files():
        rel = path.relative_to(ROOT).as_posix()
        parts = path.relative_to(ROOT).parts
        layer = parts[0] if len(parts) > 1 else None
        if layer is None:  # 包门面（__init__.py / __main__.py）允许聚合所有层
            continue
        for module in _internal_imports(path):
            target_layer = module.split(".")[1] if "." in module else ""
            if target_layer == layer:
                continue
            if target_layer not in _ALLOWED_LAYER_TARGETS[layer]:
                violations.append(f"{rel} -> {module}")
    assert violations == [], "跨层依赖违规:\n" + "\n".join(violations)


def test_core_only_imports_stdlib_and_core() -> None:
    """core 只准 import 标准库与 core 内部（已无跨层例外）。"""
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    violations: list[str] = []
    for path in sorted((ROOT / "core").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.level:
                    continue
                root = (node.module or "").split(".")[0]
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root not in stdlib and root != "mini_agent":
                        violations.append(f"{path.name}: import {alias.name}")
                continue
            else:
                continue
            if root and root != "mini_agent" and root not in stdlib:
                violations.append(f"{path.name}: from {node.module}")
    assert violations == [], "core 引入了第三方依赖:\n" + "\n".join(violations)


def test_module_level_import_graph_is_acyclic() -> None:
    graph = {
        _module_name(path): set(_top_level_internal_imports(path))
        for path in _all_py_files()
    }
    state: dict[str, int] = {}
    cycles: list[str] = []

    def dfs(node: str) -> None:
        state[node] = 1
        for dep in graph.get(node, ()):
            if state.get(dep) == 1:
                cycles.append(f"{node} -> {dep}")
            elif state.get(dep, 0) == 0 and dep in graph:
                dfs(dep)
        state[node] = 2

    for node in graph:
        if state.get(node, 0) == 0:
            dfs(node)
    assert cycles == [], "模块级 import 成环:\n" + "\n".join(cycles)


def test_import_graph_is_acyclic_including_lazy_imports() -> None:
    """函数内延迟 import 也不许成环（延迟只是把环藏起来，不是解法）。

    上一测试只看模块顶层 import；``_internal_imports`` 连函数体、TYPE_CHECKING
    块里的 import 也一起算，能抓到“靠延迟 import 躲环”的隐式耦合。
    """
    graph = {
        _module_name(path): _internal_imports(path) for path in _all_py_files()
    }
    state: dict[str, int] = {}
    cycles: list[str] = []

    def dfs(node: str) -> None:
        state[node] = 1
        for dep in graph.get(node, ()):
            if state.get(dep) == 1:
                cycles.append(f"{node} -> {dep}")
            elif state.get(dep, 0) == 0 and dep in graph:
                dfs(dep)
        state[node] = 2

    for node in graph:
        if state.get(node, 0) == 0:
            dfs(node)
    assert cycles == [], "import 成环（含延迟 import）:\n" + "\n".join(cycles)


def test_core_package_init_has_no_reexports() -> None:
    """core/__init__.py 刻意不 re-export（避免两套公开路径）。"""
    tree = ast.parse((ROOT / "core" / "__init__.py").read_text(encoding="utf-8"))
    assert not any(
        isinstance(node, (ast.Import, ast.ImportFrom)) for node in ast.walk(tree)
    )
