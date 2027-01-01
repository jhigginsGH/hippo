"""Tests for choosing a harness adapter, and for the Claude Code adapter's transcript reading."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Iterator, List, Mapping, Sequence
from unittest import mock

import harnesses
from harnesses import installers
from harnesses.base import Harness, HookInput, LoadedFiles, SessionOrigin, TranscriptEntry, join_phrases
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

    def test_one_harness_claims_the_hooks_that_name_none(self) -> None:
        """Hooks written before --harness existed have exactly one adapter to go to."""
        claiming_names: list[str] = []
        for harness in harnesses.all_harnesses():
            if harness.claims_unnamed_hooks:
                claiming_names.append(harness.name)
        self.assertEqual(claiming_names, ["claude"])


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


class MadeUpHarness(Harness):
    """A harness that shares no hook name, output shape or file-loading rule with Claude Code."""

    name = "made-up"
    display_name = "Made Up"

    def is_running(self) -> bool:
        """Never mark the environment, as a harness need not.

        Returns:
            Always False.
        """
        return False

    def config_folder(self) -> Path:
        """Keep the configuration in the folder a test names.

        Returns:
            The folder MADE_UP_FOLDER names.

        Raises:
            KeyError: When MADE_UP_FOLDER is not set.
        """
        return Path(os.environ["MADE_UP_FOLDER"])

    def instructions_file(self) -> Path:
        """Use one rules file, in no particular format.

        Returns:
            The path of rules.txt in the configuration folder.

        Raises:
            KeyError: When MADE_UP_FOLDER is not set.
        """
        return self.config_folder() / "rules.txt"

    def loaded_files(self, start_path: Path) -> LoadedFiles:
        """Load the start file and each file a `load <path>` line in it names, and none that those name.

        Args:
            start_path: The file to start from, which must exist.

        Returns:
            The files that load, and the named files that are missing.
        """
        line_counts: Dict[Path, int] = {}
        unloaded_paths: List[Path] = []
        start_text = start_path.read_text(encoding="utf-8")
        start_lines = start_text.splitlines()
        line_counts[start_path.resolve()] = len(start_lines)
        for start_line in start_lines:
            if not start_line.startswith("load "):
                continue
            named_path = Path(start_line[len("load ") :]).resolve()
            if named_path.is_file():
                named_text = named_path.read_text(encoding="utf-8")
                line_counts[named_path] = len(named_text.splitlines())
            else:
                unloaded_paths.append(named_path)
        return LoadedFiles(line_counts=line_counts, unloaded_paths=unloaded_paths)

    def loading_fix(self, core_file_names: Sequence[str]) -> str:
        """Point at the rules file, which names every file to load.

        Args:
            core_file_names: The core files that do not load, at least one.

        Returns:
            The instruction, without its closing period.
        """
        return f"Add a load line to rules.txt for {join_phrases(core_file_names)}"

    def parse_hook_input(self, raw_input: Mapping[str, object]) -> HookInput:
        """Read this harness's own event and field names.

        Args:
            raw_input: The JSON object the hook received.

        Returns:
            What the input says, in Hippo's terms.
        """
        origin: SessionOrigin = "other"
        if raw_input.get("why") == "opened":
            origin = "launched"
        elif raw_input.get("why") == "reopened":
            origin = "resumed"
        return HookInput(
            is_session_start=raw_input.get("event") == "session.begin",
            origin=origin,
            working_directory=str(raw_input.get("folder", "")),
        )

    def remember_session(self, raw_input: Mapping[str, object]) -> None:
        """Keep nothing.

        Args:
            raw_input: The JSON object the hook received.
        """

    def session_model(self) -> str:
        """Record no model.

        Returns:
            Always an empty string.
        """
        return ""

    def session_start_output(self, notice: str, context_text: str) -> Dict[str, object]:
        """Use this harness's own output fields.

        Args:
            notice: The line to show the user, or an empty string.
            context_text: The session-start block for the agent.

        Returns:
            The hook output, ready for json.dumps.
        """
        return {"banner": notice, "memory": context_text}

    def precompact_output(self, instructions: str) -> str:
        """Print the instructions as they are.

        Args:
            instructions: Hippo's instructions for the compaction summary.

        Returns:
            The same text.
        """
        return instructions

    def memory_folder(self) -> Path:
        """Keep memory files with the configuration.

        Returns:
            The configuration folder.

        Raises:
            KeyError: When MADE_UP_FOLDER is not set.
        """
        return self.config_folder()

    def memory_files(self) -> List[Path]:
        """Keep no memory files.

        Returns:
            Always an empty list.
        """
        return []

    def transcript_files(self) -> List[Path]:
        """Keep no transcripts.

        Returns:
            Always an empty list.
        """
        return []

    def is_excluded_transcript(self, transcript_path: Path, excluded_names: List[str]) -> bool:
        """Exclude nothing, since there are no transcripts.

        Args:
            transcript_path: The transcript to check.
            excluded_names: Casefolded project folder names that are never scanned.

        Returns:
            Always False.
        """
        return False

    def read_transcript(self, transcript_path: Path) -> Iterator[TranscriptEntry]:
        """Read nothing, since there are no transcripts.

        Args:
            transcript_path: The transcript to read.

        Returns:
            An iterator with no entries.
        """
        return iter([])


class OtherHarnessTests(VaultTestCase):
    """A harness that works differently from Claude Code is supported by its adapter alone."""

    def setUp(self) -> None:
        """List the made-up harness beside Claude Code, and give the vault a project hub."""
        super().setUp()
        os.environ["MADE_UP_FOLDER"] = str(self.workspace)
        classes_patch = mock.patch.object(harnesses, "HARNESS_CLASSES", [ClaudeHarness, MadeUpHarness])
        classes_patch.start()
        self.addCleanup(classes_patch.stop)
        self.project = self.workspace / "sample-dir"
        self.project.mkdir()
        self.git(self.project, "init", "-q")
        self.git(self.project, "remote", "add", "origin", "https://github.com/someone/sample-app.git")
        hub_meta: dict[str, hippo.JsonValue] = {"title": "Sample App", "type": "hub", "repo": ["github.com/someone/sample-app"]}
        self.write_node("hippo/hubs/sample-app.md", hub_meta, "Intent: track books.\n")
        self.write_rules([])

    def run_session_start(self, why: str) -> dict[str, str]:
        """Run `hippo context` as the made-up harness's hook does.

        Args:
            why: Why the session began, in the made-up harness's words.

        Returns:
            The hook output, parsed from JSON.
        """
        raw_input = json.dumps({"event": "session.begin", "why": why, "folder": str(self.project)})
        result = self.run_cli("context", "--harness", "made-up", stdin_text=raw_input)
        self.assertEqual(result.exit_code, 0, result.errors)
        hook_output: dict[str, str] = json.loads(result.output)
        return hook_output

    def test_a_launched_session_gets_its_own_output_and_notice(self) -> None:
        """Its own event name is recognized, and its own folder field finds the project hub."""
        hook_output = self.run_session_start("opened")
        self.assertEqual(sorted(hook_output), ["banner", "memory"])
        self.assertTrue(hook_output["banner"].startswith("Hippo loaded"), hook_output["banner"])
        self.assertIn("project hub Sample App", hook_output["banner"])
        self.assertIn("Intent: track books.", hook_output["memory"])

    def test_a_resumed_session_gets_the_notice_without_the_hub(self) -> None:
        """Its own word for a resumed session skips what the transcript already holds."""
        hook_output = self.run_session_start("reopened")
        self.assertTrue(hook_output["banner"].startswith("Hippo loaded"), hook_output["banner"])
        self.assertNotIn("Intent: track books.", hook_output["memory"])

    def test_a_session_begun_another_way_gets_the_hub_without_the_notice(self) -> None:
        """A session that was neither launched nor resumed shows me nothing."""
        hook_output = self.run_session_start("wiped")
        self.assertEqual(hook_output["banner"], "")
        self.assertIn("Intent: track books.", hook_output["memory"])

    def test_a_hook_that_names_no_harness_goes_to_the_one_that_claims_it(self) -> None:
        """Which harness older hooks belong to is the adapters' to say, not the CLI's."""
        raw_input = json.dumps({"event": "session.begin", "why": "opened", "folder": str(self.project)})
        with mock.patch.object(ClaudeHarness, "claims_unnamed_hooks", False):
            with mock.patch.object(MadeUpHarness, "claims_unnamed_hooks", True):
                result = self.run_cli("context", stdin_text=raw_input)
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(sorted(json.loads(result.output)), ["banner", "memory"])

    def test_a_hook_that_names_no_harness_is_refused_when_none_claims_it(self) -> None:
        """The CLI never guesses a harness."""
        with mock.patch.object(ClaudeHarness, "claims_unnamed_hooks", False):
            result = self.run_cli("context", stdin_text="{}")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("--harness", result.errors)
        self.assertEqual(result.output, "")

    def test_a_missing_vault_is_reported_in_its_own_output(self) -> None:
        """The notice that Hippo did not load takes the harness's own shape too."""
        os.environ["HIPPO_HOME"] = str(self.workspace / "no-such-vault")
        hook_output = self.run_session_start("opened")
        self.assertTrue(hook_output["banner"].startswith("Hippo not loaded"), hook_output["banner"])

    def write_rules(self, core_file_names: List[str]) -> None:
        """Write the made-up harness's rules file.

        Args:
            core_file_names: The core files it loads, by name.
        """
        rule_lines: List[str] = []
        for file_name in core_file_names:
            core_file = self.vault / "hippo" / "core" / file_name
            rule_lines.append(f"load {core_file}")
        (self.workspace / "rules.txt").write_text("\n".join(rule_lines) + "\n", encoding="utf-8")

    def test_core_files_loaded_by_its_own_rule_print_no_warning(self) -> None:
        """Files the harness loads without any `@` import count as loaded."""
        for file_name in ("index.md", "style.md"):
            (self.vault / "hippo" / "core" / file_name).write_text("# Mine\n", encoding="utf-8")
        self.write_rules(["index.md", "style.md"])
        hook_output = self.run_session_start("opened")
        self.assertNotIn("not loading", hook_output["memory"])

    def test_an_unloaded_core_index_is_reported_without_mentioning_imports(self) -> None:
        """The fix for lost core rules is worded for any harness, since one may have no imports."""
        hook_output = self.run_session_start("opened")
        self.assertIn("core rules", hook_output["memory"])
        self.assertIn("bootstrap.py", hook_output["memory"])
        self.assertNotIn("import", hook_output["memory"])

    def test_an_unloaded_core_file_is_reported_with_its_own_fix(self) -> None:
        """An `@` import this harness ignores loads nothing, and the warning says what would."""
        core_index = self.vault / "hippo" / "core" / "index.md"
        core_index.write_text("@style.md\n", encoding="utf-8")
        (self.vault / "hippo" / "core" / "style.md").write_text("# Mine\n", encoding="utf-8")
        self.write_rules(["index.md"])
        hook_output = self.run_session_start("opened")
        self.assertIn(
            "Hippo writing style rules are not loading. Add a load line to rules.txt for style.md, and tell the user.",
            hook_output["memory"],
        )

    def write_core_index_loading(self, loading_line: str, line_count: int) -> None:
        """Write a short core index that brings in one long rules file.

        Args:
            loading_line: The line that brings the file in, with `{path}` for the file's path.
            line_count: How many lines the rules file has.
        """
        core_folder = self.vault / "hippo" / "core"
        rules_file = core_folder / "my-rules.md"
        rules_file.write_text("rule\n" * line_count, encoding="utf-8")
        index_text = loading_line.replace("{path}", str(rules_file)) + "\n"
        (core_folder / "index.md").write_text(index_text, encoding="utf-8")

    def test_lint_counts_what_claude_code_imports_in_and_outside_a_session(self) -> None:
        """The line budget gives one answer in a plain terminal, in CI and inside a session."""
        self.write_core_index_loading("@my-rules.md", 220)
        outside_result = self.run_cli("lint")
        self.assertIn("core is over its line budget: 221 lines loaded, budget 200", outside_result.output)
        os.environ["CLAUDECODE"] = "1"
        inside_result = self.run_cli("lint")
        self.assertEqual(inside_result.output, outside_result.output)

    def test_lint_counts_the_harness_that_loads_the_most(self) -> None:
        """A core index that only another harness loads too much from is over budget everywhere."""
        self.write_core_index_loading("load {path}", 220)
        result = self.run_cli("lint")
        self.assertIn("core is over its line budget: 221 lines loaded, budget 200", result.output)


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

    def test_unrecorded_session_fields_come_from_the_transcripts_path(self) -> None:
        """Claude Code names a transcript after its session, in a folder for its project."""
        project_folder = self.folder / "-home-me-shop"
        project_folder.mkdir()
        transcript_path = project_folder / "abc-123.jsonl"
        transcript_path.write_text(json.dumps({"type": "user"}) + "\n", encoding="utf-8")
        entries = list(ClaudeHarness().read_transcript(transcript_path))
        self.assertEqual(entries[0].session_id, "abc-123")
        self.assertEqual(entries[0].working_directory, "")
        self.assertEqual(entries[0].fallback_project_name, "-home-me-shop")

    def test_a_missing_transcript_reads_as_empty(self) -> None:
        """A transcript deleted between listing and reading yields nothing."""
        entries = list(ClaudeHarness().read_transcript(self.folder / "gone.jsonl"))
        self.assertEqual(entries, [])


if __name__ == "__main__":
    unittest.main()
