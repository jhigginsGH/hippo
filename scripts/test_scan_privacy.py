"""Tests for scan_privacy.py, which finds personal data before it is published.

The planted values are split in two, so this file passes the scan itself.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SCANNER_PATH = REPOSITORY_ROOT / "scripts" / "scan_privacy.py"
# What a clone needs for its hook to run.
HOOK_FOLDERS = [".githooks", "scripts", "bin", "harnesses"]

PERSONAL_EMAIL = "jane.doe" + "@" + "gmail.com"
# A home folder as each system and tool writes it.
PERSONAL_HOME_PATHS = [
    "/home/" + "janedoe/notes",
    "/Users/" + "janedoe/notes",
    "C:\\Users\\" + "JaneDoe\\notes",
    "c:/users/" + "janedoe/notes",
    "C:\\\\Users\\\\" + "JaneDoe\\\\notes",
    "/c/Users/" + "JaneDoe/notes",
    "/mnt/c/Users/" + "JaneDoe/notes",
    "file:///home/" + "janedoe/notes",
    "/var/home/" + "janedoe/notes",
    "/Volumes/Data/Users/" + "janedoe/notes",
    "\\\\wsl$\\Ubuntu\\home\\" + "janedoe\\notes",
    "-I/home/" + "janedoe/include",
    "first line\\n/home/" + "janedoe/notes",
    "http://localhost:8080/?folder=/home/" + "janedoe/notes",
    "https://example.com,/home/" + "janedoe/notes",
    "Serving http://localhost:8000\\n/home/" + "janedoe/notes",
    "first line\\nC:\\Users\\" + "JaneDoe\\notes",
]
GITHUB_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"


class ScannerTestCase(unittest.TestCase):
    """Gives each test an empty git repository to scan."""

    def setUp(self) -> None:
        """Make the repository in a temporary folder."""
        temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_folder.cleanup)
        self.root = Path(temporary_folder.name).resolve()
        self.repository = self.root / "clone"
        self.repository.mkdir()
        self.git("init", "-q")

    def git(self, *git_arguments: str) -> None:
        """Run a git command in the repository, failing the test if it fails.

        Args:
            git_arguments: The arguments after `git`.
        """
        subprocess.run(["git", *git_arguments], cwd=self.repository, check=True, capture_output=True)

    def write(self, path_text: str, content: str) -> None:
        """Write a file in the repository without staging it.

        Args:
            path_text: The file's path, with forward slashes.
            content: The text to write.
        """
        file_path = self.repository / path_text
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(content.encode("utf-8"))

    def stage(self, path_text: str, content: str) -> None:
        """Write a file in the repository and stage it.

        Args:
            path_text: The file's path, with forward slashes.
            content: The text to write.
        """
        self.write(path_text, content)
        self.git("add", path_text)

    def scan(self, *scanner_arguments: str) -> "subprocess.CompletedProcess[str]":
        """Run the scanner's command line in the repository.

        Args:
            scanner_arguments: The scanner's arguments.

        Returns:
            The finished process, with its output as text.
        """
        command: List[str] = [sys.executable, str(SCANNER_PATH), *scanner_arguments]
        return subprocess.run(command, cwd=self.repository, check=False, capture_output=True, encoding="utf-8")


class TrackedFileTests(ScannerTestCase):
    """Scanning every tracked file, as CI does."""

    def test_an_email_address_fails_the_scan(self) -> None:
        """The report names the file and line, and leaves the address itself out of CI's public log."""
        self.stage("docs/notes.md", f"# Notes\n\nAsk {PERSONAL_EMAIL} about it.\n")
        result = self.scan()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("docs/notes.md:3: email address", result.stderr)
        self.assertNotIn(PERSONAL_EMAIL, result.stderr + result.stdout)

    def test_allowed_email_addresses_pass(self) -> None:
        """The repository's own addresses, GitHub's and the reserved example domains are meant to be there."""
        allowed_text = (
            "ci@example.invalid\n"
            "test@example.invalid\n"
            "someone@example.com\n"
            "someone@mail.example.org\n"
            "git@github.com:jhigginsGH/hippo.git\n"
            "12345+jane@users.noreply.github.com\n"
        )
        self.stage("allowed.md", allowed_text)
        result = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_personal_address_beside_an_allowed_one_fails(self) -> None:
        """An allowed address does not excuse the rest of its line."""
        self.stage("mixed.md", f"ci@example.invalid, {PERSONAL_EMAIL}\n")
        result = self.scan()
        self.assertIn("mixed.md:1: email address", result.stderr)

    def test_a_domain_that_only_ends_like_an_allowed_one_fails(self) -> None:
        """myexample.com is not example.com."""
        self.stage("lookalike.md", "jane" + "@" + "myexample.com\n")
        result = self.scan()
        self.assertEqual(result.returncode, 1, result.stdout)

    def test_an_import_after_an_escaped_newline_is_not_an_address(self) -> None:
        r"""In code, "\n@me.md" is a newline and an import of a node."""
        self.stage("code.py", 'text = "Rules:\\n@coding-standards.md\\n"\n')
        result = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_home_folder_path_fails_the_scan(self) -> None:
        """A home folder names its owner, however the system writes it."""
        for home_path in PERSONAL_HOME_PATHS:
            with self.subTest(home_path):
                self.stage("paths.md", f"Run it from `{home_path}`.\n")
                result = self.scan()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("paths.md:1: home-folder path", result.stderr)

    def test_paths_that_name_no_one_pass(self) -> None:
        """Placeholder names, variables, and web addresses with a home or users page are fine."""
        harmless_text = (
            "/home/me/vault\n"
            "Your home folder is /home/me.\n"
            "C:\\Users\\you\\vault\n"
            "/home/<name>/vault\n"
            "/home/$USER/vault\n"
            "//c/Users/...\n"
            "https://example.com/home/welcome\n"
            "https://example.com/Users/list\n"
            "GET /api/users/42\n"
        )
        self.stage("harmless.md", harmless_text)
        result = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_an_access_token_fails_the_scan(self) -> None:
        """The report names the kind of token and leaves the token itself out."""
        self.stage("setup.sh", f"\nexport GH_TOKEN={GITHUB_TOKEN}\n")
        result = self.scan()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("setup.sh:2: GitHub token", result.stderr)
        self.assertNotIn(GITHUB_TOKEN, result.stderr + result.stdout)

    def test_code_that_handles_a_secret_passes(self) -> None:
        """Reading a key from somewhere safe is not a token."""
        self.stage("client.py", 'api_key = os.environ["SERVICE_KEY"]\nsecret = load_secret()\n')
        result = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_utf_16_file_is_scanned(self) -> None:
        """Windows PowerShell writes UTF-16 when it redirects output to a file."""
        (self.repository / "output.txt").write_bytes(f"Ask {PERSONAL_EMAIL}\r\n".encode("utf-16"))
        self.git("add", "output.txt")
        result = self.scan()
        self.assertIn("output.txt:1: email address", result.stderr)

    def test_a_binary_file_is_skipped(self) -> None:
        """An image's bytes can look like an address by chance."""
        (self.repository / "image.png").write_bytes(b"\x89PNG\0\0" + PERSONAL_EMAIL.encode("ascii"))
        self.git("add", "image.png")
        result = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)


