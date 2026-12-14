import os
import textwrap
from pathlib import Path

import pytest
from helpers import Workspace

from mini_agent.tools import (
    BashTool,
    EditFileTool,
    GlobTool,
    GrepTool,
    ListDirTool,
    ReadFileTool,
    WriteFileTool,
    default_registry,
)


def test_reads_whole_file(workspace: Workspace) -> None:
    workspace.write("a.txt", "one\ntwo\nthree")

    result = ReadFileTool(root=workspace.root)({"path": "a.txt"})

    assert result == "one\ntwo\nthree"


def test_reads_offset_and_limit(workspace: Workspace) -> None:
    workspace.write("a.txt", "one\ntwo\nthree\nfour")

    result = ReadFileTool(root=workspace.root)(
        {"path": "a.txt", "offset": 2, "limit": 2}
    )

    assert result == "two\nthree"


def test_missing_file_raises(workspace: Workspace) -> None:
    with pytest.raises(FileNotFoundError):
        ReadFileTool(root=workspace.root)({"path": "nope.txt"})


def test_path_outside_root_raises(workspace: Workspace) -> None:
    with pytest.raises(ValueError):
        ReadFileTool(root=workspace.root)({"path": "../outside.txt"})


def test_wrong_offset_type_raises_type_error(workspace: Workspace) -> None:
    workspace.write("a.txt", "one")

    with pytest.raises(TypeError):
        ReadFileTool(root=workspace.root)({"path": "a.txt", "offset": "1"})


def test_creates_file_and_parent_dirs(workspace: Workspace) -> None:
    WriteFileTool(root=workspace.root)(
        {"path": "nested/dir/a.txt", "content": "hello"}
    )

    assert (workspace.root / "nested/dir/a.txt").read_text() == "hello"


def test_missing_content_raises(workspace: Workspace) -> None:
    with pytest.raises(ValueError):
        WriteFileTool(root=workspace.root)({"path": "a.txt"})


def test_wrong_content_type_raises_type_error(workspace: Workspace) -> None:
    with pytest.raises(TypeError):
        WriteFileTool(root=workspace.root)({"path": "a.txt", "content": 1})


def test_replaces_single_occurrence(workspace: Workspace) -> None:
    workspace.write("a.txt", "cat sat")

    EditFileTool(root=workspace.root)(
        {"path": "a.txt", "old_string": "cat", "new_string": "dog"}
    )

    assert (workspace.root / "a.txt").read_text() == "dog sat"


def test_multiple_matches_require_replace_all(workspace: Workspace) -> None:
    workspace.write("a.txt", "cat cat")

    with pytest.raises(ValueError):
        EditFileTool(root=workspace.root)(
            {"path": "a.txt", "old_string": "cat", "new_string": "dog"}
        )


def test_replace_all(workspace: Workspace) -> None:
    workspace.write("a.txt", "cat cat")

    EditFileTool(root=workspace.root)(
        {
            "path": "a.txt",
            "old_string": "cat",
            "new_string": "dog",
            "replace_all": True,
        }
    )

    assert (workspace.root / "a.txt").read_text() == "dog dog"


def test_missing_text_raises(workspace: Workspace) -> None:
    workspace.write("a.txt", "cat")

    with pytest.raises(ValueError):
        EditFileTool(root=workspace.root)(
            {"path": "a.txt", "old_string": "dog", "new_string": "fox"}
        )


def test_wrong_new_string_type_raises_type_error(workspace: Workspace) -> None:
    workspace.write("a.txt", "cat")

    with pytest.raises(TypeError):
        EditFileTool(root=workspace.root)(
            {"path": "a.txt", "old_string": "cat", "new_string": 1}
        )


def test_lists_dirs_before_files(workspace: Workspace) -> None:
    workspace.write("b.txt", "")
    workspace.write("a/inner.txt", "")

    result = ListDirTool(root=workspace.root)({})

    assert result == "a/\nb.txt"


def test_glob_matches_recursively(workspace: Workspace) -> None:
    workspace.write("a.py", "")
    workspace.write("b.txt", "")
    workspace.write("sub/c.py", "")

    result = GlobTool(root=workspace.root)({"pattern": "**/*.py"})

    assert "a.py" in result
    assert "sub/c.py" in result
    assert "b.txt" not in result


def test_glob_no_match_reports_empty(workspace: Workspace) -> None:
    result = GlobTool(root=workspace.root)({"pattern": "**/*.rs"})

    assert result == "未找到匹配的文件"


def test_search_skips_heavy_dirs(workspace: Workspace) -> None:
    workspace.write("keep.py", "needle\n")
    workspace.write("node_modules/pkg/dep.py", "needle\n")
    workspace.write(".venv/lib/x.py", "needle\n")

    globbed = GlobTool(root=workspace.root)({"pattern": "**/*.py"})
    assert "keep.py" in globbed
    assert "node_modules" not in globbed
    assert ".venv" not in globbed

    grepped = GrepTool(root=workspace.root)({"pattern": "needle"})
    assert "keep.py" in grepped
    assert "node_modules" not in grepped
    assert ".venv" not in grepped


