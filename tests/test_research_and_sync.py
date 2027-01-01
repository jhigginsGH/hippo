"""Tests for research bookkeeping, the session-start block and syncing."""

from __future__ import annotations

import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from typing import Optional
from unittest import mock

from harnesses.claude.imports import IMPORT_PATTERN
from tests.support import FIXED_TODAY, REPOSITORY_ROOT, TEST_MODEL, VaultTestCase, hippo
from tests.test_nodes import CAPTURE_ARGUMENTS, with_argument

OFFICIAL_SOURCE = "primary-official|https://pnpm.io/workspaces|2026-12-08"
RESEARCH_ARGUMENTS = [
    "research-new",
    "--topic", "pnpm workspaces",
    "--question", "How do pnpm workspaces link packages?",
    "--answer", "Through the workspace protocol.",
    "--method", "read the official docs end to end",
    "--model", TEST_MODEL,
    "--confidence", "8",
    "--reason", "official pnpm docs, read directly",
    "--source", OFFICIAL_SOURCE,
    "--primary-floor",
]
TOPIC_FOLDER = "hippo/research/pnpm-workspaces"
TOPIC_PATH = TOPIC_FOLDER + "/pnpm-workspaces.md"
NOTICE_PATH = "inbox/research/pnpm-workspaces.md"


class ResearchTestCase(VaultTestCase):
    """A vault with helpers for reading research files."""

    def create_topic(self) -> None:
        """Save the first report on the test topic."""
        result = self.run_cli(*RESEARCH_ARGUMENTS, stdin_text="Workspaces use `workspace:` ranges.\n")
        self.assertEqual(result.exit_code, 0, result.errors)

    def topic_file_names(self) -> list[str]:
        """List the files in the test topic's folder.

        Returns:
            The file names, sorted.
        """
        file_names: list[str] = []
        for topic_file in sorted((self.vault / TOPIC_FOLDER).iterdir()):
            file_names.append(topic_file.name)
        return file_names

    def topic_text(self) -> str:
        """Read the test topic's node.

        Returns:
            The node's full text.
        """
        return (self.vault / TOPIC_PATH).read_text(encoding="utf-8")


