"""Tests for capturing, finding and checking nodes through the CLI."""

from __future__ import annotations

import datetime
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from tests.support import TEST_MODEL, CommandResult, VaultTestCase, hippo

CAPTURE_ARGUMENTS = [
    "capture",
    "--type", "preference",
    "--title", "Use pnpm, not npm, in JS projects",
    "--model", TEST_MODEL,
    "--basis", "stated",
    "--confidence", "9",
    "--reason", "user said it verbatim",
    "--quote", "no, use pnpm",
]


def with_argument(arguments: list[str], flag: str, value: str) -> list[str]:
    """Copy a command line with one flag's value replaced.

    Args:
        arguments: The command-line arguments, including the flag.
        flag: The flag whose value changes, such as "--title".
        value: The new value.

    Returns:
        A new list with the value after the flag replaced.
    """
    changed_arguments = list(arguments)
    value_index = changed_arguments.index(flag) + 1
    changed_arguments[value_index] = value
    return changed_arguments


def subject_arguments() -> list[str]:
    """Build the shared capture arguments with a title that names a subject.

    Returns:
        The command-line arguments for a capture titled by its subject.
    """
    return with_argument(CAPTURE_ARGUMENTS, "--title", "Package manager for JavaScript projects")


class PendingTests(VaultTestCase):
    """`hippo pending` lists the captures waiting in the inbox."""

    def capture(self, title: str, quote: str) -> None:
        """Write one capture into the inbox.

        Args:
            title: The capture's title.
            quote: The words that triggered it.
        """
        titled_arguments = with_argument(CAPTURE_ARGUMENTS, "--title", title)
        capture_arguments = with_argument(titled_arguments, "--quote", quote)
        result = self.run_cli(*capture_arguments, stdin_text=f"{title}.\n")
        self.assertEqual(result.exit_code, 0, result.errors)

    def test_lists_every_pending_capture(self) -> None:
        """Each inbox file is shown with its path and title."""
        self.capture("Use pnpm, not npm, in JS projects", "no, use pnpm")
        self.capture("Write commit subjects in the imperative", "imperative please")
        result = self.run_cli("pending")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("Use pnpm, not npm, in JS projects", result.output)
        self.assertIn("Write commit subjects in the imperative", result.output)
        self.assertIn("inbox/", result.output)
        self.assertIn("2 pending captures", result.output)

    def test_filters_by_terms_in_title_body_or_quotes(self) -> None:
        """With terms, only captures mentioning any of them are shown."""
        self.capture("Use pnpm, not npm, in JS projects", "no, use pnpm")
        self.capture("Write commit subjects in the imperative", "imperative please")
        result = self.run_cli("pending", "NPM")
        self.assertIn("Use pnpm, not npm, in JS projects", result.output)
        self.assertNotIn("imperative", result.output)
        self.assertIn("1 pending capture", result.output)

    def test_shows_each_captures_current_answer(self) -> None:
        """The answer is shown, so a capturing agent can tell a repeat from a reversal."""
        self.capture("Package manager for JS projects", "no, use pnpm")
        result = self.run_cli("pending")
        self.assertIn("     Package manager for JS projects.\n", result.output)

    def test_counts_first_then_numbers_each_capture(self) -> None:
        """The count opens the list, and each path stands on a line of its own."""
        self.capture("Package manager for JS projects", "no, use pnpm")
        result = self.run_cli("pending")
        self.assertTrue(result.output.startswith("1 pending capture\n\n  1. Package manager"), result.output)
        self.assertRegex(
            result.output, r"\n     global · seen 1x\n     inbox/\S+\.md\n\n0 research topics waiting for ingest\n$"
        )

    def test_shows_a_long_answer_in_full(self) -> None:
        """An answer is never cut short."""
        long_answer = "Explain the reason at length. " * 30 + "Final words."
        self.write_node("inbox/20261201T000000Z-abc123-long.md", {"title": "Long"}, long_answer + "\n")
        result = self.run_cli("pending")
        self.assertIn(f"     {long_answer}\n", result.output)

    def test_reports_an_empty_inbox(self) -> None:
        """An empty inbox is a plain statement of both counts, not an error."""
        result = self.run_cli("pending")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(result.output, "0 pending captures\n\n0 research topics waiting for ingest\n")


