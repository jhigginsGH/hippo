"""The interface every harness adapter implements, and the checks the adapters share.

A harness is the agent program a session runs in, such as Claude Code. The
CLI asks the session's harness for everything that differs between them:
where its config lives, how a session hook talks to it, which model wrote a
capture, and where its transcripts and memory files are.
"""

from __future__ import annotations

import abc
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Mapping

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
    # The session's ID, or empty when unrecorded.
    session_id: str


class Harness(abc.ABC):
    """What Hippo needs from one agent harness, at run time.

    Each harness lives in its own package under `harnesses/` and is listed
    in HARNESS_CLASSES in `harnesses/__init__.py`.
    """

    # The short name its hooks pass to the CLI as --harness, such as `claude`.
    name: str = ""
    # The name recorded as a node's `author_tool`, such as `Claude Code`.
    display_name: str = ""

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
        """Locate the file whose imports load the core rules into every session.

        Returns:
            The harness's user-wide instructions file, such as CLAUDE.md.
        """

    @abc.abstractmethod
    def remember_session(self, hook_input: Mapping[str, object]) -> None:
        """Keep what the session-start hook was told, for later `hippo` calls in the session.

        Args:
            hook_input: The JSON the session-start hook received.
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
