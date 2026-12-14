"""设计度量工具：静态分析 Python 代码的耦合与内聚信号。

只读、纯标准库（``ast``）。输出 Markdown 报告，供模型阅读：模块 fan-in /
fan-out、import 环、类级 LCOM4 与 CBO。这些指标只是启发式信号，不是对
“设计好坏”的裁决。
"""

from __future__ import annotations

import ast
import importlib.util
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .base import ToolRegistry
from .paths import WorkspaceTool

DEFAULT_TOP_N = 10
MAX_TOP_N = 50

_SKIP_DIRS = {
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


def _iter_python_files(base: Path) -> list[Path]:
    return sorted(
        path
        for path in base.rglob("*.py")
        if not any(part in _SKIP_DIRS for part in path.parts)
    )


def _module_id(path: Path, base: Path) -> str:
    rel = path.relative_to(base)
    parts = list(rel.parts)
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
    else:
        parts[-1] = parts[-1][:-3]
    stem = ".".join(parts)
    prefix = base.name if base.name.isidentifier() else ""
    return f"{prefix}.{stem}" if prefix and stem else (stem or prefix)


def _match_known(candidate: str, known: set[str]) -> str | None:
    """把 import 的候选名裁到已知模块名（长前缀优先）。"""
    parts = candidate.split(".")
    while parts:
        name = ".".join(parts)
        if name in known:
            return name
        parts.pop()
    return None


def _absorb(candidate: str, known: set[str], module_id: str, found: set[str]) -> bool:
    if not candidate:
        return False
    hit = _match_known(candidate, known)
    if hit is not None and hit != module_id:
        found.add(hit)
        return True
    return False


def _import_from_base(node: ast.ImportFrom, package: str) -> str | None:
    if not node.level:
        return node.module or ""
    try:
        name = "." * node.level + (node.module or "")
        return importlib.util.resolve_name(name, package)
    except (ImportError, ValueError):
        return None


def _imports_for(
    tree: ast.Module, module_id: str, is_package: bool, known: set[str]
) -> set[str]:
    """一个模块文件里（含函数内延迟 import）引用到的内部模块。"""
    package = module_id if is_package else module_id.rpartition(".")[0]
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _absorb(alias.name, known, module_id, found)
        elif isinstance(node, ast.ImportFrom):
            base = _import_from_base(node, package)
            if base is None:
                continue
            hits = [
                _absorb(f"{base}.{a.name}" if base else a.name, known, module_id, found)
                for a in node.names
                if a.name != "*"
            ]
            if not any(hits):
                _absorb(base, known, module_id, found)
    found.discard(module_id)
    return found


def _dfs_postorder(nodes: set[str], graph: dict[str, set[str]]) -> list[str]:
    visited: set[str] = set()
    order: list[str] = []
    for start in sorted(nodes):
        if start in visited:
            continue
        stack: list[tuple[str, bool]] = [(start, False)]
        while stack:
            node, expanded = stack.pop()
            if expanded:
                order.append(node)
                continue
            if node in visited:
                continue
            visited.add(node)
            stack.append((node, True))
            stack.extend(
                (nxt, False)
                for nxt in sorted(graph.get(node, ()), reverse=True)
                if nxt not in visited
            )
    return order


def _strongly_connected_components(graph: dict[str, set[str]]) -> list[list[str]]:
    """非递归 Kosaraju；只返回成员数 > 1 的强连通分量（即 import 环）。"""
    nodes = set(graph) | {dep for deps in graph.values() for dep in deps}
    order = _dfs_postorder(nodes, graph)
    reverse: dict[str, set[str]] = {node: set() for node in nodes}
    for node, deps in graph.items():
        for dep in deps:
            reverse.setdefault(dep, set()).add(node)

    seen: set[str] = set()
    components: list[list[str]] = []
    for start in reversed(order):
        if start in seen:
            continue
        seen.add(start)
        component: list[str] = []
        stack = [start]
        while stack:
            node = stack.pop()
            component.append(node)
            for nxt in reverse.get(node, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        if len(component) > 1:
            components.append(sorted(component))
    components.sort()
    return components


def _expr_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        return _expr_name(node.func)
    if isinstance(node, ast.Subscript):
        return _expr_name(node.value)
    return ""


def _is_interface(node: ast.ClassDef) -> bool:
    for base in node.bases:
        name = _expr_name(base)
        if name.endswith("Protocol") or name in {"ABC", "ABCMeta"}:
            return True
    for child in node.body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for decorator in child.decorator_list:
                if "abstractmethod" in _expr_name(decorator):
                    return True
    return False


@dataclass
class _ClassStat:
    name: str
    path: str
    methods: int
    fields: int
    lcom4: int
    cbo: int


def _method_attrs(method: ast.AST, method_names: set[str]) -> tuple[set[str], set[str]]:
    """方法里 self.X 的属性名：X 是方法名归 calls，否则归 fields。"""
    attrs: set[str] = set()
    calls: set[str] = set()
    for child in ast.walk(method):
        if isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name):
            if child.value.id != "self":
                continue
            if child.attr in method_names:
                calls.add(child.attr)
            else:
                attrs.add(child.attr)
    return attrs, calls


def _lcom4(
    methods: list[ast.AST],
    fields_by_method: list[set[str]],
    calls_by_method: list[set[str]],
) -> int:
    parent = list(range(len(methods)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(methods)):
        for j in range(i + 1, len(methods)):
            linked = bool(fields_by_method[i] & fields_by_method[j])
            linked = linked or methods[j].name in calls_by_method[i]
            linked = linked or methods[i].name in calls_by_method[j]
            if linked:
                parent[find(i)] = find(j)
    return len({find(i) for i in range(len(methods))}) if methods else 0


def _cbo(node: ast.ClassDef, class_names: set[str]) -> int:
    names: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id in class_names:
            names.add(child.id)
        elif isinstance(child, ast.Attribute) and child.attr in class_names:
            names.add(child.attr)
    names.discard(node.name)
    return len(names)


def _class_stat(node: ast.ClassDef, path: str, class_names: set[str]) -> _ClassStat:
    methods = [
        child
        for child in node.body
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    method_names = {m.name for m in methods}
    fields_by_method: list[set[str]] = []
    calls_by_method: list[set[str]] = []
    for method in methods:
        attrs, calls = _method_attrs(method, method_names)
        fields_by_method.append(attrs)
        calls_by_method.append(calls)
    all_fields = set().union(*fields_by_method) if fields_by_method else set()
    return _ClassStat(
        name=node.name,
        path=path,
        methods=len(methods),
        fields=len(all_fields),
        lcom4=_lcom4(methods, fields_by_method, calls_by_method),
        cbo=_cbo(node, class_names),
    )


def _load_trees(
    files: list[Path], base: Path
) -> tuple[list[tuple[Path, ast.Module]], list[str]]:
    """每个文件只读一次、只 parse 一次（后面 import 与类内聚分析共用）。"""
    trees: list[tuple[Path, ast.Module]] = []
    errors: list[str] = []
    for path in files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (SyntaxError, UnicodeDecodeError) as exc:
            errors.append(f"{path.relative_to(base).as_posix()}: {exc}")
            continue
        trees.append((path, tree))
    return trees, errors


def _parse_trees(
    trees: list[tuple[Path, ast.Module]], base: Path
) -> dict[str, set[str]]:
    module_of = {path: _module_id(path, base) for path, _ in trees}
    known = set(module_of.values())
    deps: dict[str, set[str]] = {}
    for path, tree in trees:
        module = module_of[path]
        is_package = path.name == "__init__.py"
        deps[module] = _imports_for(tree, module, is_package, known)
    return deps


def _collect_class_stats(
    trees: list[tuple[Path, ast.Module]], base: Path
) -> list[_ClassStat]:
    class_names = {
        node.name
        for _, tree in trees
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    }
    stats: list[_ClassStat] = []
    for path, tree in trees:
        rel = path.relative_to(base).as_posix()
        stats.extend(
            _class_stat(node, rel, class_names)
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and not _is_interface(node)
        )
    return stats


def _fan_counts(deps: dict[str, set[str]]) -> tuple[dict[str, int], dict[str, int]]:
    fan_out = {module: len(targets) for module, targets in deps.items()}
    fan_in = dict.fromkeys(deps, 0)
    for targets in deps.values():
        for target in targets:
            fan_in[target] = fan_in.get(target, 0) + 1
    return fan_out, fan_in


@dataclass
class _ReportInput:
    deps: dict[str, set[str]]
    errors: list[str]
    classes: list[_ClassStat]
    top_n: int


def _summary_lines(data: _ReportInput, cycles: int, low_cohesion: int) -> list[str]:
    edges = sum(len(targets) for targets in data.deps.values())
    file_count = len(data.deps) + len(data.errors)
    return [
        f"- Python files: {file_count} (parse errors: {len(data.errors)})",
        f"- Modules: {len(data.deps)} | internal import edges: {edges}",
        f"- Import cycles: {cycles}",
        f"- Classes analyzed: {len(data.classes)} "
        "(interfaces excluded from cohesion ranking)",
        f"- Classes with LCOM4 > 1: {low_cohesion}",
    ]


def _coupling_lines(data: _ReportInput, cycles: list[list[str]]) -> list[str]:
    fan_out, fan_in = _fan_counts(data.deps)
    lines = ["## Coupling", ""]
    if cycles:
        lines.append("Import cycles (strongly connected components):")
        lines.extend(
            "  - " + ", ".join(f"`{m}`" for m in component) for component in cycles[:5]
        )
        if len(cycles) > 5:
            lines.append(f"  ... 等 {len(cycles)} 个环")
    else:
        lines.append("Import cycles: none.")
    lines.extend(
        [
            "",
            "Top fan-out modules (most outgoing internal dependencies):",
            "",
            "| module | fan_out | fan_in |",
            "| --- | ---: | ---: |",
        ]
    )
    lines.extend(
        f"| `{module}` | {count} | {fan_in.get(module, 0)} |"
        for module, count in sorted(fan_out.items(), key=lambda kv: (-kv[1], kv[0]))[
            : data.top_n
        ]
    )
    lines.extend(
        [
            "",
            "Top fan-in modules (most depended on):",
            "",
            "| module | fan_in | fan_out |",
            "| --- | ---: | ---: |",
        ]
    )
    lines.extend(
        f"| `{module}` | {count} | {fan_out.get(module, 0)} |"
        for module, count in sorted(fan_in.items(), key=lambda kv: (-kv[1], kv[0]))[
            : data.top_n
        ]
    )
    lines.append("")
    return lines


def _cohesion_lines(data: _ReportInput) -> list[str]:
    low_cohesion = sorted(
        (c for c in data.classes if c.methods >= 2 and c.lcom4 > 1),
        key=lambda c: (-c.lcom4, -c.methods, c.name),
    )
    top_cbo = sorted(data.classes, key=lambda c: (-c.cbo, c.name))
    lines = ["## Cohesion", ""]
    if low_cohesion:
        lines.extend(
            [
                "Least cohesive classes (LCOM4 > 1, candidate to split):",
                "",
                "| class | file | methods | fields | LCOM4 | CBO |",
                "| --- | --- | ---: | ---: | ---: | ---: |",
            ]
        )
        lines.extend(
            f"| `{s.name}` | `{s.path}` | {s.methods} | {s.fields} | "
            f"{s.lcom4} | {s.cbo} |"
            for s in low_cohesion[: data.top_n]
        )
    else:
        lines.append("No class with LCOM4 > 1 was found.")
    lines.extend(
        [
            "",
            "Highest CBO classes (most distinct project classes referenced):",
            "",
            "| class | file | CBO |",
            "| --- | --- | ---: |",
        ]
    )
    lines.extend(
        f"| `{s.name}` | `{s.path}` | {s.cbo} |" for s in top_cbo[: data.top_n]
    )
    lines.append("")
    return lines


def _how_to_read_lines() -> list[str]:
    return [
        "## How to read",
        "",
        "- `fan_out`: internal modules this module imports. High = fragile, "
        "many reasons to change.",
        "- `fan_in`: internal modules importing this module. High = change "
        "ripples; should be a stable interface.",
        "- `LCOM4`: connected components of a class's methods (linked by "
        "shared `self` fields or calls). 1 = cohesive; >1 = candidate to split.",
        "- `CBO`: distinct project class names the class references "
        "(annotations, bases, calls).",
        "- These are heuristic signals, not a verdict — verify each "
        "flagged item before refactoring.",
    ]


def _build_report(data: _ReportInput) -> str:
    cycles = _strongly_connected_components(data.deps)
    low_cohesion = sum(1 for c in data.classes if c.methods >= 2 and c.lcom4 > 1)
    lines = ["# Design metrics report", ""]
    lines.extend(_summary_lines(data, len(cycles), low_cohesion))
    lines.append("")
    lines.extend(_coupling_lines(data, cycles))
    lines.extend(_cohesion_lines(data))
    lines.extend(_how_to_read_lines())
    if data.errors:
        lines.extend(["", "Parse errors: " + "; ".join(data.errors[:5])])
    return "\n".join(lines)


def _top_n(value: object) -> int:
    if value is None:
        return DEFAULT_TOP_N
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("top_n 必须是整数")
    if value < 1 or value > MAX_TOP_N:
        raise ValueError(f"top_n 必须在 1 到 {MAX_TOP_N} 之间")
    return value


@dataclass(kw_only=True)
class DesignMetricsTool(WorkspaceTool):
    name: str = "design_metrics"
    description: str = (
        "Static, read-only analysis of Python code for coupling and cohesion "
        "signals: module fan-in/fan-out, import cycles, class LCOM4 and CBO. "
        "Use when asked whether a design, module or class is loosely coupled "
        "and highly cohesive. Returns a Markdown report; the numbers are "
        "heuristics — confirm the flagged items yourself."
    )
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Directory or .py file to analyze, relative to the "
                        "workspace root (default: workspace root)"
                    ),
                },
                "top_n": {
                    "type": "integer",
                    "description": "Max rows per ranking table (1-50)",
                    "minimum": 1,
                    "maximum": MAX_TOP_N,
                    "default": DEFAULT_TOP_N,
                },
            },
            "required": [],
        }
    )

    def __call__(self, params: dict[str, Any]) -> str:
        raw_path = params.get("path", ".")
        path = self._resolve(raw_path)
        if not path.exists():
            raise FileNotFoundError(f"路径不存在: {raw_path}")
        top_n = _top_n(params.get("top_n"))

        if path.is_file():
            if path.suffix != ".py":
                raise ValueError("只支持分析 .py 文件或目录")
            base = path.parent
            files = [path]
        else:
            base = path
            files = _iter_python_files(base)
            if not files:
                return f"在 {raw_path} 下没有找到 Python 文件。"

        trees, errors = _load_trees(files, base)
        deps = _parse_trees(trees, base)
        classes = _collect_class_stats(trees, base)
        return _build_report(
            _ReportInput(
                deps=deps,
                errors=errors,
                classes=classes,
                top_n=top_n,
            )
        )


def register_design_metrics(registry: ToolRegistry, root: Path | None = None) -> None:
    registry.register(DesignMetricsTool(root=root) if root else DesignMetricsTool())
