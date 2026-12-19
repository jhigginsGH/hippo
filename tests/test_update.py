"""Tests for the version notice and `hippo update`."""

from __future__ import annotations

import io
import json
import threading
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from unittest import mock

from harnesses.claude import ClaudeHarness
from tests.support import CommandResult, VaultTestCase, hippo

PACKAGE_URL = hippo.RELEASE_DOWNLOAD_PREFIX + "v1.1.0/hippo.zip"


class FakeReleaseServer:
    """Stands in for GitHub at `download`, the only place Hippo makes HTTP requests, for every update test."""

    def __init__(self) -> None:
        """Start with nothing published and every request answered."""
        # What each published address serves.
        self.responses: Dict[str, bytes] = {}
        # Each request's address and the timeout it was given, in order.
        self.requests: List[Tuple[str, float]] = []
        # An error every request raises, as when offline, or None.
        self.failure: Optional[hippo.HippoError] = None
        # An event each request waits on until it is set, like a lookup the socket timeout cannot stop, or None.
        self.hang_until: Optional[threading.Event] = None

    def publish(
        self, version: str, package: bytes = b"", package_url: str = PACKAGE_URL, notes: str = "Adds a thing."
    ) -> None:
        """Publish a release as GitHub's latest.

        Args:
            version: The release's tag.
            package: The zip it serves.
            package_url: Where the release says its zip is.
            notes: The release notes.
        """
        assets = [{"name": hippo.RELEASE_PACKAGE_NAME, "browser_download_url": package_url}]
        release = {"tag_name": version, "body": notes, "assets": assets}
        self.responses[hippo.LATEST_RELEASE_URL] = json.dumps(release).encode("utf-8")
        self.responses[package_url] = package

    def download(self, url: str, timeout_seconds: float = hippo.DOWNLOAD_TIMEOUT_SECONDS) -> bytes:
        """Answer one request, as `hippo.download` would.

        Args:
            url: The address asked for.
            timeout_seconds: The timeout the caller gave, recorded for the tests.

        Returns:
            The file published at that address.

        Raises:
            HippoError: When a failure is set or nothing is published there.
        """
        self.requests.append((url, timeout_seconds))
        if self.hang_until is not None:
            self.hang_until.wait()
        if self.failure is not None:
            raise self.failure
        if url not in self.responses:
            raise hippo.HippoError(f"could not fetch {url}: HTTP Error 404: Not Found")
        return self.responses[url]

    def lookup_count(self) -> int:
        """Count the lookups of the latest release.

        Returns:
            How many requests asked for it.
        """
        lookups = 0
        for url, _timeout_seconds in self.requests:
            if url == hippo.LATEST_RELEASE_URL:
                lookups += 1
        return lookups


class UpdateTestCase(VaultTestCase):
    """A vault made from the template at version 1.0.0, with no network."""

    def setUp(self) -> None:
        """Install version 1.0.0 in the vault and commit it."""
        super().setUp()
        self.installed_files = {
            "VERSION": b"1.0.0\n",
            "bin/tool.py": b"old tool\n",
            "bin/retired.py": b"retired\n",
            "config/settings.json": b"{}\n",
        }
        for path_text, content in self.installed_files.items():
            hippo.write_bytes(self.vault / path_text, content)
        hippo.write_bytes(self.vault / hippo.FILE_LIST_PATH, self.file_list(self.installed_files))
        self.commit_all()
        self.new_files = {
            "VERSION": b"1.1.0\n",
            "bin/tool.py": b"new tool\n",
            "bin/added.py": b"added\n",
            "config/settings.json": b"{}\n",
        }
        # A safety net: no update test may start a real background process, such as a push.
        background_patch = mock.patch.object(hippo, "start_in_background")
        self.start_in_background = background_patch.start()
        self.addCleanup(background_patch.stop)
        self.server = FakeReleaseServer()
        download_patch = mock.patch.object(hippo, "download", side_effect=self.server.download)
        download_patch.start()
        self.addCleanup(download_patch.stop)

    def commit_all(self) -> None:
        """Commit everything in the vault."""
        self.git(self.vault, "add", "-A")
        self.git(self.vault, "commit", "-q", "-m", "chore: change")

    def file_list(self, files: dict[str, bytes]) -> bytes:
        """Build a release's list of its files.

        Args:
            files: Each file's path and content.

        Returns:
            The list, as JSON.
        """
        file_hashes: dict[str, str] = {}
        for path_text, content in files.items():
            file_hashes[path_text] = hippo.file_hash(content)
        return json.dumps({"files": file_hashes}).encode("utf-8")

    def package(self, file_list: bytes) -> bytes:
        """Zip the new version's files.

        Args:
            file_list: The list to put in the zip.

        Returns:
            The zip file.
        """
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as package:
            package.writestr(hippo.FILE_LIST_PATH, file_list)
            for path_text, content in self.new_files.items():
                package.writestr(path_text, content)
        return buffer.getvalue()

    def run_update(
        self, *arguments: str, version: str = "v1.1.0", package: bytes = b"", package_url: str = PACKAGE_URL
    ) -> CommandResult:
        """Run `hippo update` against a pretend release.

        Args:
            *arguments: Extra command-line arguments.
            version: The release's tag.
            package: The zip to serve, or empty for the new version's files.
            package_url: Where the release says its zip is.

        Returns:
            The exit code and captured output.
        """
        package_bytes = package or self.package(self.file_list(self.new_files))
        self.server.publish(version, package_bytes, package_url)
        return self.run_cli("update", *arguments)

    def read(self, path_text: str) -> bytes:
        """Read a vault file.

        Args:
            path_text: The path inside the vault.

        Returns:
            Its content.
        """
        return (self.vault / path_text).read_bytes()