class ResearchNewTests(ResearchTestCase):
    """Saving research scaffolds a topic folder with full frontmatter."""

    def test_new_topic_writes_one_node_holding_the_report(self) -> None:
        """The topic is one node, <topic>.md, with the frontmatter and the full report; committed and lint-clean."""
        self.create_topic()
        topic_files = sorted((self.vault / TOPIC_FOLDER).iterdir())
        self.assertEqual(topic_files, [self.vault / TOPIC_PATH])
        topic_meta = self.read_meta(TOPIC_PATH)
        required_keys = list(hippo.REQUIRED_KEYS)
        required_keys.extend(hippo.RESEARCH_REQUIRED_KEYS)
        for required_key in required_keys:
            self.assertIn(required_key, topic_meta)
        self.assertEqual(topic_meta["title"], "pnpm workspaces")
        self.assertEqual(topic_meta["basis"], "researched")
        self.assertEqual(topic_meta["last_verified"], "2026-12-08")
        self.assertEqual(topic_meta["reverify_after_days"], 30)
        self.assertEqual(topic_meta["primary_floor"], True)
        self.assertNotIn("current_report", topic_meta)
        topic_text = (self.vault / TOPIC_PATH).read_text(encoding="utf-8")
        self.assertIn("**Question:** How do pnpm workspaces link packages?", topic_text)
        self.assertIn("**Short answer:** Through the workspace protocol.", topic_text)
        self.assertIn("Workspaces use `workspace:` ranges.", topic_text)
        self.assertNotIn("2026-12-08-pnpm-workspaces", topic_text)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")
        lint_result = self.run_cli("lint")
        self.assertEqual(lint_result.exit_code, 0, lint_result.output)
        self.assertNotIn("ERROR", lint_result.output)

    def test_second_report_replaces_the_body_and_keeps_related_links(self) -> None:
        """A new report rewrites the one node's body; its Related links and created date stay."""
        related_arguments = list(RESEARCH_ARGUMENTS)
        related_arguments.extend(["--related", "pnpm: the tool itself"])
        first_result = self.run_cli(*related_arguments, stdin_text="Workspaces use `workspace:` ranges.\n")
        self.assertEqual(first_result.exit_code, 0, first_result.errors)
        self.set_today(FIXED_TODAY + datetime.timedelta(days=3))
        second_report = "A second look.\n\n## Related\n- [[npm]]: the tool it replaces\n"
        second_result = self.run_cli(*RESEARCH_ARGUMENTS, stdin_text=second_report)
        self.assertEqual(second_result.exit_code, 0, second_result.errors)
        self.assertEqual(self.topic_file_names(), ["pnpm-workspaces.md"])
        topic_text = self.topic_text()
        self.assertIn("A second look.", topic_text)
        self.assertNotIn("Workspaces use `workspace:` ranges.", topic_text)
        self.assertEqual(topic_text.count("## Related"), 1)
        self.assertIn("- [[pnpm]]: the tool itself", topic_text)
        self.assertIn("- [[npm]]: the tool it replaces", topic_text)
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertEqual(topic_meta["created"], "2026-12-08")
        self.assertEqual(topic_meta["updated"], "2026-12-11")

    def test_unsourced_research_above_three_is_rejected(self) -> None:
        """Research with no sources cannot score above 3."""
        result = self.run_cli(
            "research-new",
            "--topic", "Unsourced topic",
            "--question", "Q?",
            "--answer", "A.",
            "--method", "recalled from memory",
            "--model", TEST_MODEL,
            "--confidence", "5",
            "--reason", "recalled without checking sources",
            stdin_text="Claims.\n",
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("cannot exceed 3", result.errors)
        self.assertFalse((self.vault / "hippo" / "research" / "unsourced-topic").exists())

    def test_research_with_a_tag_obsidian_cannot_read_is_rejected(self) -> None:
        """A research report names its bad tag and saves nothing."""
        result = self.run_cli(
            "research-new",
            "--topic", "Slow chart",
            "--question", "Q?",
            "--answer", "A.",
            "--method", "recalled from memory",
            "--model", TEST_MODEL,
            "--confidence", "3",
            "--reason", "recalled without checking sources",
            "--tag", "chart.js",
            stdin_text="Claims.\n",
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("chart.js", result.errors)
        self.assertFalse((self.vault / "hippo" / "research" / "slow-chart").exists())

    def test_verification_step_supports_a_high_research_score(self) -> None:
        """Research verified by running it may score 8 without a primary source."""
        result = self.run_cli(
            "research-new",
            "--topic", "Verified topic",
            "--question", "Does it work?",
            "--answer", "Yes.",
            "--method", "ran the example",
            "--model", TEST_MODEL,
            "--confidence", "8",
            "--reason", "ran the documented example myself",
            "--verified", "ran npm test, 12 passed",
            "--source", "secondary-reputable|https://blog.example/post|2026-12-08",
            stdin_text="It works.\n",
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        topic_meta = self.read_meta("hippo/research/verified-topic/verified-topic.md")
        self.assertEqual(topic_meta["verified"], ["ran npm test, 12 passed"])

    def test_topic_and_question_alone_scaffold_the_folder(self) -> None:
        """With no findings yet, the topic folder and frontmatter are scaffolded."""
        result = self.run_cli(
            "research-new", "--topic", "pnpm workspaces", "--question", "How do they link?", "--model", TEST_MODEL
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.topic_file_names(), ["pnpm-workspaces.md"])
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertEqual(topic_meta["scaffold"], True)
        self.assertEqual(topic_meta["confidence"], 1)
        lint_result = self.run_cli("lint")
        self.assertEqual(lint_result.exit_code, 0, lint_result.output)

    def test_first_real_report_replaces_the_scaffold(self) -> None:
        """Filling a scaffolded topic leaves one node with the report and no scaffold marker."""
        self.run_cli(
            "research-new", "--topic", "pnpm workspaces", "--question", "How do they link?", "--model", TEST_MODEL
        )
        tagged_arguments = list(RESEARCH_ARGUMENTS)
        tagged_arguments.extend(["--tag", "javascript"])
        fill_result = self.run_cli(*tagged_arguments, stdin_text="Workspaces use `workspace:` ranges.\n")
        self.assertEqual(fill_result.exit_code, 0, fill_result.errors)
        filled_meta = self.read_meta(TOPIC_PATH)
        self.assertEqual(filled_meta["tags"], ["javascript"])
        self.assertEqual(self.topic_file_names(), ["pnpm-workspaces.md"])
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertNotIn("scaffold", topic_meta)
        self.assertEqual(topic_meta["status"], "active")
        self.assertEqual(topic_meta["confidence"], 8)
        self.assertNotIn("No findings recorded yet", self.topic_text())
        self.assertIn("Workspaces use `workspace:` ranges.", self.topic_text())

    def test_scaffolding_an_existing_topic_changes_nothing(self) -> None:
        """A bodiless call on a topic that has findings leaves them alone."""
        self.create_topic()
        topic_before = (self.vault / TOPIC_PATH).read_text(encoding="utf-8")
        result = self.run_cli(
            "research-new", "--topic", "pnpm workspaces", "--question", "Again?", "--model", TEST_MODEL
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("already exists", result.output)
        self.assertEqual((self.vault / TOPIC_PATH).read_text(encoding="utf-8"), topic_before)

    def test_topic_whose_slug_collides_with_another_is_refused(self) -> None:
        """A different topic never replaces the report of a topic sharing its slug."""
        self.create_topic()
        colliding_arguments = list(RESEARCH_ARGUMENTS)
        colliding_arguments[colliding_arguments.index("pnpm workspaces")] = "pnpm++ workspaces"
        result = self.run_cli(*colliding_arguments, stdin_text="Different subject.\n")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("different topic", result.errors)
        self.assertEqual(self.topic_file_names(), ["pnpm-workspaces.md"])
        self.assertNotIn("Different subject.", self.topic_text())

    def test_every_research_command_refuses_a_colliding_title(self) -> None:
        """Reading, verifying and scaffolding all tell a colliding title apart."""
        self.create_topic()
        topic_before = (self.vault / TOPIC_PATH).read_text(encoding="utf-8")
        head_before = self.git(self.vault, "rev-parse", "HEAD")
        colliding_title = "pnpm++ workspaces"
        read_command = ["research-read", colliding_title]
        failed_command = ["research-verify", colliding_title, "--outcome", "failed", "--note", "offline"]
        unchanged_command = ["research-verify", colliding_title, "--outcome", "unchanged"]
        scaffold_command = ["research-new", "--topic", colliding_title, "--question", "Q?"]
        for writing_command in (failed_command, unchanged_command, scaffold_command):
            writing_command.extend(["--model", TEST_MODEL])
        labelled_commands = [
            ("read", read_command),
            ("verify failed", failed_command),
            ("verify unchanged", unchanged_command),
            ("scaffold", scaffold_command),
        ]
        for label, command in labelled_commands:
            with self.subTest(label):
                result = self.run_cli(*command)
                self.assertNotEqual(result.exit_code, 0)
                self.assertIn("different topic", result.errors)
        self.assertEqual((self.vault / TOPIC_PATH).read_text(encoding="utf-8"), topic_before)
        self.assertEqual(self.git(self.vault, "rev-parse", "HEAD"), head_before)

    def test_title_with_dropped_characters_never_matches_part_of_a_topic(self) -> None:
        """A title the slug cannot fully represent is not treated as a fragment."""
        self.create_topic()
        head_before = self.git(self.vault, "rev-parse", "HEAD")
        for lossy_reference in ("pnpm 日本語", "pnpm++"):
            with self.subTest(lossy_reference):
                read_result = self.run_cli("research-read", lossy_reference)
                self.assertNotEqual(read_result.exit_code, 0)
                verify_result = self.run_cli(
                    "research-verify", lossy_reference,
                    "--outcome", "failed", "--note", "offline", "--model", TEST_MODEL,
                )
                self.assertNotEqual(verify_result.exit_code, 0)
        self.assertEqual(self.git(self.vault, "rev-parse", "HEAD"), head_before)

    def test_plain_fragment_still_finds_its_topic(self) -> None:
        """A fragment made of plain letters still finds the one topic containing it."""
        self.create_topic()
        for plain_fragment in ("Workspaces", "pnp", "pnpm work"):
            with self.subTest(plain_fragment):
                read_result = self.run_cli("research-read", plain_fragment)
                self.assertEqual(read_result.exit_code, 0, read_result.errors)
                self.assertIn("pnpm workspaces", read_result.output)

    def test_reference_without_letters_or_digits_matches_no_topic(self) -> None:
        """Separators alone never reach a topic through the placeholder slug."""
        nodes_arguments = list(RESEARCH_ARGUMENTS)
        nodes_arguments[nodes_arguments.index("pnpm workspaces")] = "Release nodes"
        self.run_cli(*nodes_arguments, stdin_text="Findings.\n")
        head_before = self.git(self.vault, "rev-parse", "HEAD")
        for empty_reference in ("_", "- -", "日本語"):
            with self.subTest(empty_reference):
                read_result = self.run_cli("research-read", "--", empty_reference)
                self.assertNotEqual(read_result.exit_code, 0)
                verify_result = self.run_cli(
                    "research-verify", "--outcome", "failed", "--note", "offline",
                    "--model", TEST_MODEL, "--", empty_reference,
                )
                self.assertNotEqual(verify_result.exit_code, 0)
        self.assertEqual(self.git(self.vault, "rev-parse", "HEAD"), head_before)

    def test_write_to_a_folder_that_is_not_a_vault_is_refused(self) -> None:
        """A mistyped vault path is reported, not created and quietly filled."""
        missing_vault = self.workspace / "not-a-vault"
        with mock.patch.dict(os.environ, {"HIPPO_HOME": str(missing_vault)}):
            result = self.run_cli(*RESEARCH_ARGUMENTS, stdin_text="Findings.\n")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("not a git repository", result.errors)
        self.assertFalse(missing_vault.exists())

    def test_changed_report_stays_in_the_folder_of_a_retitled_topic(self) -> None:
        """A topic whose title was edited by hand keeps its folder."""
        self.create_topic()
        topic_file = self.vault / TOPIC_PATH
        original_text = topic_file.read_text(encoding="utf-8")
        retitled_text = original_text.replace("title: pnpm workspaces", "title: pnpm monorepos")
        self.assertNotEqual(retitled_text, original_text)
        topic_file.write_bytes(retitled_text.encode("utf-8"))
        self.git(self.vault, "commit", "-q", "-am", "retitle")
        result = self.run_cli(
            "research-verify", "pnpm-workspaces",
            "--outcome", "changed",
            "--model", TEST_MODEL,
            "--answer", "Through the workspace protocol and catalogs.",
            "--change", "Catalogs were added.",
            "--method", "re-read the official docs",
            "--confidence", "8",
            "--reason", "official pnpm docs, read directly",
            "--source", "primary-official|https://pnpm.io/catalogs|2026-12-08",
            stdin_text="Catalogs now share versions.\n",
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertFalse((self.vault / "hippo" / "research" / "pnpm-monorepos").exists())
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertEqual(topic_meta["title"], "pnpm monorepos")
        self.assertIn("Catalogs now share versions.", self.topic_text())
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def retitle_topic(self, new_title: str, topic_path: str = TOPIC_PATH, old_title: str = "pnpm workspaces") -> None:
        """Edit a topic's title by hand, as a person might in an editor.

        Args:
            new_title: The title to write into the topic node.
            topic_path: The topic node to edit, relative to the vault.
            old_title: The title the topic node records now.
        """
        topic_file = self.vault / topic_path
        topic_text = topic_file.read_text(encoding="utf-8")
        retitled_text = topic_text.replace("title: " + old_title, "title: " + new_title)
        self.assertNotEqual(retitled_text, topic_text)
        topic_file.write_bytes(retitled_text.encode("utf-8"))
        self.git(self.vault, "commit", "-q", "-am", "retitle")

    def test_retitled_topic_is_found_by_its_new_title(self) -> None:
        """A hand-edited title, or a plain part of it, still finds the topic."""
        self.create_topic()
        self.retitle_topic("pnpm monorepos")
        for reference in ("pnpm monorepos", "PNPM  Monorepos", "monorepos", "pnpm-workspaces"):
            with self.subTest(reference):
                read_result = self.run_cli("research-read", reference)
                self.assertEqual(read_result.exit_code, 0, read_result.errors)
                self.assertIn("hippo/research/pnpm-workspaces/pnpm-workspaces.md", read_result.output)
        verify_result = self.run_cli(
            "research-verify", "pnpm monorepos", "--outcome", "unchanged", "--model", TEST_MODEL,
        )
        self.assertEqual(verify_result.exit_code, 0, verify_result.errors)

    def test_new_report_under_a_retitled_topic_stays_in_its_folder(self) -> None:
        """Saving research under the new title adds to the topic, not a second folder."""
        self.create_topic()
        self.retitle_topic("pnpm monorepos")
        retitled_arguments = list(RESEARCH_ARGUMENTS)
        retitled_arguments[retitled_arguments.index("pnpm workspaces")] = "pnpm monorepos"
        result = self.run_cli(*retitled_arguments, stdin_text="A second look.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertFalse((self.vault / "hippo" / "research" / "pnpm-monorepos").exists())
        self.assertEqual(self.topic_file_names(), ["pnpm-workspaces.md"])
        self.assertIn("A second look.", self.topic_text())
        scaffold_result = self.run_cli(
            "research-new", "--topic", "pnpm monorepos", "--question", "Q?", "--model", TEST_MODEL,
        )
        self.assertIn("already exists: hippo/research/pnpm-workspaces/", scaffold_result.output)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def create_changelog_topic(self) -> None:
        """Save a second topic, in hippo/research/changelog/."""
        changelog_arguments = list(RESEARCH_ARGUMENTS)
        changelog_arguments[changelog_arguments.index("pnpm workspaces")] = "Changelog"
        result = self.run_cli(*changelog_arguments, stdin_text="Findings.\n")
        self.assertEqual(result.exit_code, 0, result.errors)

    def test_folder_name_wins_over_another_topic_retitled_to_match_it(self) -> None:
        """A topic's own slug always reaches it, whatever other topics are titled."""
        self.create_topic()
        self.create_changelog_topic()
        self.retitle_topic("Shipping log")
        self.retitle_topic("pnpm workspaces", "hippo/research/changelog/changelog.md", "Changelog")
        read_result = self.run_cli("research-read", "pnpm-workspaces")
        self.assertEqual(read_result.exit_code, 0, read_result.errors)
        self.assertIn("hippo/research/pnpm-workspaces/pnpm-workspaces.md", read_result.output)
        verify_result = self.run_cli(
            "research-verify", "pnpm-workspaces", "--outcome", "unchanged", "--model", TEST_MODEL,
        )
        self.assertEqual(verify_result.exit_code, 0, verify_result.errors)
        changed_files = self.git(self.vault, "show", "--name-only", "--format=", "HEAD")
        self.assertIn("hippo/research/pnpm-workspaces/", changed_files)
        self.assertNotIn("hippo/research/changelog/", changed_files)

    def test_title_shared_by_two_topics_is_reported_as_ambiguous(self) -> None:
        """Two topics recording the same title are never silently told apart."""
        self.create_topic()
        self.create_changelog_topic()
        self.retitle_topic("Shipping log")
        self.retitle_topic("Shipping log", "hippo/research/changelog/changelog.md", "Changelog")
        head_before = self.git(self.vault, "rev-parse", "HEAD")
        read_result = self.run_cli("research-read", "Shipping log")
        self.assertNotEqual(read_result.exit_code, 0)
        self.assertIn("changelog", read_result.errors)
        self.assertIn("pnpm-workspaces", read_result.errors)
        shared_title_arguments = list(RESEARCH_ARGUMENTS)
        shared_title_arguments[shared_title_arguments.index("pnpm workspaces")] = "Shipping log"
        new_result = self.run_cli(*shared_title_arguments, stdin_text="Findings.\n")
        self.assertNotEqual(new_result.exit_code, 0)
        self.assertEqual(self.git(self.vault, "rev-parse", "HEAD"), head_before)
        self.assertFalse((self.vault / "hippo" / "research" / "shipping-log").exists())
        slug_result = self.run_cli("research-read", "changelog")
        self.assertEqual(slug_result.exit_code, 0, slug_result.errors)

    def test_blank_topic_is_refused(self) -> None:
        """A topic needs a title before anything is written."""
        blank_arguments = list(RESEARCH_ARGUMENTS)
        blank_arguments[blank_arguments.index("pnpm workspaces")] = "  "
        new_result = self.run_cli(*blank_arguments, stdin_text="Findings.\n")
        self.assertNotEqual(new_result.exit_code, 0)
        self.assertIn("topic", new_result.errors)
        self.assertFalse((self.vault / "hippo" / "research" / "node").exists())

    def test_existing_topic_can_be_named_by_its_slug(self) -> None:
        """Passing the folder slug saves the report in that topic and keeps its title."""
        self.create_topic()
        slug_arguments = list(RESEARCH_ARGUMENTS)
        slug_arguments[slug_arguments.index("pnpm workspaces")] = "pnpm-workspaces"
        result = self.run_cli(*slug_arguments, stdin_text="A second look.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertEqual(topic_meta["title"], "pnpm workspaces")
        self.assertEqual(self.topic_file_names(), ["pnpm-workspaces.md"])
        self.assertIn("A second look.", self.topic_text())

    def test_official_docs_floor_rejects_a_low_score(self) -> None:
        """Research read from its primary official source cannot score below 8."""
        low_arguments = list(RESEARCH_ARGUMENTS)
        low_arguments[low_arguments.index("8")] = "6"
        result = self.run_cli(*low_arguments, stdin_text="Findings.\n")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("at least 8", result.errors)


class ResearchReadTests(ResearchTestCase):
    """Reading research computes due status at read time."""

    def test_read_prints_the_topic_and_its_report(self) -> None:
        """A fresh topic prints its answer, sources and report with no warning."""
        self.create_topic()
        result = self.run_cli("research-read", "pnpm workspaces")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("Through the workspace protocol.", result.output)
        self.assertIn("Workspaces use `workspace:` ranges.", result.output)
        self.assertIn("source: primary-official https://pnpm.io/workspaces", result.output)
        self.assertNotIn("DUE FOR RE-VERIFICATION", result.output)

    def test_due_line_appears_only_past_the_window(self) -> None:
        """Exactly 30 days is not due; 31 days is."""
        self.create_topic()
        self.set_today(FIXED_TODAY + datetime.timedelta(days=30))
        on_boundary = self.run_cli("research-read", "pnpm-workspaces")
        self.assertNotIn("DUE FOR RE-VERIFICATION", on_boundary.output)
        self.set_today(FIXED_TODAY + datetime.timedelta(days=31))
        past_boundary = self.run_cli("research-read", "pnpm-workspaces")
        self.assertIn("DUE FOR RE-VERIFICATION: last verified 31 days ago", past_boundary.output)


class ResearchTopicTests(ResearchTestCase):
    """A research topic is opened, saved and verified as one node."""

    def test_open_research_topic_reads_its_node(self) -> None:
        """Opening a topic by name gives its folder and its one node."""
        self.create_topic()
        topic = hippo.open_research_topic(self.vault, "pnpm-workspaces")
        self.assertEqual(topic.folder, self.vault / TOPIC_FOLDER)
        self.assertEqual(topic.node.relative_path, TOPIC_PATH)

    def test_reverify_window_comes_from_the_flag_then_the_topic_then_the_config(self) -> None:
        """A given window wins, then the topic's own, then the configured default."""
        config: hippo.Meta = {"reverify_after_days": 30}
        topic_meta: hippo.Meta = {"reverify_after_days": 90}
        self.assertEqual(hippo.reverify_window_days(config, None, None), 30)
        self.assertEqual(hippo.reverify_window_days(config, topic_meta, None), 90)
        self.assertEqual(hippo.reverify_window_days(config, topic_meta, 7), 7)
        self.assertEqual(hippo.reverify_window_days({}, {"reverify_after_days": "soon"}, None), 30)

class ResearchVerifyTests(ResearchTestCase):
    """Re-verification does the bookkeeping the same way every time."""

    def setUp(self) -> None:
        """Create a topic and move the clock past its window."""
        super().setUp()
        self.create_topic()
        self.later = FIXED_TODAY + datetime.timedelta(days=40)
        self.set_today(self.later)

    def test_unchanged_bumps_last_verified_and_replaces_the_author(self) -> None:
        """An unchanged outcome resets the window and leaves the report as it was."""
        result = self.run_cli(
            "research-verify", "pnpm-workspaces", "--outcome", "unchanged", "--model", "claude-fable-5-2"
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.topic_file_names(), ["pnpm-workspaces.md"])
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertEqual(topic_meta["last_verified"], self.later.isoformat())
        self.assertEqual(topic_meta["author_model"], "claude-fable-5-2")
        self.assertIn("Workspaces use `workspace:` ranges.", self.topic_text())
        read_result = self.run_cli("research-read", "pnpm-workspaces")
        self.assertNotIn("DUE FOR RE-VERIFICATION", read_result.output)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def test_unchanged_can_rescore_on_new_evidence(self) -> None:
        """Evidence given while re-verifying is recorded and supports the new score."""
        result = self.run_cli(
            "research-verify", "pnpm-workspaces",
            "--outcome", "unchanged",
            "--model", TEST_MODEL,
            "--confidence", "9",
            "--reason", "ran the documented example myself",
            "--verified", "ran pnpm install in a workspace",
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertEqual(topic_meta["confidence"], 9)
        self.assertEqual(topic_meta["verified"], ["ran pnpm install in a workspace"])

    def test_failed_can_lower_a_score_that_had_the_official_floor(self) -> None:
        """A source that could not be read this run no longer holds the score at 8."""
        result = self.run_cli(
            "research-verify", "pnpm-workspaces",
            "--outcome", "failed",
            "--model", TEST_MODEL,
            "--note", "pnpm.io returns 404",
            "--confidence", "5",
            "--reason", "official source is gone",
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertEqual(topic_meta["confidence"], 5)
        self.assertNotIn("primary_floor", topic_meta)

    def test_changed_replaces_the_report_in_the_one_node(self) -> None:
        """A changed outcome rewrites the topic's body; the change is named in the commit."""
        result = self.run_cli(
            "research-verify", "pnpm-workspaces",
            "--outcome", "changed",
            "--model", TEST_MODEL,
            "--answer", "Through the workspace protocol and catalogs.",
            "--change", "catalogs added in pnpm 9.5",
            "--method", "re-read the official docs",
            "--confidence", "8",
            "--reason", "official pnpm docs, read directly",
            "--source", "primary-official|https://pnpm.io/catalogs|2027-01-17",
            stdin_text="Catalogs now share versions.\n",
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.topic_file_names(), ["pnpm-workspaces.md"])
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertEqual(topic_meta["last_verified"], self.later.isoformat())
        self.assertEqual(topic_meta["created"], "2026-12-08")
        topic_text = self.topic_text()
        self.assertNotIn("catalogs added in pnpm 9.5", topic_text)
        self.assertNotIn("Workspaces use `workspace:` ranges.", topic_text)
        self.assertIn("Through the workspace protocol and catalogs.", topic_text)
        self.assertIn("Catalogs now share versions.", topic_text)
        commit_subject = self.git(self.vault, "log", "-1", "--format=%s")
        self.assertIn("catalogs added in pnpm 9.5", commit_subject)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")
        lint_result = self.run_cli("lint")
        self.assertEqual(lint_result.exit_code, 0, lint_result.output)

    def test_secret_in_a_verification_node_is_refused(self) -> None:
        """Re-verification text is scanned like any other write."""
        topic_before = (self.vault / TOPIC_PATH).read_text(encoding="utf-8")
        secret_note = "used token ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
        result = self.run_cli(
            "research-verify", "pnpm-workspaces",
            "--outcome", "failed",
            "--model", TEST_MODEL,
            "--note", secret_note,
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("secret", result.errors)
        self.assertEqual((self.vault / TOPIC_PATH).read_text(encoding="utf-8"), topic_before)

    def test_secret_in_a_change_line_is_refused(self) -> None:
        """The line describing a change is scanned before anything is written."""
        secret_change = "rotated key AKIA" + "ABCDEFGHIJKLMNOP"
        result = self.run_cli(
            "research-verify", "pnpm-workspaces",
            "--outcome", "changed",
            "--model", TEST_MODEL,
            "--answer", "Through the workspace protocol and catalogs.",
            "--change", secret_change,
            "--method", "re-read the official docs",
            "--confidence", "8",
            "--reason", "official pnpm docs, read directly",
            "--source", "primary-official|https://pnpm.io/catalogs|2027-01-17",
            stdin_text="Catalogs now share versions.\n",
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("secret", result.errors)
        self.assertEqual(self.topic_file_names(), ["pnpm-workspaces.md"])
        self.assertNotIn("Catalogs now share versions.", self.topic_text())

    def test_secret_opening_a_change_line_is_refused_beside_related_links(self) -> None:
        """A token at the very start of the change line is caught, whatever the topic links to."""
        related_arguments = list(RESEARCH_ARGUMENTS)
        related_arguments.extend(["--related", "pnpm: the tool itself"])
        self.run_cli(*related_arguments, stdin_text="Linked findings.\n")
        head_before = self.git(self.vault, "rev-parse", "HEAD")
        result = self.run_cli(
            "research-verify", "pnpm-workspaces",
            "--outcome", "changed",
            "--model", TEST_MODEL,
            "--answer", "Through the workspace protocol and catalogs.",
            "--change", "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8",
            "--method", "re-read the official docs",
            "--confidence", "8",
            "--reason", "official pnpm docs, read directly",
            "--source", "primary-official|https://pnpm.io/catalogs|2027-01-17",
            stdin_text="Catalogs now share versions.\n",
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("secret", result.errors)
        self.assertEqual(self.git(self.vault, "rev-parse", "HEAD"), head_before)

    def test_repeated_verification_on_one_day_gives_no_warning(self) -> None:
        """Recording the same outcome twice changes nothing, so there is nothing to commit or warn about."""
        verify_arguments = ["research-verify", "pnpm-workspaces", "--outcome", "unchanged", "--model", TEST_MODEL]
        self.run_cli(*verify_arguments)
        head_before = self.git(self.vault, "rev-parse", "HEAD")
        result = self.run_cli(*verify_arguments)
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(result.errors, "")
        self.assertEqual(self.git(self.vault, "rev-parse", "HEAD"), head_before)

    def test_failed_leaves_the_research_due_and_records_the_attempt(self) -> None:
        """A failed attempt does not reset the window and warns the reader."""
        result = self.run_cli(
            "research-verify", "pnpm-workspaces",
            "--outcome", "failed",
            "--model", TEST_MODEL,
            "--note", "offline, could not fetch pnpm.io",
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("WARNING", result.output)
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertEqual(topic_meta["last_verified"], "2026-12-08")
        commit_subject = self.git(self.vault, "log", "-1", "--format=%s")
        self.assertIn("offline", commit_subject)
        read_result = self.run_cli("research-read", "pnpm-workspaces")
        self.assertIn("DUE FOR RE-VERIFICATION", read_result.output)


class ResearchMigrationTests(ResearchTestCase):
    """A topic left in the old layout, an index beside a dated report, is merged into one node."""

    def write_two_file_topic(self, slug: str = "pnpm-workspaces", report_text: str = "Workspaces use `workspace:` ranges.") -> None:
        """Write a topic as an older Hippo saved it, an index beside a dated report, and commit it.

        Args:
            slug: The topic's folder name, also its title.
            report_text: The findings the dated report holds.
        """
        research_meta: dict[str, hippo.JsonValue] = {
            "title": slug,
            "type": "research",
            "basis": "researched",
            "confidence": 3,
            "confidence_reason": "recalled without checking sources",
            "topic": slug,
            "question": "How do pnpm workspaces link packages?",
            "last_verified": "2026-12-01",
            "reverify_after_days": 30,
            "sources": [],
            "method": "read docs",
        }
        index_meta = dict(research_meta)
        index_meta["answer"] = "Through the workspace protocol."
        index_meta["current_report"] = "2026-12-01-" + slug
        topic_folder = "hippo/research/" + slug
        self.write_node(
            topic_folder + "/" + slug + ".md",
            index_meta,
            "**Question:** How do pnpm workspaces link packages?\n\n"
            "**Short answer:** Through the workspace protocol.\n\n"
            "## Report\n- [[2026-12-01-" + slug + "]]: current report\n\n"
            "## Related\n- [[" + slug + "-user]]: who relies on it\n",
        )
        report_meta = dict(research_meta)
        report_meta["title"] = slug + ": report of 2026-12-01"
        report_meta["subagent_models"] = [TEST_MODEL]
        self.write_node(
            topic_folder + "/2026-12-01-" + slug + ".md",
            report_meta,
            "# Findings\n\n" + report_text + "\n\n## Related\n- [[" + slug + "]]: topic index\n",
        )
        self.write_node(
            "hippo/nodes/" + slug + "-user.md",
            {"title": slug + " user"},
            "Use it.\n\n## Related\n- [[" + slug + "]]: research\n",
        )
        self.git(self.vault, "add", "-A")
        self.git(self.vault, "commit", "-q", "-m", "old layout")

    def test_lint_names_a_topic_in_the_old_layout(self) -> None:
        """A dated report beside the topic node is an error that points at the migration."""
        self.write_two_file_topic()
        result = self.run_cli("lint")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("2026-12-01-pnpm-workspaces.md", result.output)
        self.assertIn("hippo research-migrate", result.output)

    def test_migrate_merges_the_report_into_the_topic_node(self) -> None:
        """The report's text joins the topic node, the dated file goes, and lint passes."""
        self.write_two_file_topic()
        result = self.run_cli("research-migrate")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.topic_file_names(), ["pnpm-workspaces.md"])
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertNotIn("current_report", topic_meta)
        self.assertEqual(topic_meta["title"], "pnpm-workspaces")
        self.assertEqual(topic_meta["subagent_models"], [TEST_MODEL])
        self.assertEqual(topic_meta["last_verified"], "2026-12-01")
        topic_text = self.topic_text()
        self.assertIn("**Short answer:** Through the workspace protocol.", topic_text)
        self.assertIn("Workspaces use `workspace:` ranges.", topic_text)
        self.assertIn("- [[pnpm-workspaces-user]]: who relies on it", topic_text)
        self.assertNotIn("2026-12-01-pnpm-workspaces", topic_text)
        self.assertNotIn("[[pnpm-workspaces]]", topic_text)
        self.assertNotIn("## Report", topic_text)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")
        lint_result = self.run_cli("lint")
        self.assertEqual(lint_result.exit_code, 0, lint_result.output)

    def test_lint_says_to_move_or_delete_a_file_the_topic_does_not_name(self) -> None:
        """A stray file research-migrate cannot merge is named with what to do instead."""
        self.create_topic()
        self.write_node(TOPIC_FOLDER + "/notes.md", {"title": "Loose notes"}, "Scratch.\n")
        result = self.run_cli("lint")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("notes.md", result.output)
        self.assertIn("move or delete it", result.output)
        self.assertNotIn("research-migrate", result.output)

    def test_migrate_writes_nothing_when_any_topic_would_fail(self) -> None:
        """A secret in one topic stops the run before any topic is rewritten."""
        self.write_two_file_topic("aaa-first")
        secret_text = "token ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
        self.write_two_file_topic("zzz-second", secret_text)
        head_before = self.git(self.vault, "rev-parse", "HEAD")
        result = self.run_cli("research-migrate")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("secret", result.errors)
        self.assertTrue((self.vault / "hippo/research/aaa-first/2026-12-01-aaa-first.md").exists())
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")
        self.assertEqual(self.git(self.vault, "rev-parse", "HEAD"), head_before)

    def test_new_report_on_a_topic_in_the_old_layout_is_refused(self) -> None:
        """Saving over a two-file topic would strand its dated report, so it asks for the migration first."""
        self.write_two_file_topic()
        topic_before = self.topic_text()
        slug_arguments = list(RESEARCH_ARGUMENTS)
        slug_arguments[slug_arguments.index("pnpm workspaces")] = "pnpm-workspaces"
        result = self.run_cli(*slug_arguments, stdin_text="A second look.\n")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("hippo research-migrate", result.errors)
        self.assertEqual(self.topic_text(), topic_before)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def test_new_report_on_a_topic_whose_dated_report_is_gone_is_saved(self) -> None:
        """A topic naming a dated report that no longer exists has nothing to migrate, so saving drops the name."""
        self.write_two_file_topic()
        dated_report_path = self.vault / TOPIC_FOLDER / "2026-12-01-pnpm-workspaces.md"
        dated_report_path.unlink()
        self.git(self.vault, "commit", "-qam", "remove the dated report by hand")
        slug_arguments = list(RESEARCH_ARGUMENTS)
        slug_arguments[slug_arguments.index("pnpm workspaces")] = "pnpm-workspaces"
        result = self.run_cli(*slug_arguments, stdin_text="A second look.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        topic_meta = self.read_meta(TOPIC_PATH)
        self.assertNotIn("current_report", topic_meta)
        self.assertIn("A second look.", self.topic_text())

    def test_migrate_with_nothing_to_merge_changes_nothing(self) -> None:
        """A vault already in the one-node layout gets no commit."""
        self.create_topic()
        head_before = self.git(self.vault, "rev-parse", "HEAD")
        result = self.run_cli("research-migrate")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("nothing to merge", result.output)
        self.assertEqual(self.git(self.vault, "rev-parse", "HEAD"), head_before)


class ResearchNoticeTests(ResearchTestCase):
    """Saved research leaves a notice in the inbox, so ingest files it under hubs and links it."""

    def notice_text(self) -> str:
        """Read the test topic's notice.

        Returns:
            The notice's full text.
        """
        return (self.vault / NOTICE_PATH).read_text(encoding="utf-8")

    def verify_changed(self) -> None:
        """Re-verify the test topic 40 days on, with a changed report."""
        self.set_today(FIXED_TODAY + datetime.timedelta(days=40))
        result = self.run_cli(
            "research-verify", "pnpm-workspaces",
            "--outcome", "changed",
            "--model", TEST_MODEL,
            "--answer", "Through the workspace protocol and catalogs.",
            "--change", "catalogs added in pnpm 9.5",
            "--method", "re-read the official docs",
            "--confidence", "8",
            "--reason", "official pnpm docs, read directly",
            "--source", "primary-official|https://pnpm.io/catalogs|2027-01-17",
            stdin_text="Catalogs now share versions.\n",
        )
        self.assertEqual(result.exit_code, 0, result.errors)

    def test_new_report_leaves_a_notice_in_the_same_commit(self) -> None:
        """The notice names the topic and is committed with the report."""
        self.create_topic()
        notice_meta = self.read_meta(NOTICE_PATH)
        self.assertEqual(notice_meta["type"], "research-notice")
        self.assertEqual(notice_meta["research"], "pnpm-workspaces")
        self.assertEqual(notice_meta["title"], "pnpm workspaces")
        self.assertIn("[[pnpm-workspaces]]", self.notice_text())
        self.assertIn("- 2026-12-08: report saved", self.notice_text())
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")
        committed_files = self.git(self.vault, "show", "--name-only", "--format=", "HEAD")
        self.assertIn(NOTICE_PATH, committed_files)
        self.assertIn(TOPIC_PATH, committed_files)

    def test_a_second_report_updates_the_one_notice(self) -> None:
        """Saving the topic again adds a line to its notice rather than a second notice."""
        self.create_topic()
        self.set_today(FIXED_TODAY + datetime.timedelta(days=3))
        result = self.run_cli(*RESEARCH_ARGUMENTS, stdin_text="Workspaces also share catalogs.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        notice_files = sorted((self.vault / "inbox" / "research").iterdir())
        self.assertEqual(len(notice_files), 1)
        notice_meta = self.read_meta(NOTICE_PATH)
        self.assertEqual(notice_meta["created"], "2026-12-08")
        self.assertEqual(notice_meta["updated"], "2026-12-11")
        self.assertIn("- 2026-12-08: report saved", self.notice_text())
        self.assertIn("- 2026-12-11: report saved", self.notice_text())

    def test_a_scaffold_leaves_no_notice(self) -> None:
        """A scaffold has no findings to file yet."""
        result = self.run_cli(
            "research-new", "--topic", "pnpm workspaces", "--question", "How do they link?", "--model", TEST_MODEL
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertFalse((self.vault / NOTICE_PATH).exists())

    def test_a_changed_reverification_leaves_a_notice_naming_the_change(self) -> None:
        """Nodes may rest on the old conclusion, so ingest is told what changed."""
        self.create_topic()
        (self.vault / NOTICE_PATH).unlink()
        self.git(self.vault, "commit", "-q", "-am", "chore(ingest): consolidate 1 captures")
        self.verify_changed()
        self.assertIn("- 2027-01-17: re-verified, changed: catalogs added in pnpm 9.5", self.notice_text())
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def test_an_unchanged_reverification_leaves_no_notice(self) -> None:
        """Nothing new to file when the report still holds."""
        self.create_topic()
        (self.vault / NOTICE_PATH).unlink()
        self.git(self.vault, "commit", "-q", "-am", "chore(ingest): consolidate 1 captures")
        self.set_today(FIXED_TODAY + datetime.timedelta(days=40))
        result = self.run_cli(
            "research-verify", "pnpm-workspaces", "--outcome", "unchanged", "--model", TEST_MODEL, "--primary-floor"
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertFalse((self.vault / NOTICE_PATH).exists())

    def test_status_lists_notices_and_counts_them_in_the_inbox(self) -> None:
        """A notice is an inbox item, so it counts toward the ingest reminder."""
        self.create_topic()
        result = self.run_cli("status")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("Inbox: 1 items", result.output)
        self.assertIn("Research waiting for ingest:\n  " + TOPIC_PATH + "\n", result.output)

    def test_pending_lists_research_after_captures(self) -> None:
        """Research waiting for ingest follows the captures, with its title, dated event and topic path."""
        self.create_topic()
        result = self.run_cli("pending")
        self.assertEqual(result.exit_code, 0, result.errors)
        expected_research = (
            "1 research topic waiting for ingest\n"
            "\n"
            "  1. pnpm workspaces\n"
            f"     {FIXED_TODAY.isoformat()}: report saved\n"
            f"     {TOPIC_PATH}\n"
        )
        self.assertTrue(result.output.startswith("0 pending captures\n"), result.output)
        self.assertTrue(result.output.endswith(expected_research), result.output)

    def test_pending_terms_filter_research_by_topic(self) -> None:
        """Terms match the topic, never the standard wording every notice shares."""
        self.create_topic()
        standard_wording_result = self.run_cli("pending", "ingest")
        self.assertIn("0 research topics waiting for ingest", standard_wording_result.output)
        self.assertNotIn(TOPIC_PATH, standard_wording_result.output)
        topic_result = self.run_cli("pending", "PNPM")
        self.assertIn("1 research topic waiting for ingest", topic_result.output)
        self.assertIn(TOPIC_PATH, topic_result.output)

    def test_pending_counts_add_up_to_the_status_inbox_total(self) -> None:
        """Captures plus research in pending equal the inbox items status reports."""
        self.create_topic()
        capture_arguments = with_argument(CAPTURE_ARGUMENTS, "--title", "Package manager for JS projects")
        capture_result = self.run_cli(*capture_arguments, "--body", "Use pnpm.")
        self.assertEqual(capture_result.exit_code, 0, capture_result.errors)
        pending_result = self.run_cli("pending")
        self.assertIn("1 pending capture\n", pending_result.output)
        self.assertIn("1 research topic waiting for ingest\n", pending_result.output)
        status_result = self.run_cli("status")
        self.assertIn("Inbox: 2 items", status_result.output)

    def test_same_as_cannot_name_research_that_pending_lists(self) -> None:
        """Research shows in pending, but --same-as still refuses it and writes nothing."""
        self.create_topic()
        for research_name in (NOTICE_PATH, "pnpm-workspaces.md"):
            capture_arguments = with_argument(CAPTURE_ARGUMENTS, "--title", "pnpm workspaces")
            result = self.run_cli(*capture_arguments, "--body", "Use pnpm workspaces.", "--same-as", research_name)
            self.assertNotEqual(result.exit_code, 0, result.output)
            self.assertIn("no pending capture has that name", result.errors)
        self.assertEqual(self.read_meta(NOTICE_PATH)["type"], "research-notice")
        pending_result = self.run_cli("pending")
        self.assertIn("0 pending captures", pending_result.output)

    def test_notices_are_not_captures(self) -> None:
        """A notice is never counted as a capture, and a capture titled like a topic never folds into its notice."""
        self.create_topic()
        pending_result = self.run_cli("pending")
        self.assertIn("0 pending captures", pending_result.output)
        capture_arguments = with_argument(CAPTURE_ARGUMENTS, "--title", "pnpm workspaces")
        capture_result = self.run_cli(*capture_arguments, "--body", "Use pnpm workspaces.")
        self.assertEqual(capture_result.exit_code, 0, capture_result.errors)
        self.assertIn("Captured: inbox/2", capture_result.output)
        self.assertEqual(self.read_meta(NOTICE_PATH)["type"], "research-notice")

    def test_lint_and_confidence_accept_a_notice(self) -> None:
        """A notice is not a capture, so it needs no capture frontmatter."""
        self.create_topic()
        lint_result = self.run_cli("lint")
        self.assertEqual(lint_result.exit_code, 0, lint_result.output)
        self.assertNotIn("inbox/research", lint_result.output)
        confidence_result = self.run_cli("confidence", "--all")
        self.assertEqual(confidence_result.exit_code, 0, confidence_result.output)

    def test_lint_flags_a_notice_whose_topic_is_gone(self) -> None:
        """A notice for a topic that no longer exists has nothing for ingest to file."""
        self.create_topic()
        self.git(self.vault, "rm", "-q", "-r", TOPIC_FOLDER)
        lint_result = self.run_cli("lint")
        self.assertNotEqual(lint_result.exit_code, 0)
        self.assertIn(NOTICE_PATH + ": names no research topic [[pnpm-workspaces]]", lint_result.output)


class PrecompactTests(VaultTestCase):
    """The pre-compaction block asks the summary to keep what was not captured."""

    def test_block_asks_the_summary_to_list_uncaptured_items(self) -> None:
        """The instructions name the section to keep and the capture command."""
        result = self.run_cli("precompact", stdin_text='{"trigger": "auto", "custom_instructions": null}')
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("Hippo: not yet captured", result.output)
        self.assertIn("hippo capture", result.output)
        self.assertLessEqual(len(result.output.splitlines()), 8)

    def test_block_writes_nothing_to_the_vault(self) -> None:
        """The hook only shapes the summary; it saves no file."""
        head_before = self.git(self.vault, "rev-parse", "HEAD")
        self.run_cli("precompact", stdin_text="{}")
        self.assertEqual(self.git(self.vault, "rev-parse", "HEAD"), head_before)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")
        self.assertEqual(self.inbox_files(), [])

    def test_missing_vault_prints_nothing(self) -> None:
        """Without a vault there is nothing to capture into, so nothing is asked."""
        missing_vault = self.workspace / "no-vault-here"
        with mock.patch.dict(os.environ, {"HIPPO_HOME": str(missing_vault)}):
            result = self.run_cli("precompact", stdin_text="{}")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.output, "")


class VaultLocationTests(VaultTestCase):
    """The CLI uses the vault it is installed in, unless HIPPO_HOME names another."""

    def test_without_hippo_home_the_vault_is_the_folder_holding_the_cli(self) -> None:
        """A vault cloned to any folder needs no setting."""
        os.environ.pop("HIPPO_HOME")
        self.assertEqual(hippo.vault_home(), REPOSITORY_ROOT)

    def test_hippo_home_names_another_vault(self) -> None:
        """HIPPO_HOME overrides the folder the CLI is in."""
        self.assertEqual(hippo.vault_home(), self.vault)


class ContextTests(VaultTestCase):
    """The session-start block shows the matched project and inbox reminders."""

    def setUp(self) -> None:
        """Create a project hub and a matching repository."""
        super().setUp()
        self.write_node(
            "hippo/hubs/sample-app.md",
            {"title": "Sample App", "type": "hub", "repo": ["github.com/someone/sample-app", "sample-dir"]},
            "Intent: track books.\n",
        )
        self.project = self.workspace / "elsewhere"
        self.project.mkdir()
        self.git(self.project, "init", "-q")
        self.git(self.project, "remote", "add", "origin", "https://github.com/Someone/sample-app.git")
        self.core_index = self.vault / "hippo" / "core" / "index.md"
        self.core_index.write_text("# Hippo\n\n@coding-standards.md\n", encoding="utf-8")
        self.standards = self.vault / "hippo" / "core" / "coding-standards.md"
        self.standards.write_text("# Coding standards\n", encoding="utf-8")
        self.claude_home.mkdir(parents=True, exist_ok=True)
        self.claude_md = self.claude_home / "CLAUDE.md"
        self.claude_md.write_text(f"# Mine\n\n## Hippo\n\n@{self.core_index.as_posix()}\n", encoding="utf-8")

    def hook_input(self, source: str, working_directory: Path) -> str:
        """Build the JSON a SessionStart hook receives.

        Args:
            source: Why the session started.
            working_directory: The session's working directory.

        Returns:
            The hook input as JSON text.
        """
        return json.dumps({"source": source, "cwd": str(working_directory), "model": "claude-fable-5-2"})

    def test_working_imports_print_no_warning(self) -> None:
        """When CLAUDE.md reaches the core rules and the standards, the block says nothing about imports."""
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertNotIn("not loading", result.output)

    def test_stale_core_import_is_reported(self) -> None:
        """An import left pointing at a moved core folder is named, with the fix."""
        old_index = self.vault / "core" / "index.md"
        self.claude_md.write_text(f"@{old_index.as_posix()}\n", encoding="utf-8")
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Hippo core rules and coding standards are not loading", result.output)
        self.assertIn(old_index.resolve().as_posix(), result.output)
        self.assertIn("bootstrap.py", result.output)

    def test_core_index_without_the_standards_import_is_reported(self) -> None:
        """A core index that does not import the standards is reported, with that fix rather than bootstrap."""
        self.core_index.write_text("# Hippo\n", encoding="utf-8")
        result = self.run_cli("context", stdin_text=self.hook_input("resume", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Hippo coding standards are not loading", result.output)
        self.assertIn("imports `@coding-standards.md`", result.output)
        self.assertNotIn("bootstrap.py", result.output)

    def test_unreadable_standards_are_reported(self) -> None:
        """Standards the core index imports but that are not UTF-8 are named."""
        self.standards.write_bytes(b"\xff\xfe not text")
        result = self.run_cli("context", stdin_text=self.hook_input("resume", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Hippo coding standards are not loading", result.output)
        self.assertIn(self.standards.resolve().as_posix(), result.output)

    def write_every_core_file(self) -> None:
        """Give the vault each core file that sessions load, and an index importing them all."""
        import_lines = ["# Hippo"]
        for file_name, _description in hippo.IMPORTED_CORE_FILES:
            (self.vault / "hippo" / "core" / file_name).write_text("# Mine\n", encoding="utf-8")
            import_lines.append(f"@{file_name}")
        self.core_index.write_text("\n".join(import_lines) + "\n", encoding="utf-8")

    def test_each_imported_core_file_is_checked(self) -> None:
        """Dropping any one import is reported, naming that file and no other."""
        self.write_every_core_file()
        result = self.run_cli("context", stdin_text=self.hook_input("resume", self.project))
        self.assertNotIn("not loading", result.output)
        full_index = self.core_index.read_text(encoding="utf-8")
        for file_name, description in hippo.IMPORTED_CORE_FILES:
            with self.subTest(file_name):
                index_without_import = full_index.replace(f"@{file_name}\n", "")
                self.core_index.write_text(index_without_import, encoding="utf-8")
                result = self.run_cli("context", stdin_text=self.hook_input("resume", self.project))
                self.assertIn(f"Hippo {description} are not loading", result.output)
                self.assertIn(f"imports `@{file_name}`, that", result.output)

    def test_missing_core_file_is_reported(self) -> None:
        """A core file the index imports but the vault has lost is named."""
        self.write_every_core_file()
        style_file = self.vault / "hippo" / "core" / "style.md"
        style_file.unlink()
        result = self.run_cli("context", stdin_text=self.hook_input("resume", self.project))
        self.assertIn("Hippo writing style rules are not loading", result.output)
        self.assertIn(style_file.resolve().as_posix(), result.output)

    def test_several_unloaded_core_files_are_listed_together(self) -> None:
        """An index that imports nothing gives one warning naming every file."""
        self.write_every_core_file()
        self.core_index.write_text("# Hippo\n", encoding="utf-8")
        result = self.run_cli("context", stdin_text=self.hook_input("resume", self.project))
        expected_text = "Hippo personal rules, personal details, writing style rules and coding standards are not loading"
        self.assertIn(expected_text, result.output)

    def test_missing_claude_md_is_reported(self) -> None:
        """With no CLAUDE.md at all, nothing loads the core rules, and the block says so."""
        self.claude_md.unlink()
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Hippo core rules and coding standards are not loading", result.output)
        self.assertIn(self.claude_md.resolve().as_posix(), result.output)

    def test_warning_is_one_line_naming_only_the_relevant_imports(self) -> None:
        """Both parts missing make one line, and an unrelated missing import is left out."""
        self.claude_md.write_text("@/elsewhere/unrelated-nodes.md\n@/old/hippo/core/index.md\n", encoding="utf-8")
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        warning_lines = []
        for output_line in result.output.splitlines():
            if "not loading" in output_line:
                warning_lines.append(output_line)
        self.assertEqual(len(warning_lines), 1, result.output)
        self.assertIn("core rules and coding standards are not loading", warning_lines[0])
        self.assertIn("/old/hippo/core/index.md", warning_lines[0])
        self.assertIn("bootstrap.py", warning_lines[0])
        self.assertNotIn("unrelated-nodes", result.output)

    def write_import_chain(self, link_count: int) -> None:
        """Make CLAUDE.md reach the core index only through a chain of imported files.

        Args:
            link_count: How many files sit between CLAUDE.md and the core index,
                so the core index is that many hops plus one from CLAUDE.md.
        """
        chain_paths = []
        for link_number in range(link_count):
            chain_paths.append(self.claude_home / f"link-{link_number}.md")
        for link_number in range(link_count - 1):
            chain_paths[link_number].write_text(f"@{chain_paths[link_number + 1].as_posix()}\n", encoding="utf-8")
        chain_paths[-1].write_text(f"@{self.core_index.as_posix()}\n", encoding="utf-8")
        self.claude_md.write_text(f"@{chain_paths[0].as_posix()}\n", encoding="utf-8")

    def test_standards_five_hops_deep_still_load(self) -> None:
        """Claude Code follows imports five hops from CLAUDE.md, so standards at hop five load."""
        self.write_import_chain(3)
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertNotIn("not loading", result.output)

    def test_standards_six_hops_deep_do_not_load(self) -> None:
        """With the core index at hop five, the standards it imports are past Claude Code's limit."""
        self.write_import_chain(4)
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Hippo coding standards are not loading", result.output)
        self.assertIn("imports the core index within 4 hops", result.output)

    def test_core_index_six_hops_deep_does_not_load(self) -> None:
        """A core index six hops from CLAUDE.md is past Claude Code's limit, so it is reported."""
        self.write_import_chain(5)
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Hippo core rules and coding standards are not loading", result.output)

    def test_undecodable_claude_md_keeps_the_rest_of_the_block(self) -> None:
        """A CLAUDE.md that is not UTF-8 is reported, and the inbox reminder still prints."""
        self.claude_md.write_bytes(b"\xff\xfe not text")
        for capture_number in range(12):
            self.write_node(f"inbox/2026112{capture_number % 10}T000000Z-aaaaa{capture_number:x}-item.md", {}, "Item.\n")
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Hippo core rules and coding standards are not loading", result.output)
        self.assertIn("Run /hippo-ingest", result.output)

    def test_config_folder_written_with_a_tilde_is_expanded(self) -> None:
        """A CLAUDE_CONFIG_DIR given as `~/...` is read from the home folder, not the working folder."""
        home_folder = self.workspace / "home"
        config_folder = home_folder / "claude-config"
        config_folder.mkdir(parents=True)
        (config_folder / "CLAUDE.md").write_text(self.claude_md.read_text(encoding="utf-8"), encoding="utf-8")
        tilde_environment = {"HOME": str(home_folder), "USERPROFILE": str(home_folder), "CLAUDE_CONFIG_DIR": "~/claude-config"}
        with mock.patch.dict(os.environ, tilde_environment):
            result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertNotIn("not loading", result.output)

    def test_windows_drive_imports_are_recognized(self) -> None:
        """An absolute import with a drive letter, as bootstrap writes on Windows, is read as an import."""
        found_imports = []
        for match in IMPORT_PATTERN.finditer("Rules:\n\n@C:/Users/me/hippo/hippo/core/index.md\n"):
            found_imports.append(match.group(1))
        self.assertEqual(found_imports, ["C:/Users/me/hippo/hippo/core/index.md"])

    def test_tilde_inside_a_path_is_part_of_the_import(self) -> None:
        """A Windows short name such as RUNNER~1 does not cut an import short."""
        import_line = "@C:/Users/RUNNER~1/AppData/hippo/core/index.md\n"
        found_imports = []
        for match in IMPORT_PATTERN.finditer(import_line):
            found_imports.append(match.group(1))
        self.assertEqual(found_imports, ["C:/Users/RUNNER~1/AppData/hippo/core/index.md"])

    def test_input_left_open_does_not_hang(self) -> None:
        """Standard input that never closes, as in an agent's shell, is given up on."""
        read_descriptor, write_descriptor = os.pipe()
        open_input = os.fdopen(read_descriptor, "r", encoding="utf-8")
        # Cleanups run in reverse order: closing the write end ends the reader thread's read before the input is closed.
        self.addCleanup(open_input.close)
        self.addCleanup(os.close, write_descriptor)
        with (
            mock.patch.object(sys, "stdin", open_input),
            mock.patch.object(hippo, "HOOK_INPUT_TIMEOUT_SECONDS", 0.2),
        ):
            hook_input = hippo.read_hook_input()
        self.assertEqual(hook_input, {})

    def test_project_is_matched_by_remote_url(self) -> None:
        """A repository whose remote matches a hub prints that hub."""
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("Sample App", result.output)
        self.assertIn("Intent: track books.", result.output)

    def test_session_start_names_the_cli_command(self) -> None:
        """The block says how to run `hippo`, since no machine has it on PATH."""
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        script_path = Path(hippo.__file__).resolve()
        command_text = hippo.cli_command_text(sys.executable, script_path)
        expected_line = "Hippo CLI, written `hippo` in nodes and skills: " + command_text
        self.assertIn(expected_line, result.output.splitlines())

    def test_session_start_names_the_command_that_ran_it(self) -> None:
        """Run through bootstrap's `hippo` command, the block names that command, which the allow rule permits."""
        with mock.patch.dict(os.environ, {"HIPPO_COMMAND": "hippo"}):
            result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        expected_line = "Hippo CLI, written `hippo` in nodes and skills: hippo"
        self.assertIn(expected_line, result.output.splitlines())

    def test_session_start_names_the_vault_folder(self) -> None:
        """The block says where the vault is, since HIPPO_HOME can move it away from the CLI."""
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        expected_line = "Hippo vault, the folder that paths in `hippo` output are relative to: " + self.vault.as_posix()
        self.assertIn(expected_line, result.output.splitlines())

    def test_resumed_session_does_not_repeat_the_cli_command(self) -> None:
        """A resumed session already has the command in its transcript."""
        result = self.run_cli("context", stdin_text=self.hook_input("resume", self.project))
        self.assertNotIn("Hippo CLI", result.output)

    def test_cli_command_quotes_a_path_with_spaces(self) -> None:
        """A path with a space is quoted so it can be pasted into a shell."""
        command_text = hippo.cli_command_text("/usr/bin/python3", Path("/home/First Last/hippo/bin/hippo.py"))
        self.assertEqual(command_text, '/usr/bin/python3 "/home/First Last/hippo/bin/hippo.py"')

    def test_cli_command_uses_forward_slashes_for_windows_paths(self) -> None:
        """Backslashes would be read as escapes by the Git Bash shell Claude Code uses on Windows."""
        windows_script = PureWindowsPath("C:\\Users\\me\\projects\\hippo\\bin\\hippo.py")
        command_text = hippo.cli_command_text("C:\\Python313\\python.exe", windows_script)
        self.assertEqual(command_text, "C:/Python313/python.exe C:/Users/me/projects/hippo/bin/hippo.py")

    def test_project_is_matched_by_directory_name(self) -> None:
        """A directory whose name matches a hub prints that hub."""
        named_directory = self.workspace / "sample-dir"
        named_directory.mkdir()
        result = self.run_cli("context", stdin_text=self.hook_input("startup", named_directory))
        self.assertIn("Intent: track books.", result.output)

    def test_project_hub_lists_its_children(self) -> None:
        """The block lists the project hub's children by title and path, sub-hubs first and marked."""
        self.write_node(
            "hippo/nodes/naming-rules.md", {"title": "Naming rules", "parent": ["[[sample-app]]"]}, "Use short names.\n"
        )
        self.write_node("hippo/hubs/reports.md", {"title": "Reports", "type": "hub", "parent": ["sample-app"]}, "Topic.\n")
        self.write_node("hippo/nodes/unrelated.md", {"title": "Unrelated node"}, "Elsewhere.\n")
        hook_output = self.run_session_start_hook("startup", self.project)
        context_text = self.hook_context(hook_output)
        expected_list = (
            "Nodes under this hub:\n"
            "- Reports (hub): hippo/hubs/reports.md\n"
            "- Naming rules: hippo/nodes/naming-rules.md\n"
        )
        self.assertIn(expected_list, context_text)
        self.assertNotIn("Unrelated node", context_text)

    def test_project_hub_leaves_superseded_children_out(self) -> None:
        """A superseded child no longer gives a current answer, so session start does not list it."""
        self.write_node(
            "hippo/nodes/old-names.md",
            {"title": "Old names", "parent": ["sample-app"], "status": "superseded"},
            "Retired.\n",
        )
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertNotIn("Old names", result.output)
        self.assertNotIn("Nodes under this hub", result.output)

    def test_project_hub_without_children_lists_none(self) -> None:
        """A project hub with no children prints its body, with no empty list."""
        result = self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertIn("Intent: track books.", result.output)
        self.assertNotIn("Nodes under this hub", result.output)

    def test_topic_hub_named_like_the_directory_does_not_print(self) -> None:
        """Only a hub with repo patterns is a project hub; a topic hub never prints at session start."""
        self.write_node("hippo/hubs/design.md", {"title": "Design", "type": "hub"}, "Topic: visual design.\n")
        design_directory = self.workspace / "design"
        design_directory.mkdir()
        result = self.run_cli("context", stdin_text=self.hook_input("startup", design_directory))
        self.assertNotIn("Topic: visual design.", result.output)

    def test_unknown_project_and_small_inbox_print_only_the_two_header_lines(self) -> None:
        """With no matching hub and a quiet inbox the block is the command and the vault."""
        other_directory = self.workspace / "unrelated"
        other_directory.mkdir()
        result = self.run_cli("context", stdin_text=self.hook_input("startup", other_directory))
        self.assertEqual(result.exit_code, 0)
        printed_lines = result.output.strip().splitlines()
        self.assertEqual(len(printed_lines), 2)
        self.assertIn("Hippo CLI", printed_lines[0])
        self.assertIn("Hippo vault", printed_lines[1])

    def run_session_start_hook(self, source: str, working_directory: Path) -> dict[str, hippo.JsonValue]:
        """Run `hippo context` as the SessionStart hook does and parse its JSON output.

        Args:
            source: Why the session started.
            working_directory: The session's working directory.

        Returns:
            The hook output, parsed from JSON.
        """
        hook_input = json.dumps({
            "hook_event_name": "SessionStart",
            "source": source,
            "cwd": str(working_directory),
            "model": "claude-fable-5-2",
        })
        result = self.run_cli("context", stdin_text=hook_input)
        self.assertEqual(result.exit_code, 0, result.errors)
        parsed_output = json.loads(result.output)
        if not isinstance(parsed_output, dict):
            self.fail(f"hook output is not a JSON object: {result.output}")
        return parsed_output

    def hook_context(self, hook_output: dict[str, hippo.JsonValue]) -> str:
        """Pull the context Claude receives out of a SessionStart hook's output.

        Args:
            hook_output: The parsed hook output.

        Returns:
            The additionalContext text.
        """
        specific_output = hook_output.get("hookSpecificOutput")
        if not isinstance(specific_output, dict):
            self.fail(f"no hookSpecificOutput object: {hook_output}")
        self.assertEqual(specific_output.get("hookEventName"), "SessionStart")
        context_text = specific_output.get("additionalContext")
        if not isinstance(context_text, str):
            self.fail(f"no additionalContext text: {hook_output}")
        return context_text

    def hook_notice(self, hook_output: dict[str, hippo.JsonValue]) -> str:
        """Pull the notice shown to me out of a SessionStart hook's output.

        Args:
            hook_output: The parsed hook output.

        Returns:
            The systemMessage text.
        """
        notice = hook_output.get("systemMessage")
        if not isinstance(notice, str):
            self.fail(f"no systemMessage text: {hook_output}")
        return notice

    def test_session_start_hook_passes_the_block_as_context(self) -> None:
        """Run by the hook, the block reaches Claude as additionalContext."""
        hook_output = self.run_session_start_hook("startup", self.project)
        context_text = self.hook_context(hook_output)
        self.assertIn("Hippo CLI", context_text)
        self.assertIn("Intent: track books.", context_text)

    def test_session_start_hook_shows_a_one_line_notice(self) -> None:
        """Run by the hook, one line tells me Hippo loaded, with the vault and the project hub."""
        hook_output = self.run_session_start_hook("startup", self.project)
        notice = self.hook_notice(hook_output)
        self.assertEqual(len(notice.splitlines()), 1, notice)
        self.assertTrue(notice.startswith("Hippo loaded"), notice)
        self.assertIn(self.vault.as_posix(), notice)
        self.assertIn("project hub Sample App", notice)

    def test_session_start_notice_says_when_no_hub_matches(self) -> None:
        """Outside any known project, the notice says there is no project hub."""
        other_directory = self.workspace / "unrelated"
        other_directory.mkdir()
        hook_output = self.run_session_start_hook("startup", other_directory)
        notice = self.hook_notice(hook_output)
        self.assertIn("no project hub", notice)

    def test_session_start_notice_counts_the_inbox(self) -> None:
        """The notice counts inbox items even below the reminder threshold."""
        self.write_node("inbox/20261208T000000Z-abc123-new.md", {"created": "2026-12-08"}, "New.\n")
        hook_output = self.run_session_start_hook("startup", self.project)
        notice = self.hook_notice(hook_output)
        self.assertIn("1 inbox item", notice)

    def test_session_start_notice_warns_when_core_rules_do_not_load(self) -> None:
        """A broken import is in the notice too, since I can't see the context."""
        self.claude_md.unlink()
        hook_output = self.run_session_start_hook("startup", self.project)
        notice = self.hook_notice(hook_output)
        self.assertIn("not loading", notice)

    def test_resumed_session_still_shows_the_notice(self) -> None:
        """A resumed session shows the notice but doesn't repeat the CLI command in context."""
        hook_output = self.run_session_start_hook("resume", self.project)
        notice = self.hook_notice(hook_output)
        context_text = self.hook_context(hook_output)
        self.assertTrue(notice.startswith("Hippo loaded"), notice)
        self.assertNotIn("Hippo CLI", context_text)

    def test_clear_and_compact_pass_context_without_a_notice(self) -> None:
        """The notice is for launching Claude Code, so /clear and compaction only pass the context."""
        for source in ("clear", "compact"):
            hook_output = self.run_session_start_hook(source, self.project)
            context_text = self.hook_context(hook_output)
            self.assertNotIn("systemMessage", hook_output, source)
            self.assertIn("Hippo CLI", context_text)

    def test_missing_vault_shows_a_not_loaded_notice(self) -> None:
        """With no vault folder, the notice says Hippo did not load and where it looked."""
        missing_vault = self.workspace / "no-such-vault"
        with mock.patch.dict(os.environ, {"HIPPO_HOME": str(missing_vault)}):
            hook_output = self.run_session_start_hook("startup", self.project)
        notice = self.hook_notice(hook_output)
        self.assertTrue(notice.startswith("Hippo not loaded"), notice)
        self.assertIn(missing_vault.as_posix(), notice)

    def test_crash_shows_a_not_loaded_notice(self) -> None:
        """An unexpected error still starts the session, and the notice says Hippo did not load."""
        with mock.patch.object(hippo, "find_project_hub", side_effect=RuntimeError("broken hub")):
            hook_output = self.run_session_start_hook("startup", self.project)
        notice = self.hook_notice(hook_output)
        self.assertTrue(notice.startswith("Hippo not loaded"), notice)
        self.assertIn("broken hub", notice)

    def test_multi_line_error_still_makes_a_one_line_notice(self) -> None:
        """An error message with line breaks is folded onto the one notice line."""
        with mock.patch.object(hippo, "find_project_hub", side_effect=RuntimeError("first line\nsecond line")):
            hook_output = self.run_session_start_hook("startup", self.project)
        notice = self.hook_notice(hook_output)
        self.assertEqual(len(notice.splitlines()), 1, notice)
        self.assertIn("first line second line", notice)

    def test_old_inbox_item_prints_the_reminder(self) -> None:
        """An inbox item past the age threshold produces the status line."""
        self.write_node("inbox/20261125T000000Z-abc123-old.md", {"created": "2026-11-29"}, "Old.\n")
        other_directory = self.workspace / "unrelated"
        other_directory.mkdir()
        result = self.run_cli("context", stdin_text=self.hook_input("startup", other_directory))
        self.assertIn("Hippo: 1 inbox items, oldest 9 days. Run /hippo-ingest.", result.output)

    def test_resume_does_not_reprint_the_project_node(self) -> None:
        """Resuming a session skips the hub, which is already in the transcript."""
        result = self.run_cli("context", stdin_text=self.hook_input("resume", self.project))
        self.assertNotIn("Intent: track books.", result.output)

    def test_model_is_exported_for_later_commands(self) -> None:
        """The session's model ID is written to the environment file."""
        environment_file = self.workspace / "session-env"
        with mock.patch.dict(os.environ, {"CLAUDE_ENV_FILE": str(environment_file)}):
            self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        exported_text = environment_file.read_text(encoding="utf-8")
        self.assertIn("export HIPPO_MODEL='claude-fable-5-2'", exported_text)

    def test_transcript_path_is_exported_for_later_commands(self) -> None:
        """The session's transcript path is written to the environment file."""
        environment_file = self.workspace / "session-env"
        hook_input = json.dumps({
            "source": "startup",
            "cwd": str(self.project),
            "transcript_path": "/home/me/.claude/projects/-home-me/abc-123.jsonl",
        })
        with mock.patch.dict(os.environ, {"CLAUDE_ENV_FILE": str(environment_file)}):
            self.run_cli("context", stdin_text=hook_input)
        exported_text = environment_file.read_text(encoding="utf-8")
        self.assertIn("export HIPPO_TRANSCRIPT='/home/me/.claude/projects/-home-me/abc-123.jsonl'\n", exported_text)
        self.assertNotIn("HIPPO_MODEL", exported_text)

    def test_transcript_path_that_could_break_the_export_is_skipped(self) -> None:
        """A path with a quote or a line break is never written into the sourced file."""
        environment_file = self.workspace / "session-env"
        for unsafe_path in ("/tmp/a'; rm -rf x; '.jsonl", "/a/b.jsonl\n", "/a/b\nrm -rf x"):
            with self.subTest(unsafe_path):
                hook_input = json.dumps({"source": "startup", "cwd": str(self.project), "transcript_path": unsafe_path})
                with mock.patch.dict(os.environ, {"CLAUDE_ENV_FILE": str(environment_file)}):
                    self.run_cli("context", stdin_text=hook_input)
                self.assertFalse(environment_file.exists())

    def test_transcript_path_with_spaces_and_accents_is_exported(self) -> None:
        """A home folder named with a space or an accent still gets its transcript exported."""
        environment_file = self.workspace / "session-env"
        accented_path = "C:\\Users\\José Álvarez\\.claude\\projects\\x\\y.jsonl"
        hook_input = json.dumps({"source": "startup", "cwd": str(self.project), "transcript_path": accented_path})
        with mock.patch.dict(os.environ, {"CLAUDE_ENV_FILE": str(environment_file)}):
            self.run_cli("context", stdin_text=hook_input)
        exported_text = environment_file.read_text(encoding="utf-8")
        self.assertIn("export HIPPO_TRANSCRIPT='" + accented_path + "'\n", exported_text)

    def test_model_with_a_line_break_is_not_exported(self) -> None:
        """A model ID is exported only when the whole of it is safe."""
        environment_file = self.workspace / "session-env"
        hook_input = json.dumps({"source": "startup", "cwd": str(self.project), "model": "claude-x\n"})
        with mock.patch.dict(os.environ, {"CLAUDE_ENV_FILE": str(environment_file)}):
            self.run_cli("context", stdin_text=hook_input)
        self.assertFalse(environment_file.exists())

    def test_tests_never_write_to_a_live_session_environment_file(self) -> None:
        """The test harness hides a surrounding session's environment file."""
        live_environment_file = self.workspace / "live-session-env"
        os.environ["CLAUDE_ENV_FILE"] = str(live_environment_file)
        self.isolate_from_session()
        self.run_cli("context", stdin_text=self.hook_input("startup", self.project))
        self.assertFalse(live_environment_file.exists())

    def test_missing_vault_never_fails(self) -> None:
        """A machine without the vault still starts its session cleanly."""
        missing_vault = self.workspace / "no-such-vault"
        with mock.patch.dict(os.environ, {"HIPPO_HOME": str(missing_vault)}):
            result = self.run_cli("context", stdin_text="not json")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.output.strip(), "")


class ProjectHubMatchTests(VaultTestCase):
    """Matching a repository to its project hub by its remote URL."""

    def setUp(self) -> None:
        """Set up a hub for one repository."""
        super().setUp()
        self.write_project_hub("app", "github.com/acme/app")

    def write_project_hub(self, slug: str, pattern: str) -> None:
        """Write a project hub into the vault.

        Args:
            slug: The hub's file name without its extension.
            pattern: The hub's only `repo` pattern.
        """
        self.write_node(f"hippo/hubs/{slug}.md", {"type": "hub", "repo": [pattern]}, "Intent.\n")

    def matched_hub(self, remote_url: str) -> Optional[str]:
        """Find the hub that loads in a clone of a remote.

        Args:
            remote_url: The clone's origin URL.

        Returns:
            The matching hub's slug, or None when no hub matches.
        """
        clone = Path(tempfile.mkdtemp(dir=self.workspace))
        self.git(clone, "init", "-q")
        self.git(clone, "remote", "add", "origin", remote_url)
        hub = hippo.find_project_hub(self.vault, clone)
        if hub is None:
            return None
        return hub.stem

    def test_hub_does_not_load_in_a_repo_whose_name_starts_the_same(self) -> None:
        """A clone of `app-admin` loads its own hub, never the one for `app`."""
        admin_url = "https://github.com/acme/app-admin.git"
        self.assertIsNone(self.matched_hub(admin_url))
        self.write_project_hub("zz-app-admin", "github.com/acme/app-admin")
        self.assertEqual(self.matched_hub(admin_url), "zz-app-admin")

    def test_ssh_remotes_load_the_hub(self) -> None:
        """A clone over SSH loads the hub whose pattern is written with slashes."""
        self.assertEqual(self.matched_hub("git@github.com:acme/app.git"), "app")
        self.assertEqual(self.matched_hub("ssh://git@github.com/acme/app.git"), "app")

    def test_https_remotes_load_the_hub(self) -> None:
        """A clone over HTTPS loads the hub, however its URL ends and whoever signs in."""
        self.assertEqual(self.matched_hub("https://github.com/acme/app"), "app")
        self.assertEqual(self.matched_hub("https://github.com/Acme/App.git"), "app")
        self.assertEqual(self.matched_hub("https://github.com/acme/app/"), "app")
        self.assertEqual(self.matched_hub("https://git@github.com/acme/app.git"), "app")

    def test_pattern_can_be_a_whole_url(self) -> None:
        """A pattern pasted as the remote's own URL matches clones made either way."""
        self.write_project_hub("ssh-hub", "git@github.com:acme/server.git")
        self.write_project_hub("https-hub", "https://github.com/acme/client.git")
        self.assertEqual(self.matched_hub("https://github.com/acme/server"), "ssh-hub")
        self.assertEqual(self.matched_hub("git@github.com:acme/client.git"), "https-hub")

    def test_pattern_can_be_the_end_of_the_remote(self) -> None:
        """A pattern can leave out the host, but must start at a whole part of the address."""
        self.write_project_hub("short-hub", "acme/site")
        self.assertEqual(self.matched_hub("git@github.com:acme/site.git"), "short-hub")
        self.assertIsNone(self.matched_hub("https://github.com/not-acme/site"))

    def test_blank_pattern_matches_nothing(self) -> None:
        """An empty pattern never loads its hub, even in a repo without a remote."""
        self.write_project_hub("blank-hub", " ")
        self.assertIsNone(self.matched_hub("https://github.com/acme/other"))
        folder_without_remote = self.workspace / "no-remote"
        folder_without_remote.mkdir()
        self.assertIsNone(hippo.find_project_hub(self.vault, folder_without_remote))

    def test_folder_name_with_an_at_sign_matches_only_that_folder(self) -> None:
        """A folder name is compared as written, never cut at `@` as a remote's sign-in name is."""
        self.write_project_hub("versioned-hub", "app@v2")
        named_folder = self.workspace / "app@v2"
        named_folder.mkdir()
        hub = hippo.find_project_hub(self.vault, named_folder)
        self.assertIsNotNone(hub)
        self.assertIsNone(self.matched_hub("https://github.com/acme/v2"))

    def test_at_sign_in_an_ssh_path_is_kept(self) -> None:
        """Only the sign-in name is dropped from an SSH remote, not a path part that holds an `@`."""
        self.write_project_hub("team-hub", "git.example.com/team@x/app")
        self.assertEqual(self.matched_hub("git@git.example.com:team@x/app.git"), "team-hub")

    def test_sign_in_name_holding_an_at_sign_is_dropped_whole(self) -> None:
        """A sign-in name such as `me@work` ends at the last `@` before the host."""
        self.write_project_hub("site-hub", "git.example.com/acme/site")
        self.assertEqual(self.matched_hub("ssh://me@work@git.example.com/acme/site.git"), "site-hub")
        self.assertEqual(self.matched_hub("me@work@git.example.com:acme/site.git"), "site-hub")

    def test_at_sign_in_a_short_pattern_is_kept(self) -> None:
        """A short pattern has no sign-in name, so an `@` in it is part of the owner."""
        self.write_project_hub("team-hub", "team@x/site")
        self.assertEqual(self.matched_hub("https://git.example.com/team@x/site.git"), "team-hub")
        self.assertIsNone(self.matched_hub("https://github.com/x/site"))


class SyncTests(VaultTestCase):
    """Sync pulls with a rebase, pushes, and never resolves a conflict destructively."""

    def setUp(self) -> None:
        """Give the vault a remote and a second clone standing in for another machine."""
        super().setUp()
        self.remote = self.workspace / "remote.git"
        self.git(self.workspace, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.git(self.vault, "remote", "add", "origin", str(self.remote))
        self.git(self.vault, "push", "-q", "-u", "origin", "main")
        self.other_machine = self.workspace / "other"
        self.git(self.workspace, "clone", "-q", str(self.remote), str(self.other_machine))
        self.git(self.other_machine, "config", "user.name", "Other Machine")
        self.git(self.other_machine, "config", "user.email", "other@example.invalid")

    def commit_file(self, repository: Path, relative_path: str, content: str) -> None:
        """Write and commit one file in a repository.

        Args:
            repository: The repository to commit in.
            relative_path: The file to write.
            content: The file's content.
        """
        file_path = repository / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")
        self.git(repository, "add", "-A")
        self.git(repository, "commit", "-q", "-m", "test: change " + relative_path)

    def test_sync_brings_in_remote_work_and_pushes_local_work(self) -> None:
        """Captures from both machines end up on both sides."""
        self.commit_file(self.other_machine, "inbox/from-other.md", "other\n")
        self.git(self.other_machine, "push", "-q")
        self.commit_file(self.vault, "inbox/from-here.md", "here\n")
        result = self.run_cli("sync")
        self.assertEqual(result.exit_code, 0, result.errors + result.output)
        self.assertTrue((self.vault / "inbox" / "from-other.md").exists())
        remote_files = self.git(self.remote, "ls-tree", "-r", "--name-only", "main")
        self.assertIn("inbox/from-here.md", remote_files)

    def test_sync_pushes_when_the_tracked_branch_is_not_on_the_remote_yet(self) -> None:
        """A configured upstream with no remote branch behind it, as with a new empty remote, is pushed to."""
        empty_remote = self.workspace / "empty.git"
        self.git(self.workspace, "init", "-q", "--bare", "-b", "main", str(empty_remote))
        self.git(self.vault, "remote", "set-url", "origin", str(empty_remote))
        self.git(self.vault, "update-ref", "-d", "refs/remotes/origin/main")
        self.commit_file(self.vault, "inbox/first.md", "first\n")
        result = self.run_cli("sync")
        self.assertEqual(result.exit_code, 0, result.errors + result.output)
        remote_files = self.git(empty_remote, "ls-tree", "-r", "--name-only", "main")
        self.assertIn("inbox/first.md", remote_files)

    def test_sync_on_another_branch_pushes_nothing(self) -> None:
        """Only main is shared, so a feature branch stays local and the user is told why."""
        self.git(self.vault, "checkout", "-q", "-b", "chore/ingest")
        self.commit_file(self.vault, "inbox/on-branch.md", "branch\n")
        result = self.run_cli("sync")
        self.assertEqual(result.exit_code, 1, result.errors + result.output)
        self.assertIn("only from main", result.output)
        remote_branches = self.git(self.remote, "branch", "--list")
        self.assertNotIn("chore/ingest", remote_branches)

    def test_capture_without_a_remote_gives_no_push_notice(self) -> None:
        """A vault with no remote has nothing to push to, so a capture off main stays quiet."""
        self.git(self.vault, "remote", "remove", "origin")
        self.git(self.vault, "checkout", "-q", "-b", "chore/ingest")
        result = self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use tabs.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertNotIn("not pushed", result.errors)

    def test_capture_on_another_branch_is_committed_but_not_pushed(self) -> None:
        """A capture off main stays local, and the user is told how to share it."""
        self.git(self.vault, "checkout", "-q", "-b", "chore/ingest")
        result = self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use tabs.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("committed but not pushed", result.errors)
        branch_log = self.git(self.vault, "log", "-1", "--format=%s")
        self.assertIn("capture:", branch_log)
        remote_branches = self.git(self.remote, "branch", "--list")
        self.assertNotIn("chore/ingest", remote_branches)

    def test_uncommitted_edit_that_conflicts_is_reported(self) -> None:
        """An autostash that cannot be reapplied is a conflict, not a success."""
        self.commit_file(self.vault, "hippo/nodes/shared.md", "base\n")
        self.git(self.vault, "push", "-q")
        self.git(self.other_machine, "pull", "-q")
        self.commit_file(self.other_machine, "hippo/nodes/shared.md", "their version\n")
        self.git(self.other_machine, "push", "-q")
        shared_path = self.vault / "hippo" / "nodes" / "shared.md"
        shared_path.write_text("my uncommitted version\n", encoding="utf-8")
        result = self.run_cli("sync")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("conflict", result.output.lower())
        self.assertIn("hippo/nodes/shared.md", result.output)
        self.assertIn("my uncommitted version", shared_path.read_text(encoding="utf-8"))
        self.assertIn("stash", self.git(self.vault, "stash", "list") + result.output.lower())

    def test_conflict_is_reported_and_local_work_is_kept(self) -> None:
        """A conflicting pull stops with a message and leaves the vault as it was."""
        self.commit_file(self.other_machine, "hippo/nodes/shared.md", "their version\n")
        self.git(self.other_machine, "push", "-q")
        self.commit_file(self.vault, "hippo/nodes/shared.md", "my version\n")
        result = self.run_cli("sync")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("conflict", result.output.lower() + result.errors.lower())
        local_text = (self.vault / "hippo" / "nodes" / "shared.md").read_text(encoding="utf-8")
        self.assertEqual(local_text, "my version\n")
        self.assertFalse((self.vault / ".git" / "rebase-merge").exists())
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
