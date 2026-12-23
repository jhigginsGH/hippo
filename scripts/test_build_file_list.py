"""Tests for build_file_list.py, which writes the list of files `hippo update` installs."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_file_list  # noqa: E402

hippo = build_file_list.load_hippo()


def write_file(root: Path, path_text: str, content: str) -> None:
    """Write a file under a folder, making its parent folders.

    Args:
        root: The folder to write under.
        path_text: The file's path inside it, with forward slashes.
        content: The text to write.
    """
    file_path = root / path_text
    file_path.parent.mkdir(parents=True, exist_ok=True)
    # write_bytes keeps the line endings as given; write_text's newline needs Python 3.10.
    content_bytes = content.encode("utf-8")
    file_path.write_bytes(content_bytes)


def make_repository(root: Path, files: dict[str, str]) -> None:
    """Make a git repository that tracks the given files.

    Args:
        root: The folder to make it in.
        files: Each file's path and text.
    """
    for path_text, content in files.items():
        write_file(root, path_text, content)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)


class IsCoveredTests(unittest.TestCase):
    """Which paths a list of files and folders names."""

    def test_a_file_is_covered_by_its_own_name(self) -> None:
        """An exact file name covers that file."""
        self.assertTrue(build_file_list.is_covered("VERSION", ["VERSION"]))

    def test_a_folder_covers_the_files_inside_it(self) -> None:
        """A name ending in a slash covers everything in that folder."""
        self.assertTrue(build_file_list.is_covered("skills/hippo/SKILL.md", ["skills/"]))

    def test_a_folder_name_does_not_cover_a_file_that_only_starts_the_same(self) -> None:
        """skills/ does not cover a file called skills.md."""
        self.assertFalse(build_file_list.is_covered("skills.md", ["skills/"]))


class ShippedPathsTests(unittest.TestCase):
    """Sorting tracked files into shipped and kept."""

    def test_kept_paths_win_over_shipped_paths(self) -> None:
        """A kept file inside a shipped folder stays out."""
        shipped = build_file_list.shipped_paths(["bin/hippo.py", "README.md", "hippo/core/me.md", "hippo/core/index.md"])
        self.assertEqual(shipped, ["bin/hippo.py", "hippo/core/index.md"])

    def test_a_file_in_neither_list_stops_the_build(self) -> None:
        """A new file must be named before the list can be built."""
        with self.assertRaises(build_file_list.FileListError) as raised:
            build_file_list.shipped_paths(["bin/hippo.py", "notes/todo.md"])
        self.assertIn("notes/todo.md", str(raised.exception))


class IgnoreFileTests(unittest.TestCase):
    """What the shipped ignore file may hold."""

    def test_no_line_brings_a_file_back_into_git(self) -> None:
        """A line starting with "!" could expose a file a user ignores elsewhere, and an update commits everything."""
        ignore_content = (build_file_list.REPOSITORY_ROOT / hippo.IGNORE_FILE_PATH).read_bytes()
        for line in hippo.ignore_file_lines(ignore_content):
            with self.subTest(line):
                self.assertFalse(line.startswith("!"))


class BuildFileListTests(unittest.TestCase):
    """Building and checking the list in a real repository."""

    def setUp(self) -> None:
        """Make a repository holding a shipped file, a kept file and the list."""
        temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_folder.cleanup)
        self.repository = Path(temporary_folder.name)
        make_repository(
            self.repository,
            {
                "VERSION": "0.1.0\n",
                "README.md": "readme\n",
                "skills/hippo/SKILL.md": "skill\n",
                hippo.FILE_LIST_PATH: "{}\n",
            },
        )

    def test_the_list_names_each_shipped_file_with_its_hash(self) -> None:
        """Shipped files are listed with hippo's hash; kept files are not listed."""
        list_bytes = build_file_list.build_file_list(self.repository, hippo)
        listed = json.loads(list_bytes.decode("utf-8"))
        expected_hashes = {
            "VERSION": hippo.file_hash(b"0.1.0\n"),
            "skills/hippo/SKILL.md": hippo.file_hash(b"skill\n"),
        }
        self.assertEqual(listed, {"files": expected_hashes})

    def test_a_stale_list_is_not_current_until_it_is_rebuilt(self) -> None:
        """The check fails on an old list and passes once the list is rewritten."""
        self.assertFalse(build_file_list.is_list_current(self.repository, hippo))
        new_list = build_file_list.build_file_list(self.repository, hippo)
        (self.repository / hippo.FILE_LIST_PATH).write_bytes(new_list)
        self.assertTrue(build_file_list.is_list_current(self.repository, hippo))

    def test_a_changed_file_makes_the_list_stale(self) -> None:
        """Editing a shipped file after the list was built makes the check fail."""
        new_list = build_file_list.build_file_list(self.repository, hippo)
        (self.repository / hippo.FILE_LIST_PATH).write_bytes(new_list)
        write_file(self.repository, "VERSION", "0.2.0\n")
        self.assertFalse(build_file_list.is_list_current(self.repository, hippo))

    def test_windows_line_endings_do_not_make_the_list_stale(self) -> None:
        """A checkout with CRLF line endings hashes the same as one with LF."""
        new_list = build_file_list.build_file_list(self.repository, hippo)
        windows_list = new_list.replace(b"\n", b"\r\n")
        (self.repository / hippo.FILE_LIST_PATH).write_bytes(windows_list)
        (self.repository / "VERSION").write_bytes(b"0.1.0\r\n")
        self.assertTrue(build_file_list.is_list_current(self.repository, hippo))


if __name__ == "__main__":
    unittest.main()
