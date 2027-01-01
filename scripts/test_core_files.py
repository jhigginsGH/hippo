"""Tests that the core files are used by a session, and that the shipped settings match the built-in ones."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from typing import List

import build_file_list

REPOSITORY_ROOT = build_file_list.REPOSITORY_ROOT
hippo = build_file_list.load_hippo()
CORE_FOLDER_PATH = REPOSITORY_ROOT / hippo.CORE_FOLDER
# How the interview prompt in the README heads each file, such as "FILE 1: hippo/core/me.md, ABOUT ME".
INTERVIEW_FILE_PATTERN = re.compile(r"^FILE \d+: hippo/core/([a-z-]+\.md),", re.MULTILINE)


class CoreFileUseTests(unittest.TestCase):
    """An interview answer is loaded into every session, or the core rules say when to read it."""

    def claude_loaded_paths(self, index_path: Path) -> List[Path]:
        """List the files Claude Code loads from the core index, whose `@` imports it follows.

        Args:
            index_path: The core index.

        Returns:
            The resolved paths, the index included.
        """
        claude_harness = hippo.harness_named("claude")
        loaded_paths: List[Path] = list(claude_harness.loaded_files(index_path).line_counts)
        return loaded_paths

    def interview_file_names(self) -> List[str]:
        """List the core files the interview prompt fills in.

        Returns:
            The file names, in the prompt's order.
        """
        readme_text = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")
        file_names: List[str] = INTERVIEW_FILE_PATTERN.findall(readme_text)
        return file_names

    def test_interview_covers_every_core_file(self) -> None:
        """The interview fills in each core file but Hippo's own index."""
        core_file_names: List[str] = []
        for core_path in CORE_FOLDER_PATH.glob("*.md"):
            if core_path.name != "index.md":
                core_file_names.append(core_path.name)
        self.assertEqual(sorted(self.interview_file_names()), sorted(core_file_names))

    def test_every_interview_file_is_loaded_or_has_a_trigger(self) -> None:
        """No interview file depends on a search happening to find it."""
        index_path = CORE_FOLDER_PATH / "index.md"
        index_text = index_path.read_text(encoding="utf-8")
        loaded_paths = self.claude_loaded_paths(index_path)
        for file_name in self.interview_file_names():
            with self.subTest(file_name):
                core_path = CORE_FOLDER_PATH / file_name
                is_loaded = core_path.resolve() in loaded_paths
                has_trigger = f"Read `hippo/core/{file_name}`" in index_text
                self.assertTrue(is_loaded or has_trigger, f"index.md neither imports {file_name} nor says when to read it")

    def test_session_start_checks_every_import(self) -> None:
        """The loading warning covers exactly the files the index imports."""
        index_path = CORE_FOLDER_PATH / "index.md"
        imported_names: List[str] = []
        for loaded_path in self.claude_loaded_paths(index_path):
            if loaded_path != index_path.resolve():
                imported_names.append(loaded_path.name)
        checked_names: List[str] = []
        for file_name, _description in hippo.IMPORTED_CORE_FILES:
            checked_names.append(file_name)
        self.assertEqual(sorted(imported_names), sorted(checked_names))


class ShippedSettingsTests(unittest.TestCase):
    """Every place that states a default states the same one."""

    def test_shipped_settings_are_the_built_in_defaults(self) -> None:
        """config/settings.json holds each threshold at the value used without it."""
        settings_text = (REPOSITORY_ROOT / "config" / "settings.json").read_text(encoding="utf-8")
        self.assertEqual(json.loads(settings_text), hippo.DEFAULT_SETTINGS)

    def test_readme_states_the_core_line_budget(self) -> None:
        """The interview prompt gives the budget lint enforces."""
        readme_text = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")
        core_line_budget = hippo.DEFAULT_SETTINGS["core_line_budget"]
        self.assertIn(f"must stay under {core_line_budget} lines", readme_text)