class UpdateTests(UpdateTestCase):
    """`hippo update` replaces Hippo's own files and nothing else."""

    def test_unedited_files_are_replaced_added_and_removed(self) -> None:
        """The vault ends up with the new version's files, uncommitted."""
        result = self.run_update()
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.read("bin/tool.py"), b"new tool\n")
        self.assertEqual(self.read("bin/added.py"), b"added\n")
        self.assertFalse((self.vault / "bin/retired.py").exists())
        self.assertEqual(hippo.installed_version(self.vault), "1.1.0")
        self.assertEqual(self.read(hippo.FILE_LIST_PATH), self.file_list(self.new_files))
        self.assertNotEqual(self.git(self.vault, "status", "--porcelain"), "")

    def test_edited_file_is_kept_and_its_new_version_set_aside(self) -> None:
        """A file edited here that the release also changes is left to merge."""
        hippo.write_bytes(self.vault / "bin/tool.py", b"my tool\n")
        self.commit_all()
        result = self.run_update()
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.read("bin/tool.py"), b"my tool\n")
        self.assertIn("bin/tool.py  new version:", result.output)
        self.assertEqual(self.read(".git/hippo-update/bin/tool.py"), b"new tool\n")

    def test_edited_file_the_release_leaves_alone_is_not_mentioned(self) -> None:
        """An edit needs no merge when the release has nothing new for the file."""
        hippo.write_bytes(self.vault / "config/settings.json", b'{"update_check": false}\n')
        self.commit_all()
        result = self.run_update()
        self.assertEqual(self.read("config/settings.json"), b'{"update_check": false}\n')
        self.assertNotIn("config/settings.json", result.output)

    def test_edited_file_the_release_drops_is_kept(self) -> None:
        """A dropped file is deleted only when it was not edited."""
        hippo.write_bytes(self.vault / "bin/retired.py", b"mine\n")
        self.commit_all()
        result = self.run_update()
        self.assertEqual(self.read("bin/retired.py"), b"mine\n")
        self.assertIn("no longer part of Hippo", result.output)

    def test_file_of_mine_at_a_new_path_is_kept(self) -> None:
        """A release adding a file where one of mine is does not overwrite it."""
        hippo.write_bytes(self.vault / "bin/added.py", b"mine\n")
        self.commit_all()
        self.run_update()
        self.assertEqual(self.read("bin/added.py"), b"mine\n")

    def test_deleted_file_is_not_brought_back(self) -> None:
        """A Hippo file deleted here stays deleted, and is listed only when the release changes it."""
        (self.vault / "bin/tool.py").unlink()
        (self.vault / "config/settings.json").unlink()
        self.commit_all()
        result = self.run_update()
        self.assertFalse((self.vault / "bin/tool.py").exists())
        self.assertFalse((self.vault / "config/settings.json").exists())
        self.assertIn("bin/tool.py  new version:", result.output)
        self.assertNotIn("config/settings.json", result.output)

    def test_update_that_stops_partway_is_not_reported_as_installed(self) -> None:
        """The version changes last, so a failed write leaves the vault asking to update."""
        real_write_bytes = hippo.write_bytes

        def fail_on_tool(target_file: Path, content: bytes) -> None:
            """Write a file, unless it is the one that cannot be written.

            Args:
                target_file: The file to write.
                content: What to write.
            """
            if target_file.name == "tool.py":
                raise OSError("file is locked")
            real_write_bytes(target_file, content)

        with mock.patch.object(hippo, "write_bytes", side_effect=fail_on_tool):
            result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn("stopped partway", result.errors)
        self.assertEqual(hippo.installed_version(self.vault), "1.0.0")

    def test_windows_line_endings_are_not_an_edit(self) -> None:
        """A checkout that changed line endings still updates."""
        (self.vault / ".git/info/attributes").write_text("* -text\n", encoding="utf-8")
        hippo.write_bytes(self.vault / "bin/tool.py", b"old tool\r\n")
        self.commit_all()
        self.run_update()
        self.assertEqual(self.read("bin/tool.py"), b"new tool\n")

    def test_check_shows_notes_and_changes_nothing(self) -> None:
        """--check prints the release notes only."""
        result = self.run_update("--check")
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertIn("Adds a thing.", result.output)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def test_up_to_date_vault_is_left_alone(self) -> None:
        """The same or an older release changes nothing."""
        for version in ["v1.0.0", "v0.9.0"]:
            result = self.run_update(version=version)
            self.assertIn("up to date", result.output)
            self.assertEqual(self.read("bin/tool.py"), b"old tool\n")

    def test_uncommitted_changes_stop_the_update(self) -> None:
        """Uncommitted work is never mixed into an update."""
        hippo.write_bytes(self.vault / "bin/tool.py", b"unsaved\n")
        result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn("uncommitted", result.errors)
        self.assertEqual(self.read("bin/tool.py"), b"unsaved\n")

    def test_failed_git_check_stops_the_update(self) -> None:
        """When git cannot say whether the vault is clean, the update refuses rather than assume it is."""
        hippo.write_bytes(self.vault / ".git" / "index", b"not an index\n")
        result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn("could not check the vault for uncommitted changes", result.errors)
        self.assertEqual(self.read("bin/tool.py"), b"old tool\n")

    def test_vault_not_made_from_the_template_is_refused(self) -> None:
        """Without the file list there is no telling Hippo's files from the user's."""
        (self.vault / hippo.FILE_LIST_PATH).unlink()
        result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn("not made from the Hippo template", result.errors)


