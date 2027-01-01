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

    def test_edited_file_is_replaced_and_named(self) -> None:
        """A file edited here that the release also changes is brought to the new version."""
        hippo.write_bytes(self.vault / "bin/tool.py", b"my tool\n")
        self.commit_all()
        result = self.run_update()
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.read("bin/tool.py"), b"new tool\n")
        self.assertIn("Edited in this vault, and replaced. Git history has your version:\n  bin/tool.py", result.output)

    def test_edited_shared_settings_are_replaced(self) -> None:
        """The settings outside `config/my-settings` are Hippo's own."""
        hippo.write_bytes(self.vault / "config/settings.json", b'{"search_result_limit": 3}\n')
        self.commit_all()
        self.new_files["config/settings.json"] = b'{"search_result_limit": 9}\n'
        self.run_update()
        self.assertEqual(self.read("config/settings.json"), b'{"search_result_limit": 9}\n')

    def test_my_settings_are_added_but_never_replaced_or_removed(self) -> None:
        """A settings file of mine survives a release that changes, first adds or drops it."""
        changed_path = "config/my-settings/changed.json"
        dropped_path = "config/my-settings/dropped.json"
        taken_path = "config/my-settings/taken.json"
        added_path = "config/my-settings/added.json"
        shipped_files = dict(self.installed_files)
        shipped_files[changed_path] = b"{}\n"
        shipped_files[dropped_path] = b"{}\n"
        hippo.write_bytes(self.vault / hippo.FILE_LIST_PATH, self.file_list(shipped_files))
        # Still as shipped, so only the folder's rule protects it.
        hippo.write_bytes(self.vault / changed_path, b"{}\n")
        hippo.write_bytes(self.vault / dropped_path, b"{}\n")
        hippo.write_bytes(self.vault / taken_path, b"mine\n")
        self.commit_all()
        for path_text in [changed_path, taken_path, added_path]:
            self.new_files[path_text] = b"new default\n"
        result = self.run_update()
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.read(changed_path), b"{}\n")
        self.assertEqual(self.read(dropped_path), b"{}\n")
        self.assertEqual(self.read(taken_path), b"mine\n")
        self.assertEqual(self.read(added_path), b"new default\n")

    def test_notes_come_after_the_install(self) -> None:
        """The release notes are the last thing an update prints."""
        result = self.run_update()
        self.assertLess(result.output.index("are now at 1.1.0"), result.output.index("Adds a thing."))

    def test_edited_file_the_release_leaves_alone_is_not_mentioned(self) -> None:
        """An edit stays when the release has nothing new for the file."""
        hippo.write_bytes(self.vault / "config/settings.json", b'{"search_result_limit": 3}\n')
        self.commit_all()
        result = self.run_update()
        self.assertEqual(self.read("config/settings.json"), b'{"search_result_limit": 3}\n')
        self.assertNotIn("config/settings.json", result.output)

    def test_edited_file_the_release_drops_is_removed_and_named(self) -> None:
        """A dropped file goes even when it was edited."""
        hippo.write_bytes(self.vault / "bin/retired.py", b"mine\n")
        self.commit_all()
        result = self.run_update()
        self.assertFalse((self.vault / "bin/retired.py").exists())
        self.assertIn("removed as no longer part of Hippo. Git history has your version:\n  bin/retired.py", result.output)

    def test_file_of_mine_at_a_new_path_stops_the_update(self) -> None:
        """A release adding a file where one of mine is changes nothing."""
        hippo.write_bytes(self.vault / "bin/added.py", b"mine\n")
        self.commit_all()
        result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn("bin/added.py", result.errors)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def test_file_of_mine_where_a_folder_is_needed_stops_the_update(self) -> None:
        """A file of mine standing in for a new folder is found before anything is written."""
        hippo.write_bytes(self.vault / "extras", b"mine\n")
        self.commit_all()
        self.new_files["extras/added.py"] = b"added\n"
        self.new_files["extras/deeper/added.py"] = b"added\n"
        result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn("rename yours first: extras\n", result.errors)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def test_folder_of_mine_in_place_of_a_file_stops_the_update(self) -> None:
        """A folder I put where one of Hippo's files was is found before anything is written."""
        (self.vault / "bin/tool.py").unlink()
        hippo.write_bytes(self.vault / "bin/tool.py/mine.txt", b"mine\n")
        self.commit_all()
        result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn("rename yours first: bin/tool.py\n", result.errors)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def test_untracked_edit_stops_the_update_until_it_is_committed(self) -> None:
        """An edit is only replaced or removed once git history can bring it back."""
        edited_paths = ["bin/retired.py", "bin/tool.py"]
        self.git(self.vault, "rm", "-q", "--cached", *edited_paths)
        hippo.write_bytes(self.vault / ".git/info/exclude", b"bin/\n")
        self.git(self.vault, "commit", "-q", "-m", "chore: untrack")
        # Not valid UTF-8, as some Windows tools save text.
        my_content = b"caf\xe9\r"
        for path_text in edited_paths:
            hippo.write_bytes(self.vault / path_text, my_content)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")
        refused_result = self.run_update()
        self.assertEqual(refused_result.exit_code, 2)
        self.assertIn("git may have no copy of your version", refused_result.errors)
        for path_text in edited_paths:
            self.assertIn(path_text, refused_result.errors)
            self.assertEqual(self.read(path_text), my_content)
        self.assertEqual(hippo.installed_version(self.vault), "1.0.0")
        self.git(self.vault, "add", "--force", *edited_paths)
        self.git(self.vault, "commit", "-q", "-m", "chore: keep my version")
        result = self.run_update()
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.read("bin/tool.py"), b"new tool\n")

    def untrack_and_ignore(self, path_text: str) -> None:
        """Make git stop tracking a file and ignore it, leaving it on disk.

        Args:
            path_text: The path inside the vault.
        """
        self.git(self.vault, "rm", "-q", "--cached", path_text)
        hippo.write_bytes(self.vault / ".git/info/exclude", f"{path_text}\n".encode("utf-8"))
        self.git(self.vault, "commit", "-q", "-m", "chore: untrack")

    def undo_update(self) -> None:
        """Undo an update with the commands the `/hippo-update` skill runs."""
        self.git(self.vault, "reset", "-q", "--hard")
        self.git(self.vault, "clean", "-q", "-fd")

    def test_untracked_file_survives_an_update_and_its_undo(self) -> None:
        """A Hippo file only the disk holds stops the update until it is committed, so an undo always brings it back."""
        # Git would otherwise change line endings on Windows as it brings a file back.
        (self.vault / ".git/info/attributes").write_text("* -text\n", encoding="utf-8")
        self.install_ignore_file()
        self.new_files[".gitignore"] = b"*.pyc\n*.log\n"
        changed_paths = ["bin/tool.py", "bin/retired.py", ".gitignore", "VERSION", hippo.FILE_LIST_PATH]
        for changed_path in changed_paths:
            with self.subTest(changed_path):
                old_content = self.read(changed_path)
                self.untrack_and_ignore(changed_path)
                self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

                refused_result = self.run_update()
                self.undo_update()
                self.assertTrue((self.vault / changed_path).exists(), "the undo deleted the file")
                self.assertEqual(self.read(changed_path), old_content)
                self.assertEqual(refused_result.exit_code, 2)
                self.assertIn(f"then update again: {changed_path}\n", refused_result.errors)
                self.assertEqual(self.read("bin/tool.py"), b"old tool\n")

                # Following the advice lets the update through, and its undo works.
                self.git(self.vault, "add", "--force", changed_path)
                self.git(self.vault, "commit", "-q", "-m", "chore: track")
                result = self.run_update()
                self.assertEqual(result.exit_code, 0, result.errors)
                self.undo_update()
                self.assertEqual(self.read(changed_path), old_content)

    def test_untracked_ignore_file_of_mine_stops_the_update(self) -> None:
        """An edited .gitignore the update would add lines to must be committed first, like any other file."""
        self.edit_ignore_file(b"private/\n")
        self.untrack_and_ignore(".gitignore")
        self.new_files[".gitignore"] = b"*.pyc\n"
        result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn("then update again: .gitignore\n", result.errors)
        self.assertEqual(self.read(".gitignore"), b"private/\n")

    def test_untracked_file_the_release_leaves_alone_does_not_stop_the_update(self) -> None:
        """Only files the update would change need a copy in git."""
        self.untrack_and_ignore("config/settings.json")
        result = self.run_update()
        self.assertEqual(result.exit_code, 0, result.errors)
        self.undo_update()
        self.assertEqual(self.read("config/settings.json"), b"{}\n")

    def test_edit_behind_a_link_stops_the_update(self) -> None:
        """Git keeps only where a link points, so an edit to an ignored file behind one has no copy."""
        hippo.write_bytes(self.vault / ".git/info/exclude", b"private/\n")
        target_path = self.vault / "private/tool.py"
        hippo.write_bytes(target_path, b"my tool\n")
        tool_path = self.vault / "bin/tool.py"
        tool_path.unlink()
        try:
            tool_path.symlink_to(target_path)
        except OSError:
            self.skipTest("this system does not let the tests make links")
        self.commit_all()
        result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn("then update again: bin/tool.py\n", result.errors)
        self.assertEqual(target_path.read_bytes(), b"my tool\n")

    def test_unedited_file_behind_a_link_stops_the_update(self) -> None:
        """The update would write through the link to an ignored file, which an undo cannot bring back."""
        hippo.write_bytes(self.vault / ".git/info/exclude", b"private/\n")
        for linked_path in ["bin/tool.py", "VERSION"]:
            with self.subTest(linked_path):
                old_content = self.read(linked_path)
                target_path = self.vault / "private" / linked_path
                hippo.write_bytes(target_path, old_content)
                link_path = self.vault / linked_path
                link_path.unlink()
                try:
                    link_path.symlink_to(target_path)
                except OSError:
                    self.skipTest("this system does not let the tests make links")
                self.commit_all()
                result = self.run_update()
                self.assertEqual(result.exit_code, 2)
                self.assertIn(linked_path, result.errors)
                self.assertEqual(target_path.read_bytes(), old_content)

    def test_file_hidden_from_git_status_stops_the_update_until_it_is_shown(self) -> None:
        """An edit git was told not to notice is found, and following the advice clears the way."""
        for flag in ["skip-worktree", "assume-unchanged"]:
            with self.subTest(flag):
                self.git(self.vault, "update-index", f"--{flag}", "bin/tool.py")
                hippo.write_bytes(self.vault / "bin/tool.py", b"my edit\n")
                self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")
                refused_result = self.run_update()
                self.assertEqual(refused_result.exit_code, 2)
                self.assertIn("then update again: bin/tool.py\n", refused_result.errors)
                self.assertEqual(self.read("bin/tool.py"), b"my edit\n")
                self.git(self.vault, "update-index", "--no-skip-worktree", "bin/tool.py")
                self.git(self.vault, "update-index", "--no-assume-unchanged", "bin/tool.py")
                self.commit_all()
                result = self.run_update()
                self.assertEqual(result.exit_code, 0, result.errors)
                self.git(self.vault, "reset", "-q", "--hard", "HEAD~1")
                self.git(self.vault, "clean", "-q", "-fd")

    def test_file_of_hippos_where_a_folder_is_needed_is_replaced(self) -> None:
        """A release may turn one of its files into a folder, even a file edited here."""
        hippo.write_bytes(self.vault / "bin/tool.py", b"my tool\n")
        self.commit_all()
        del self.new_files["bin/tool.py"]
        self.new_files["bin/tool.py/main.py"] = b"split tool\n"
        result = self.run_update()
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.read("bin/tool.py/main.py"), b"split tool\n")
        self.assertIn("removed as no longer part of Hippo. Git history has your version:\n  bin/tool.py", result.output)

    def test_setting_of_mine_where_a_folder_is_needed_stops_the_update(self) -> None:
        """A settings file the release drops stays, so it still blocks a folder of its name."""
        setting_path = "config/my-settings/shipped"
        shipped_files = dict(self.installed_files)
        shipped_files[setting_path] = b"{}\n"
        hippo.write_bytes(self.vault / hippo.FILE_LIST_PATH, self.file_list(shipped_files))
        hippo.write_bytes(self.vault / setting_path, b"{}\n")
        self.commit_all()
        self.new_files[f"{setting_path}/added.json"] = b"{}\n"
        result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn(f"rename yours first: {setting_path}\n", result.errors)
        self.assertEqual(self.git(self.vault, "status", "--porcelain"), "")

    def install_ignore_file(self) -> None:
        """Make a .gitignore part of the installed version, as shipped."""
        self.installed_files[".gitignore"] = b"*.pyc\n"
        hippo.write_bytes(self.vault / ".gitignore", b"*.pyc\n")
        hippo.write_bytes(self.vault / hippo.FILE_LIST_PATH, self.file_list(self.installed_files))
        self.commit_all()

    def edit_ignore_file(self, content: bytes) -> None:
        """Commit my own .gitignore, with a file on disk that `private/` keeps out of git.

        Args:
            content: The .gitignore's content.
        """
        self.install_ignore_file()
        hippo.write_bytes(self.vault / ".gitignore", content)
        self.commit_all()
        hippo.write_bytes(self.vault / "private/key.txt", b"secret\n")

    def test_edited_ignore_file_gains_the_new_lines_above_mine(self) -> None:
        """My lines stay last, so they win over the release's, and no line of the release's exposes a file."""
        self.edit_ignore_file(b"*.pyc\nprivate/\n!keep.log\n")
        self.new_files[".gitignore"] = b"# Tool litter\n*.pyc\n\n*.log\n!private/\n"
        hippo.write_bytes(self.vault / "keep.log", b"kept\n")
        self.commit_all()
        result = self.run_update()
        self.assertEqual(result.exit_code, 0, result.errors)
        self.assertEqual(self.read(".gitignore"), b"# Tool litter\n*.log\n*.pyc\nprivate/\n!keep.log\n")
        self.assertIn("with Hippo's missing lines added above yours:\n  .gitignore\n", result.output)
        hippo.write_bytes(self.vault / "new.log", b"noise\n")
        status_text = self.git(self.vault, "status", "--porcelain")
        self.assertNotIn("private", status_text)
        self.assertNotIn("new.log", status_text)

    def test_ignore_file_with_a_byte_order_mark_still_ignores_its_first_line(self) -> None:
        """Lines added above a file saved by a Windows tool keep its line endings and its first rule working."""
        self.edit_ignore_file(b"\xef\xbb\xbfprivate/\r\n*.pyc\r\n")
        self.new_files[".gitignore"] = b"*.pyc\n*.log\n"
        self.run_update()
        self.assertEqual(self.read(".gitignore"), b"*.log\r\nprivate/\r\n*.pyc\r\n")
        self.assertNotIn("private", self.git(self.vault, "status", "--porcelain"))

    def test_removed_ignore_lines_are_restored(self) -> None:
        """Hippo's own lines come back at every update, even when the release did not change the file."""
        for my_content, restored_content in [(b"private/\n", b"*.pyc\nprivate/\n"), (None, b"*.pyc\n")]:
            with self.subTest(my_content=my_content):
                self.install_ignore_file()
                if my_content is None:
                    (self.vault / ".gitignore").unlink()
                else:
                    hippo.write_bytes(self.vault / ".gitignore", my_content)
                self.commit_all()
                self.new_files[".gitignore"] = b"*.pyc\n"
                result = self.run_update()
                self.assertEqual(result.exit_code, 0, result.errors)
                self.assertEqual(self.read(".gitignore"), restored_content)
                self.assertIn(":\n  .gitignore\n", result.output)
                self.git(self.vault, "reset", "-q", "--hard")
                self.git(self.vault, "clean", "-q", "-fd")

    def test_new_file_that_an_ignore_rule_matches_is_staged(self) -> None:
        """An ignored Hippo file still reaches the commit, but a setting of mine I ignore does not."""
        self.edit_ignore_file(b"private/\nadded.*\n")
        self.new_files["config/my-settings/added.json"] = b"{}\n"
        result = self.run_update()
        self.assertEqual(result.exit_code, 0, result.errors)
        self.git(self.vault, "add", "-A")
        staged_text = self.git(self.vault, "diff", "--cached", "--name-only")
        self.assertIn("bin/added.py", staged_text)
        self.assertNotIn("config/my-settings/added.json", staged_text)

    def test_failed_staging_stops_the_update(self) -> None:
        """A vault whose new files cannot be staged never reports itself as updated."""
        staging_failure = hippo.HippoError("could not stage the new files: index is locked")
        with mock.patch.object(hippo, "stage_written_files", side_effect=staging_failure):
            result = self.run_update()
        self.assertEqual(result.exit_code, 2)
        self.assertIn("stopped partway: could not stage the new files", result.errors)
        self.assertEqual(hippo.installed_version(self.vault), "1.0.0")

    def test_edited_ignore_file_that_lacks_nothing_is_not_mentioned(self) -> None:
        """A line I already added myself is not added twice."""
        self.edit_ignore_file(b"*.pyc\nprivate/\n*.log\n")
        self.new_files[".gitignore"] = b"*.pyc\n*.log\n"
        result = self.run_update()
        self.assertEqual(self.read(".gitignore"), b"*.pyc\nprivate/\n*.log\n")
        self.assertNotIn(".gitignore", result.output)

    def test_edited_ignore_file_the_release_drops_is_kept_and_named(self) -> None:
        """What I ignore stays out of git when Hippo stops shipping a .gitignore."""
        self.edit_ignore_file(b"*.pyc\nprivate/\n")
        result = self.run_update()
        self.assertEqual(self.read(".gitignore"), b"*.pyc\nprivate/\n")
        self.assertIn("kept, though no longer part of Hippo:\n  .gitignore\n", result.output)
        self.assertNotIn("private", self.git(self.vault, "status", "--porcelain"))

    def test_unedited_ignore_file_is_replaced(self) -> None:
        """A .gitignore still as shipped takes the release's changes."""
        self.install_ignore_file()
        self.new_files[".gitignore"] = b"*.pyc\n*.log\n"
        result = self.run_update()
        self.assertEqual(self.read(".gitignore"), b"*.pyc\n*.log\n")
        self.assertNotIn("Edited in this vault", result.output)

    def test_deleted_setting_of_mine_is_restored_and_named(self) -> None:
        """A settings file I deleted comes back with its default, even when the release did not change it."""
        setting_path = "config/my-settings/shipped.json"
        self.new_files[setting_path] = b"{}\n"
        shipped_files = dict(self.installed_files)
        shipped_files[setting_path] = b"{}\n"
        hippo.write_bytes(self.vault / hippo.FILE_LIST_PATH, self.file_list(shipped_files))
        self.commit_all()
        result = self.run_update()
        self.assertEqual(self.read(setting_path), b"{}\n")
        self.assertIn(f"Deleted from this vault, and restored:\n  {setting_path}", result.output)

    def test_deleted_file_is_restored_when_the_release_changes_it(self) -> None:
        """A Hippo file deleted here comes back with a change to it, and otherwise stays deleted."""
        (self.vault / "bin/tool.py").unlink()
        (self.vault / "config/settings.json").unlink()
        self.commit_all()
        result = self.run_update()
        self.assertEqual(self.read("bin/tool.py"), b"new tool\n")
        self.assertFalse((self.vault / "config/settings.json").exists())
        self.assertIn("Deleted from this vault, and restored:\n  bin/tool.py", result.output)
        self.assertNotIn("config/settings.json", result.output)

    def test_update_that_stops_partway_is_not_reported_as_installed(self) -> None:
        """The version changes last, so a failed write leaves the vault asking to update."""
        real_write_bytes = hippo.write_bytes

        def fail_on_tool(target_file: Path, content: bytes) -> None:
            """Write a file, unless it is the one that cannot be written.

            Args:
                target_file: The file to write.
                content: What to write.

            Raises:
                OSError: When the file is tool.py, as if it were locked.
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
        notice = hippo.update_notice(self.vault)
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
        hippo.write_bytes(self.vault / "config/my-settings/update-check.json", b'{"update_check": false}\n')
        self.assertEqual(self.notice(), "")
        self.assertEqual(self.server.lookup_count(), 0)

    def test_unreadable_setting_is_mentioned_and_never_looks(self) -> None:
        """A typing mistake while turning the check off does not leave it on, nor fail session start."""
        self.find_release("1.1.0")
        for broken_text in [b"{update_check: false}", b'{"update_check": "false"}', b"\xff\xfe{\x00"]:
            with self.subTest(broken_text):
                hippo.write_bytes(self.vault / "config/my-settings/update-check.json", broken_text)
                self.assertIn("update-check.json", self.notice())
                self.assertEqual(self.server.lookup_count(), 0)

    def test_setting_with_a_byte_order_mark_is_read(self) -> None:
        """Windows tools may start the file with a byte order mark."""
        self.find_release("1.1.0")
        hippo.write_bytes(self.vault / "config/my-settings/update-check.json", b'\xef\xbb\xbf{"update_check": false}')
        self.assertEqual(self.notice(), "")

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
        raw_input: hippo.Meta = {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(self.workspace)}
        harness = ClaudeHarness()
        hook_input = harness.parse_hook_input(raw_input)
        session_start = hippo.run_session_start(self.vault, raw_input, hook_input, harness)
        self.assertIn("Hippo 1.1.0 is available; run /hippo-update.", session_start.notice)
        first_context_line = session_start.context_lines[0]
        self.assertTrue(first_context_line.startswith("Hippo CLI"), first_context_line)

    def test_session_start_run_by_hand_never_looks_for_a_version(self) -> None:
        """Run by hand, session start shows no notice, so it never waits on the network."""
        self.find_release("1.1.0")
        raw_input: hippo.Meta = {"cwd": str(self.workspace)}
        harness = ClaudeHarness()
        hook_input = harness.parse_hook_input(raw_input)
        session_start = hippo.run_session_start(self.vault, raw_input, hook_input, harness)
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
