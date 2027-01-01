"""The interface every harness adapter implements, and the checks the adapters share.

A harness is the agent program a session runs in, such as Claude Code. The
CLI asks the session's harness for everything that differs between them:
where its config lives, which files it loads, how a session hook talks to it,
which model wrote a capture, and where its transcripts and memory files are.
"""

from __future__ import annotations

import abc
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Literal, Mapping, Sequence

# How a session began: a fresh launch, an earlier session resumed with its
# transcript, or any other way, such as after the context was cleared.
SessionOrigin = Literal["launched", "resumed", "other"]

SAFE_MODEL_PATTERN = re.compile(r"[A-Za-z0-9._:/@\[\]-]+")


def is_safe_model(model: str) -> bool:
    """Decide whether a model ID is plain enough to record and to export.

    Args:
        model: The model ID to check.

    Returns:
        True when the whole ID is letters, digits and the punctuation model
        IDs use, with no quote, space or line break.
    """
    return SAFE_MODEL_PATTERN.fullmatch(model) is not None


def is_safe_inside_single_quotes(text: str) -> bool:
    """Decide whether text can sit between single quotes in a sourced shell file.

    Between single quotes a shell reads every character literally, so only
    a single quote or a control character such as a line break can end or
    split the value.

    Args:
        text: The value to check.

    Returns:
        True when the text is not empty, printable and free of single quotes.
    """
    return text != "" and "'" not in text and text.isprintable()


def join_phrases(phrases: Sequence[str]) -> str:
    """Join phrases the way a sentence lists them.

    Args:
        phrases: The phrases, at least one.

    Returns:
        The phrases separated by commas, with "and" before the last.
    """
    leading_phrases = phrases[:-1]
    last_phrase = phrases[-1]
    if not leading_phrases:
        return last_phrase
    leading_text = ", ".join(leading_phrases)
    return f"{leading_text} and {last_phrase}"


@dataclass(frozen=True)
class LoadedFiles:
    """The files a harness puts into a session when it loads one instructions file."""

    # The line count of each file that loads, by resolved path, the instructions file included.
    line_counts: Dict[Path, int]
    # The resolved paths of files it should load but cannot: missing, unreadable or not text.
    unloaded_paths: List[Path]


@dataclass(frozen=True)
class HookInput:
    """What a hook told `hippo context`, in Hippo's own terms."""

    # Whether the session-start hook ran the command, rather than a person.
    is_session_start: bool
    # How the session began; "launched" when the input does not say.
    origin: SessionOrigin
    # The session's working directory, or empty when the input does not say.
    working_directory: str


@dataclass(frozen=True)
class TranscriptEntry:
    """One entry of a session transcript, in the terms a transcript scan needs."""

    # The text I typed myself, or empty for anything else: the agent's
    # messages, tool results, subagents' lines and text written for me.
    typed_text: str
    # When the entry was written, as ISO 8601 text, or empty when unrecorded.
    timestamp_text: str
    # The session's working directory at this entry, or empty when unrecorded.
    working_directory: str
    # The session's ID, or the harness's stand-in for it when unrecorded.
    session_id: str
    # What to call the project when the working directory is unrecorded.
    fallback_project_name: str