class CaptureTests(VaultTestCase):
    """A capture becomes exactly one committed inbox file."""

    def test_capture_writes_one_committed_inbox_file(self) -> None:
        """The capture lands in the inbox with full frontmatter and a commit."""
        result = self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm for every JS project.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        inbox_files = self.inbox_files()
        self.assertEqual(len(inbox_files), 1)
        capture_path = inbox_files[0]
        self.assertTrue(capture_path.name.endswith("-use-pnpm-not-npm-in-js-projects.md"))
        self.assertEqual(hippo.filename_problems(capture_path.name), [])
        capture_text = capture_path.read_text(encoding="utf-8")
        meta, body = hippo.parse_node_text(capture_text)
        self.assertEqual(meta["author_model"], TEST_MODEL)
        self.assertEqual(meta["confidence"], 9)
        self.assertEqual(meta["quotes"], ["no, use pnpm"])
        self.assertEqual(meta["created"], "2026-12-08")
        self.assertNotIn("machine", meta)
        self.assertIn("Use pnpm for every JS project.", body)
        for required_key in hippo.REQUIRED_KEYS:
            self.assertIn(required_key, meta)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")
        last_subject = self.git(self.vault, "log", "-1", "--format=%s")
        self.assertTrue(last_subject.startswith("capture:"), last_subject)

    def test_capture_file_name_and_created_date_come_from_one_clock(self) -> None:
        """The inbox file's timestamp is the same moment as the capture's created date."""
        result = self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm for every JS project.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        capture_path = self.inbox_files()[0]
        fixed_moment = hippo.current_time()
        expected_timestamp = fixed_moment.strftime(hippo.CAPTURE_TIMESTAMP_FORMAT)
        self.assertTrue(capture_path.name.startswith(expected_timestamp), capture_path.name)
        capture_text = capture_path.read_text(encoding="utf-8")
        meta, _ = hippo.parse_node_text(capture_text)
        local_moment = fixed_moment.astimezone()
        local_date = local_moment.date()
        self.assertEqual(meta["created"], local_date.isoformat())

    def test_duplicate_capture_updates_the_existing_file(self) -> None:
        """Capturing the same title again updates the file and counts the repeat."""
        self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm for every JS project.\n")
        repeat_arguments = list(CAPTURE_ARGUMENTS)
        repeat_arguments.extend(["--quote", "I told you, pnpm"])
        result = self.run_cli(*repeat_arguments, stdin_text="Use pnpm for every JS project.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        meta = self.only_capture_meta()
        self.assertEqual(meta["quotes"], ["no, use pnpm", "I told you, pnpm"])
        self.assertEqual(meta["seen_count"], 2)
        self.assertIn("Updated", result.output)

    def reworded_repeat_arguments(self, same_as: str) -> list[str]:
        """Build a capture that restates the shared rule in other words.

        Args:
            same_as: The value to pass as --same-as.

        Returns:
            The command-line arguments.
        """
        repeat_arguments = with_argument(
            CAPTURE_ARGUMENTS, "--title", "Use pnpm, not npm, in JavaScript and TypeScript projects"
        )
        repeat_arguments.extend(["--quote", "please always use pnpm over npm", "--same-as", same_as, "--restates"])
        return repeat_arguments

    def test_reworded_repeat_named_with_same_as_updates_that_capture(self) -> None:
        """--same-as folds a restatement into the pending capture and takes its newer title."""
        self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm for every JS project.\n")
        pending_name = self.inbox_files()[0].name
        result = self.run_cli(*self.reworded_repeat_arguments(pending_name), stdin_text="Use pnpm everywhere.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(len(self.inbox_files()), 1)
        meta = self.only_capture_meta()
        self.assertEqual(meta["seen_count"], 2)
        self.assertEqual(meta["title"], "Use pnpm, not npm, in JavaScript and TypeScript projects")
        self.assertEqual(meta["quotes"], ["no, use pnpm", "please always use pnpm over npm"])
        self.assertIn("Updated", result.output)

    def test_same_as_accepts_the_path_hippo_pending_prints(self) -> None:
        """The inbox-relative path works as well as the bare file name."""
        self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm for every JS project.\n")
        pending_path = "inbox/" + self.inbox_files()[0].name
        result = self.run_cli(*self.reworded_repeat_arguments(pending_path), stdin_text="Use pnpm everywhere.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(len(self.inbox_files()), 1)

    def test_same_as_naming_no_pending_capture_writes_nothing(self) -> None:
        """A --same-as that matches no inbox file is refused, so nothing is silently duplicated."""
        self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm for every JS project.\n")
        for missing_name in ("20200101T000000Z-aaaaaa-missing.md", "../core/index.md", "hippo/nodes/missing.md"):
            with self.subTest(missing_name):
                result = self.run_cli(*self.reworded_repeat_arguments(missing_name), stdin_text="Use pnpm.\n")
                self.assertEqual(result.exit_code, 2)
                self.assertIn("no pending capture", result.errors)
        self.assertEqual(len(self.inbox_files()), 1)

    def test_same_as_accepts_a_windows_style_path(self) -> None:
        """A backslash between the folder and the file name works too."""
        self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm for every JS project.\n")
        pending_path = "inbox\\" + self.inbox_files()[0].name
        result = self.run_cli(*self.reworded_repeat_arguments(pending_path), stdin_text="Use pnpm everywhere.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(len(self.inbox_files()), 1)

    def test_reversal_replaces_the_value_and_starts_the_count_again(self) -> None:
        """--reverses keeps one entry: the new answer and its quote, with nothing kept of the old."""
        titled_arguments = subject_arguments()
        self.run_cli(*titled_arguments, stdin_text="Use pnpm, not npm.\n")
        pending_name = self.inbox_files()[0].name
        reversal_arguments = with_argument(titled_arguments, "--quote", "always use npm over pnpm")
        reversal_arguments.extend(["--same-as", pending_name, "--reverses"])
        result = self.run_cli(*reversal_arguments, stdin_text="Use npm, not pnpm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(len(self.inbox_files()), 1)
        meta = self.only_capture_meta()
        self.assertEqual(meta["title"], "Package manager for JavaScript projects")
        self.assertEqual(meta["quotes"], ["always use npm over pnpm"])
        self.assertNotIn("seen_count", meta)
        capture_text = self.inbox_files()[0].read_text(encoding="utf-8")
        self.assertIn("Use npm, not pnpm.", capture_text)
        self.assertNotIn("Use pnpm, not npm.", capture_text)
        self.assertNotIn("no, use pnpm", capture_text)
        self.assertIn("Reversed", result.output)

    def test_widening_the_scope_drops_the_earlier_project(self) -> None:
        """A repeat that makes a project rule global no longer names the project."""
        project_arguments = list(CAPTURE_ARGUMENTS)
        project_arguments.extend(["--scope", "project", "--project", "sample-app"])
        self.run_cli(*project_arguments, stdin_text="Use pnpm in sample-app.\n")
        pending_name = self.inbox_files()[0].name
        global_arguments = list(CAPTURE_ARGUMENTS)
        global_arguments.extend(["--scope", "global", "--same-as", pending_name, "--restates"])
        self.run_cli(*global_arguments, stdin_text="Use pnpm everywhere.\n")
        meta = self.only_capture_meta()
        self.assertEqual(meta["scope"], "global")
        self.assertNotIn("project", meta)
        capture_text = self.inbox_files()[0].read_text(encoding="utf-8")
        self.assertNotIn("[[sample-app]]", capture_text)

    def test_repeat_after_a_reversal_keeps_only_the_new_quotes(self) -> None:
        """Restating the new answer later adds to its quotes, and the old answer's stay gone."""
        titled_arguments = subject_arguments()
        self.run_cli(*titled_arguments, stdin_text="Use pnpm, not npm.\n")
        pending_name = self.inbox_files()[0].name
        reversal_arguments = with_argument(titled_arguments, "--quote", "always use npm over pnpm")
        reversal_arguments.extend(["--same-as", pending_name, "--reverses"])
        self.run_cli(*reversal_arguments, stdin_text="Use npm, not pnpm.\n")
        repeat_arguments = with_argument(titled_arguments, "--quote", "like I said, npm")
        repeat_arguments.extend(["--same-as", pending_name])
        self.run_cli(*repeat_arguments, stdin_text="Use npm, not pnpm.\n")
        meta = self.only_capture_meta()
        self.assertEqual(meta["quotes"], ["always use npm over pnpm", "like I said, npm"])
        self.assertEqual(meta["seen_count"], 2)

    def subject_capture(self) -> str:
        """Capture an answer on a subject, with a verification step and a source.

        Returns:
            The pending capture's file name.
        """
        titled_arguments = subject_arguments()
        titled_arguments.extend(["--verified", "ran pnpm -v", "--evidence", "pnpm-lock.yaml in every repo"])
        result = self.run_cli(*titled_arguments, stdin_text="Use pnpm, not npm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        return self.inbox_files()[0].name

    def test_changed_answer_without_a_label_is_refused(self) -> None:
        """A repeat whose answer differs must say whether it reverses or restates."""
        pending_name = self.subject_capture()
        before_text = self.inbox_files()[0].read_text(encoding="utf-8")
        repeat_arguments = subject_arguments()
        repeat_arguments.extend(["--same-as", pending_name])
        result = self.run_cli(*repeat_arguments, stdin_text="Use yarn.\n")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("--reverses", result.errors)
        self.assertIn("--restates", result.errors)
        self.assertEqual(self.inbox_files()[0].read_text(encoding="utf-8"), before_text)

    def test_unchanged_answer_needs_no_label(self) -> None:
        """Repeating the same answer, whatever its spacing, just counts the repeat."""
        pending_name = self.subject_capture()
        repeat_arguments = subject_arguments()
        repeat_arguments.extend(["--same-as", pending_name])
        result = self.run_cli(*repeat_arguments, stdin_text="Use pnpm,  not npm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["seen_count"], 2)

    def test_reverses_and_restates_cannot_both_be_given(self) -> None:
        """A repeat either changes the answer or keeps it."""
        pending_name = self.subject_capture()
        repeat_arguments = list(CAPTURE_ARGUMENTS)
        repeat_arguments.extend(["--same-as", pending_name, "--reverses", "--restates"])
        result = self.run_cli(*repeat_arguments, stdin_text="Use yarn.\n")
        self.assertEqual(result.exit_code, 2)

    def test_reversal_drops_all_of_the_old_answers_evidence(self) -> None:
        """Verification and other evidence for the old answer do not support the new one."""
        pending_name = self.subject_capture()
        reversal_arguments = with_argument(CAPTURE_ARGUMENTS, "--quote", "use npm now")
        reversal_arguments.extend(["--same-as", pending_name, "--reverses"])
        result = self.run_cli(*reversal_arguments, stdin_text="Use npm, not pnpm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        meta = self.only_capture_meta()
        self.assertNotIn("verified", meta)
        self.assertNotIn("evidence", meta)
        self.assertEqual(meta["quotes"], ["use npm now"])

    def test_restating_needs_an_earlier_capture(self) -> None:
        """--restates on a first capture is refused: there is nothing to restate."""
        restating_arguments = list(CAPTURE_ARGUMENTS)
        restating_arguments.append("--restates")
        result = self.run_cli(*restating_arguments, stdin_text="Use npm.\n")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("nothing to restate", result.errors)
        self.assertEqual(self.inbox_files(), [])

    def test_reversal_with_the_same_answer_is_refused(self) -> None:
        """A reversal that changes nothing would throw the evidence away for no reason."""
        pending_name = self.subject_capture()
        reversal_arguments = subject_arguments()
        reversal_arguments.extend(["--same-as", pending_name, "--reverses"])
        result = self.run_cli(*reversal_arguments, stdin_text="use pnpm, not npm\n")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("same answer", result.errors)
        self.assertIn("verified", self.only_capture_meta())

    def test_same_as_cannot_take_another_pending_captures_title(self) -> None:
        """Retitling onto a title another capture holds would leave two entries on one subject."""
        quote_arguments = with_argument(CAPTURE_ARGUMENTS, "--title", "Quote style")
        self.run_cli(*quote_arguments, stdin_text="Single quotes.\n")
        indent_arguments = with_argument(CAPTURE_ARGUMENTS, "--title", "Indent style")
        self.run_cli(*indent_arguments, stdin_text="Use spaces.\n")
        indent_path = ""
        for inbox_path in self.inbox_files():
            if inbox_path.name.endswith("indent-style.md"):
                indent_path = inbox_path.name
        retitle_arguments = list(quote_arguments)
        retitle_arguments.extend(["--same-as", indent_path])
        result = self.run_cli(*retitle_arguments, stdin_text="Use spaces.\n")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("Quote style", result.errors)

    def test_answers_differing_only_in_a_final_full_stop_are_the_same(self) -> None:
        """An answer with or without its final full stop is the same answer."""
        pending_name = self.subject_capture()
        repeat_arguments = subject_arguments()
        repeat_arguments.extend(["--same-as", pending_name])
        result = self.run_cli(*repeat_arguments, stdin_text="Use pnpm, not npm\n")
        self.assertEqual(result.exit_code, 0, result.errors)

    def test_reversal_needs_an_earlier_capture(self) -> None:
        """--reverses on a first capture is refused: there is nothing to reverse."""
        reversal_arguments = list(CAPTURE_ARGUMENTS)
        reversal_arguments.append("--reverses")
        result = self.run_cli(*reversal_arguments, stdin_text="Use npm.\n")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("nothing to reverse", result.errors)
        self.assertEqual(self.inbox_files(), [])

    def test_repeat_capture_keeps_frontmatter_in_step_with_the_new_body(self) -> None:
        """A repeat that changes basis, scope or project updates those fields too."""
        self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm for every JS project.\n")
        repeat_arguments = list(CAPTURE_ARGUMENTS)
        repeat_arguments[repeat_arguments.index("stated")] = "observed"
        repeat_arguments.extend(["--project", "sample-app", "--scope", "project", "--restates"])
        self.run_cli(*repeat_arguments, stdin_text="Use pnpm in sample-app.\n")
        meta = self.only_capture_meta()
        self.assertEqual(meta["basis"], "observed")
        self.assertEqual(meta["scope"], "project")
        self.assertEqual(meta["project"], "sample-app")

    def test_repeat_capture_takes_the_new_claim_and_keeps_what_was_not_restated(self) -> None:
        """A repeat replaces type and body, merges tags, and keeps an unstated project."""
        first_arguments = list(CAPTURE_ARGUMENTS)
        first_arguments.extend(["--project", "My App", "--scope", "project", "--tag", "js"])
        self.run_cli(*first_arguments, stdin_text="Use pnpm in My App.\n")
        repeat_arguments = list(CAPTURE_ARGUMENTS)
        repeat_arguments[repeat_arguments.index("preference")] = "fact"
        repeat_arguments.extend(["--tag", "tooling", "--restates"])
        self.run_cli(*repeat_arguments, stdin_text="pnpm is the package manager.\n")
        meta = self.only_capture_meta()
        self.assertEqual(meta["type"], "fact")
        self.assertEqual(meta["tags"], ["js", "tooling"])
        self.assertEqual(meta["scope"], "project")
        self.assertEqual(meta["project"], "my-app")
        capture_text = self.inbox_files()[0].read_text(encoding="utf-8")
        self.assertIn("pnpm is the package manager.", capture_text)
        self.assertIn("[[my-app]]", capture_text)

    def test_capture_with_a_tag_obsidian_cannot_read_is_rejected(self) -> None:
        """A capture names its bad tag and writes nothing."""
        result = self.run_cli(
            "capture",
            "--type", "lesson",
            "--title", "Slow chart",
            "--model", TEST_MODEL,
            "--basis", "observed",
            "--confidence", "6",
            "--reason", "one clear observation",
            "--tag", "chart.js",
            stdin_text="Charts render late.\n",
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("chart.js", result.errors)
        self.assertIn("try 'chartjs'", result.errors)
        self.assertEqual(self.inbox_files(), [])

    def test_guardrail_failure_rejects_the_write(self) -> None:
        """A score the evidence cannot support writes nothing."""
        result = self.run_cli(
            "capture",
            "--type", "lesson",
            "--title", "Guess about caching",
            "--model", TEST_MODEL,
            "--basis", "inferred",
            "--confidence", "9",
            "--reason", "seems likely from context",
            stdin_text="Caching probably helps.\n",
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("8 or above", result.errors)
        self.assertEqual(self.inbox_files(), [])

    def test_model_is_required_when_the_session_did_not_record_one(self) -> None:
        """Without a session model or --model the write is refused."""
        result = self.run_cli(
            "capture",
            "--type", "fact",
            "--title", "Some fact",
            "--basis", "observed",
            "--confidence", "5",
            "--reason", "one clear observation",
            stdin_text="A fact.\n",
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("--model", result.errors)
        self.assertEqual(self.inbox_files(), [])

    def test_session_model_wins_over_the_flag(self) -> None:
        """The model recorded by the session is used, not the agent's own claim."""
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "HIPPO_MODEL": "claude-fable-5-2"}):
            self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm.\n")
        meta = self.only_capture_meta()
        self.assertEqual(meta["author_model"], "claude-fable-5-2")

    def test_secret_shaped_text_is_refused(self) -> None:
        """A capture containing a token-shaped string is not written."""
        secret_body = "Token is ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8\n"
        result = self.run_cli(*CAPTURE_ARGUMENTS, stdin_text=secret_body)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("secret", result.errors)
        self.assertEqual(self.inbox_files(), [])

    def test_capture_names_the_node_it_corrects(self) -> None:
        """A capture whose title matches an existing node is recorded as a correction."""
        self.write_node("hippo/nodes/use-pnpm-not-npm-in-js-projects.md", {}, "Use pnpm.\n")
        self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm.\n")
        meta = self.only_capture_meta()
        self.assertEqual(meta["corrects"], "use-pnpm-not-npm-in-js-projects")
        self.assertEqual(meta["answer_change"], "restates")

    def write_subject_node(self) -> None:
        """Write an ingested node that answers the shared subject with pnpm."""
        self.write_node(
            "hippo/nodes/package-manager-for-javascript-projects.md",
            {"title": "Package manager for JavaScript projects", "quotes": ["no, use pnpm"]},
            "Use pnpm, not npm.\n",
        )

    def test_changed_answer_to_an_ingested_node_must_be_labelled(self) -> None:
        """A capture that answers a node's subject differently must say reverses or restates."""
        self.write_subject_node()
        result = self.run_cli(*subject_arguments(), stdin_text="Use npm, not pnpm.\n")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("hippo/nodes/package-manager-for-javascript-projects.md", result.errors)
        self.assertIn("--reverses", result.errors)
        self.assertEqual(self.inbox_files(), [])

    def test_reversing_an_ingested_node_is_recorded_for_ingest(self) -> None:
        """A reversal of a node goes to the inbox marked, so ingest updates the node in place."""
        self.write_subject_node()
        reversal_arguments = subject_arguments()
        reversal_arguments.append("--reverses")
        result = self.run_cli(*reversal_arguments, stdin_text="Use npm, not pnpm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        meta = self.only_capture_meta()
        self.assertEqual(meta["corrects"], "package-manager-for-javascript-projects")
        self.assertEqual(meta["answer_change"], "reverses")

    def test_restating_an_ingested_node_is_recorded_for_ingest(self) -> None:
        """A reworded answer to a node's subject is marked as a restatement."""
        self.write_subject_node()
        restating_arguments = subject_arguments()
        restating_arguments.append("--restates")
        result = self.run_cli(*restating_arguments, stdin_text="Always pnpm, never npm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["answer_change"], "restates")

    def test_node_is_found_by_title_whatever_its_file_name(self) -> None:
        """A filed node is matched by its title, not only when its file name is the title's slug."""
        self.write_node(
            "hippo/nodes/js-tooling.md", {"title": "Package manager for JavaScript projects"}, "Use pnpm, not npm.\n"
        )
        result = self.run_cli(*subject_arguments(), stdin_text="Use npm, not pnpm.\n")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("hippo/nodes/js-tooling.md", result.errors)

    def test_corrects_must_name_a_node(self) -> None:
        """--corrects naming no node is refused rather than recorded as a dangling link."""
        correcting_arguments = subject_arguments()
        correcting_arguments.extend(["--corrects", "no-such-node"])
        result = self.run_cli(*correcting_arguments, stdin_text="Use npm.\n")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("no-such-node", result.errors)
        self.assertEqual(self.inbox_files(), [])

    def test_superseded_node_is_not_the_answer_to_check_against(self) -> None:
        """Only an active node holds the current answer."""
        self.write_node(
            "hippo/nodes/package-manager-for-javascript-projects.md",
            {"title": "Package manager for JavaScript projects", "status": "superseded"},
            "Use pnpm, not npm.\n",
        )
        result = self.run_cli(*subject_arguments(), stdin_text="Use npm, not pnpm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)

    def test_reversing_back_to_the_nodes_answer_is_not_a_reversal_of_the_node(self) -> None:
        """A pending reversal that is reversed again back to the node's answer leaves the node unchanged."""
        self.write_subject_node()
        reversal_arguments = subject_arguments()
        reversal_arguments.append("--reverses")
        self.run_cli(*reversal_arguments, stdin_text="Use npm, not pnpm.\n")
        pending_name = self.inbox_files()[0].name
        back_arguments = subject_arguments()
        back_arguments.extend(["--same-as", pending_name, "--reverses"])
        result = self.run_cli(*back_arguments, stdin_text="Use pnpm, not npm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["answer_change"], "restates")

    def test_later_reversal_of_a_matching_capture_is_recorded_against_the_node(self) -> None:
        """A capture that first agreed with the node and is then reversed records the reversal."""
        self.write_subject_node()
        self.run_cli(*subject_arguments(), stdin_text="Use pnpm, not npm.\n")
        pending_name = self.inbox_files()[0].name
        reversal_arguments = subject_arguments()
        reversal_arguments.extend(["--same-as", pending_name, "--reverses"])
        result = self.run_cli(*reversal_arguments, stdin_text="Use npm, not pnpm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["answer_change"], "reverses")

    def test_restatement_in_other_words_is_left_for_ingest_to_compare(self) -> None:
        """A label is not carried once the wording differs from the node, since the node may have changed."""
        self.write_subject_node()
        restating_arguments = subject_arguments()
        restating_arguments.append("--restates")
        self.run_cli(*restating_arguments, stdin_text="Always pnpm, never npm.\n")
        pending_name = self.inbox_files()[0].name
        repeat_arguments = subject_arguments()
        repeat_arguments.extend(["--same-as", pending_name])
        result = self.run_cli(*repeat_arguments, stdin_text="Always pnpm, never npm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertNotIn("answer_change", self.only_capture_meta())

    def test_restating_a_capture_never_compared_with_the_node_is_left_for_ingest(self) -> None:
        """A label judged against a pending capture says nothing about a node named only later."""
        self.write_subject_node()
        other_title_arguments = with_argument(CAPTURE_ARGUMENTS, "--title", "JS install tool")
        self.run_cli(*other_title_arguments, stdin_text="Use npm.\n")
        pending_name = self.inbox_files()[0].name
        restating_arguments = list(other_title_arguments)
        restating_arguments.extend(
            ["--same-as", pending_name, "--restates", "--corrects", "package-manager-for-javascript-projects"]
        )
        result = self.run_cli(*restating_arguments, stdin_text="Use the npm client.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertNotIn("answer_change", self.only_capture_meta())

    def test_only_a_nodes_first_paragraph_is_its_answer(self) -> None:
        """A node's "why" paragraph is not part of the answer a capture is compared with."""
        self.write_node(
            "hippo/nodes/package-manager-for-javascript-projects.md",
            {"title": "Package manager for JavaScript projects"},
            "Use pnpm, not npm.\n\nIt saves disk space across many projects.\n",
        )
        result = self.run_cli(*subject_arguments(), stdin_text="Use pnpm, not npm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["answer_change"], "restates")

    def test_capture_with_a_why_paragraph_matches_its_node(self) -> None:
        """A capture laid out like a node, answer then reason, is compared by its answer."""
        self.write_node(
            "hippo/nodes/package-manager-for-javascript-projects.md",
            {"title": "Package manager for JavaScript projects"},
            "Use pnpm, not npm.\n\nIt saves disk space across many projects.\n",
        )
        result = self.run_cli(
            *subject_arguments(), stdin_text="Use pnpm, not npm.\n\nIt is faster on large monorepos.\n"
        )
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["answer_change"], "restates")

    def test_reversal_of_a_capture_never_compared_with_the_node_is_left_for_ingest(self) -> None:
        """A reversal judged against an unrelated pending capture is not a reversal of the node."""
        self.write_subject_node()
        other_title_arguments = with_argument(CAPTURE_ARGUMENTS, "--title", "JS install tool")
        self.run_cli(*other_title_arguments, stdin_text="Use npm.\n")
        pending_name = self.inbox_files()[0].name
        reversing_arguments = list(other_title_arguments)
        reversing_arguments.extend(
            ["--same-as", pending_name, "--reverses", "--corrects", "package-manager-for-javascript-projects"]
        )
        result = self.run_cli(*reversing_arguments, stdin_text="Use yarn.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertNotIn("answer_change", self.only_capture_meta())

    def test_a_recorded_change_counts_only_for_the_node_it_was_judged_against(self) -> None:
        """Pointing a pending capture at another node drops the label judged against the first."""
        self.write_subject_node()
        self.write_node("hippo/nodes/js-install-tool.md", {"title": "JS install tool"}, "Use yarn.\n")
        self.run_cli(*subject_arguments(), stdin_text="Use pnpm, not npm.\n")
        pending_name = self.inbox_files()[0].name
        retarget_arguments = subject_arguments()
        retarget_arguments.extend(["--same-as", pending_name, "--restates", "--corrects", "js-install-tool"])
        result = self.run_cli(*retarget_arguments, stdin_text="Always pnpm, never npm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        meta = self.only_capture_meta()
        self.assertEqual(meta["corrects"], "js-install-tool")
        self.assertNotIn("answer_change", meta)

    def write_core_rules(self) -> None:
        """Write a core node that holds many rules under a heading."""
        self.write_node(
            "hippo/core/coding-standards.md", {"title": "Coding standards"}, "# Coding standards\n\nUse loops.\n"
        )

    def test_correcting_a_rule_in_a_core_node_needs_no_label(self) -> None:
        """A core node holds many rules, so its first paragraph is not one answer to compare with."""
        self.write_core_rules()
        correcting_arguments = subject_arguments()
        correcting_arguments.extend(["--corrects", "coding-standards"])
        result = self.run_cli(*correcting_arguments, stdin_text="Prefer comprehensions for simple maps.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        meta = self.only_capture_meta()
        self.assertEqual(meta["corrects"], "coding-standards")
        self.assertNotIn("answer_change", meta)

    def test_reversing_a_rule_in_a_core_node_is_accepted(self) -> None:
        """--reverses against a core node is recorded as given, for ingest to change only that rule."""
        self.write_core_rules()
        reversing_arguments = subject_arguments()
        reversing_arguments.extend(["--corrects", "coding-standards", "--reverses"])
        result = self.run_cli(*reversing_arguments, stdin_text="Prefer comprehensions for simple maps.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["answer_change"], "reverses")

    def test_repeat_keeps_a_reversal_of_a_core_rule(self) -> None:
        """A restated repeat of a reversed core rule is still a reversal of that rule."""
        self.write_core_rules()
        reversing_arguments = subject_arguments()
        reversing_arguments.extend(["--corrects", "coding-standards", "--reverses"])
        self.run_cli(*reversing_arguments, stdin_text="Prefer comprehensions for simple maps.\n")
        pending_name = self.inbox_files()[0].name
        repeat_arguments = subject_arguments()
        repeat_arguments.extend(["--same-as", pending_name, "--restates"])
        result = self.run_cli(*repeat_arguments, stdin_text="Use comprehensions for simple maps.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["answer_change"], "reverses")

    def test_label_judged_against_another_capture_is_not_a_core_rule_reversal(self) -> None:
        """Pointing a pending capture at a core node does not carry a label never judged against it."""
        self.write_core_rules()
        self.run_cli(*subject_arguments(), stdin_text="Use npm.\n")
        pending_name = self.inbox_files()[0].name
        retarget_arguments = subject_arguments()
        retarget_arguments.extend(["--same-as", pending_name, "--reverses", "--corrects", "coding-standards"])
        result = self.run_cli(*retarget_arguments, stdin_text="Use pnpm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        meta = self.only_capture_meta()
        self.assertEqual(meta["corrects"], "coding-standards")
        self.assertNotIn("answer_change", meta)

    def test_restated_repeat_of_a_core_correction_is_left_for_ingest(self) -> None:
        """A restatement judged against the pending capture says nothing about the core rule itself."""
        self.write_core_rules()
        correcting_arguments = subject_arguments()
        correcting_arguments.extend(["--corrects", "coding-standards"])
        self.run_cli(*correcting_arguments, stdin_text="Prefer comprehensions for simple maps.\n")
        pending_name = self.inbox_files()[0].name
        repeat_arguments = subject_arguments()
        repeat_arguments.extend(["--same-as", pending_name, "--restates"])
        result = self.run_cli(*repeat_arguments, stdin_text="Use comprehensions for simple maps.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertNotIn("answer_change", self.only_capture_meta())

    def test_reversal_through_a_confirmed_core_correction_is_recorded(self) -> None:
        """A capture already compared with a core rule passes a later reversal on to that rule."""
        self.write_core_rules()
        restating_arguments = subject_arguments()
        restating_arguments.extend(["--corrects", "coding-standards", "--restates"])
        self.run_cli(*restating_arguments, stdin_text="Use loops.\n")
        pending_name = self.inbox_files()[0].name
        reversing_arguments = subject_arguments()
        reversing_arguments.extend(["--same-as", pending_name, "--reverses"])
        result = self.run_cli(*reversing_arguments, stdin_text="Prefer comprehensions for simple maps.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["answer_change"], "reverses")

    def test_repeat_by_another_model_replaces_the_author(self) -> None:
        """A capture names only the model that wrote it last."""
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "HIPPO_MODEL": "claude-fable-5-2"}):
            self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm.\n")
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "HIPPO_MODEL": "claude-sonnet-5-5"}):
            result = self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm.\n")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["author_model"], "claude-sonnet-5-5")
        capture_text = self.inbox_files()[0].read_text(encoding="utf-8")
        self.assertNotIn("claude-fable-5-2", capture_text)

    def test_reversing_a_node_with_its_own_answer_is_refused(self) -> None:
        """A reversal that gives the node's own answer changes nothing."""
        self.write_subject_node()
        reversal_arguments = subject_arguments()
        reversal_arguments.append("--reverses")
        result = self.run_cli(*reversal_arguments, stdin_text="Use pnpm, not npm\n")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("same answer", result.errors)

    def test_titles_that_share_a_slug_stay_separate_captures(self) -> None:
        """Different titles are different captures even when their slugs collide."""
        for title in ("C conventions", "C# conventions", "C++ conventions"):
            arguments = list(CAPTURE_ARGUMENTS)
            arguments[arguments.index("Use pnpm, not npm, in JS projects")] = title
            result = self.run_cli(*arguments, stdin_text="Rules for " + title + ".\n")
            self.assertEqual(result.exit_code, 0, result.errors)
            self.assertIn("Captured", result.output)
        self.assertEqual(len(self.inbox_files()), 3)

    def write_transcript(self, entries: list[dict[str, hippo.JsonValue]]) -> Path:
        """Write a session transcript in the JSON Lines form Claude Code keeps.

        Args:
            entries: The transcript entries, oldest first.

        Returns:
            The path of the transcript file.
        """
        transcript_path = self.workspace / "session.jsonl"
        transcript_lines = []
        for entry in entries:
            transcript_lines.append(json.dumps(entry))
        transcript_path.write_text("\n".join(transcript_lines) + "\n", encoding="utf-8")
        return transcript_path

    def capture_without_model_flag(self, transcript_path: Path) -> CommandResult:
        """Run a capture that relies on the session transcript for its model.

        Args:
            transcript_path: The transcript the session exported.

        Returns:
            The result of the capture command.
        """
        arguments = list(CAPTURE_ARGUMENTS)
        model_flag_index = arguments.index("--model")
        del arguments[model_flag_index:model_flag_index + 2]
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "HIPPO_TRANSCRIPT": str(transcript_path)}):
            return self.run_cli(*arguments, stdin_text="Use pnpm.\n")

    def test_model_is_read_from_the_session_transcript(self) -> None:
        """The newest assistant message in the transcript names the writing model."""
        transcript_path = self.write_transcript([
            {"type": "assistant", "message": {"model": "claude-sonnet-5-5"}},
            {"type": "user", "message": {"content": "no, use pnpm"}},
            {"type": "assistant", "isSidechain": True, "message": {"model": "claude-haiku-5-5"}},
            {"type": "assistant", "message": {"model": "claude-opus-5-5"}},
            {"type": "assistant", "message": {"model": "<synthetic>"}},
        ])
        result = self.capture_without_model_flag(transcript_path)
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["author_model"], "claude-opus-5-5")

    def test_transcript_model_wins_over_the_flag(self) -> None:
        """The session's record is trusted over what the agent says it is."""
        transcript_path = self.write_transcript([{"type": "assistant", "message": {"model": "claude-sonnet-5-5"}}])
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "HIPPO_TRANSCRIPT": str(transcript_path)}):
            self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm.\n")
        self.assertEqual(self.only_capture_meta()["author_model"], "claude-sonnet-5-5")

    def test_transcript_model_wins_over_the_model_exported_at_session_start(self) -> None:
        """The transcript follows a mid-session model switch; the startup export cannot."""
        transcript_path = self.write_transcript([{"type": "assistant", "message": {"model": "claude-sonnet-5-5"}}])
        session_environment = {"CLAUDECODE": "1", "HIPPO_TRANSCRIPT": str(transcript_path), "HIPPO_MODEL": "claude-haiku-5-5"}
        with mock.patch.dict(os.environ, session_environment):
            self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm.\n")
        self.assertEqual(self.only_capture_meta()["author_model"], "claude-sonnet-5-5")

    def test_transcript_entries_that_cannot_be_trusted_are_skipped(self) -> None:
        """A model with a line break, or a line too deeply nested to parse, is passed over."""
        transcript_path = self.workspace / "odd.jsonl"
        deeply_nested_line = "[" * 100000
        trailing_newline_entry = json.dumps({"type": "assistant", "message": {"model": "claude-x\n"}})
        good_entry = json.dumps({"type": "assistant", "message": {"model": "claude-sonnet-5-5"}})
        transcript_lines = [good_entry, trailing_newline_entry, deeply_nested_line]
        transcript_path.write_text("\n".join(transcript_lines) + "\n", encoding="utf-8")
        result = self.capture_without_model_flag(transcript_path)
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["author_model"], "claude-sonnet-5-5")

    def test_unreadable_transcript_falls_back_to_the_flag(self) -> None:
        """A missing or garbled transcript never blocks a capture."""
        garbled_path = self.workspace / "garbled.jsonl"
        garbled_path.write_text("not json\n{\"type\": \"assistant\"}\n", encoding="utf-8")
        for transcript_path in (self.workspace / "missing.jsonl", garbled_path):
            with self.subTest(transcript_path.name):
                with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "HIPPO_TRANSCRIPT": str(transcript_path)}):
                    result = self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm.\n")
                self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.only_capture_meta()["author_model"], TEST_MODEL)

    def test_no_transcript_and_no_flag_is_refused(self) -> None:
        """Without any record of the model the write is refused."""
        result = self.capture_without_model_flag(self.workspace / "missing.jsonl")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("--model", result.errors)

    def test_blank_title_is_refused(self) -> None:
        """A capture needs a title before anything is written."""
        blank_arguments = list(CAPTURE_ARGUMENTS)
        blank_arguments[blank_arguments.index("Use pnpm, not npm, in JS projects")] = "  "
        result = self.run_cli(*blank_arguments, stdin_text="Use pnpm.\n")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("title", result.errors)
        self.assertEqual(self.inbox_files(), [])

    def test_same_title_in_different_case_is_a_repeat(self) -> None:
        """Case and spacing do not make a title a different capture."""
        self.run_cli(*CAPTURE_ARGUMENTS, stdin_text="Use pnpm.\n")
        arguments = list(CAPTURE_ARGUMENTS)
        arguments[arguments.index("Use pnpm, not npm, in JS projects")] = "use  PNPM, not npm, in JS projects"
        self.run_cli(*arguments, stdin_text="Use pnpm.\n")
        self.assertEqual(self.only_capture_meta()["seen_count"], 2)

    def test_capture_does_not_correct_a_node_that_only_shares_its_slug(self) -> None:
        """A node with a different title is not the node being corrected."""
        self.write_node("hippo/nodes/c-conventions.md", {"title": "C# conventions"}, "Old.\n")
        arguments = list(CAPTURE_ARGUMENTS)
        arguments[arguments.index("Use pnpm, not npm, in JS projects")] = "C conventions"
        self.run_cli(*arguments, stdin_text="Rules for C.\n")
        self.assertNotIn("corrects", self.only_capture_meta())

    def test_capture_does_not_correct_a_research_topic(self) -> None:
        """Research is evidence, so a capture with a topic's name does not correct it."""
        self.write_node("hippo/research/use-pnpm/use-pnpm.md", {"type": "research"}, "Findings.\n")
        arguments = list(CAPTURE_ARGUMENTS)
        arguments[arguments.index("Use pnpm, not npm, in JS projects")] = "Use pnpm"
        self.run_cli(*arguments, stdin_text="Use pnpm.\n")
        self.assertNotIn("corrects", self.only_capture_meta())


class SearchTests(VaultTestCase):
    """Search ranks by relevance and confidence and labels research."""

    def setUp(self) -> None:
        """Seed nodes in searched and unsearched folders."""
        super().setUp()
        self.write_node(
            "hippo/nodes/use-pnpm.md",
            {"title": "Use pnpm, not npm", "type": "preference", "tags": ["javascript"], "confidence": 7},
            "Install packages with pnpm.\n",
        )
        self.write_node(
            "hippo/nodes/lockfiles.md",
            {"title": "Commit lockfiles", "confidence": 3},
            "The pnpm lockfile is committed.\n",
        )
        self.write_node("archive/old-pnpm.md", {"title": "Old pnpm node"}, "pnpm pnpm pnpm\n")
        self.write_node("inbox/20261201T000000Z-abc123-pnpm.md", {"title": "pnpm capture"}, "pnpm\n")
        self.write_node(
            "hippo/research/pnpm-workspaces/pnpm-workspaces.md",
            {
                "title": "pnpm workspaces",
                "type": "research",
                "basis": "researched",
                "question": "How do pnpm workspaces work?",
                "last_verified": "2026-10-01",
                "reverify_after_days": 30,
                "sources": [],
                "method": "read docs",
                "confidence": 3,
            },
            "pnpm workspaces link local packages.\n",
        )

    def test_title_match_ranks_first_and_shows_score_and_model(self) -> None:
        """The node with the term in its title comes first, with its metadata."""
        result = self.run_cli("search", "pnpm")
        self.assertEqual(result.exit_code, 0, result.errors)
        first_position = result.output.index("hippo/nodes/use-pnpm.md")
        second_position = result.output.index("hippo/nodes/lockfiles.md")
        self.assertLess(first_position, second_position)
        self.assertIn("confidence 7", result.output)
        self.assertIn(TEST_MODEL, result.output)
        self.assertIn("Install packages with pnpm.", result.output)

    def test_archive_and_inbox_are_excluded(self) -> None:
        """Retired nodes and raw captures never appear in results."""
        result = self.run_cli("search", "pnpm")
        self.assertNotIn("archive/", result.output)
        self.assertNotIn("inbox/", result.output)

    def test_research_is_labelled_ranked_lower_and_flagged_when_due(self) -> None:
        """Research shows its label and date, below personal nodes, with the due line."""
        result = self.run_cli("search", "pnpm")
        research_position = result.output.index("hippo/research/pnpm-workspaces/pnpm-workspaces.md")
        node_position = result.output.index("hippo/nodes/use-pnpm.md")
        self.assertLess(node_position, research_position)
        self.assertIn("RESEARCH", result.output)
        self.assertIn("2026-10-01", result.output)
        self.assertIn("DUE FOR RE-VERIFICATION: last verified 68 days ago", result.output)

    def test_research_on_the_subject_outranks_a_passing_mention(self) -> None:
        """Research titled with both words comes before a personal node that mentions one."""
        # Nodes on other subjects, so "pnpm" is not in every node and still counts as a match.
        for position in range(3):
            self.write_node(f"hippo/nodes/other-{position}.md", {"title": f"Other {position}"}, "Unrelated.")
        result = self.run_cli("search", "pnpm", "workspaces")
        strong_node_position = result.output.index("hippo/nodes/use-pnpm.md")
        research_position = result.output.index("hippo/research/pnpm-workspaces/pnpm-workspaces.md")
        weak_node_position = result.output.index("hippo/nodes/lockfiles.md")
        self.assertLess(strong_node_position, research_position)
        self.assertLess(research_position, weak_node_position)

    def write_crowd_research(self) -> None:
        """Write a research node on crowd simulation."""
        research_meta: dict[str, hippo.JsonValue] = {
            "title": "Crowd simulation",
            "type": "research",
            "question": "How are crowds simulated?",
            "last_verified": "2026-12-08",
            "reverify_after_days": 30,
            "sources": [],
            "method": "read the papers",
        }
        self.write_node("hippo/research/crowd/crowd.md", research_meta, "Use boids for computer games.")

    def test_common_words_do_not_make_a_match(self) -> None:
        """A node that shares only words like 'for' with the search is not a hit."""
        self.write_crowd_research()
        self.write_node("hippo/nodes/commits.md", {"title": "Rules for commits"}, "How a commit should be made.")
        result = self.run_cli("search", "how should a crowd be simulated for games?")
        self.assertIn("CROWD SIMULATION", result.output)
        self.assertNotIn("commits", result.output)

    def test_search_of_only_common_words_still_searches(self) -> None:
        """A search made only of common words uses them, so it is never empty."""
        self.write_node("hippo/nodes/who.md", {"title": "Who I am"}, "A baker.")
        result = self.run_cli("search", "who", "am", "I")
        self.assertIn("WHO I AM", result.output)

    def test_strong_research_outranks_a_weak_personal_match(self) -> None:
        """A personal node that only mentions one word comes after research on the subject."""
        self.write_crowd_research()
        self.write_node("hippo/nodes/repair-shop.md", {"title": "Repair shop"}, "I repair computer hardware.")
        result = self.run_cli("search", "crowd simulation computer games")
        research_position = result.output.index("CROWD SIMULATION")
        weak_node_position = result.output.index("repair-shop.md")
        self.assertLess(research_position, weak_node_position)

    def test_weak_personal_matches_never_push_strong_research_past_the_limit(self) -> None:
        """Research that matches best is shown however many personal nodes match weakly."""
        self.write_crowd_research()
        for position in range(12):
            self.write_node(f"hippo/nodes/pc-{position}.md", {"title": f"Machine {position}"}, "A computer.")
        result = self.run_cli("search", "crowd simulation computer")
        self.assertIn("CROWD SIMULATION", result.output)

    def test_strong_personal_match_still_comes_before_research(self) -> None:
        """A personal node about the subject keeps its place above research."""
        self.write_crowd_research()
        self.write_node("hippo/nodes/my-crowd.md", {"title": "My crowd preference"}, "Simulation at 60 Hz.")
        result = self.run_cli("search", "crowd simulation games")
        strong_node_position = result.output.index("MY CROWD PREFERENCE")
        research_position = result.output.index("hippo/research/crowd")
        self.assertLess(strong_node_position, research_position)

    def test_superseded_node_never_outranks_an_active_title_match(self) -> None:
        """A retired node that contains every word stays below the active node on the subject."""
        superseded_meta: dict[str, hippo.JsonValue] = {"title": "Old way", "status": "superseded"}
        self.write_node("hippo/nodes/old-way.md", superseded_meta, "Deploy staging servers by hand.")
        self.write_node("hippo/nodes/deploy.md", {"title": "Deploy"}, "Use the pipeline.")
        result = self.run_cli("search", "deploy staging servers")
        self.assertTrue(result.output.startswith("DEPLOY"), result.output)

    def test_bookkeeping_frontmatter_is_not_searched(self) -> None:
        """The tool that wrote a node, or why it was scored, does not make it a match."""
        other_meta: dict[str, hippo.JsonValue] = {
            "title": "Other",
            "author_tool": "Claude Code",
            "confidence_reason": "seen in the hooks settings",
        }
        self.write_node("hippo/nodes/other.md", other_meta, "Text.")
        self.write_node("hippo/nodes/hooks.md", {"title": "Claude Code hooks"}, "Text.")
        result = self.run_cli("search", "claude code hooks")
        self.assertIn("CLAUDE CODE HOOKS", result.output)
        self.assertNotIn("other.md", result.output)

    def test_low_confidence_hit_is_marked_as_a_lead(self) -> None:
        """A node at 5 or below is flagged as something to verify."""
        result = self.run_cli("search", "lockfile")
        self.assertIn("LOW CONFIDENCE", result.output)

    def test_no_match_says_so_plainly(self) -> None:
        """An empty result is stated, not silent."""
        result = self.run_cli("search", "kubernetes")
        self.assertEqual(result.exit_code, 0)
        self.assertIn("No Hippo nodes match", result.output)

    def test_a_word_inside_a_longer_word_is_not_a_match(self) -> None:
        """'form' does not find a node that only says 'performance'."""
        self.write_node("hippo/nodes/speed.md", {"title": "Performance budget"}, "Pages load in a second.")
        self.write_node("hippo/nodes/forms.md", {"title": "Web forms"}, "Label every form field.")
        result = self.run_cli("search", "form")
        self.assertIn("WEB FORMS", result.output)
        self.assertNotIn("speed.md", result.output)

    def test_other_forms_of_a_word_match(self) -> None:
        """A plural, -ing or -ed form finds a node that uses another form of the word."""
        self.write_node("hippo/nodes/naming.md", {"title": "Branch naming"}, "Name each branch for its change.")
        self.write_node("hippo/nodes/commits.md", {"title": "Commit size"}, "Committing small changes helps review.")
        branch_result = self.run_cli("search", "branches")
        commit_result = self.run_cli("search", "committed")
        self.assertIn("BRANCH NAMING", branch_result.output)
        self.assertIn("COMMIT SIZE", commit_result.output)

    def test_cutting_an_ending_never_makes_a_different_word(self) -> None:
        """'notes' does not find 'not', nor 'string' find 'str', though 'noting' still finds 'notes'."""
        self.write_node("hippo/nodes/notes.md", {"title": "Meeting notes"}, "Keep them short.")
        self.write_node("hippo/nodes/never.md", {"title": "Never"}, "Do not push to main. Cast with str.")
        notes_result = self.run_cli("search", "notes")
        string_result = self.run_cli("search", "string")
        noting_result = self.run_cli("search", "noting")
        self.assertNotIn("never.md", notes_result.output)
        self.assertNotIn("never.md", string_result.output)
        self.assertIn("MEETING NOTES", noting_result.output)

    def test_irregular_endings_still_meet_their_base_word(self) -> None:
        """'tried' finds 'tries', 'succeeded' finds 'succeed', and 'used' finds 'use' but not 'us'."""
        self.write_node("hippo/nodes/retries.md", {"title": "Retries"}, "It tries three times, then must succeed.")
        self.write_node("hippo/nodes/tools.md", {"title": "Tools"}, "Use the formatter.")
        self.write_node("hippo/nodes/team.md", {"title": "Team"}, "Let us pair.")
        tried_result = self.run_cli("search", "tried")
        succeeded_result = self.run_cli("search", "succeeded")
        used_result = self.run_cli("search", "used")
        self.assertIn("RETRIES", tried_result.output)
        self.assertIn("RETRIES", succeeded_result.output)
        self.assertIn("tools.md", used_result.output)
        self.assertNotIn("team.md", used_result.output)

    def test_a_rare_word_counts_for_more_than_a_common_one(self) -> None:
        """A node with the one rare word beats a node titled with a word most nodes share."""
        for position in range(5):
            self.write_node(f"hippo/nodes/app-{position}.md", {"title": f"App {position}"}, "A project.")
        self.write_node("hippo/nodes/layout.md", {"title": "Project layout"}, "Keep source in src.")
        self.write_node("hippo/nodes/solver.md", {"title": "Solver"}, "Step the crowd with boids.")
        result = self.run_cli("search", "project", "boids")
        self.assertTrue(result.output.startswith("SOLVER"), result.output)

    def test_a_word_also_matches_the_longer_words_it_starts(self) -> None:
        """'repos' finds 'repositories', but not 'report', which only shares 'repo'."""
        self.write_node("hippo/nodes/folder.md", {"title": "Mirror of upstream repositories"}, "Clone into one place.")
        self.write_node("hippo/nodes/report.md", {"title": "Weekly report"}, "Sent on Fridays.")
        result = self.run_cli("search", "repos")
        self.assertIn("MIRROR OF UPSTREAM REPOSITORIES", result.output)
        self.assertNotIn("report.md", result.output)


class NeighborTests(VaultTestCase):
    """Neighbors lists outgoing links and backlinks."""

    def setUp(self) -> None:
        """Seed a small chain of linked nodes."""
        super().setUp()
        self.write_node(
            "hippo/nodes/alpha.md", {}, "Alpha.\n\n## Related\n- [[beta]]: builds on it\n"
        )
        self.write_node("hippo/nodes/beta.md", {}, "Beta.\n\n## Related\n- [[gamma]]: same area\n")
        self.write_node("hippo/nodes/gamma.md", {}, "Gamma.\n")

    def test_depth_one_shows_links_and_backlinks(self) -> None:
        """Direct links out and in are listed with the link's reason."""
        result = self.run_cli("neighbors", "beta")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("hippo/nodes/gamma.md", result.output)
        self.assertIn("same area", result.output)
        self.assertIn("hippo/nodes/alpha.md", result.output)

    def test_depth_two_reaches_the_second_hop(self) -> None:
        """Depth 2 includes nodes two links away; depth 1 does not."""
        shallow_result = self.run_cli("neighbors", "alpha")
        deep_result = self.run_cli("neighbors", "alpha", "--depth", "2")
        self.assertNotIn("hippo/nodes/gamma.md", shallow_result.output)
        self.assertIn("hippo/nodes/gamma.md", deep_result.output)

    def test_unknown_node_fails_with_a_message(self) -> None:
        """Asking for a node that does not exist is an error."""
        result = self.run_cli("neighbors", "missing-node")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("missing-node", result.errors)


class LintTests(VaultTestCase):
    """Lint reports structural problems and passes a clean vault."""

    def test_empty_vault_is_clean(self) -> None:
        """A vault with no nodes has nothing to report."""
        result = self.run_cli("lint")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("clean", result.output)

    def test_problems_are_reported(self) -> None:
        """Each class of problem produces a finding and a failing exit code."""
        self.write_node("hippo/nodes/linked.md", {"title": "Linked"}, "See [[nowhere]].\n")
        self.write_node("hippo/nodes/hub.md", {"title": "Hub"}, "## Related\n- [[linked]]: example\n")
        incomplete_path = self.vault / "hippo" / "nodes" / "incomplete.md"
        incomplete_path.write_text("---\ntype: fact\n---\n\nNo model recorded.\n", encoding="utf-8")
        long_body = "line\n" * 70
        self.write_node("hippo/nodes/long.md", {"title": "Long"}, long_body)
        self.write_node("hippo/nodes/twin-a.md", {"title": "Use pnpm not npm"}, "A.\n")
        self.write_node("hippo/nodes/twin-b.md", {"title": "Use pnpm, not npm"}, "B.\n")
        secret_body = "key AKIA" + "ABCDEFGHIJKLMNOP\n"
        self.write_node("hippo/nodes/leaky.md", {"title": "Leaky"}, secret_body)
        core_body = "rule\n" * 220
        self.write_node("hippo/core/index.md", {"title": "Core"}, core_body)
        result = self.run_cli("lint")
        self.assertNotEqual(result.exit_code, 0)
        expected_fragments = [
            "broken link [[nowhere]]",
            "hippo/nodes/incomplete.md: missing frontmatter: ",
            "author_model",
            "hippo/nodes/long.md: ",
            "near-duplicate title",
            "hippo/nodes/leaky.md: secret-shaped",
            "core is over its line budget",
            "hippo/nodes/long.md: orphan",
        ]
        for fragment in expected_fragments:
            with self.subTest(fragment):
                self.assertIn(fragment, result.output)
        self.assertNotIn("hippo/nodes/linked.md: orphan", result.output)

    def test_long_coding_standards_do_not_count_toward_the_core_budget(self) -> None:
        """The core index imports the standards, but only its rules count toward the line budget."""
        self.write_node("hippo/core/index.md", {"title": "Core"}, "rule\n\n@coding-standards.md\n")
        self.write_node("hippo/core/coding-standards.md", {"title": "Coding standards"}, "standard\n" * 300)
        result = self.run_cli("lint")
        self.assertNotIn("core is over its line budget", result.output)

    def test_tag_obsidian_cannot_read_fails_lint(self) -> None:
        """A tag with a character Obsidian refuses, such as a dot, is a lint error."""
        self.write_node("hippo/nodes/slow-chart.md", {"title": "Slow chart", "tags": ["chart.js"]}, "Body.\n")
        result = self.run_cli("lint")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("tag 'chart.js'", result.output)

    def test_tags_obsidian_reads_pass_lint(self) -> None:
        """Letters, digits, underscores, hyphens and slashes make a valid tag."""
        valid_tags: list[hippo.JsonValue] = ["chartjs", "web/gpu_2", "chart-js"]
        self.write_node("hippo/nodes/slow-chart.md", {"title": "Slow chart", "tags": valid_tags}, "Body.\n")
        result = self.run_cli("lint")
        self.assertNotIn("tag '", result.output)

    def test_a_tag_of_only_digits_is_rejected(self) -> None:
        """Obsidian needs at least one non-digit in a tag."""
        self.write_node("hippo/nodes/year.md", {"title": "Year", "tags": ["2026"]}, "Body.\n")
        result = self.run_cli("lint")
        self.assertIn("tag '2026'", result.output)

    def test_two_active_nodes_on_one_subject_fail_lint(self) -> None:
        """Contradicting nodes cannot sit side by side: one node per subject."""
        self.write_node("hippo/nodes/package-manager.md", {"title": "Package manager"}, "Use pnpm.\n")
        self.write_node("hippo/hubs/package-manager-old.md", {"title": "package  manager"}, "Use npm.\n")
        result = self.run_cli("lint")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("same subject", result.output)

    def test_a_superseded_node_does_not_count_as_a_second_subject(self) -> None:
        """Only active nodes are held to one per subject."""
        self.write_node("hippo/nodes/package-manager.md", {"title": "Package manager"}, "Use pnpm.\n")
        self.write_node(
            "hippo/nodes/package-manager-old.md", {"title": "Package manager", "status": "superseded"}, "Use npm.\n"
        )
        result = self.run_cli("lint")
        self.assertNotIn("same subject", result.output)

    def test_node_that_links_out_is_not_an_orphan(self) -> None:
        """A new node that links to others is reachable, even before anything links to it."""
        self.write_node("hippo/nodes/anchor.md", {"title": "Anchor"}, "Anchor.\n")
        self.write_node("hippo/nodes/newcomer.md", {"title": "Newcomer"}, "## Related\n- [[anchor]]: example\n")
        self.write_node("hippo/nodes/island.md", {"title": "Island"}, "Alone.\n")
        result = self.run_cli("lint")
        self.assertNotIn("hippo/nodes/newcomer.md: orphan", result.output)
        self.assertNotIn("hippo/nodes/anchor.md: orphan", result.output)
        self.assertIn("hippo/nodes/island.md: orphan", result.output)

    def test_invalid_values_are_reported(self) -> None:
        """Frontmatter that is present but invalid fails lint."""
        self.write_node(
            "hippo/nodes/invalid.md",
            {
                "type": "banana",
                "basis": "vibes",
                "status": "whatever",
                "created": "nope",
                "confidence": 99,
                "confidence_reason": "",
            },
            "Invalid.\n",
        )
        result = self.run_cli("lint")
        self.assertNotEqual(result.exit_code, 0)
        expected_fragments = [
            "type is 'banana'",
            "basis is 'vibes'",
            "status is 'whatever'",
            "created is not an ISO date",
            "confidence must be an integer from 1 to 10",
        ]
        for fragment in expected_fragments:
            with self.subTest(fragment):
                self.assertIn(fragment, result.output)

    def test_blank_author_fields_count_as_missing(self) -> None:
        """A key with nothing after its colon is not a recorded value."""
        blank_path = self.vault / "hippo" / "nodes" / "blank.md"
        blank_text = (
            "---\ntype: fact\ntags: []\ncreated: 2026-12-01\nupdated: 2026-12-01\n"
            "author_model:\nauthor_tool:\nbasis: observed\nconfidence: 6\n"
            "confidence_reason: one clear observation\nstatus: active\n---\n\nBody.\n"
        )
        blank_path.write_text(blank_text, encoding="utf-8")
        result = self.run_cli("lint")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("hippo/nodes/blank.md: missing frontmatter: author_model, author_tool", result.output)

    def test_blank_core_file_passes(self) -> None:
        """Emptying a core file I do not use is fine, and links to it still work."""
        self.write_node("hippo/nodes/me.md", {"title": "Me"}, "See [[style]].\n")
        for file_name, blank_text in [("style.md", ""), ("workflow.md", "\n\n")]:
            blank_path = self.vault / "hippo" / "core" / file_name
            blank_path.parent.mkdir(parents=True, exist_ok=True)
            blank_path.write_text(blank_text, encoding="utf-8")
        self.write_node("hippo/nodes/writing.md", {"title": "Style"}, "See [[me]].\n")
        for command in ["lint", "confidence"]:
            with self.subTest(command):
                result = self.run_cli(command)
                self.assertEqual(result.exit_code, 0, result.output)

    def test_blank_file_of_any_other_kind_fails_lint(self) -> None:
        """Only the user's own core files may be blank, not Hippo's rules or a node."""
        for blank_name in ["hippo/core/index.md", "hippo/nodes/empty.md"]:
            blank_path = self.vault / blank_name
            blank_path.parent.mkdir(parents=True, exist_ok=True)
            blank_path.write_text("", encoding="utf-8")
        result = self.run_cli("lint")
        self.assertIn("hippo/core/index.md: missing frontmatter", result.output)
        self.assertIn("hippo/nodes/empty.md: missing frontmatter", result.output)

    def test_due_status_is_only_valid_on_research(self) -> None:
        """A personal node never expires, so it cannot be marked due."""
        self.write_node("hippo/nodes/due-node.md", {"status": "due"}, "Not research.\n")
        result = self.run_cli("lint")
        self.assertIn("status is 'due'", result.output)

    def test_research_age_is_not_a_lint_finding(self) -> None:
        """Old research does not make lint fail."""
        self.write_node(
            "hippo/research/topic/topic.md",
            {
                "type": "research",
                "basis": "researched",
                "question": "Q?",
                "last_verified": "2025-01-01",
                "reverify_after_days": 30,
                "sources": [],
                "method": "read docs",
                "confidence": 2,
            },
            "Old report.\n",
        )
        result = self.run_cli("lint")
        self.assertEqual(result.exit_code, 0, result.output)

    def lint_long_node_with_settings(self, settings_content: bytes) -> CommandResult:
        """Lint a 70-line node, over the default limit, with the given config/settings.json.

        Args:
            settings_content: The settings file's raw bytes, in any encoding.

        Returns:
            The exit code and captured output.
        """
        self.write_node("hippo/nodes/long.md", {"title": "Long"}, "line\n" * 70)
        hippo.write_bytes(self.vault / "config" / "settings.json", settings_content)
        return self.run_cli("lint")

    def test_settings_in_utf_16_fall_back_to_the_defaults(self) -> None:
        """Windows PowerShell's `>` saves UTF-16, which counts as a malformed file."""
        settings_content = b"\xff\xfe" + '{"node_line_limit": 1}'.encode("utf-16-le")
        result = self.lint_long_node_with_settings(settings_content)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("over the 60-line limit", result.output)

    def test_settings_with_a_byte_order_mark_are_read(self) -> None:
        """Windows tools may start the file with a byte order mark."""
        result = self.lint_long_node_with_settings(b'\xef\xbb\xbf{"node_line_limit": 1}')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("over the 1-line limit", result.output)

    def test_settings_that_are_not_valid_json_fall_back_to_the_defaults(self) -> None:
        """A typing mistake in Hippo's own thresholds is not an error."""
        result = self.lint_long_node_with_settings(b'{"node_line_limit": 1')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("over the 60-line limit", result.output)


class ConfidenceCommandTests(VaultTestCase):
    """The confidence command validates scores and lists nodes needing review."""

    def test_guardrail_failure_and_weak_author_are_listed(self) -> None:
        """A bad score fails the command; a node last written by a weak-tier model is listed."""
        models_config = {
            "tiers": {"strong": ["claude-opus-*"], "standard": [], "weak": ["qwen*"]},
            "default": "weak",
        }
        models_path = self.vault / "config" / "models.json"
        models_path.write_text(json.dumps(models_config), encoding="utf-8")
        self.write_node("hippo/nodes/overscored.md", {"confidence": 9}, "No evidence.\n")
        self.write_node("hippo/nodes/weak.md", {"author_model": "qwen3.8-27b"}, "From a local model.\n")
        self.write_node("hippo/nodes/fine.md", {}, "Fine.\n")
        result = self.run_cli("confidence", "--all")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("hippo/nodes/overscored.md", result.output)
        self.assertIn("8 or above", result.output)
        self.assertIn("hippo/nodes/weak.md", result.output)
        self.assertNotIn("hippo/nodes/fine.md", result.output)

    def test_single_valid_node_passes(self) -> None:
        """A node within the guardrails passes on its own."""
        self.write_node("hippo/nodes/fine.md", {}, "Fine.\n")
        result = self.run_cli("confidence", "fine")
        self.assertEqual(result.exit_code, 0, result.output)


class HubTests(VaultTestCase):
    """Hubs gather nodes and sub-hubs into a tree; children name their parents."""

    def write_hub(self, slug: str, parents: list[hippo.JsonValue]) -> Path:
        """Write a topic hub.

        Args:
            slug: The hub's slug, also its title.
            parents: The slugs of the hubs it sits under.

        Returns:
            The path of the written hub.
        """
        return self.write_node(f"hippo/hubs/{slug}.md", {"title": slug, "type": "hub", "parent": parents}, f"About {slug}.\n")

    def test_tree_shows_children_under_each_parent(self) -> None:
        """A node with two parents appears under both, and a sub-hub nests its own children."""
        self.write_hub("frontend-design", [])
        self.write_hub("print-design", [])
        self.write_hub("layout", ["frontend-design"])
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design", "print-design"]}, "Contrast.\n")
        self.write_node("hippo/nodes/grid-systems.md", {"parent": ["layout"]}, "Twelve columns.\n")
        result = self.run_cli("tree")
        self.assertEqual(result.exit_code, 0, result.output)
        expected_lines = [
            "frontend-design (hub)",
            "  color-theory",
            "  layout (hub)",
            "    grid-systems",
            "print-design (hub)",
        ]
        for expected_line in expected_lines:
            with self.subTest(expected_line):
                self.assertIn(expected_line + "\n", result.output)
        print_design_section = result.output.split("print-design (hub)")[1]
        self.assertIn("  color-theory", print_design_section)

    def test_parents_written_as_wikilinks_are_read_as_slugs(self) -> None:
        """A parent written as a wikilink, so Obsidian draws it, joins the hub like a bare slug."""
        self.write_hub("frontend-design", [])
        self.write_hub("layout", ["[[frontend-design]]"])
        self.write_node("hippo/nodes/grid-systems.md", {"parent": ["[[layout|Layout]]"]}, "Twelve columns.\n")
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design"]}, "Contrast.\n")
        tree_result = self.run_cli("tree")
        self.assertEqual(tree_result.exit_code, 0, tree_result.output)
        expected_lines = ["frontend-design (hub)", "  color-theory", "  layout (hub)", "    grid-systems"]
        for expected_line in expected_lines:
            with self.subTest(expected_line):
                self.assertIn(expected_line + "\n", tree_result.output)
        self.assertIn("Not under any hub:\n  (none)\n", tree_result.output)
        lint_result = self.run_cli("lint")
        self.assertNotIn("parent", lint_result.output)

    def test_wikilink_parent_that_is_not_a_hub_fails_lint(self) -> None:
        """A wikilink parent is checked by its slug, the same as a bare one."""
        self.write_node("hippo/nodes/anchor.md", {"title": "Anchor"}, "Anchor.\n")
        self.write_node("hippo/nodes/child.md", {"title": "Child", "parent": ["[[anchor]]"]}, "Child.\n")
        result = self.run_cli("lint")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("parent [[anchor]] is not a hub", result.output)

    def test_tree_of_one_hub_shows_only_its_branch(self) -> None:
        """Naming a hub prints that hub's subtree alone."""
        self.write_hub("frontend-design", [])
        self.write_hub("print-design", [])
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design"]}, "Contrast.\n")
        result = self.run_cli("tree", "frontend-design")
        self.assertIn("color-theory", result.output)
        self.assertNotIn("print-design", result.output)

    def test_search_points_to_the_file_when_there_is_more_to_read(self) -> None:
        """The main result names its file and sections, so one shown line is not taken for all of it."""
        body = "Use Courier New.\n\n## Sizes\nSize 12.\n\n```\n## Sample\n```\n\n## Related\n- [[colors]]: the theme\n"
        self.write_node("hippo/nodes/fonts.md", {}, body)
        result = self.run_cli("search", "fonts")
        self.assertIn("\nOpen hippo/nodes/fonts.md to see the full file, including: Sizes\n", result.output)

    def test_search_points_to_the_file_of_a_node_without_sections(self) -> None:
        """A second paragraph alone is worth opening the file for."""
        self.write_node("hippo/nodes/fonts.md", {}, "Use Courier New.\n\nSize 12.\n")
        result = self.run_cli("search", "fonts")
        self.assertIn("\nOpen hippo/nodes/fonts.md to see the full file\n", result.output)

    def test_search_adds_no_hint_when_all_the_text_is_shown(self) -> None:
        """A one-line node, whose related nodes are listed anyway, has nothing more to open."""
        self.write_node("hippo/nodes/fonts.md", {}, "Use Courier New.\n\n## Related\n- [[colors]]: the theme\n")
        self.write_node("hippo/nodes/colors.md", {}, "Dark.\n")
        result = self.run_cli("search", "fonts")
        self.assertNotIn("to see the full file", result.output)

    def test_search_shows_the_hub_a_node_sits_under(self) -> None:
        """A hit names each hub it sits under and how many other nodes that hub gathers."""
        self.write_hub("frontend-design", [])
        self.write_hub("print-design", [])
        self.write_hub("layout", ["frontend-design"])
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["[[frontend-design]]", "print-design"]}, "Contrast.\n")
        self.write_node("hippo/nodes/type-scale.md", {"parent": ["frontend-design", "print-design"]}, "Steps.\n")
        result = self.run_cli("search", "contrast")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("\nUnder: frontend-design (2 other nodes)\n", result.output)
        self.assertIn("\nUnder: print-design (1 other node)\n", result.output)

    def test_search_shows_the_hub_of_an_only_child(self) -> None:
        """An only child still names its hub, with no other nodes to find there."""
        self.write_hub("frontend-design", [])
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design"]}, "Contrast.\n")
        result = self.run_cli("search", "contrast")
        self.assertIn("\nUnder: frontend-design (no other nodes)\n", result.output)

    def test_search_shows_the_children_of_a_hub(self) -> None:
        """The main result's children are listed without descriptions, and a sub-hub names its own."""
        self.write_hub("frontend-design", [])
        self.write_hub("layout", ["frontend-design"])
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design"]}, "Contrast.\n")
        self.write_node("hippo/nodes/grid.md", {"parent": ["layout"]}, "Twelve columns.\n")
        result = self.run_cli("search", "about", "frontend-design")
        self.assertIn("\n2 children, 0 related, 0 other matches\n", result.output)
        self.assertIn("\nCHILDREN\n\n  1. layout\n     hub · ", result.output)
        self.assertIn("\n  2. color-theory\n     fact · ", result.output)
        self.assertIn("     Children: grid\n", result.output)
        self.assertNotIn("About layout.", result.output)
        self.assertNotIn("Contrast.", result.output)
        self.assertNotIn("Twelve columns.", result.output)
        self.assertNotIn("Under: frontend-design", result.output)

    def test_search_keeps_a_childs_other_hubs(self) -> None:
        """A listed child drops only the line naming the hub it is listed under."""
        self.write_hub("frontend-design", [])
        self.write_hub("print-design", [])
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design", "print-design"]}, "Contrast.\n")
        result = self.run_cli("search", "frontend-design")
        self.assertIn("     Under: print-design (no other nodes)\n", result.output)
        self.assertNotIn("Under: frontend-design", result.output)

    def test_search_groups_related_nodes_and_other_matches(self) -> None:
        """Related nodes come from the Related section alone, each with its reason; other hits follow, none described."""
        self.write_node(
            "hippo/nodes/fonts.md",
            {},
            "Use Courier New, unlike [[margins]].\n\n## Related\n- [[colors]]: the `theme` half\n- [[missing]]: gone\n\n"
            "## Notes\n- [[spacing]]: not related\n",
        )
        self.write_node("hippo/nodes/colors.md", {}, "Dark colors.\n")
        self.write_node("hippo/nodes/margins.md", {}, "Some fonts need margins.\n")
        self.write_node("hippo/nodes/spacing.md", {}, "Two spaces.\n")
        result = self.run_cli("search", "fonts")
        self.assertIn("\n0 children, 1 related, 1 other match\n", result.output)
        self.assertIn("\nRELATED\n\n  1. colors\n     Why related: the `theme` half\n     fact · ", result.output)
        self.assertNotIn("Dark colors.", result.output)
        self.assertIn("\nOTHER MATCHES\n\n  1. margins\n     fact · ", result.output)
        self.assertNotIn("Some fonts need margins.", result.output)
        self.assertNotIn("spacing", result.output)
        self.assertNotIn("CHILDREN", result.output)

    def test_search_lists_a_child_that_is_also_related_once(self) -> None:
        """A related child stays among the children and keeps its reason."""
        hub_body = "Design.\n\n## Related\n- [[color-theory]]: where to start\n"
        self.write_node("hippo/hubs/frontend-design.md", {"type": "hub", "parent": []}, hub_body)
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design"]}, "Contrast.\n")
        result = self.run_cli("search", "frontend-design")
        self.assertIn("\n1 child, 0 related, 0 other matches\n", result.output)
        self.assertEqual(result.output.count("hippo/nodes/color-theory.md"), 1)
        self.assertIn("     Why related: where to start\n", result.output)

    def test_search_limit_never_miscounts_listed_matches(self) -> None:
        """A match past the limit that is listed as a child is not counted as hidden."""
        self.write_hub("frontend-design", [])
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design"]}, "Contrast.\n")
        self.write_node("hippo/nodes/stray.md", {}, "A frontend-design aside.\n")
        result = self.run_cli("search", "frontend-design", "--limit", "1")
        self.assertIn("\n1 child, 0 related, 0 other matches\n", result.output)
        self.assertIn("(1 more; narrow the terms or pass --limit)", result.output)

    def test_terminal_output_wraps_and_keeps_paths_whole(self) -> None:
        """A terminal gets wrapped text, with no word or path split."""
        long_text = "Several plain words in a row. " * 8
        node_path = "hippo/nodes/a-rather-long-name-for-one-single-node-in-the-vault.md"
        self.write_node(node_path, {"title": "Fonts"}, long_text + "\n")
        with mock.patch.object(hippo, "is_terminal_output", return_value=True):
            with mock.patch.dict(os.environ, {"COLUMNS": "70", "NO_COLOR": "1"}):
                result = self.run_cli("search", "fonts")
        for line in result.output.splitlines():
            self.assertLessEqual(len(line), 70)
        self.assertIn(node_path, result.output.splitlines())

    def test_color_is_for_terminals_only(self) -> None:
        """Color codes reach a terminal, unless NO_COLOR is set, and never an agent."""
        self.write_node("hippo/nodes/fonts.md", {}, "Use Courier New.\n")
        piped_result = self.run_cli("search", "fonts")
        self.assertNotIn("\033", piped_result.output)
        terminal_environment = {"TERM": "xterm", "NO_COLOR": "", "WT_SESSION": "1"}
        with mock.patch.object(hippo, "is_terminal_output", return_value=True):
            with mock.patch.dict(os.environ, terminal_environment):
                color_result = self.run_cli("search", "fonts")
            self.assertIn("\033[1mFONTS\033[0m", color_result.output)
            with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
                plain_result = self.run_cli("search", "fonts")
            self.assertNotIn("\033", plain_result.output)

    def test_search_leaves_superseded_children_out(self) -> None:
        """A superseded child is neither counted nor listed, but as a hit still names its hub."""
        self.write_hub("frontend-design", [])
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design"]}, "About contrast.\n")
        self.write_node(
            "hippo/nodes/old-grid.md", {"parent": ["frontend-design"], "status": "superseded"}, "About twelve columns.\n"
        )
        result = self.run_cli("search", "frontend")
        self.assertIn("\n1 child, 0 related, 1 other match\n", result.output)
        self.assertIn("\nOTHER MATCHES\n\n  1. old-grid\n", result.output)
        self.assertIn("     fact, superseded · ", result.output)
        self.assertIn("     Under: frontend-design (1 other node)\n", result.output)

    def test_search_adds_no_hub_lines_outside_the_tree(self) -> None:
        """A node under no hub, or naming a parent that is not one, and a hub with no children add nothing."""
        self.write_hub("frontend-design", [])
        self.write_node("hippo/nodes/heading-font.md", {}, "About Courier New.\n")
        self.write_node("hippo/nodes/stray.md", {"parent": ["heading-font"]}, "About strays.\n")
        result = self.run_cli("search", "about")
        self.assertIn("hippo/hubs/frontend-design.md", result.output)
        self.assertIn("hippo/nodes/stray.md", result.output)
        self.assertNotIn("Under:", result.output)
        self.assertNotIn("Children:", result.output)

    def test_tree_lists_nodes_under_no_hub(self) -> None:
        """Nodes without a parent are listed, so ingest and linking can file them."""
        self.write_hub("frontend-design", [])
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design"]}, "Contrast.\n")
        self.write_node("hippo/nodes/heading-font.md", {}, "Courier New.\n")
        result = self.run_cli("tree")
        unfiled_section = result.output.split("Not under any hub:")[1]
        self.assertIn("hippo/nodes/heading-font.md", unfiled_section)
        self.assertNotIn("color-theory", unfiled_section)

    def test_tree_lists_research_under_no_hub(self) -> None:
        """Research without a parent is listed too, so ingest and linking can file it like a node."""
        self.write_hub("frontend-design", [])
        filed_meta = {"type": "research", "parent": ["[[frontend-design]]"]}
        self.write_node("hippo/research/color-spaces/color-spaces.md", filed_meta, "OKLCH.\n")
        self.write_node("hippo/research/pnpm-workspaces/pnpm-workspaces.md", {"type": "research"}, "Links.\n")
        result = self.run_cli("tree")
        unfiled_section = result.output.split("Not under any hub:")[1]
        self.assertIn("hippo/research/pnpm-workspaces/pnpm-workspaces.md: pnpm-workspaces (research)\n", unfiled_section)
        self.assertNotIn("color-spaces", unfiled_section)

    def test_tree_marks_research_apart_from_my_own_nodes(self) -> None:
        """Research is evidence, not my preference, so the tree labels it."""
        self.write_hub("frontend-design", [])
        self.write_node("hippo/nodes/heading-font.md", {"parent": ["[[frontend-design]]"]}, "Courier New.\n")
        research_meta = {"type": "research", "parent": ["[[frontend-design]]"]}
        self.write_node("hippo/research/color-spaces/color-spaces.md", research_meta, "OKLCH.\n")
        result = self.run_cli("tree")
        self.assertIn("  color-spaces (research)\n", result.output)
        self.assertIn("  heading-font\n", result.output)

    def test_parent_that_is_not_a_hub_fails_lint(self) -> None:
        """A parent must be an existing hub."""
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["design"]}, "Contrast.\n")
        self.write_node("hippo/nodes/layout.md", {"parent": ["color-theory"]}, "Grids.\n")
        result = self.run_cli("lint")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("hippo/nodes/color-theory.md: parent [[design]] is not a hub", result.output)
        self.assertIn("hippo/nodes/layout.md: parent [[color-theory]] is not a hub", result.output)

    def test_parent_cycle_fails_lint_and_tree_still_ends(self) -> None:
        """Hubs that contain each other are an error, and the tree does not loop forever."""
        self.write_hub("design", ["layout"])
        self.write_hub("layout", ["design"])
        lint_result = self.run_cli("lint")
        self.assertNotEqual(lint_result.exit_code, 0)
        self.assertIn("parent cycle", lint_result.output)
        tree_result = self.run_cli("tree", "design")
        self.assertIn("layout (hub)", tree_result.output)
        full_tree = self.run_cli("tree")
        self.assertIn("On a parent cycle (see hippo lint):", full_tree.output)
        self.assertIn("design (hub)", full_tree.output)

    def test_hub_under_itself_fails_lint(self) -> None:
        """A hub naming itself as its parent is the shortest cycle."""
        self.write_hub("design", ["design"])
        result = self.run_cli("lint")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("hippo/hubs/design.md: parent [[design]] is the node itself", result.output)

    def test_hub_outside_the_hubs_folder_fails_lint(self) -> None:
        """Every hub lives in hippo/hubs/, and everything in hippo/hubs/ is a hub."""
        self.write_node("hippo/nodes/design.md", {"type": "hub"}, "About design.\n")
        self.write_node("hippo/hubs/layout.md", {"type": "fact"}, "Grids.\n")
        result = self.run_cli("lint")
        self.assertIn("hippo/nodes/design.md: a hub belongs in hippo/hubs/", result.output)
        self.assertIn("hippo/hubs/layout.md: type is 'fact', expected hub", result.output)

    def test_project_node_outside_a_hub_fails_lint(self) -> None:
        """A project's knowledge belongs in its hub, never in a loose node."""
        self.write_node("hippo/nodes/sample-app-server.md", {"type": "project"}, "Start with docker compose.\n")
        result = self.run_cli("lint")
        self.assertIn("hippo/nodes/sample-app-server.md: type 'project' belongs in a project hub", result.output)

    def test_a_child_is_not_an_orphan_and_neighbors_show_the_parent(self) -> None:
        """A parent link joins child and hub to the graph."""
        self.write_hub("frontend-design", [])
        self.write_node("hippo/nodes/color-theory.md", {"parent": ["frontend-design"]}, "Contrast.\n")
        lint_result = self.run_cli("lint")
        self.assertNotIn("orphan", lint_result.output)
        child_neighbors = self.run_cli("neighbors", "color-theory")
        self.assertIn("hippo/hubs/frontend-design.md: parent hub", child_neighbors.output)
        hub_neighbors = self.run_cli("neighbors", "frontend-design")
        self.assertIn("hippo/nodes/color-theory.md: child", hub_neighbors.output)


class StatusTests(VaultTestCase):
    """Status summarizes the inbox and sync state."""

    def test_status_counts_inbox_and_reports_last_ingest(self) -> None:
        """Inbox size, oldest item age and the last consolidation date are shown."""
        self.write_node("inbox/20261201T000000Z-abc123-one.md", {"created": "2026-11-29"}, "One.\n")
        self.write_node("inbox/20261205T000000Z-def456-two.md", {"created": "2026-12-05"}, "Two.\n")
        self.git(self.vault, "add", "-A")
        self.git(self.vault, "commit", "-q", "-m", "chore(ingest): consolidate 2 captures")
        result = self.run_cli("status")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("Inbox: 2 items, oldest 9 days", result.output)
        self.assertIn("Last consolidation:", result.output)
        today_text = datetime.date.today().isoformat()
        self.assertIn(today_text, result.output)


if __name__ == "__main__":
    unittest.main()