class UntrustedReleaseTests(UpdateTestCase):
    """A bad release changes nothing."""

    def assert_refused(self, result: CommandResult) -> None:
        """Check that an update failed and left the vault as it was.

        Args:
            result: The update's outcome.
        """
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def test_release_may_not_touch_the_users_files(self) -> None:
        """Knowledge, git's folder and anything outside the vault are out of reach."""
        unsafe_paths = [
            "hippo/nodes/mine.md",
            "hippo/core/me.md",
            "Hippo/core/me.md",
            "inbox/a.md",
            "archive/a.md",
            ".git/hooks/pre-commit",
            "bin/.GIT/config",
            "../outside.txt",
            "/outside.txt",
            "bin\\..\\..\\outside.txt",
            "C:/outside.txt",
        ]
        for unsafe_path in unsafe_paths:
            with self.subTest(unsafe_path):
                self.assertFalse(hippo.is_hippo_file(unsafe_path))
                self.new_files[unsafe_path] = b"bad\n"
                self.assert_refused(self.run_update())
                del self.new_files[unsafe_path]

    def test_release_may_update_hippos_rules(self) -> None:
        """The core rules are Hippo's own, though they sit beside the user's files."""
        self.assertTrue(hippo.is_hippo_file("hippo/core/index.md"))

    def test_file_not_matching_the_list_is_refused(self) -> None:
        """A file that differs from its hash means a damaged release."""
        file_list = self.file_list(self.new_files)
        self.new_files["bin/tool.py"] = b"tampered\n"
        self.assert_refused(self.run_update(package=self.package(file_list)))

    def test_release_whose_version_differs_from_its_tag_is_refused(self) -> None:
        """A mismatched VERSION file would make the vault update forever."""
        self.assert_refused(self.run_update(version="v1.2.0"))

    def test_package_that_is_not_a_zip_is_refused(self) -> None:
        """A damaged download is reported, not raised."""
        self.assert_refused(self.run_update(package=b"not a zip"))

    def test_package_from_elsewhere_is_refused(self) -> None:
        """Only the template's own release files are downloaded."""
        self.assert_refused(self.run_update(package_url="https://example.com/hippo.zip"))

    def test_link_leading_out_of_the_vault_is_refused(self) -> None:
        """A folder linked elsewhere is never written through."""
        outside = self.workspace / "outside"
        outside.mkdir()
        try:
            (self.vault / "linked").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks are not permitted here")
        self.commit_all()
        self.new_files["linked/file.txt"] = b"bad\n"
        self.assert_refused(self.run_update())
        self.assertFalse((outside / "file.txt").exists())