class Harness(abc.ABC):
    """What Hippo needs from one agent harness, at run time.

    Each harness lives in its own package under `harnesses/` and is listed
    in HARNESS_CLASSES in `harnesses/__init__.py`.
    """

    # The short name its hooks pass to the CLI as --harness, such as `claude`.
    name: str = ""
    # The name recorded as a node's `author_tool`, such as `Claude Code`.
    display_name: str = ""
    # Whether hooks that pass no --harness are this harness's. Hooks named none before the
    # option existed, so only the harness Hippo supported back then claims them.
    claims_unnamed_hooks: bool = False

    @abc.abstractmethod
    def is_running(self) -> bool:
        """Tell whether this process was started from inside this harness.

        Returns:
            True when the harness's own environment marker is set.
        """

    @abc.abstractmethod
    def config_folder(self) -> Path:
        """Locate the harness's configuration folder on this machine.

        Returns:
            The folder, honoring the harness's own override variable.
        """

    @abc.abstractmethod
    def instructions_file(self) -> Path:
        """Locate the file that brings the core rules into every session.

        Returns:
            The harness's user-wide instructions file, such as CLAUDE.md.
        """

    @abc.abstractmethod
    def loaded_files(self, start_path: Path) -> LoadedFiles:
        """Work out which files the harness loads, by its own rules, when it loads one file.

        Args:
            start_path: The file to start from: the instructions file, or the
                vault's core index.

        Returns:
            The start file and every file it brings in, each as loaded or, when
            it cannot be read, as unloaded. A harness without imports brings in none.
        """

    @abc.abstractmethod
    def loading_fix(self, core_file_names: Sequence[str]) -> str:
        """Say what to check when sessions load the core index but not every core file it needs.

        Args:
            core_file_names: The core files that do not load, by name, at least one.

        Returns:
            An instruction without its closing period, which the warning
            continues with "and tell the user".
        """

    @abc.abstractmethod
    def parse_hook_input(self, raw_input: Mapping[str, object]) -> HookInput:
        """Translate the JSON a hook received from the harness's own event and field names.

        Args:
            raw_input: The JSON object, which is empty when a person runs
                the command by hand, and may lack any field.

        Returns:
            What the input says, in Hippo's terms.
        """

    @abc.abstractmethod
    def remember_session(self, raw_input: Mapping[str, object]) -> None:
        """Keep what the session-start hook was told, for later `hippo` calls in the session.

        Args:
            raw_input: The JSON the session-start hook received.
        """

    @abc.abstractmethod
    def session_model(self) -> str:
        """Read the model this session runs, from the harness's own record of it.

        Returns:
            The model ID, or an empty string when the harness recorded none.
        """

    @abc.abstractmethod
    def session_start_output(self, notice: str, context_text: str) -> Dict[str, object]:
        """Build the JSON the session-start hook prints.

        Args:
            notice: The line to show me, or "" to show nothing.
            context_text: The session-start block for the agent.

        Returns:
            The hook output, ready for json.dumps.
        """

    @abc.abstractmethod
    def precompact_output(self, instructions: str) -> str:
        """Write what the pre-compaction hook prints, so the summary keeps what was not yet captured.

        Args:
            instructions: Hippo's instructions for the compaction summary, as plain text.

        Returns:
            The hook's output, in the form the harness reads.
        """

    @abc.abstractmethod
    def memory_folder(self) -> Path:
        """Locate the folder the harness keeps its own memory files under.

        Returns:
            The folder, whether or not it exists.
        """

    @abc.abstractmethod
    def memory_files(self) -> List[Path]:
        """List the harness's own memory files on this machine.

        Returns:
            The files, sorted by path; empty when there are none.
        """

    @abc.abstractmethod
    def transcript_files(self) -> List[Path]:
        """List the session transcripts kept on this machine.

        Returns:
            The transcript files, sorted by path; empty when there are none.
        """

    @abc.abstractmethod
    def is_excluded_transcript(self, transcript_path: Path, excluded_names: List[str]) -> bool:
        """Tell from its location alone whether a transcript belongs to a project that is never scanned.

        Args:
            transcript_path: One of the files transcript_files lists.
            excluded_names: Casefolded project folder names that are never scanned.

        Returns:
            True when the transcript must be skipped without being read.
        """

    @abc.abstractmethod
    def read_transcript(self, transcript_path: Path) -> Iterator[TranscriptEntry]:
        """Read a session transcript entry by entry.

        Args:
            transcript_path: One of the files transcript_files lists.

        Yields:
            Each entry the harness recorded, in order, skipping lines it cannot parse.
        """