class TermsFileTests(ScannerTestCase):
    """Scanning for private words kept outside the repository."""

    def write_terms(self, content: str) -> str:
        """Write a terms file beside the repository.

        Args:
            content: The file's text.

        Returns:
            The file's path.
        """
        terms_path = self.root / "terms.txt"
        terms_path.write_bytes(content.encode("utf-8"))
        return str(terms_path)

    def test_a_term_fails_the_scan_only_when_its_file_is_given(self) -> None:
        """The report names the term, in any case, so the maintainer can find it."""
        self.stage("plan.md", "Notes\nShip it to ACME CORP first.\n")
        result_without_terms = self.scan()
        self.assertEqual(result_without_terms.returncode, 0, result_without_terms.stderr)
        terms_path = self.write_terms("Acme Corp\n")
        result_with_terms = self.scan("--terms", terms_path)
        self.assertEqual(result_with_terms.returncode, 1, result_with_terms.stdout)
        self.assertIn('plan.md:2: private term "Acme Corp"', result_with_terms.stderr)

    def test_a_term_matches_whole_words(self) -> None:
        """A name inside a longer word, such as the owner in the repository's address, is not the name."""
        terms_path = self.write_terms("higgins\n")
        self.stage("link.md", "https://github.com/jhigginsGH/hippo\n")
        clean_result = self.scan("--terms", terms_path)
        self.assertEqual(clean_result.returncode, 0, clean_result.stderr)
        self.stage("names.md", "higgins_notes = 1\n")
        result = self.scan("--terms", terms_path)
        self.assertIn("names.md:1:", result.stderr)

    def test_blank_lines_and_comments_are_not_terms(self) -> None:
        """A terms file can be grouped and explained, and one saved by Notepad works."""
        terms_path = self.write_terms("\ufeff# Clients\n\n  Globex  \r\n")
        self.stage("clean.md", "# Clients\n\nNone.\n")
        clean_result = self.scan("--terms", terms_path)
        self.assertEqual(clean_result.returncode, 0, clean_result.stderr)
        self.stage("client.md", "Globex\n")
        result = self.scan("--terms", terms_path)
        self.assertIn('client.md:1: private term "Globex"', result.stderr)

    def test_a_missing_terms_file_stops_the_scan(self) -> None:
        """A scan that skipped the terms must not look like a clean one."""
        self.stage("clean.md", "Nothing here.\n")
        missing_path = str(self.root / "missing.txt")
        result = self.scan("--terms", missing_path)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("missing.txt", result.stderr)


