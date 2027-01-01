"""The rules Claude Code follows to load a memory file and the files it imports with `@` lines."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from harnesses.base import LoadedFiles

# Claude Code reads no import inside a code block or a code span. bin/hippo.py has the same two
# patterns for Hippo's own wikilinks; they stay separate because either set of rules may change.
FENCED_CODE_PATTERN = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_PATTERN = re.compile(r"`[^`\n]*`")
# An optional drive letter covers the absolute imports bootstrap writes on Windows, and a
# `~` may sit inside a path as well as start it, as in Windows short names like RUNNER~1.
IMPORT_PATTERN = re.compile(r"(?:^|\s)@((?:[A-Za-z]:)?[A-Za-z0-9_./\\~-]+\.md)")
# Claude Code follows imports at most this many hops from the file that starts the chain.
MAXIMUM_IMPORT_HOPS = 5


def import_targets(importing_path: Path, file_text: str) -> List[Path]:
    """List the files a markdown file imports with `@path` lines, outside code.

    Args:
        importing_path: The file the text came from; relative imports resolve from its folder.
        file_text: The file's text.

    Returns:
        The imported paths, resolved, in the order they appear.
    """
    without_fences = FENCED_CODE_PATTERN.sub("", file_text)
    prose_text = INLINE_CODE_PATTERN.sub("", without_fences)
    target_paths: List[Path] = []
    for match in IMPORT_PATTERN.finditer(prose_text):
        import_text = match.group(1)
        if import_text.startswith("~"):
            expanded_path = Path(import_text).expanduser()
            target_paths.append(expanded_path.resolve())
        else:
            joined_path = importing_path.parent / import_text
            target_paths.append(joined_path.resolve())
    return target_paths


def read_memory_file(file_path: Path) -> Optional[str]:
    """Read a file the way Claude Code loads a memory file, or report that it cannot.

    Args:
        file_path: The file to read.

    Returns:
        The file's text, or None when it is missing, unreadable or not UTF-8.
    """
    try:
        if not file_path.is_file():
            return None
        return file_path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


def walk_imports(start_path: Path) -> LoadedFiles:
    """Follow `@` imports from a file, as Claude Code does when loading memory files.

    Args:
        start_path: The file to start from, such as CLAUDE.md.

    Returns:
        The files that load and the ones that do not. Imports more than
        MAXIMUM_IMPORT_HOPS deep are not followed.
    """
    pending_entries: List[Tuple[Path, int]] = [(start_path.resolve(), 0)]
    line_counts: Dict[Path, int] = {}
    unloaded_paths: List[Path] = []
    # Breadth-first, so each file is first reached by its shortest chain of imports.
    while pending_entries:
        current_path, hop_count = pending_entries.pop(0)
        if current_path in line_counts or current_path in unloaded_paths:
            continue
        file_text = read_memory_file(current_path)
        if file_text is None:
            unloaded_paths.append(current_path)
            continue
        line_counts[current_path] = len(file_text.splitlines())
        if hop_count >= MAXIMUM_IMPORT_HOPS:
            continue
        for imported_path in import_targets(current_path, file_text):
            pending_entries.append((imported_path, hop_count + 1))
    return LoadedFiles(line_counts=line_counts, unloaded_paths=unloaded_paths)
