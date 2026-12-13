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