def test_search_prunes_walk_before_descending(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """剪枝的关键：命中 SKIP_DIRS 的目录本身可见，但不应进入其内部子目录。"""
    workspace.write("keep.py", "x\n")
    workspace.write("node_modules/pkg/dep.py", "x\n")

    records: list[tuple[str, tuple[str, ...]]] = []
    real_walk = os.walk

    def spy_walk(top: str, *args: object, **kwargs: object):
        for dirpath, dirnames, filenames in real_walk(top, *args, **kwargs):
            # 记录 yield 时刻的 dirnames（此时尚未被 _iter_matches 剪枝）。
            records.append((Path(dirpath).name, tuple(dirnames)))
            yield dirpath, dirnames, filenames

    monkeypatch.setattr("mini_agent.tools.search.os.walk", spy_walk)
    GlobTool(root=workspace.root)({"pattern": "**/*.py"})

    visited_dirs = [name for name, _ in records]
    # 顶层能看到 node_modules / .venv 作为候选子目录……
    assert "node_modules" in records[0][1]
    # ……但它们从未被真正下钻（pkg 位于 node_modules 内部）。
    assert "node_modules" not in visited_dirs
    assert "pkg" not in visited_dirs


def test_grep_finds_matching_lines(workspace: Workspace) -> None:
    workspace.write("a.py", "x = 1\nneedle = 2\n")
    workspace.write("b.txt", "needle here\n")

    result = GrepTool(root=workspace.root)({"pattern": "needle"})

    assert "a.py:2: needle = 2" in result
    assert "b.txt:1: needle here" in result


def test_grep_include_filters_files(workspace: Workspace) -> None:
    workspace.write("a.py", "needle\n")
    workspace.write("b.txt", "needle\n")

    result = GrepTool(root=workspace.root)({"pattern": "needle", "include": "*.py"})

    assert "a.py" in result
    assert "b.txt" not in result


def test_grep_invalid_regex_raises(workspace: Workspace) -> None:
    with pytest.raises(ValueError):
        GrepTool(root=workspace.root)({"pattern": "("})


def test_grep_wrong_max_results_type_raises_type_error(
    workspace: Workspace,
) -> None:
    workspace.write("a.py", "needle\n")

    with pytest.raises(TypeError):
        GrepTool(root=workspace.root)({"pattern": "needle", "max_results": "10"})


def test_grep_skips_binary(workspace: Workspace) -> None:
    (workspace.root / "bin.dat").write_bytes(b"\x00needle")

    result = GrepTool(root=workspace.root)({"pattern": "needle"})

    assert result == "未找到匹配内容"


def test_bash_runs_command_and_reports_exit_code(workspace: Workspace) -> None:
    result = BashTool(root=workspace.root)({"command": "echo hello"})

    assert "hello" in result
    assert "[exit code: 0]" in result


def test_bash_non_zero_exit_is_reported(workspace: Workspace) -> None:
    result = BashTool(root=workspace.root)({"command": "exit 1"})

    assert "[exit code: 1]" in result


def test_bash_missing_command_raises(workspace: Workspace) -> None:
    with pytest.raises(ValueError):
        BashTool(root=workspace.root)({})


def test_bash_invalid_timeout_raises(workspace: Workspace) -> None:
    with pytest.raises(ValueError):
        BashTool(root=workspace.root)({"command": "echo hi", "timeout": 0})


def test_bash_wrong_timeout_type_raises_type_error(workspace: Workspace) -> None:
    with pytest.raises(TypeError):
        BashTool(root=workspace.root)({"command": "echo hi", "timeout": "5"})


@pytest.mark.parametrize(
    "name",
    [
        "echo",
        "read_file",
        "write_file",
        "edit_file",
        "list_dir",
        "glob",
        "grep",
        "bash",
    ],
)
def test_registers_all_builtin_tools(name: str) -> None:
    assert name in default_registry()


def test_bash_env_policy_excludes_secrets(workspace: Workspace, monkeypatch) -> None:
    monkeypatch.setenv("MY_API_TOKEN", "leak-me")
    command = "printf '%s' \"$MY_API_TOKEN\""

    # 开启默认脱敏：令牌应被剔除，命令看不到它。
    filtered = BashTool(
        root=workspace.root,
        env_policy={"inherit": "all", "ignore_default_excludes": False},
    )({"command": command})
    assert "leak-me" not in filtered

    # 对照：不脱敏时命令能看到（命令仍在继承环境）。
    plain = BashTool(root=workspace.root)({"command": command})
    assert "leak-me" in plain


def test_bash_pre_bash_hook_can_block(
    workspace: Workspace, tmp_path, monkeypatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text(
        textwrap.dedent(
            """
            [hooks]
            pre_bash = [{ command = "exit 3", timeout_s = 5 }]
            """
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("MINI_AGENT_HOME", str(home))

    with pytest.raises(PermissionError):
        BashTool(root=workspace.root)({"command": "echo hi"})


def test_bash_pre_bash_hook_allow_runs(
    workspace: Workspace, tmp_path, monkeypatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text(
        '[hooks]\npre_bash = ["exit 0"]\n', encoding="utf-8"
    )
    monkeypatch.setenv("MINI_AGENT_HOME", str(home))

    result = BashTool(root=workspace.root)({"command": "echo hi"})
    assert "hi" in result


def test_read_file_rejects_oversized_without_limit(workspace: Workspace) -> None:
    workspace.write("big.txt", "x" * 2_000_001)

    with pytest.raises(ValueError):
        ReadFileTool(root=workspace.root)({"path": "big.txt"})


def test_read_file_oversized_ok_with_limit(workspace: Workspace) -> None:
    workspace.write("big.txt", "line\n" * 50)

    result = ReadFileTool(root=workspace.root, max_bytes=10)(
        {"path": "big.txt", "offset": 1, "limit": 2}
    )
    assert result == "line\nline"


def test_grep_skips_oversized_files(workspace: Workspace) -> None:
    workspace.write("big.py", "needle\n" * 500)

    result = GrepTool(root=workspace.root, max_bytes=100)({"pattern": "needle"})
    assert result == "未找到匹配内容"
