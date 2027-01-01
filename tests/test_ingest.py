"""Tests for the read-only helpers that /hippo-ingest relies on."""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
from unittest import mock

from tests.support import VaultTestCase, hippo


class AutoMemoryTests(VaultTestCase):
    """`hippo auto-memory` lists this machine's auto memory files."""

    def write_memory(self, project_folder: str, file_name: str) -> Path:
        """Create one auto memory file under the test Claude config folder.

        Args:
            project_folder: The project's folder name under `projects/`.
            file_name: The memory file's name.

        Returns:
            The path of the file.
        """
        memory_folder = self.claude_home / "projects" / project_folder / "memory"
        memory_folder.mkdir(parents=True, exist_ok=True)
        memory_path = memory_folder / file_name
        memory_path.write_text("---\nname: example\n---\n\nA fact.\n", encoding="utf-8")
        return memory_path

    def test_lists_memory_files_of_every_project(self) -> None:
        """Each project's memory files are printed with their full paths."""
        first_path = self.write_memory("-home-me-alpha", "use-pnpm.md")
        second_path = self.write_memory("-home-me-beta", "branch-names.md")
        result = self.run_cli("auto-memory")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn(first_path.as_posix(), result.output)
        self.assertIn(second_path.as_posix(), result.output)
        self.assertIn("2 auto memory files", result.output)

    def test_lists_the_memory_index_too(self) -> None:
        """MEMORY.md can hold facts of its own, so it is listed with the rest."""
        self.write_memory("-home-me-alpha", "MEMORY.md")
        self.write_memory("-home-me-alpha", "use-pnpm.md")
        result = self.run_cli("auto-memory")
        self.assertIn("MEMORY.md", result.output)
        self.assertIn("2 auto memory files", result.output)

    def test_reports_none_when_no_memory_exists(self) -> None:
        """A machine with no auto memory gets a plain statement, not an error."""
        result = self.run_cli("auto-memory")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("0 auto memory files", result.output)

    def test_leaves_memory_files_untouched(self) -> None:
        """Listing never edits or deletes auto memory."""
        memory_path = self.write_memory("-home-me-alpha", "use-pnpm.md")
        content_before = memory_path.read_text(encoding="utf-8")
        self.run_cli("auto-memory")
        self.assertEqual(memory_path.read_text(encoding="utf-8"), content_before)


SECONDS_PER_DAY = 24 * 3600


