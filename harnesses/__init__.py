"""Hippo's harness adapters, and how the CLI finds the one a command runs in.

To add a harness, add a package beside `claude` whose module defines a
subclass of `harnesses.base.Harness`, and list the class in HARNESS_CLASSES.
"""

from __future__ import annotations

from typing import List, Optional, Type

from harnesses.base import (
    Harness,
    HookInput,
    TranscriptEntry,
    is_safe_inside_single_quotes,
    is_safe_model,
    join_phrases,
)
from harnesses.claude import ClaudeHarness

__all__ = [
    "HARNESS_CLASSES",
    "Harness",
    "HookInput",
    "TranscriptEntry",
    "all_harnesses",
    "harness_named",
    "is_safe_inside_single_quotes",
    "is_safe_model",
    "join_phrases",
    "running_harness",
    "unnamed_hook_harness",
]

HARNESS_CLASSES: List[Type[Harness]] = [ClaudeHarness]


def all_harnesses() -> List[Harness]:
    """Make one adapter for every harness Hippo supports.

    Returns:
        The adapters, in HARNESS_CLASSES order.
    """
    harnesses: List[Harness] = []
    for harness_class in HARNESS_CLASSES:
        harnesses.append(harness_class())
    return harnesses


def harness_named(name: str) -> Optional[Harness]:
    """Find the adapter for a harness by its short name.

    Args:
        name: The short name, such as `claude`.

    Returns:
        The adapter, or None when no supported harness has that name.
    """
    for harness in all_harnesses():
        if harness.name == name:
            return harness
    return None


def unnamed_hook_harness() -> Optional[Harness]:
    """Find the harness whose older hooks run without --harness.

    Returns:
        The adapter that claims them, or None when none does.
    """
    for harness in all_harnesses():
        if harness.claims_unnamed_hooks:
            return harness
    return None


def running_harness() -> Optional[Harness]:
    """Find the harness this process was started from inside, by its environment marker.

    A `hippo` command typed into an ordinary terminal finds none. A hook
    names its harness with --harness instead, since a harness need not mark
    its hooks' environment.

    Returns:
        The adapter, or None outside every supported harness.
    """
    for harness in all_harnesses():
        if harness.is_running():
            return harness
    return None
