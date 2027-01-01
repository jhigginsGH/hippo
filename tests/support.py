"""Shared test support: loads the single-file CLI and builds temporary vaults."""

from __future__ import annotations

import contextlib
import datetime
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest import mock

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
CLI_PATH = REPOSITORY_ROOT / "bin" / "hippo.py"
FIXED_TODAY = datetime.date(2026, 12, 8)
TEST_MODEL = "claude-opus-5-5"


def load_cli_module() -> ModuleType:
    """Import bin/hippo.py as a module, since it is not on the import path.

    Returns:
        The loaded hippo module.

    Raises:
        ImportError: When bin/hippo.py cannot be loaded.
    """
    module_spec = importlib.util.spec_from_file_location("hippo", CLI_PATH)
    if module_spec is None or module_spec.loader is None:
        raise ImportError(f"Cannot load {CLI_PATH}")
    module = importlib.util.module_from_spec(module_spec)
    sys.modules["hippo"] = module
    module_spec.loader.exec_module(module)
    return module


hippo = load_cli_module()


class CommandResult:
    """The outcome of one CLI run."""

    def __init__(self, exit_code: int, output: str, errors: str) -> None:
        """Store the exit code and captured streams.

        Args:
            exit_code: The exit code the CLI returned.
            output: Everything written to stdout.
            errors: Everything written to stderr.
        """
        self.exit_code = exit_code
        self.output = output
        self.errors = errors


class VaultTestCase(unittest.TestCase):
    """A test case that runs the CLI against a throwaway git vault."""

    def setUp(self) -> None:
        """Create an empty vault with a git repository and a fixed date."""
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.workspace = Path(temporary_directory.name)
        self.vault = self.workspace / "vault"
        self.make_vault(self.vault)
        environment_patch = mock.patch.dict(os.environ, {"HIPPO_HOME": str(self.vault)})
        environment_patch.start()
        self.addCleanup(environment_patch.stop)
        self.isolate_from_session()
        self.set_today(FIXED_TODAY)

    def isolate_from_session(self) -> None:
        """Hide the surrounding agent session from the CLI under test.

        Without this, a test run inside a live session would read that
        session's model and transcript and append to its real environment file. The
        environment patch started in setUp restores them afterwards.
        """
        os.environ.pop("HIPPO_MODEL", None)
        os.environ.pop("HIPPO_TRANSCRIPT", None)
        os.environ.pop("CLAUDE_ENV_FILE", None)
        # A session's model is read only inside the harness that runs it.
        os.environ.pop("CLAUDECODE", None)
        # Auto memory and transcripts are read from here, never from the real config.
        self.claude_home = self.workspace / "claude-home"
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.claude_home)

    def set_today(self, today: datetime.date) -> None:
        """Stop the CLI's clock at local noon on the given date.

        Every reading of the time, today's date included, then comes from
        that one moment.

        Args:
            today: The date the CLI should treat as today.
        """
        local_noon = datetime.datetime.combine(today, datetime.time(12, 0))
        fixed_moment = local_noon.astimezone(datetime.timezone.utc)
        clock_patch = mock.patch.object(hippo, "current_time", return_value=fixed_moment)
        clock_patch.start()
        self.addCleanup(clock_patch.stop)

    def make_vault(self, vault: Path) -> None:
        """Create the vault folders and an initial commit.

        Args:
            vault: The directory to turn into a vault.
        """
        for folder_name in hippo.VAULT_FOLDERS:
            folder = vault / folder_name
            folder.mkdir(parents=True)
        self.git(vault, "init", "-q", "-b", "main")
        self.git(vault, "config", "user.name", "Test User")
        self.git(vault, "config", "user.email", "test@example.invalid")
        self.git(vault, "commit", "-q", "--allow-empty", "-m", "chore: start vault")

    def git(self, repository: Path, *arguments: str) -> str:
        """Run a git command in a repository and return its output.

        Args:
            repository: The repository to run in.
            *arguments: The git arguments.

        Returns:
            The command's stdout, stripped.
        """
        command = ["git", "-C", str(repository)]
        command.extend(arguments)
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=True)
        return completed.stdout.strip()

    def run_cli(self, *arguments: str, stdin_text: str = "") -> CommandResult:
        """Run the CLI in-process and capture its streams.

        Args:
            *arguments: The command-line arguments after the program name.
            stdin_text: Text to supply on standard input.

        Returns:
            The exit code and captured output.
        """
        output_stream = io.StringIO()
        error_stream = io.StringIO()
        input_stream = io.StringIO(stdin_text)
        with contextlib.redirect_stdout(output_stream), contextlib.redirect_stderr(error_stream):
            with mock.patch.object(sys, "stdin", input_stream):
                exit_code = hippo.main(list(arguments))
        return CommandResult(exit_code, output_stream.getvalue(), error_stream.getvalue())

    def write_node(self, relative_path: str, meta: dict[str, hippo.JsonValue], body: str) -> Path:
        """Write a node with complete frontmatter into the vault.

        Args:
            relative_path: Where to write it, relative to the vault.
            meta: Frontmatter values that override the defaults.
            body: The node body.

        Returns:
            The path of the written node.
        """
        full_meta: dict[str, hippo.JsonValue] = {
            "title": Path(relative_path).stem,
            "type": "fact",
            "tags": [],
            "created": "2026-12-01",
            "updated": "2026-12-01",
            "author_model": TEST_MODEL,
            "author_tool": "Claude Code",
            "basis": "observed",
            "confidence": 6,
            "confidence_reason": "one clear observation",
            "status": "active",
        }
        full_meta.update(meta)
        node_path = self.vault / relative_path
        node_path.parent.mkdir(parents=True, exist_ok=True)
        node_path.write_text(hippo.format_node(full_meta, body), encoding="utf-8")
        return node_path

    def read_meta(self, relative_path: str) -> dict[str, hippo.JsonValue]:
        """Read the frontmatter of a vault file.

        Args:
            relative_path: The file, relative to the vault.

        Returns:
            The file's frontmatter.
        """
        node_path = self.vault / relative_path
        node_text = node_path.read_text(encoding="utf-8")
        meta, _body = hippo.parse_node_text(node_text)
        return meta

    def only_capture_meta(self) -> dict[str, hippo.JsonValue]:
        """Read the frontmatter of the single capture in the inbox.

        Returns:
            The capture's frontmatter.
        """
        inbox_files = self.inbox_files()
        self.assertEqual(len(inbox_files), 1)
        capture_path = inbox_files[0]
        relative_path = capture_path.relative_to(self.vault)
        return self.read_meta(relative_path.as_posix())

    def inbox_files(self) -> list[Path]:
        """List the capture files currently in the inbox.

        Returns:
            The inbox markdown files, sorted by name.
        """
        return sorted((self.vault / "inbox").glob("*.md"))
