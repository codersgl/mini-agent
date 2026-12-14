"""设计度量工具（design_metrics）的单元测试。"""

from __future__ import annotations

import pytest
from helpers import Workspace

from mini_agent.tools import DesignMetricsTool, default_registry


def _tool(workspace: Workspace) -> DesignMetricsTool:
    return DesignMetricsTool(root=workspace.root)


def test_reports_summary_and_fan_counts(workspace: Workspace) -> None:
    workspace.write("pkg/__init__.py", "")
    workspace.write("pkg/a.py", "from . import b\n\n\ndef f():\n    return b.g()\n")
    workspace.write("pkg/b.py", "def g():\n    return 1\n")

    out = _tool(workspace)({"path": "pkg"})

    assert "# Design metrics report" in out
    assert "- Python files: 3" in out
    assert "Import cycles: 0" in out
    assert "| `pkg.a` | 1 | 0 |" in out  # fan_out 1, fan_in 0
    assert "| `pkg.b` | 0 | 1 |" in out  # fan_out 0, fan_in 1


def test_detects_import_cycle(workspace: Workspace) -> None:
    workspace.write("cyc/a.py", "import cyc.b\n")
    workspace.write("cyc/b.py", "import cyc.a\n")

    out = _tool(workspace)({"path": "cyc"})

    assert "Import cycles: 1" in out
    assert "`cyc.a`, `cyc.b`" in out


def test_detects_low_cohesion_class_and_skips_interface(
    workspace: Workspace,
) -> None:
    source = """
class Messy:
    def a(self):
        return 1

    def b(self):
        return 2


class Cohesive:
    def __init__(self):
        self.x = 1

    def get(self):
        return self.x

    def put(self, value):
        self.x = value


class SomeProtocol(Protocol):
    def a(self):
        ...

    def b(self):
        ...
"""
    workspace.write("m.py", source)

    out = _tool(workspace)({"path": "m.py"})

    assert "Classes with LCOM4 > 1: 1" in out
    assert "| `Messy` | `m.py` | 2 | 0 | 2 |" in out
    assert "`SomeProtocol`" not in out.split("## Cohesion")[1].split("##")[0]


def test_missing_path_raises(workspace: Workspace) -> None:
    with pytest.raises(FileNotFoundError):
        _tool(workspace)({"path": "nope"})


def test_path_outside_root_raises(workspace: Workspace) -> None:
    with pytest.raises(ValueError):
        _tool(workspace)({"path": "../outside"})


def test_non_python_file_raises(workspace: Workspace) -> None:
    workspace.write("a.txt", "hello")

    with pytest.raises(ValueError):
        _tool(workspace)({"path": "a.txt"})


@pytest.mark.parametrize("value", ["5", 1.5, True])
def test_top_n_type_is_validated(workspace: Workspace, value: object) -> None:
    workspace.write("a.py", "x = 1\n")

    with pytest.raises(TypeError):
        _tool(workspace)({"path": ".", "top_n": value})


def test_top_n_range_is_validated(workspace: Workspace) -> None:
    workspace.write("a.py", "x = 1\n")

    with pytest.raises(ValueError):
        _tool(workspace)({"path": ".", "top_n": 0})


def test_empty_directory_returns_message(workspace: Workspace) -> None:
    (workspace.root / "empty").mkdir()

    assert "没有找到 Python 文件" in _tool(workspace)({"path": "empty"})


def test_registered_in_default_registry(workspace: Workspace) -> None:
    assert "design_metrics" in default_registry(root=workspace.root)
    assert isinstance(
        default_registry(root=workspace.root).get("design_metrics"),
        DesignMetricsTool,
    )
