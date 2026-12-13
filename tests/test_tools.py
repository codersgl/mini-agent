import tempfile
import unittest
from pathlib import Path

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


class WorkspaceTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path


class ReadFileToolTest(WorkspaceTest):
    def test_reads_whole_file(self) -> None:
        self.write("a.txt", "one\ntwo\nthree")

        result = ReadFileTool(root=self.root)({"path": "a.txt"})

        self.assertEqual(result, "one\ntwo\nthree")

    def test_reads_offset_and_limit(self) -> None:
        self.write("a.txt", "one\ntwo\nthree\nfour")

        result = ReadFileTool(root=self.root)(
            {"path": "a.txt", "offset": 2, "limit": 2}
        )

        self.assertEqual(result, "two\nthree")

    def test_missing_file_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            ReadFileTool(root=self.root)({"path": "nope.txt"})

    def test_path_outside_root_raises(self) -> None:
        with self.assertRaises(ValueError):
            ReadFileTool(root=self.root)({"path": "../outside.txt"})

    def test_wrong_offset_type_raises_type_error(self) -> None:
        self.write("a.txt", "one")

        with self.assertRaises(TypeError):
            ReadFileTool(root=self.root)({"path": "a.txt", "offset": "1"})


class WriteFileToolTest(WorkspaceTest):
    def test_creates_file_and_parent_dirs(self) -> None:
        WriteFileTool(root=self.root)(
            {"path": "nested/dir/a.txt", "content": "hello"}
        )

        self.assertEqual((self.root / "nested/dir/a.txt").read_text(), "hello")

    def test_missing_content_raises(self) -> None:
        with self.assertRaises(ValueError):
            WriteFileTool(root=self.root)({"path": "a.txt"})

    def test_wrong_content_type_raises_type_error(self) -> None:
        with self.assertRaises(TypeError):
            WriteFileTool(root=self.root)({"path": "a.txt", "content": 1})


class EditFileToolTest(WorkspaceTest):
    def test_replaces_single_occurrence(self) -> None:
        self.write("a.txt", "cat sat")

        EditFileTool(root=self.root)(
            {"path": "a.txt", "old_string": "cat", "new_string": "dog"}
        )

        self.assertEqual((self.root / "a.txt").read_text(), "dog sat")

    def test_multiple_matches_require_replace_all(self) -> None:
        self.write("a.txt", "cat cat")

        with self.assertRaises(ValueError):
            EditFileTool(root=self.root)(
                {"path": "a.txt", "old_string": "cat", "new_string": "dog"}
            )

    def test_replace_all(self) -> None:
        self.write("a.txt", "cat cat")

        EditFileTool(root=self.root)(
            {
                "path": "a.txt",
                "old_string": "cat",
                "new_string": "dog",
                "replace_all": True,
            }
        )

        self.assertEqual((self.root / "a.txt").read_text(), "dog dog")

    def test_missing_text_raises(self) -> None:
        self.write("a.txt", "cat")

        with self.assertRaises(ValueError):
            EditFileTool(root=self.root)(
                {"path": "a.txt", "old_string": "dog", "new_string": "fox"}
            )

    def test_wrong_new_string_type_raises_type_error(self) -> None:
        self.write("a.txt", "cat")

        with self.assertRaises(TypeError):
            EditFileTool(root=self.root)(
                {"path": "a.txt", "old_string": "cat", "new_string": 1}
            )


class ListDirToolTest(WorkspaceTest):
    def test_lists_dirs_before_files(self) -> None:
        self.write("b.txt", "")
        self.write("a/inner.txt", "")

        result = ListDirTool(root=self.root)({})

        self.assertEqual(result, "a/\nb.txt")


class GlobToolTest(WorkspaceTest):
    def test_matches_recursively(self) -> None:
        self.write("a.py", "")
        self.write("b.txt", "")
        self.write("sub/c.py", "")

        result = GlobTool(root=self.root)({"pattern": "**/*.py"})

        self.assertIn("a.py", result)
        self.assertIn("sub/c.py", result)
        self.assertNotIn("b.txt", result)

    def test_no_match_reports_empty(self) -> None:
        result = GlobTool(root=self.root)({"pattern": "**/*.rs"})

        self.assertEqual(result, "未找到匹配的文件")


class GrepToolTest(WorkspaceTest):
    def test_finds_matching_lines(self) -> None:
        self.write("a.py", "x = 1\nneedle = 2\n")
        self.write("b.txt", "needle here\n")

        result = GrepTool(root=self.root)({"pattern": "needle"})

        self.assertIn("a.py:2: needle = 2", result)
        self.assertIn("b.txt:1: needle here", result)

    def test_include_filters_files(self) -> None:
        self.write("a.py", "needle\n")
        self.write("b.txt", "needle\n")

        result = GrepTool(root=self.root)(
            {"pattern": "needle", "include": "*.py"}
        )

        self.assertIn("a.py", result)
        self.assertNotIn("b.txt", result)

    def test_invalid_regex_raises(self) -> None:
        with self.assertRaises(ValueError):
            GrepTool(root=self.root)({"pattern": "("})

    def test_wrong_max_results_type_raises_type_error(self) -> None:
        self.write("a.py", "needle\n")

        with self.assertRaises(TypeError):
            GrepTool(root=self.root)({"pattern": "needle", "max_results": "10"})

    def test_skips_binary(self) -> None:
        (self.root / "bin.dat").write_bytes(b"\x00needle")

        result = GrepTool(root=self.root)({"pattern": "needle"})

        self.assertEqual(result, "未找到匹配内容")


class BashToolTest(WorkspaceTest):
    def test_runs_command_and_reports_exit_code(self) -> None:
        result = BashTool(root=self.root)({"command": "echo hello"})

        self.assertIn("hello", result)
        self.assertIn("[exit code: 0]", result)

    def test_non_zero_exit_is_reported(self) -> None:
        result = BashTool(root=self.root)({"command": "exit 1"})

        self.assertIn("[exit code: 1]", result)

    def test_missing_command_raises(self) -> None:
        with self.assertRaises(ValueError):
            BashTool(root=self.root)({})

    def test_invalid_timeout_raises(self) -> None:
        with self.assertRaises(ValueError):
            BashTool(root=self.root)({"command": "echo hi", "timeout": 0})

    def test_wrong_timeout_type_raises_type_error(self) -> None:
        with self.assertRaises(TypeError):
            BashTool(root=self.root)({"command": "echo hi", "timeout": "5"})


class DefaultRegistryTest(unittest.TestCase):
    def test_registers_all_builtin_tools(self) -> None:
        registry = default_registry()

        for name in (
            "echo",
            "read_file",
            "write_file",
            "edit_file",
            "list_dir",
            "glob",
            "grep",
            "bash",
        ):
            self.assertIn(name, registry)


if __name__ == "__main__":
    unittest.main()
