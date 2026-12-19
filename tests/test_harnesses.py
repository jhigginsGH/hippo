"""Tests for choosing a harness adapter, and for the Claude Code adapter's transcript reading."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import harnesses
from harnesses import installers
from harnesses.claude import ClaudeHarness
from tests.support import VaultTestCase, hippo


class HarnessChoiceTests(unittest.TestCase):
    """A command finds its harness by the harness's environment marker; outside every harness it finds none."""

    def setUp(self) -> None:
        """Start each test outside every harness, as in a plain terminal."""
        environment_patch = mock.patch.dict(os.environ, {})
        environment_patch.start()
        self.addCleanup(environment_patch.stop)
        for variable_name in ("CLAUDECODE", "HIPPO_MODEL", "HIPPO_TRANSCRIPT"):
            os.environ.pop(variable_name, None)

    def test_outside_every_harness_none_is_running(self) -> None:
        """A plain terminal runs inside no harness, so a write records the tool as unknown."""
        self.assertIsNone(harnesses.running_harness())
        self.assertEqual(hippo.resolve_tool(None), "unknown")

    def test_inside_claude_code_the_tool_is_recorded(self) -> None:
        """CLAUDECODE marks a Claude Code session, recorded by its display name."""
        os.environ["CLAUDECODE"] = "1"
        self.assertEqual(hippo.resolve_tool(None), "Claude Code")

    def test_a_plain_terminal_reads_no_session_model(self) -> None:
        """Outside every harness, a leftover HIPPO_MODEL is ignored and the flag decides."""
        os.environ["HIPPO_MODEL"] = "claude-fable-5-2"
        self.assertEqual(hippo.resolve_model("claude-opus-5-5"), "claude-opus-5-5")
        with self.assertRaises(hippo.HippoError):
            hippo.resolve_model(None)

    def test_inside_claude_code_the_session_model_wins(self) -> None:
        """Inside Claude Code, the model its session-start hook exported wins over the flag."""
        os.environ["CLAUDECODE"] = "1"
        os.environ["HIPPO_MODEL"] = "claude-fable-5-2"
        self.assertEqual(hippo.resolve_model("claude-opus-5-5"), "claude-fable-5-2")

    def test_every_installer_has_a_matching_harness(self) -> None:
        """Each installer shares its name and display name with a harness adapter, so hooks and the CLI agree."""
        for installer in installers.all_installers():
            harness = harnesses.harness_named(installer.name)
            self.assertIsNotNone(harness, installer.name)
            assert harness is not None
            self.assertEqual(harness.display_name, installer.display_name)

    def test_every_harness_has_a_unique_name(self) -> None:
        """Each listed harness has a name and display name no other harness uses."""
        seen_names: list[str] = []
        for harness in harnesses.all_harnesses():
            self.assertTrue(harness.name)
            self.assertTrue(harness.display_name)
            self.assertNotIn(harness.name, seen_names)
            seen_names.append(harness.name)


class HookHarnessTests(VaultTestCase):
    """A hook names its harness with --harness; hooks written before the flag are Claude Code's."""

    def test_context_for_claude_prints_claude_hook_json(self) -> None:
        """The session-start block comes back in the JSON Claude Code reads."""
        hook_input = json.dumps({"hook_event_name": "SessionStart", "source": "clear", "cwd": str(self.workspace)})
        result = self.run_cli("context", "--harness", "claude", stdin_text=hook_input)
        self.assertEqual(result.exit_code, 0, result.errors)
        hook_output = json.loads(result.output)
        self.assertIn("Hippo vault", hook_output["hookSpecificOutput"]["additionalContext"])

    def test_precompact_for_claude_prints_the_instructions(self) -> None:
        """Claude Code reads the pre-compaction instructions as plain text."""
        result = self.run_cli("precompact", "--harness", "claude", stdin_text="{}")
        self.assertEqual(result.output, hippo.PRECOMPACT_INSTRUCTIONS)

    def test_an_unknown_harness_is_refused(self) -> None:
        """A hook naming a harness this version lacks fails at once instead of guessing."""
        result = self.run_cli("context", "--harness", "no-such-harness", stdin_text="{}")
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(result.output, "")


class ClaudeTranscriptTests(unittest.TestCase):
    """The Claude Code adapter turns transcript lines into entries."""

    def setUp(self) -> None:
        """Make a throwaway folder for transcripts."""
        temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_folder.cleanup)
        self.folder = Path(temporary_folder.name)

    def test_entries_carry_typed_text_and_session_fields(self) -> None:
        """A typed prompt keeps its text; other lines keep only their session fields; broken lines are skipped."""
        typed_line = {
            "type": "user",
            "promptSource": "typed",
            "message": {"content": "no, use pnpm"},
            "timestamp": "2026-12-07T10:00:00.000Z",
            "cwd": "/home/me/shop",
            "sessionId": "abc-123",
        }
        assistant_line = {"type": "assistant", "cwd": "/home/me/shop", "message": {"model": "claude-opus-5-5"}}
        transcript_lines = [json.dumps(typed_line), "not json", json.dumps(["a list"]), json.dumps(assistant_line)]
        transcript_path = self.folder / "session.jsonl"
        transcript_path.write_text("\n".join(transcript_lines) + "\n", encoding="utf-8")
        entries = list(ClaudeHarness().read_transcript(transcript_path))
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].typed_text, "no, use pnpm")
        self.assertEqual(entries[0].timestamp_text, "2026-12-07T10:00:00.000Z")
        self.assertEqual(entries[0].working_directory, "/home/me/shop")
        self.assertEqual(entries[0].session_id, "abc-123")
        self.assertEqual(entries[1].typed_text, "")
        self.assertEqual(entries[1].working_directory, "/home/me/shop")

    def test_a_missing_transcript_reads_as_empty(self) -> None:
        """A transcript deleted between listing and reading yields nothing."""
        entries = list(ClaudeHarness().read_transcript(self.folder / "gone.jsonl"))
        self.assertEqual(entries, [])


if __name__ == "__main__":
    unittest.main()
