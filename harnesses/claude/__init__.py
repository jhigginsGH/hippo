"""Hippo's adapter for Claude Code."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, Iterator, List, Mapping, Sequence

from harnesses.base import (
    Harness,
    HookInput,
    LoadedFiles,
    SessionOrigin,
    TranscriptEntry,
    is_safe_inside_single_quotes,
    is_safe_model,
    join_phrases,
)
from harnesses.claude.imports import MAXIMUM_IMPORT_HOPS, walk_imports

# Only this much of the end of a transcript is read to find the session's model.
TRANSCRIPT_TAIL_BYTES = 1_000_000
# Prompt sources Claude Code records for text I typed myself.
TYPED_PROMPT_SOURCES = ["typed", "queued"]
COMPACTION_SUMMARY_OPENING = "This session is being continued from a previous conversation"


def text_field(mapping: Mapping[str, object], field_name: str) -> str:
    """Read one text field of a JSON object.

    Args:
        mapping: The parsed object.
        field_name: The field to read.

    Returns:
        The field's text, or an empty string when it is absent or not text.
    """
    field_value = mapping.get(field_name)
    if isinstance(field_value, str):
        return field_value
    return ""


def export_for_session(variable_name: str, variable_value: str) -> None:
    """Make a value available to later hippo calls in the same session.

    Claude Code sources the file named by CLAUDE_ENV_FILE before each shell
    command, so an export written there reaches every later `hippo` call.

    Args:
        variable_name: The environment variable to export.
        variable_value: Its value. The caller has checked that it holds no
            single quote or control character.
    """
    environment_file = os.environ.get("CLAUDE_ENV_FILE", "").strip()
    if environment_file == "":
        return
    with open(environment_file, "a", encoding="utf-8", newline="\n") as export_file:
        export_file.write(f"export {variable_name}='{variable_value}'\n")


def model_from_transcript(transcript_location: str) -> str:
    """Read the model that wrote the newest assistant message of a session.

    Claude Code keeps each session as JSON Lines and records the model ID
    on every assistant message, so this follows a mid-session model switch.
    Only the end of the file is read, and only the model field is used.

    Args:
        transcript_location: The path of the session transcript, or an
            empty string when the session exported none.

    Returns:
        The model ID, or an empty string when the transcript is missing,
        unreadable or names no model.
    """
    if transcript_location == "":
        return ""
    transcript_path = Path(transcript_location)
    try:
        with open(transcript_path, "rb") as transcript_file:
            transcript_file.seek(0, os.SEEK_END)
            file_size = transcript_file.tell()
            tail_start = max(0, file_size - TRANSCRIPT_TAIL_BYTES)
            transcript_file.seek(tail_start)
            tail_bytes = transcript_file.read()
    except OSError:
        return ""
    tail_text = tail_bytes.decode("utf-8", errors="replace")
    tail_lines = tail_text.splitlines()
    for transcript_line in reversed(tail_lines):
        try:
            transcript_entry = json.loads(transcript_line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(transcript_entry, dict) or transcript_entry.get("type") != "assistant":
            continue
        # A sidechain entry belongs to a subagent, which may run another model.
        if transcript_entry.get("isSidechain") is True:
            continue
        assistant_message = transcript_entry.get("message")
        if not isinstance(assistant_message, dict):
            continue
        model = assistant_message.get("model")
        if isinstance(model, str) and is_safe_model(model):
            return model
    return ""


def is_typed_by_me(transcript_entry: Mapping[str, object]) -> bool:
    """Decide whether a user entry holds text I typed, not text written for me.

    Accepted suggestions, system notices and prompts sent through the SDK
    are recorded as user entries too, but none of them are my own words.

    Args:
        transcript_entry: One user entry of a session transcript.

    Returns:
        True when the entry records a prompt I typed.
    """
    for flag_name in ("isSidechain", "isMeta", "isCompactSummary"):
        if transcript_entry.get(flag_name) is True:
            return False
    prompt_source = transcript_entry.get("promptSource")
    if prompt_source is not None:
        return prompt_source in TYPED_PROMPT_SOURCES
    # Older entries record no prompt source; their origin, when present, says who wrote them.
    origin = transcript_entry.get("origin")
    if isinstance(origin, dict):
        return origin.get("kind") == "human"
    return True


def typed_text(transcript_entry: Mapping[str, object]) -> str:
    """Pull out the text I typed from one transcript entry.

    Args:
        transcript_entry: One parsed line of a session transcript.

    Returns:
        The typed text, or an empty string when the entry is anything else:
        an assistant message, a tool result, a subagent's line, a compaction
        summary, text I did not type, or a block the harness wrapped in tags.
    """
    is_user_entry = transcript_entry.get("type") == "user"
    if not is_user_entry or not is_typed_by_me(transcript_entry):
        return ""
    message = transcript_entry.get("message")
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    text_parts: List[str] = []
    if isinstance(content, str):
        text_parts.append(content)
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                block_text = block.get("text")
                if isinstance(block_text, str):
                    text_parts.append(block_text)
    joined_text = "\n".join(text_parts)
    message_text = joined_text.strip()
    if message_text.startswith("<") or message_text.startswith(COMPACTION_SUMMARY_OPENING):
        return ""
    return message_text


def is_excluded_transcript_folder(project_folder_name: str, excluded_names: List[str]) -> bool:
    """Decide whether a transcript folder belongs to a project that must never be scanned.

    Claude Code names the folder after the session's path with every other
    character turned into a dash, so an excluded name matches as a run of
    whole dash-separated words. This errs towards excluding: excluding
    `shop` also skips `card-shop-website`.

    Args:
        project_folder_name: The name of the folder holding the transcript.
        excluded_names: Casefolded project folder names that are never scanned.

    Returns:
        True when the folder name contains an excluded project's name.
    """
    padded_folder_name = project_folder_name.casefold() + "-"
    for excluded_name in excluded_names:
        padded_excluded_name = f"-{excluded_name}-"
        if padded_excluded_name in padded_folder_name:
            return True
    return False


def claude_config_folder(home: Path) -> Path:
    """Locate Claude Code's configuration folder, as Claude Code and bootstrap both find it.

    Args:
        home: The home directory.

    Returns:
        CLAUDE_CONFIG_DIR when it is set, with `~` expanded, or `.claude` in home.
    """
    raw_config_override = os.environ.get("CLAUDE_CONFIG_DIR", "")
    config_override = raw_config_override.strip()
    if config_override:
        return Path(config_override).expanduser()
    return home / ".claude"


class ClaudeHarness(Harness):
    """Claude Code: CLAUDE.md, settings.json hooks and JSON Lines transcripts."""

    name = "claude"
    display_name = "Claude Code"
    claims_unnamed_hooks = True

    def is_running(self) -> bool:
        """Tell whether this process was started from inside Claude Code.

        Returns:
            True when CLAUDECODE is 1, as Claude Code sets it for its shells.
        """
        return os.environ.get("CLAUDECODE") == "1"

    def config_folder(self) -> Path:
        """Locate Claude Code's configuration folder on this machine.

        Returns:
            The folder claude_config_folder finds under this user's home.
        """
        return claude_config_folder(Path.home())

    def instructions_file(self) -> Path:
        """Locate the user-wide CLAUDE.md, whose imports load the core rules.

        Returns:
            CLAUDE.md in the configuration folder.
        """
        return self.config_folder() / "CLAUDE.md"

    def loaded_files(self, start_path: Path) -> LoadedFiles:
        """Work out which files Claude Code loads with one file, by following its `@` imports.

        Args:
            start_path: The file to start from, such as CLAUDE.md.

        Returns:
            The start file and every file its imports reach.
        """
        return walk_imports(start_path)

    def loading_fix(self, core_file_names: Sequence[str]) -> str:
        """Say which `@` imports to check when sessions load the core index but not every core file.

        Args:
            core_file_names: The core files that do not load, by name, at least one.

        Returns:
            The imports the core index needs, and how near CLAUDE.md must import it.
        """
        import_texts: List[str] = []
        for file_name in core_file_names:
            import_texts.append(f"`@{file_name}`")
        return (
            f"Check that hippo/core/index.md imports {join_phrases(import_texts)}, that each exists as UTF-8 text, "
            f"and that {self.instructions_file().name} imports the core index within "
            f"{MAXIMUM_IMPORT_HOPS - 1} hops"
        )

    def parse_hook_input(self, raw_input: Mapping[str, object]) -> HookInput:
        """Read the fields Claude Code gives its SessionStart hook.

        Args:
            raw_input: The JSON object the hook received, or an empty one.

        Returns:
            What the input says. `source` is `startup`, `resume`, `clear` or
            `compact`, and a missing one counts as a launch.
        """
        source = text_field(raw_input, "source")
        origin: SessionOrigin = "other"
        if source in ("", "startup"):
            origin = "launched"
        elif source == "resume":
            origin = "resumed"
        return HookInput(
            is_session_start=text_field(raw_input, "hook_event_name") == "SessionStart",
            origin=origin,
            working_directory=text_field(raw_input, "cwd"),
        )

    def remember_session(self, raw_input: Mapping[str, object]) -> None:
        """Export the session's model and transcript path for later `hippo` calls.

        Each value is exported only when it is safe to write inside single
        quotes, since Claude Code sources the export file as shell.

        Args:
            raw_input: The JSON the SessionStart hook received.
        """
        model = text_field(raw_input, "model")
        if is_safe_model(model):
            export_for_session("HIPPO_MODEL", model)
        # A write reads the session's model from the transcript.
        transcript_location = text_field(raw_input, "transcript_path")
        if is_safe_inside_single_quotes(transcript_location):
            export_for_session("HIPPO_TRANSCRIPT", transcript_location)

    def session_model(self) -> str:
        """Read the session's model, preferring the transcript to the hook's word.

        The transcript follows a mid-session model switch; HIPPO_MODEL holds
        the model the SessionStart hook was told when the session began.

        Returns:
            The model ID, or an empty string when neither names one.
        """
        transcript_location = os.environ.get("HIPPO_TRANSCRIPT", "").strip()
        transcript_model = model_from_transcript(transcript_location)
        if transcript_model:
            return transcript_model
        return os.environ.get("HIPPO_MODEL", "").strip()

    def session_start_output(self, notice: str, context_text: str) -> Dict[str, object]:
        """Build the JSON the SessionStart hook prints.

        Claude Code adds `additionalContext` to Claude's context and shows
        `systemMessage` to me; plain hook output is never shown to me.

        Args:
            notice: The line to show me, or "" to show nothing.
            context_text: The session-start block for Claude.

        Returns:
            The hook output, ready for json.dumps.
        """
        specific_output: Dict[str, object] = {
            "hookEventName": "SessionStart",
            "additionalContext": context_text,
        }
        hook_output: Dict[str, object] = {"hookSpecificOutput": specific_output}
        if notice:
            hook_output["systemMessage"] = notice
        return hook_output

    def precompact_output(self, instructions: str) -> str:
        """Write the PreCompact hook's output, which Claude Code adds to its compaction instructions.

        Args:
            instructions: Hippo's instructions for the compaction summary, as plain text.

        Returns:
            The instructions unchanged: Claude Code reads the hook's plain output.
        """
        return instructions

    def memory_folder(self) -> Path:
        """Locate the folder where Claude Code keeps per-project data, auto memory included.

        Returns:
            The `projects` folder inside the configuration folder.
        """
        return self.config_folder() / "projects"

    def memory_files(self) -> List[Path]:
        """List the auto memory files of every project on this machine.

        Returns:
            Each `projects/*/memory/*.md` file, sorted by path.
        """
        return sorted(self.memory_folder().glob("*/memory/*.md"))

    def transcript_files(self) -> List[Path]:
        """List the session transcripts of every project on this machine.

        Returns:
            Each `projects/*/*.jsonl` file, sorted by path.
        """
        return sorted(self.memory_folder().glob("*/*.jsonl"))

    def is_excluded_transcript(self, transcript_path: Path, excluded_names: List[str]) -> bool:
        """Tell from its project folder's name whether a transcript is never scanned.

        Args:
            transcript_path: A session transcript.
            excluded_names: Casefolded project folder names that are never scanned.

        Returns:
            True when the folder holding the transcript names an excluded project.
        """
        return is_excluded_transcript_folder(transcript_path.parent.name, excluded_names)

    def read_transcript(self, transcript_path: Path) -> Iterator[TranscriptEntry]:
        """Read a session's JSON Lines transcript entry by entry.

        Claude Code names a transcript after its session and keeps it in a
        folder named for the project, which stand in for what an entry lacks.

        Args:
            transcript_path: A session transcript.

        Yields:
            Each entry that parses as a JSON object; nothing when the file cannot be opened.
        """
        try:
            transcript_file = open(transcript_path, "r", encoding="utf-8", errors="replace")
        except OSError:
            return
        with transcript_file:
            for transcript_line in transcript_file:
                try:
                    parsed_entry: object = json.loads(transcript_line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(parsed_entry, dict):
                    continue
                yield TranscriptEntry(
                    typed_text=typed_text(parsed_entry),
                    timestamp_text=text_field(parsed_entry, "timestamp"),
                    working_directory=text_field(parsed_entry, "cwd"),
                    session_id=text_field(parsed_entry, "sessionId") or transcript_path.stem,
                    fallback_project_name=transcript_path.parent.name,
                )