class TranscriptScanTests(VaultTestCase):
    """`hippo transcript-scan` prints my own lines that read like corrections."""

    def user_entry(self, text: str, working_directory: str = "/home/me/alpha") -> dict[str, hippo.JsonValue]:
        """Build a transcript entry for a message I typed.

        Args:
            text: The message text.
            working_directory: The directory the session ran in.

        Returns:
            The entry in the form Claude Code records.
        """
        return {
            "type": "user",
            "isSidechain": False,
            "cwd": working_directory,
            "sessionId": "0123456789abcdef",
            "timestamp": "2026-12-07T10:00:00.000Z",
            "promptSource": "typed",
            "message": {"role": "user", "content": text},
        }

    def write_session(
        self,
        entries: list[dict[str, hippo.JsonValue]],
        project_folder: str = "-home-me-alpha",
        file_name: str = "session.jsonl",
    ) -> Path:
        """Write a session transcript under the test Claude config folder.

        Args:
            entries: The transcript entries, oldest first.
            project_folder: The project's folder name under `projects/`.
            file_name: The transcript's file name.

        Returns:
            The path of the transcript.
        """
        project_path = self.claude_home / "projects" / project_folder
        project_path.mkdir(parents=True, exist_ok=True)
        transcript_lines: list[str] = []
        for entry in entries:
            transcript_lines.append(json.dumps(entry))
        transcript_path = project_path / file_name
        transcript_path.write_text("\n".join(transcript_lines) + "\n", encoding="utf-8")
        return transcript_path

    def test_prints_a_correction_with_its_project_and_date(self) -> None:
        """A line that reads like a correction is shown with where and when."""
        self.write_session([self.user_entry("no, use pnpm here, never npm")])
        result = self.run_cli("transcript-scan")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("no, use pnpm here, never npm", result.output)
        self.assertIn("2026-12-07", result.output)
        self.assertIn("alpha", result.output)
        self.assertIn("1 candidate line", result.output)

    def test_ignores_ordinary_requests(self) -> None:
        """A message with no trigger phrase is not shown."""
        self.write_session([self.user_entry("add a login page to the site")])
        result = self.run_cli("transcript-scan")
        self.assertNotIn("login page", result.output)
        self.assertIn("0 candidate lines", result.output)

    def test_reads_only_what_i_typed(self) -> None:
        """Assistant text, tool results, subagent lines and wrapped blocks are skipped."""
        assistant_entry: dict[str, hippo.JsonValue] = {
            "type": "assistant",
            "timestamp": "2026-12-07T10:00:00.000Z",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "I told you so, again"}]},
        }
        tool_result_entry = self.user_entry("placeholder")
        tool_result_entry["message"] = {
            "role": "user",
            "content": [{"type": "tool_result", "content": "from now on always use tabs"}],
        }
        subagent_entry = self.user_entry("I told you to use tabs in the subagent")
        subagent_entry["isSidechain"] = True
        wrapped_entry = self.user_entry("<task-notification>again and again</task-notification>")
        self.write_session([assistant_entry, tool_result_entry, subagent_entry, wrapped_entry])
        result = self.run_cli("transcript-scan")
        self.assertIn("0 candidate lines", result.output)

    def test_skips_text_i_did_not_type(self) -> None:
        """An accepted suggestion, a system prompt and an SDK prompt were not typed by me."""
        suggestion_entry = self.user_entry("from now on use tabs, as suggested")
        suggestion_entry["promptSource"] = "suggestion_accepted"
        system_entry = self.user_entry("again: the background task finished")
        system_entry["promptSource"] = "system"
        sdk_entry = self.user_entry("I told you to use tabs, from a script")
        sdk_entry["promptSource"] = "sdk"
        self.write_session([suggestion_entry, system_entry, sdk_entry])
        result = self.run_cli("transcript-scan")
        self.assertIn("0 candidate lines", result.output)

    def test_reads_lines_from_before_prompt_sources_were_recorded(self) -> None:
        """An older entry with no prompt source but a human origin counts as typed."""
        older_entry = self.user_entry("from now on use spaces")
        older_entry.pop("promptSource")
        older_entry["origin"] = {"kind": "human"}
        self.write_session([older_entry])
        result = self.run_cli("transcript-scan")
        self.assertIn("from now on use spaces", result.output)

    def test_reads_text_blocks_of_a_typed_message(self) -> None:
        """A typed message stored as a list of text blocks is still read."""
        entry = self.user_entry("placeholder")
        entry["message"] = {"role": "user", "content": [{"type": "text", "text": "from now on use tabs"}]}
        self.write_session([entry])
        result = self.run_cli("transcript-scan")
        self.assertIn("from now on use tabs", result.output)

    def test_skips_excluded_projects(self) -> None:
        """A project named in the exclude list is never scanned, whatever its case."""
        self.exclude_project("Client-Work")
        self.write_session(
            [self.user_entry("I told you to use tabs", working_directory="/home/me/client-work")],
            project_folder="-home-me-client-work",
        )
        result = self.run_cli("transcript-scan")
        self.assertNotIn("use tabs", result.output)
        self.assertIn("0 candidate lines", result.output)

    def exclude_project(self, project_name: str) -> None:
        """Name one project in the vault's transcript exclude list.

        Args:
            project_name: The project's folder name, as I would write it in the settings.
        """
        self.write_excluded_projects(json.dumps({"transcript_scan_excluded_projects": [project_name]}))

    def write_excluded_projects(self, file_text: str) -> None:
        """Write the vault's transcript exclude list.

        Args:
            file_text: The file's whole content.
        """
        setting_path = self.vault / "config/my-settings/transcript-scan-excluded-projects.json"
        setting_path.parent.mkdir(parents=True, exist_ok=True)
        setting_path.write_text(file_text, encoding="utf-8")

    def test_unreadable_exclude_list_stops_the_scan(self) -> None:
        """A typing mistake in the exclude list never lets an excluded project be scanned."""
        self.write_session([self.user_entry("I told you to use tabs")])
        broken_texts = [
            '{"transcript_scan_excluded_projects": ["client-work",]}',
            '{"transcript_scan_excluded_projects": "client-work"}',
            '{"transcript_scan_excluded_projects": [1]}',
            '{"excluded": ["client-work"]}',
            "",
        ]
        for broken_text in broken_texts:
            with self.subTest(broken_text):
                self.write_excluded_projects(broken_text)
                result = self.run_cli("transcript-scan")
                self.assertEqual(result.exit_code, 2)
                self.assertIn("transcript-scan-excluded-projects.json", result.errors)
                self.assertNotIn("use tabs", result.output)

    def test_skips_sessions_in_a_subfolder_of_an_excluded_project(self) -> None:
        """A session in a subfolder or worktree of an excluded project is skipped too."""
        self.exclude_project("client-work")
        self.write_session(
            [self.user_entry("I told you to use tabs", working_directory="/home/me/client-work/src")],
            project_folder="-home-me-client-work-src",
        )
        worktree_folder = "C:\\Users\\me\\client-work\\.claude\\worktrees\\feature-x"
        self.write_session(
            [self.user_entry("from now on use spaces", working_directory=worktree_folder)],
            project_folder="C--Users-me-client-work--claude-worktrees-feature-x",
        )
        result = self.run_cli("transcript-scan")
        self.assertIn("0 candidate lines", result.output)

    def test_skips_a_whole_session_that_enters_an_excluded_project(self) -> None:
        """Lines read before the session moved into an excluded project are dropped too."""
        self.exclude_project("client-work")
        self.write_session([
            self.user_entry("I told you to use tabs", working_directory="/home/me/alpha"),
            self.user_entry("from now on use spaces", working_directory="/home/me/client-work"),
        ])
        result = self.run_cli("transcript-scan")
        self.assertNotIn("use tabs", result.output)
        self.assertIn("0 candidate lines", result.output)

    def test_withholds_lines_that_look_like_secrets(self) -> None:
        """A matching line holding a secret-shaped string is counted, not printed."""
        secret_text = "I told you the key is ghp_" + "a" * 36
        self.write_session([self.user_entry(secret_text)])
        result = self.run_cli("transcript-scan")
        self.assertNotIn("ghp_", result.output)
        self.assertIn("1 line withheld", result.output)

    def test_skips_lines_older_than_the_window(self) -> None:
        """Only lines from the last --days days are shown."""
        old_entry = self.user_entry("I told you to use tabs")
        old_entry["timestamp"] = "2026-10-01T10:00:00.000Z"
        self.write_session([old_entry, self.user_entry("from now on use spaces")])
        result = self.run_cli("transcript-scan", "--days", "7")
        self.assertNotIn("use tabs", result.output)
        self.assertIn("from now on use spaces", result.output)

    def test_starts_from_the_recorded_mark(self) -> None:
        """After --mark-scanned, only lines typed after that moment are shown."""
        before_entry = self.user_entry("I told you to use tabs")
        before_entry["timestamp"] = "2026-12-07T09:59:59.000Z"
        after_entry = self.user_entry("from now on use spaces")
        after_entry["timestamp"] = "2026-12-07T10:00:01.000Z"
        self.write_session([before_entry, after_entry])
        mark_result = self.run_cli("transcript-scan", "--mark-scanned", "2026-12-07T10:00:00+00:00")
        self.assertEqual(mark_result.exit_code, 0, mark_result.errors)
        result = self.run_cli("transcript-scan")
        self.assertNotIn("use tabs", result.output)
        self.assertIn("from now on use spaces", result.output)

    def test_a_line_without_a_working_directory_names_its_transcripts_folder(self) -> None:
        """The harness's own name for the project stands in for an unrecorded working directory."""
        entry = self.user_entry("from now on use spaces")
        del entry["cwd"]
        self.write_session([entry], project_folder="-home-me-beta")
        result = self.run_cli("transcript-scan")
        self.assertIn("  -home-me-beta  (session 01234567", result.output)

    def test_mark_stays_out_of_the_synced_vault(self) -> None:
        """The mark belongs to this machine, so it never shows up as a vault change."""
        self.run_cli("transcript-scan", "--mark-scanned", "2026-12-07T10:00:00+00:00")
        changed_files = self.git(self.vault, "status", "--porcelain", "--ignored")
        self.assertEqual(changed_files, "")

    def test_rejects_a_mark_that_is_not_a_timestamp(self) -> None:
        """A malformed mark is refused and nothing is recorded."""
        result = self.run_cli("transcript-scan", "--mark-scanned", "yesterday")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("timestamp", result.errors)

    def test_prints_the_mark_to_record_afterwards(self) -> None:
        """The scan ends by naming the --mark-scanned value that covers it."""
        self.write_session([self.user_entry("from now on use spaces")])
        result = self.run_cli("transcript-scan")
        self.assertIn("--mark-scanned ", result.output)

    def test_a_days_scan_does_not_offer_to_move_the_mark(self) -> None:
        """A --days scan ignores the mark, so recording it could skip lines it never showed."""
        self.write_session([self.user_entry("from now on use spaces")])
        result = self.run_cli("transcript-scan", "--days", "7")
        self.assertIn("from now on use spaces", result.output)
        self.assertNotIn("--mark-scanned ", result.output)

    def test_skips_lines_without_a_timestamp(self) -> None:
        """A line that cannot be placed in time would come back in every scan, so it is left out."""
        undated_entry = self.user_entry("from now on use spaces")
        undated_entry.pop("timestamp")
        self.write_session([undated_entry])
        result = self.run_cli("transcript-scan")
        self.assertIn("0 candidate lines", result.output)

    def test_a_capped_scan_shows_the_oldest_lines_and_marks_only_up_to_them(self) -> None:
        """Past the cap, the newest lines wait for the next scan: the mark stops a second before the first of them."""
        entries: list[dict[str, hippo.JsonValue]] = []
        for hour in (12, 10, 11):
            entry = self.user_entry(f"from now on rule {hour}")
            entry["timestamp"] = f"2026-12-07T{hour}:00:00+00:00"
            entries.append(entry)
        self.write_session(entries)
        with mock.patch.object(hippo, "TRANSCRIPT_CANDIDATE_LIMIT", 2):
            result = self.run_cli("transcript-scan")
        self.assertIn("rule 10", result.output)
        self.assertIn("rule 11", result.output)
        self.assertNotIn("rule 12", result.output)
        self.assertIn("--mark-scanned 2026-12-07T11:59:59+00:00", result.output)

    def test_a_capped_scan_loses_no_line_that_shares_the_last_shown_moment(self) -> None:
        """An unshown line typed in the same second as the last shown one comes up next time."""
        entries: list[dict[str, hippo.JsonValue]] = []
        for label, moment in (("first", "10:00:00"), ("second", "11:00:00"), ("third", "11:00:00")):
            entry = self.user_entry(f"from now on rule {label}")
            entry["timestamp"] = f"2026-12-07T{moment}.000Z"
            entries.append(entry)
        self.write_session(entries)
        with mock.patch.object(hippo, "TRANSCRIPT_CANDIDATE_LIMIT", 2):
            first_result = self.run_cli("transcript-scan")
        output_parts = first_result.output.split("--mark-scanned ")
        mark_tail = output_parts[1]
        mark_text = mark_tail.strip()
        self.run_cli("transcript-scan", "--mark-scanned", mark_text)
        second_result = self.run_cli("transcript-scan")
        self.assertIn("rule second", second_result.output)
        self.assertIn("rule third", second_result.output)
        self.assertNotIn("rule first", second_result.output)

    def test_names_a_single_unshown_line_in_the_singular(self) -> None:
        """One line past the cap is reported as one line."""
        entries: list[dict[str, hippo.JsonValue]] = []
        for hour in (10, 11, 12):
            entry = self.user_entry(f"from now on rule {hour}")
            entry["timestamp"] = f"2026-12-07T{hour}:00:00+00:00"
            entries.append(entry)
        self.write_session(entries)
        with mock.patch.object(hippo, "TRANSCRIPT_CANDIDATE_LIMIT", 2):
            result = self.run_cli("transcript-scan")
        self.assertIn("1 newer candidate line is not shown", result.output)

    def test_keeps_the_mark_out_of_an_enclosing_repository(self) -> None:
        """A vault folder that is not itself a repository gets no mark, even inside another repository."""
        nested_vault = self.vault / "nested"
        nested_vault.mkdir()
        with mock.patch.dict(os.environ, {"HIPPO_HOME": str(nested_vault)}):
            result = self.run_cli("transcript-scan", "--mark-scanned", "2026-12-07T10:00:00+00:00")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("not a git repository", result.errors)
        enclosing_mark = self.vault / ".git" / hippo.TRANSCRIPT_MARK_FILE_NAME
        self.assertFalse(enclosing_mark.exists())

    def test_rejects_a_mark_in_the_future(self) -> None:
        """A mark later than now would skip lines not yet typed, so it is refused."""
        result = self.run_cli("transcript-scan", "--mark-scanned", "2999-01-01T00:00:00+00:00")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("future", result.errors)

    def test_an_ingest_commit_does_not_move_the_window(self) -> None:
        """An ingest on another machine, or one without a scan, leaves this machine's lines due."""
        self.git(self.vault, "commit", "-q", "--allow-empty", "-m", "chore(ingest): consolidate 1 capture")
        self.write_session([self.user_entry("from now on use spaces")])
        result = self.run_cli("transcript-scan")
        self.assertIn("from now on use spaces", result.output)

    def test_shortens_a_long_line(self) -> None:
        """A long message is cut so pasted material is not reproduced in full."""
        long_text = "I told you to use tabs. " + "x" * 2000
        self.write_session([self.user_entry(long_text)])
        result = self.run_cli("transcript-scan")
        self.assertIn("I told you to use tabs.", result.output)
        self.assertNotIn("x" * 600, result.output)

    def test_survives_a_damaged_transcript(self) -> None:
        """Lines that are not JSON are skipped and the rest is still read."""
        transcript_path = self.write_session([self.user_entry("from now on use spaces")])
        with open(transcript_path, "a", encoding="utf-8") as transcript_file:
            transcript_file.write("{not json\n[1, 2]\n")
        result = self.run_cli("transcript-scan")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("from now on use spaces", result.output)

    def test_skips_transcripts_not_modified_in_the_window(self) -> None:
        """A transcript file last written before the window is not opened."""
        transcript_path = self.write_session([self.user_entry("from now on use spaces")])
        # The line itself is inside the window, so only the file's age can keep it out.
        fixed_moment = hippo.current_time()
        long_ago = fixed_moment.timestamp() - 400 * SECONDS_PER_DAY
        os.utime(transcript_path, (long_ago, long_ago))
        result = self.run_cli("transcript-scan", "--days", "7")
        self.assertIn("0 candidate lines", result.output)

    def test_rejects_a_mark_later_than_the_clock(self) -> None:
        """A mark after the CLI's clock, even one already past in real time, is refused."""
        fixed_moment = hippo.current_time()
        one_day = datetime.timedelta(days=1)
        later_moment = fixed_moment + one_day
        result = self.run_cli("transcript-scan", "--mark-scanned", later_moment.isoformat())
        self.assertEqual(result.exit_code, 2)
        self.assertIn("in the future", result.errors)


class StatusIngestTests(VaultTestCase):
    """`hippo status` recognizes the ingest commit."""

    def test_ingest_commit_is_found_whatever_the_grep_pattern_type(self) -> None:
        """A user's grep.patternType setting does not hide the ingest commit."""
        self.git(self.vault, "config", "grep.patternType", "perl")
        self.git(self.vault, "commit", "-q", "--allow-empty", "-m", "chore(ingest): consolidate inbox")
        commit_date = self.git(self.vault, "log", "-1", "--format=%cs")
        result = self.run_cli("status")
        self.assertIn(f"Last consolidation: {commit_date}", result.output)

    def test_conventional_ingest_commit_counts_as_a_consolidation(self) -> None:
        """A `chore(ingest):` commit sets the last consolidation date."""
        self.git(self.vault, "commit", "-q", "--allow-empty", "-m", "chore(ingest): consolidate inbox")
        commit_date = self.git(self.vault, "log", "-1", "--format=%cs")
        result = self.run_cli("status")
        self.assertIn(f"Last consolidation: {commit_date}", result.output)