class PreCommitHookTests(ScannerTestCase):
    """Committing in a clone that has turned the hook on."""

    def setUp(self) -> None:
        """Copy the hook and scanner into the repository, commit them, and turn the hook on."""
        super().setUp()
        self.git("config", "user.name", "hippo tests")
        self.git("config", "user.email", "test@example.invalid")
        for folder_name in HOOK_FOLDERS:
            ignored_names = shutil.ignore_patterns("__pycache__")
            shutil.copytree(REPOSITORY_ROOT / folder_name, self.repository / folder_name, ignore=ignored_names)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore: start")
        self.git("config", "core.hooksPath", ".githooks")

    def commit(self, *commit_arguments: str) -> "subprocess.CompletedProcess[str]":
        """Try to commit in the repository.

        Args:
            commit_arguments: Extra arguments for `git commit`.

        Returns:
            The finished process, with its output as text.
        """
        command: List[str] = ["git", "commit", "-m", "docs: add notes", *commit_arguments]
        return subprocess.run(command, cwd=self.repository, check=False, capture_output=True, encoding="utf-8")

    def commit_count(self) -> int:
        """Count the commits on the current branch.

        Returns:
            How many there are.
        """
        command: List[str] = ["git", "rev-list", "--count", "HEAD"]
        completed = subprocess.run(command, cwd=self.repository, check=True, capture_output=True, encoding="utf-8")
        return int(completed.stdout)

    def test_a_commit_with_personal_data_is_refused(self) -> None:
        """Each kind of personal data stops the commit, naming the file and line."""
        planted_values = {
            "email address": PERSONAL_EMAIL,
            "home-folder path": PERSONAL_HOME_PATHS[0],
            "GitHub token": GITHUB_TOKEN,
        }
        for kind, planted_value in planted_values.items():
            with self.subTest(kind):
                self.stage("notes.md", f"# Notes\n{planted_value}\n")
                result = self.commit()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"notes.md:2: {kind}", result.stderr)
                self.assertEqual(self.commit_count(), 1)

    def test_a_clean_commit_goes_through(self) -> None:
        """The hook does not get in the way of an ordinary commit."""
        self.stage("notes.md", "# Notes\n")
        result = self.commit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.commit_count(), 2)

    def test_personal_data_outside_the_commit_does_not_stop_it(self) -> None:
        """An unstaged edit, an untracked file, a deletion and an untouched file are not in the commit."""
        self.stage("deleted.md", f"{PERSONAL_EMAIL}\n")
        self.stage("untouched.md", f"{PERSONAL_EMAIL}\n")
        self.git("commit", "-q", "--no-verify", "-m", "docs: leak")
        self.git("rm", "-q", "deleted.md")
        self.stage("notes.md", "# Notes\n")
        self.write("notes.md", f"{PERSONAL_EMAIL}\n")
        self.write("scratch.md", f"{PERSONAL_EMAIL}\n")
        result = self.commit()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_commit_of_unstaged_edits_is_scanned(self) -> None:
        """`git commit -a` stages the edits itself, just before the hook runs."""
        self.stage("notes.md", "# Notes\n")
        self.commit()
        self.write("notes.md", f"{PERSONAL_EMAIL}\n")
        result = self.commit("-a")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("notes.md:1: email address", result.stderr)


if __name__ == "__main__":
    unittest.main()