class UpdateNoticeTests(UpdateTestCase):
    """Every session start looks for a new version and mentions it in the same session."""

    def setUp(self) -> None:
        """Publish the installed version as the latest, unless a test says otherwise."""
        super().setUp()
        self.server.publish("v1.0.0")

    def notice(self) -> str:
        """Build the notice with the vault's settings.

        Returns:
            The notice, or an empty string.
        """
        settings = hippo.load_config(self.vault, "settings.json", hippo.default_settings())
        notice = hippo.update_notice(self.vault, settings)
        self.assertIsInstance(notice, str)
        return str(notice)

    def find_release(self, version: str) -> None:
        """Make the next lookups find a release.

        Args:
            version: The version the lookups find.
        """
        self.server.publish(version)

    def fail_lookup(self) -> None:
        """Make the next lookups fail, as they do offline."""
        self.server.failure = hippo.HippoError("could not fetch the latest release")

    def write_check(self, latest_version: str) -> None:
        """Write this machine's record of an earlier check.

        Args:
            latest_version: The newest version it found.
        """
        check_file = hippo.machine_file_path(self.vault, hippo.UPDATE_CHECK_FILE_NAME)
        check_text = json.dumps({"latest_version": latest_version})
        check_file.write_text(check_text, encoding="utf-8")

    def test_new_version_is_mentioned_in_the_session_that_finds_it(self) -> None:
        """The session whose lookup finds a newer version names it at once."""
        self.find_release("1.1.0")
        self.assertEqual(self.notice(), "Hippo 1.1.0 is available; run /hippo-update.")

    def test_lookup_waits_only_briefly(self) -> None:
        """Session start gives the lookup a short timeout, not the download one."""
        self.notice()
        self.assertEqual(self.server.requests, [(hippo.LATEST_RELEASE_URL, hippo.UPDATE_CHECK_TIMEOUT_SECONDS)])
        self.assertLess(hippo.UPDATE_CHECK_TIMEOUT_SECONDS, hippo.DOWNLOAD_TIMEOUT_SECONDS)

    def test_lookup_that_hangs_is_given_up_on_at_the_deadline(self) -> None:
        """A lookup stuck past the deadline, such as on a DNS lookup, does not hold up session start."""
        release_lookup = threading.Event()
        self.addCleanup(release_lookup.set)
        self.find_release("1.1.0")
        self.server.hang_until = release_lookup
        self.write_check("1.0.0")
        with mock.patch.object(hippo, "UPDATE_CHECK_TIMEOUT_SECONDS", 0.05):
            started_at = time.monotonic()
            notice = self.notice()
            waited_seconds = time.monotonic() - started_at
        self.assertEqual(notice, "")
        self.assertLess(waited_seconds, 1.0)
        self.assertEqual(hippo.read_update_check(self.vault)["latest_version"], "1.0.0")

    def test_lookup_runs_every_session(self) -> None:
        """Each session start looks again, even after a successful lookup the same day."""
        self.notice()
        self.notice()
        self.assertEqual(self.server.lookup_count(), 2)

    def test_successful_lookup_records_the_version(self) -> None:
        """A lookup that succeeds records the version it found, and nothing else."""
        self.find_release("1.2.0")
        self.notice()
        last_check = hippo.read_update_check(self.vault)
        self.assertEqual(last_check, {"latest_version": "1.2.0"})

    def test_failed_lookup_leaves_the_record_alone(self) -> None:
        """A lookup that fails leaves the record alone, and the next session looks again."""
        self.write_check("1.0.0")
        self.fail_lookup()
        self.assertEqual(self.notice(), "")
        self.assertEqual(hippo.read_update_check(self.vault), {"latest_version": "1.0.0"})
        self.notice()
        self.assertEqual(self.server.lookup_count(), 2)

    def test_failed_lookup_keeps_the_version_already_found(self) -> None:
        """A version found by an earlier check is still mentioned when this session's lookup fails."""
        self.write_check("1.1.0")
        self.fail_lookup()
        self.assertEqual(self.notice(), "Hippo 1.1.0 is available; run /hippo-update.")

    def test_current_version_is_not_mentioned(self) -> None:
        """Nothing is said when up to date."""
        self.assertEqual(self.notice(), "")

    def test_setting_turns_it_off(self) -> None:
        """`update_check` set to false stops the lookup and the notice."""
        self.find_release("1.1.0")
        hippo.write_bytes(self.vault / "config/settings.json", b'{"update_check": false}\n')
        self.assertEqual(self.notice(), "")
        self.assertEqual(self.server.lookup_count(), 0)

    def test_vault_not_made_from_the_template_never_looks(self) -> None:
        """Hippo's source vault has nothing to update from."""
        (self.vault / hippo.FILE_LIST_PATH).unlink()
        self.assertEqual(self.notice(), "")
        self.assertEqual(self.server.lookup_count(), 0)

    def test_failure_to_record_the_check_still_mentions_the_version(self) -> None:
        """A check that cannot be recorded still names what it found, and never fails session start."""
        self.find_release("1.1.0")
        with mock.patch.object(Path, "write_text", side_effect=OSError("read-only")):
            self.assertEqual(self.notice(), "Hippo 1.1.0 is available; run /hippo-update.")

    def test_session_start_shows_it(self) -> None:
        """The session-start hook's one line carries the notice."""
        self.find_release("1.1.0")
        hook_input = json.dumps(
            {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(self.workspace), "model": "claude-opus-5-5"}
        )
        result = self.run_cli("context", stdin_text=hook_input)
        hook_output = json.loads(result.output)
        self.assertIn("Hippo 1.1.0 is available; run /hippo-update.", hook_output["systemMessage"])

    def test_session_start_gathers_the_notice_with_its_context(self) -> None:
        """Gathered before anything is printed, a session start holds its context lines and its notice."""
        self.find_release("1.1.0")
        hook_input: hippo.Meta = {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(self.workspace)}
        session_start = hippo.run_session_start(self.vault, hook_input, ClaudeHarness())
        self.assertIn("Hippo 1.1.0 is available; run /hippo-update.", session_start.notice)
        first_context_line = session_start.context_lines[0]
        self.assertTrue(first_context_line.startswith("Hippo CLI"), first_context_line)

    def test_session_start_run_by_hand_never_looks_for_a_version(self) -> None:
        """Run by hand, session start shows no notice, so it never waits on the network."""
        self.find_release("1.1.0")
        session_start = hippo.run_session_start(self.vault, {"cwd": str(self.workspace)}, ClaudeHarness())
        self.assertEqual(session_start.notice, "")
        self.assertEqual(self.server.lookup_count(), 0)

    def test_background_check_command_is_gone(self) -> None:
        """Session start looks for itself, so there is no `update-check` command to run."""
        self.assertEqual(self.run_cli("update-check").exit_code, 2)


class VersionTests(VaultTestCase):
    """Version numbers compare as numbers."""

    def test_versions_compare_as_numbers(self) -> None:
        """1.10.0 is newer than 1.9.0, and text that is no version is never newer."""
        self.assertTrue(hippo.is_newer_version("1.10.0", "1.9.0"))
        self.assertFalse(hippo.is_newer_version("1.0.0", "1.0.0"))
        self.assertFalse(hippo.is_newer_version("latest", "1.0.0"))

    def test_this_repository_has_a_version(self) -> None:
        """The VERSION file holds a version number."""
        repository_root = Path(__file__).resolve().parent.parent
        self.assertIsNotNone(hippo.parse_version(hippo.installed_version(repository_root)))
