#!/usr/bin/env python3
"""Hippo: the command-line tool for a git-synced markdown knowledge vault.

Python 3 standard library only, so the same file runs on Linux, macOS and
Windows. Invoke it as `<python> <vault>/bin/hippo.py <subcommand>`.
"""

from __future__ import annotations

import argparse
import codecs
import datetime
import difflib
import fnmatch
import hashlib
import http.client
import io
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import textwrap
import threading
import unicodedata
import urllib.request
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Dict, List, Literal, Optional, Sequence, Tuple, Union

# The harness adapters live at the vault root, one folder above this script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harnesses import (  # noqa: E402 - importable only once the vault root is on the path
    Harness,
    TranscriptEntry,
    all_harnesses,
    harness_named,
    running_harness,
)

JsonValue = Union[str, int, float, bool, None, List["JsonValue"], Dict[str, "JsonValue"]]
Meta = Dict[str, JsonValue]
AnswerChange = Literal["reverses", "restates", ""]
# How the vault's copy of one of Hippo's files compares with the installed version's.
VaultCopy = Literal["as installed", "edited", "deleted", "new"]

# The knowledge in active use lives under one folder, apart from the inbox, archive and tooling.
KNOWLEDGE_ROOT = "hippo"
CORE_FOLDER = f"{KNOWLEDGE_ROOT}/core"
# The user's core files that hippo/core/index.md imports into every session, each with what a warning calls it.
IMPORTED_CORE_FILES = [
    ("my-rules.md", "personal rules"),
    ("me.md", "personal details"),
    ("style.md", "writing style rules"),
    ("coding-standards.md", "coding standards"),
]
HUBS_FOLDER = f"{KNOWLEDGE_ROOT}/hubs"
NODES_FOLDER = f"{KNOWLEDGE_ROOT}/nodes"
RESEARCH_FOLDER = f"{KNOWLEDGE_ROOT}/research"
VAULT_FOLDERS = [
    CORE_FOLDER,
    HUBS_FOLDER,
    NODES_FOLDER,
    RESEARCH_FOLDER,
    "inbox",
    "archive",
    "templates",
    "config",
]
# The thresholds config/settings.json ships with, used for any it lacks: inbox reminders, size budgets and limits.
DEFAULT_SETTINGS: Dict[str, int] = {
    "inbox_reminder_items": 10,
    "inbox_reminder_days": 7,
    "core_line_budget": 200,
    "node_line_limit": 60,
    "pull_timeout_seconds": 4,
    "search_result_limit": 8,
    "transcript_scan_days": 30,
    "hub_proposal_minimum_nodes": 3,
}
# Settings that belong to the user, one file each. An update adds a missing file and never replaces one.
MY_SETTINGS_FOLDER = "config/my-settings"


@dataclass(frozen=True)
class MySetting:
    """A setting that belongs to the user, kept in a file of its own."""

    # The file's path inside the vault.
    path_text: str
    # The one key the file holds.
    key: str


UPDATE_CHECK_SETTING = MySetting(f"{MY_SETTINGS_FOLDER}/update-check.json", "update_check")
EXCLUDED_PROJECTS_SETTING = MySetting(
    f"{MY_SETTINGS_FOLDER}/transcript-scan-excluded-projects.json", "transcript_scan_excluded_projects"
)
# Saved research leaves a notice here, one per topic, so ingest files the topic under hubs and links it.
RESEARCH_NOTICE_FOLDER = "inbox/research"
RESEARCH_NOTICE_TYPE = "research-notice"
# Each event in a research notice's body is a list item: `- <date>: <what happened>`.
NOTICE_EVENT_PREFIX = "- "
# My own nodes. A capture can correct one of these, never research, which is evidence.
PERSONAL_FOLDERS = [CORE_FOLDER, HUBS_FOLDER, NODES_FOLDER]
# Folders whose nodes are searched and linked. The inbox and archive stay out.
KNOWLEDGE_FOLDERS = PERSONAL_FOLDERS + [RESEARCH_FOLDER]
CAPTURE_TYPES = ["preference", "fact", "decision", "lesson", "project"]
NODE_TYPES = CAPTURE_TYPES + ["hub", "research"]
BASIS_VALUES = ["stated", "observed", "inferred", "researched"]
PERSONAL_STATUS_VALUES = ["active", "superseded"]
# Only research expires, so only research may be marked due.
STATUS_VALUES = PERSONAL_STATUS_VALUES + ["due"]
PRIMARY_SOURCE_CLASSES = ["primary-official", "primary-code"]
SOURCE_CLASSES = ["primary-official", "primary-code", "secondary-reputable", "community", "unknown"]
REQUIRED_KEYS = [
    "type",
    "tags",
    "created",
    "updated",
    "author_model",
    "author_tool",
    "basis",
    "confidence",
    "confidence_reason",
    "status",
]
# Required keys whose value is a list, so an empty list is a complete value.
LIST_KEYS = ["tags", "sources"]
# The key an older Hippo used to point a topic index at its dated report file.
LEGACY_REPORT_KEY = "current_report"
RESEARCH_REQUIRED_KEYS = ["question", "last_verified", "reverify_after_days", "sources", "method"]
META_KEY_ORDER = [
    "title",
    "type",
    "tags",
    "created",
    "updated",
    "author_model",
    "author_tool",
    "basis",
    "confidence",
    "confidence_reason",
    "confidence_pinned",
    "status",
]
WINDOWS_RESERVED_NAMES = [
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
]
WINDOWS_INVALID_CHARACTERS = '<>:"/\\|?*'
MAXIMUM_SLUG_LENGTH = 60
PLAIN_SCALAR_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _./()',+-]*$")
META_LINE_PATTERN = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$")
BLOCK_ITEM_PATTERN = re.compile(r"^\s*-\s+(.*)$")
MAPPING_ITEM_PATTERN = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):\s+(.*)$")
NESTED_PAIR_PATTERN = re.compile(r"^\s+([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$")
INLINE_COMMENT_PATTERN = re.compile(r"\s+#.*$")
QUOTED_WITH_COMMENT_PATTERN = re.compile(r"""^("(?:[^"\\]|\\.)*"|'[^']*')\s+#.*$""")


class HippoError(Exception):
    """A problem the CLI reports to the caller as a message and a failing exit code."""


def current_time() -> datetime.datetime:
    """Read the clock: the one source of the current moment for every command.

    Returns:
        The current time in UTC.
    """
    return datetime.datetime.now(datetime.timezone.utc)


def current_date() -> datetime.date:
    """Return today's date in local time, read from the same clock as current_time.

    Returns:
        The local date of the current moment.
    """
    utc_moment = current_time()
    local_moment = utc_moment.astimezone()
    return local_moment.date()


# The UTC moment that starts each inbox file name, such as 20261208T120000Z.
CAPTURE_TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def default_confidence_config() -> Meta:
    """Return the built-in confidence settings, used when the config file is absent.

    Returns:
        The confidence configuration: re-verification window and guardrail numbers.
    """
    guardrails: Meta = {
        "high_score_minimum": 8,
        "unsourced_research_maximum": 3,
        "bare_inference_maximum": 6,
        "primary_floor_minimum": 8,
        "minimum_reason_words": 3,
    }
    usage: Meta = {
        "core_promotion_minimum": 8,
        "treat_as_lead_at_or_below": 5,
        "recheck_at_ingest_at_or_below": 4,
    }
    return {"reverify_after_days": 30, "guardrails": guardrails, "usage": usage}


def default_models_config() -> Meta:
    """Return the built-in model tiers, used when the config file is absent.

    Returns:
        An empty tier table in which every model falls to the default tier.
    """
    tiers: Meta = {"strong": [], "standard": [], "weak": []}
    return {"tiers": tiers, "default": "weak"}


def parse_json_object(json_text: str) -> Meta:
    """Parse text that should hold one JSON object.

    Args:
        json_text: The text to parse.

    Returns:
        The object, or an empty one when the text is not a JSON object.
    """
    try:
        parsed_json = json.loads(json_text)
    except ValueError:
        return {}
    if isinstance(parsed_json, dict):
        return parsed_json
    return {}


def read_json_file(path: Path) -> Meta:
    """Read a JSON object from a file, returning nothing usable as an empty object.

    Args:
        path: The JSON file to read.

    Returns:
        The parsed object, or an empty one when the file is missing or
        malformed, which includes one that is not saved as UTF-8.
    """
    try:
        # utf-8-sig also reads files that Windows tools start with a byte order mark.
        file_text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return {}
    return parse_json_object(file_text)


def load_config(vault: Path, file_name: str, defaults: Meta) -> Meta:
    """Load one config file over its defaults, one level of nesting deep.

    Args:
        vault: The vault root.
        file_name: The file name inside the vault's config folder.
        defaults: The built-in values to fall back on.

    Returns:
        The defaults with the file's values laid over them.
    """
    merged: Meta = dict(defaults)
    file_values = read_json_file(vault / "config" / file_name)
    for key, file_value in file_values.items():
        default_value = merged.get(key)
        if isinstance(default_value, dict) and isinstance(file_value, dict):
            combined: Meta = dict(default_value)
            combined.update(file_value)
            merged[key] = combined
        else:
            merged[key] = file_value
    return merged


def load_settings(vault: Path) -> Meta:
    """Load the thresholds that are not about confidence.

    Args:
        vault: The vault root.

    Returns:
        The built-in defaults with config/settings.json laid over them.
    """
    defaults: Meta = {}
    defaults.update(DEFAULT_SETTINGS)
    return load_config(vault, "settings.json", defaults)


def read_my_setting(vault: Path, setting: MySetting) -> Optional[JsonValue]:
    """Read a setting that belongs to the user.

    Args:
        vault: The vault root.
        setting: The setting to read.

    Returns:
        The setting's value, or None when the file does not exist.

    Raises:
        HippoError: When the file exists but the setting cannot be read from
            it, so a typing mistake never passes for the default.
    """
    try:
        # utf-8-sig also reads files that Windows tools start with a byte order mark.
        file_text = (vault / setting.path_text).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as error:
        raise HippoError(f"could not read {setting.path_text}: {error}") from error
    file_values = parse_json_object(file_text)
    setting_value = file_values.get(setting.key)
    if setting_value is None:
        raise HippoError(f"{setting.path_text} does not hold a JSON object with a value for {setting.key}")
    return setting_value


def is_update_check_on(vault: Path) -> bool:
    """Tell whether session start may look for a new version of Hippo.

    Args:
        vault: The vault root.

    Returns:
        True unless the user turned the check off.

    Raises:
        HippoError: When the setting's file is not readable as true or false.
    """
    is_check_on = read_my_setting(vault, UPDATE_CHECK_SETTING)
    if is_check_on is None:
        return True
    if not isinstance(is_check_on, bool):
        raise HippoError(f"{UPDATE_CHECK_SETTING.key} in {UPDATE_CHECK_SETTING.path_text} must be true or false")
    return is_check_on


def excluded_project_names(vault: Path) -> List[str]:
    """List the projects whose session transcripts must never be scanned.

    Args:
        vault: The vault root.

    Returns:
        The projects' folder names, casefolded.

    Raises:
        HippoError: When the setting's file is not readable as a list of
            names, since scanning anyway could read an excluded project.
    """
    setting = EXCLUDED_PROJECTS_SETTING
    project_names = read_my_setting(vault, setting)
    excluded_names: List[str] = []
    if project_names is None:
        return excluded_names
    list_problem = f"{setting.key} in {setting.path_text} must be a list of project folder names"
    if not isinstance(project_names, list):
        raise HippoError(list_problem)
    for project_name in project_names:
        if not isinstance(project_name, str):
            raise HippoError(list_problem)
        excluded_names.append(project_name.casefold())
    return excluded_names


def as_integer(candidate: JsonValue) -> Optional[int]:
    """Narrow a JSON value to an integer, treating booleans as not integers.

    Args:
        candidate: The value to narrow.

    Returns:
        The integer, or None when the value is anything else.
    """
    if isinstance(candidate, bool) or not isinstance(candidate, int):
        return None
    return candidate


def config_number(config: Meta, section: Optional[str], key: str, fallback: int) -> int:
    """Read an integer setting, tolerating a missing or mistyped value.

    Args:
        config: The loaded configuration.
        section: The nested section holding the key, or None for the top level.
        key: The setting name.
        fallback: The value to use when the setting is absent or not an integer.

    Returns:
        The setting as an integer.
    """
    container: JsonValue = config
    if section is not None:
        container = config.get(section)
    if not isinstance(container, dict):
        return fallback
    setting = as_integer(container.get(key))
    if setting is None:
        return fallback
    return setting


def setting_number(settings: Meta, key: str) -> int:
    """Read one of the thresholds in config/settings.json.

    Args:
        settings: The loaded settings.
        key: The setting's name, which DEFAULT_SETTINGS must hold.

    Returns:
        The setting, or its built-in default when it is absent or not an integer.

    Raises:
        KeyError: When the setting has no built-in default.
    """
    return config_number(settings, None, key, DEFAULT_SETTINGS[key])


# ---------------------------------------------------------------------------
# Frontmatter
# ---------------------------------------------------------------------------


def parse_scalar(raw_value: str) -> JsonValue:
    """Parse one frontmatter value written on a single line.

    Values the CLI writes are JSON, which is also valid YAML. Hand-written
    values may be plain YAML scalars or unquoted flow lists.

    Args:
        raw_value: The text after the key's colon.

    Returns:
        The parsed value.
    """
    stripped_value = raw_value.strip()
    if stripped_value == "":
        return ""
    try:
        parsed_json: JsonValue = json.loads(stripped_value)
        return parsed_json
    except ValueError:
        pass
    is_quoted = stripped_value.startswith('"') or stripped_value.startswith("'")
    # A hand-written value may end in a YAML comment.
    uncommented_value = stripped_value
    quoted_match = QUOTED_WITH_COMMENT_PATTERN.match(stripped_value)
    if quoted_match:
        uncommented_value = quoted_match.group(1)
    if not is_quoted:
        uncommented_value = INLINE_COMMENT_PATTERN.sub("", stripped_value)
    if uncommented_value != stripped_value:
        try:
            uncommented_json: JsonValue = json.loads(uncommented_value)
            return uncommented_json
        except ValueError:
            pass
    if uncommented_value.startswith("[") and uncommented_value.endswith("]"):
        inner_text = uncommented_value[1:-1]
        list_items: List[JsonValue] = []
        for piece in inner_text.split(","):
            trimmed_piece = piece.strip()
            item_text = trimmed_piece.strip("\"'")
            if item_text:
                list_items.append(item_text)
        return list_items
    is_double_quoted = uncommented_value.startswith('"') and uncommented_value.endswith('"')
    is_single_quoted = uncommented_value.startswith("'") and uncommented_value.endswith("'")
    if len(uncommented_value) >= 2 and (is_double_quoted or is_single_quoted):
        return uncommented_value[1:-1]
    return uncommented_value


def parse_node_text(node_text: str) -> Tuple[Meta, str]:
    """Split a node into its frontmatter and its body.

    Args:
        node_text: The full text of a markdown file.

    Returns:
        The frontmatter values and the body. A file without a frontmatter
        block yields empty frontmatter and the whole text as the body.
    """
    normalized_text = node_text.replace("\r\n", "\n")
    if not normalized_text.startswith("---\n"):
        return {}, normalized_text
    lines = normalized_text.split("\n")
    closing_index = -1
    for line_index in range(1, len(lines)):
        if lines[line_index].strip() == "---":
            closing_index = line_index
            break
    if closing_index == -1:
        return {}, normalized_text
    meta: Meta = {}
    open_list_key = ""
    open_mapping: Optional[Meta] = None
    for line in lines[1:closing_index]:
        block_match = BLOCK_ITEM_PATTERN.match(line)
        if open_list_key and block_match:
            open_list = meta[open_list_key]
            item_text = block_match.group(1)
            mapping_match = MAPPING_ITEM_PATTERN.match(item_text)
            open_mapping = None
            if not isinstance(open_list, list):
                continue
            if mapping_match:
                # A block item written as `- key: value` starts a mapping.
                open_mapping = {mapping_match.group(1): parse_scalar(mapping_match.group(2))}
                open_list.append(open_mapping)
            else:
                open_list.append(parse_scalar(item_text))
            continue
        nested_match = NESTED_PAIR_PATTERN.match(line)
        if open_mapping is not None and nested_match:
            open_mapping[nested_match.group(1)] = parse_scalar(nested_match.group(2))
            continue
        key_match = META_LINE_PATTERN.match(line)
        if not key_match:
            continue
        open_mapping = None
        key = key_match.group(1)
        raw_value = key_match.group(2)
        if raw_value.strip() == "":
            meta[key] = []
            open_list_key = key
        else:
            meta[key] = parse_scalar(raw_value)
            open_list_key = ""
    body_lines = lines[closing_index + 1 :]
    if body_lines and body_lines[0] == "":
        body_lines = body_lines[1:]
    body = "\n".join(body_lines)
    return meta, body


def format_scalar(frontmatter_value: JsonValue) -> str:
    """Format one frontmatter value on a single line, as valid YAML.

    Args:
        frontmatter_value: The value to write.

    Returns:
        A plain scalar when that is unambiguous, otherwise JSON.
    """
    if isinstance(frontmatter_value, str):
        is_trimmed = frontmatter_value == frontmatter_value.strip()
        if PLAIN_SCALAR_PATTERN.match(frontmatter_value) and is_trimmed:
            try:
                json.loads(frontmatter_value)
            except ValueError:
                return frontmatter_value
    return json.dumps(frontmatter_value, ensure_ascii=False)


def format_node(meta: Meta, body: str) -> str:
    """Join frontmatter and a body into the text of a node.

    Args:
        meta: The frontmatter values.
        body: The node body.

    Returns:
        The full file text, with known keys in a fixed order.
    """
    ordered_keys: List[str] = []
    for key in META_KEY_ORDER:
        if key in meta:
            ordered_keys.append(key)
    for key in meta:
        if key not in ordered_keys:
            ordered_keys.append(key)
    lines = ["---"]
    for key in ordered_keys:
        formatted_value = format_scalar(meta[key])
        lines.append(f"{key}: {formatted_value}")
    lines.append("---")
    lines.append("")
    frontmatter_text = "\n".join(lines)
    return frontmatter_text + "\n" + body


def meta_text(meta: Meta, key: str) -> str:
    """Read a frontmatter value as text.

    Args:
        meta: The frontmatter values.
        key: The key to read.

    Returns:
        The value as a string, or an empty string when absent.
    """
    stored_value = meta.get(key)
    if stored_value is None:
        return ""
    if isinstance(stored_value, str):
        return stored_value
    return json.dumps(stored_value, ensure_ascii=False)


def meta_list(meta: Meta, key: str) -> List[JsonValue]:
    """Read a frontmatter value as a list.

    Args:
        meta: The frontmatter values.
        key: The key to read.

    Returns:
        The list, an empty list when absent, or a one-item list for a scalar.
    """
    stored_value = meta.get(key)
    if stored_value is None or stored_value == "":
        return []
    if isinstance(stored_value, list):
        return stored_value
    return [stored_value]


def meta_confidence(meta: Meta) -> int:
    """Read a node's confidence score.

    Args:
        meta: The frontmatter values.

    Returns:
        The score, or 0 when it is missing or not an integer.
    """
    confidence = as_integer(meta.get("confidence"))
    if confidence is None:
        return 0
    return confidence


# ---------------------------------------------------------------------------
# Names that are valid on every operating system
# ---------------------------------------------------------------------------


def slugify(title: str) -> str:
    """Turn a title into a stable kebab-case slug that is a valid filename everywhere.

    Args:
        title: The human-readable title.

    Returns:
        A lowercase ASCII slug, never empty and never a reserved Windows name.
    """
    decomposed_title = unicodedata.normalize("NFKD", title)
    ascii_bytes = decomposed_title.encode("ascii", "ignore")
    ascii_title = ascii_bytes.decode("ascii")
    lowercase_title = ascii_title.lower()
    hyphenated_title = re.sub(r"[^a-z0-9]+", "-", lowercase_title)
    trimmed_slug = hyphenated_title.strip("-")
    shortened_slug = trimmed_slug[:MAXIMUM_SLUG_LENGTH]
    slug = shortened_slug.strip("-")
    if slug == "":
        return "node"
    if slug.upper() in WINDOWS_RESERVED_NAMES:
        return "node-" + slug
    return slug


def title_key(title: str) -> str:
    """Reduce a title to the form that decides whether two titles are the same.

    A slug cannot decide this, because it drops punctuation and non-ASCII
    characters: "C conventions" and "C# conventions" share a slug.

    Args:
        title: The human-readable title.

    Returns:
        The title without case, with hyphens and underscores as spaces and
        runs of whitespace collapsed.
    """
    caseless_title = title.casefold()
    spaced_title = re.sub(r"[-_]", " ", caseless_title)
    title_words = spaced_title.split()
    return " ".join(title_words)


def filename_problems(file_name: str) -> List[str]:
    """List the reasons a filename would be invalid on Windows.

    Args:
        file_name: The filename to check, without any directory.

    Returns:
        One message per problem; empty when the name is valid everywhere.
    """
    problems: List[str] = []
    for character in file_name:
        if character in WINDOWS_INVALID_CHARACTERS or ord(character) < 32:
            problems.append(f"contains the character {character!r}")
            break
    if file_name.endswith(".") or file_name.endswith(" "):
        problems.append("ends with a dot or space")
    name_before_first_dot = file_name.split(".")[0]
    if name_before_first_dot.upper() in WINDOWS_RESERVED_NAMES:
        problems.append("is a reserved Windows device name")
    return problems


# ---------------------------------------------------------------------------
# Confidence guardrails
# ---------------------------------------------------------------------------


def has_primary_source(meta: Meta) -> bool:
    """Check whether a node records a primary source that can be located.

    Args:
        meta: The frontmatter values.

    Returns:
        True when at least one primary source has a URL or a path.
    """
    for source in meta_list(meta, "sources"):
        if not isinstance(source, dict):
            continue
        source_class = source.get("class")
        has_location = bool(source.get("url")) or bool(source.get("path"))
        if source_class in PRIMARY_SOURCE_CLASSES and has_location:
            return True
    return False


def check_guardrails(meta: Meta, confidence_config: Meta) -> List[str]:
    """Check a node's confidence score against the guardrails.

    The score itself is the writing agent's judgment; this only rejects
    scores the recorded evidence cannot support.

    Args:
        meta: The node's frontmatter.
        confidence_config: The confidence configuration.

    Returns:
        One message per failed guardrail; empty when the score is acceptable.
    """
    problems: List[str] = []
    confidence = as_integer(meta.get("confidence"))
    if confidence is None or confidence < 1 or confidence > 10:
        return ["confidence must be an integer from 1 to 10"]
    minimum_reason_words = config_number(confidence_config, "guardrails", "minimum_reason_words", 3)
    reason_words = meta_text(meta, "confidence_reason").split()
    if len(reason_words) < minimum_reason_words:
        problems.append("confidence_reason must name the evidence in a short line")
    if meta.get("confidence_pinned") is True:
        return problems

    sources = meta_list(meta, "sources")
    for source in sources:
        if not isinstance(source, dict):
            problems.append("each source must record a class and a url or path")
            continue
        if source.get("class") not in SOURCE_CLASSES:
            allowed_text = ", ".join(SOURCE_CLASSES)
            problems.append(f"source class must be one of: {allowed_text}")
        if not source.get("url") and not source.get("path"):
            problems.append("each source must record a url or a path")

    has_quote = len(meta_list(meta, "quotes")) > 0
    has_verification = len(meta_list(meta, "verified")) > 0
    has_other_evidence = len(meta_list(meta, "evidence")) > 0
    is_human_written = meta_text(meta, "author_model") == "human"
    has_primary = has_primary_source(meta)

    high_score_minimum = config_number(confidence_config, "guardrails", "high_score_minimum", 8)
    has_strong_evidence = has_primary or has_quote or has_verification or is_human_written
    if confidence >= high_score_minimum and not has_strong_evidence:
        problems.append(
            f"a score of {high_score_minimum} or above needs a primary-official or "
            "primary-code source with a url or path, the user's quoted statement, "
            "or a recorded verification step"
        )

    is_research = meta_text(meta, "type") == "research"
    unsourced_maximum = config_number(confidence_config, "guardrails", "unsourced_research_maximum", 3)
    if is_research and len(sources) == 0 and confidence > unsourced_maximum:
        problems.append(f"research with no sources listed cannot exceed {unsourced_maximum}")

    inference_maximum = config_number(confidence_config, "guardrails", "bare_inference_maximum", 6)
    is_inference = meta_text(meta, "basis") == "inferred"
    has_any_evidence = has_strong_evidence or has_other_evidence or len(sources) > 0
    if is_inference and not has_any_evidence and confidence > inference_maximum:
        problems.append(
            f"an inference with no supporting evidence listed cannot exceed {inference_maximum}"
        )

    if meta.get("primary_floor") is True:
        floor_minimum = config_number(confidence_config, "guardrails", "primary_floor_minimum", 8)
        has_official_source = False
        for source in sources:
            if not isinstance(source, dict):
                continue
            is_official = source.get("class") == "primary-official"
            was_fetched = bool(source.get("url")) and bool(source.get("accessed"))
            if is_official and was_fetched:
                has_official_source = True
        if not has_official_source:
            problems.append(
                "primary_floor needs a primary-official source with a url and an access date"
            )
        elif confidence < floor_minimum:
            problems.append(
                f"research read directly from its primary official source scores at least "
                f"{floor_minimum}; raise the score, or clear primary_floor if the version "
                "or date does not match"
            )
    return problems


# ---------------------------------------------------------------------------
# Research expiry
# ---------------------------------------------------------------------------


def parse_date(date_text: str) -> Optional[datetime.date]:
    """Parse an ISO date.

    Args:
        date_text: A date written as YYYY-MM-DD.

    Returns:
        The date, or None when the text is not a valid ISO date.
    """
    try:
        return datetime.date.fromisoformat(date_text.strip())
    except ValueError:
        return None


def is_due(last_verified: datetime.date, window_days: int, today: datetime.date) -> bool:
    """Decide whether research is past its re-verification window.

    Args:
        last_verified: The date the research was last verified.
        window_days: How many days a verification stays good for.
        today: The current date.

    Returns:
        True when more than the window has passed; exactly the window is not due.
    """
    age = today - last_verified
    return age.days > window_days


def reverify_window_days(confidence_config: Meta, topic_meta: Optional[Meta], given_days: Optional[int]) -> int:
    """Read how many days research stays trusted before it must be re-verified.

    Args:
        confidence_config: The confidence configuration, holding the default window.
        topic_meta: The topic's frontmatter, whose own window
            wins over the default, or None for a new topic.
        given_days: A window given with --reverify-days, which wins over both,
            or None.

    Returns:
        The window in days.
    """
    window_days = config_number(confidence_config, None, "reverify_after_days", 30)
    if topic_meta is not None:
        window_days = config_number(topic_meta, None, "reverify_after_days", window_days)
    if given_days is not None:
        window_days = given_days
    return window_days


def research_days_overdue(meta: Meta, confidence_config: Meta, today: datetime.date) -> int:
    """Count how many days past its window a research node is.

    Args:
        meta: The node's frontmatter.
        confidence_config: The confidence configuration, holding the default window.
        today: The current date.

    Returns:
        Days past the window, or 0 when the node is not due. Only active
        research with findings and a last_verified date can be due.
    """
    if meta_text(meta, "type") != "research":
        return 0
    if meta_text(meta, "status") == "superseded":
        return 0
    if meta.get("scaffold") is True:
        return 0
    last_verified = parse_date(meta_text(meta, "last_verified"))
    if last_verified is None:
        return 0
    window_days = reverify_window_days(confidence_config, meta, None)
    if not is_due(last_verified, window_days, today):
        return 0
    age = today - last_verified
    return age.days - window_days


def due_line(meta: Meta, confidence_config: Meta, today: datetime.date) -> str:
    """Build the warning line shown when research is read past its window.

    Args:
        meta: The node's frontmatter.
        confidence_config: The confidence configuration.
        today: The current date.

    Returns:
        The warning line, or an empty string when the node is not due.
    """
    if research_days_overdue(meta, confidence_config, today) == 0:
        return ""
    last_verified = parse_date(meta_text(meta, "last_verified"))
    if last_verified is None:
        return ""
    age = today - last_verified
    return (
        f"DUE FOR RE-VERIFICATION: last verified {age.days} days ago. "
        "Re-verify before relying on this."
    )


# ---------------------------------------------------------------------------
# The vault on disk
# ---------------------------------------------------------------------------


@dataclass
class Node:
    """One markdown file in the vault."""

    path: Path
    relative_path: str
    meta: Meta
    body: str
    full_text: str

    @property
    def stem(self) -> str:
        """Return the filename without its extension, which is the link target.

        Returns:
            The node's slug.
        """
        return self.path.stem

    @property
    def title(self) -> str:
        """Return the node's title, falling back to its filename.

        Returns:
            The title from frontmatter, or the slug when none is recorded.
        """
        recorded_title = meta_text(self.meta, "title")
        if recorded_title:
            return recorded_title
        return self.stem


def vault_home() -> Path:
    """Locate the vault: HIPPO_HOME, or the folder this CLI is installed in.

    Returns:
        The vault root. It may not exist when HIPPO_HOME names it.
    """
    raw_override = os.environ.get("HIPPO_HOME", "")
    override = raw_override.strip()
    if override:
        return Path(override).expanduser()
    script_path = Path(__file__).resolve()
    bin_folder = script_path.parent
    return bin_folder.parent


def read_node(vault: Path, path: Path) -> Optional[Node]:
    """Read one markdown file as a node.

    Args:
        vault: The vault root.
        path: The file to read.

    Returns:
        The node, or None when the file cannot be read.
    """
    try:
        full_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    meta, body = parse_node_text(full_text)
    relative_path = vault_relative_text(vault, path)
    return Node(path=path, relative_path=relative_path, meta=meta, body=body, full_text=full_text)


def vault_relative_text(vault: Path, path: Path) -> str:
    """Write a path inside the vault the way nodes record it: relative, with forward slashes.

    Args:
        vault: The vault root.
        path: A path inside the vault.

    Returns:
        The path relative to the vault, in POSIX form.
    """
    path_inside_vault = path.relative_to(vault)
    return path_inside_vault.as_posix()


def is_in_folder(node: Node, folder_name: str) -> bool:
    """Tell whether a node sits in a vault folder or below it.

    Args:
        node: The node to check.
        folder_name: The folder, relative to the vault, such as NODES_FOLDER.

    Returns:
        True when the node's path starts with that folder.
    """
    folder_prefix = folder_name + "/"
    return node.relative_path.startswith(folder_prefix)


def is_blank_core_file(node: Node) -> bool:
    """Tell whether a node is one of the user's core files, left blank.

    A user with nothing to say in one can empty it, which keeps the core
    index's import of it working. There is nothing in it to check.

    Args:
        node: The node to check.

    Returns:
        True for an empty core file, apart from Hippo's own rules.
    """
    is_own_core_file = is_in_folder(node, CORE_FOLDER) and node.relative_path != HIPPO_RULES_PATH
    return is_own_core_file and node.full_text.strip() == ""


def load_nodes(vault: Path, folder_names: Sequence[str]) -> List[Node]:
    """Read every markdown node under the given vault folders.

    Args:
        vault: The vault root.
        folder_names: The folders to read, recursively, relative to the vault.

    Returns:
        The nodes, sorted by path.
    """
    nodes: List[Node] = []
    for folder_name in folder_names:
        folder = vault / folder_name
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*.md")):
            node = read_node(vault, path)
            if node is not None:
                nodes.append(node)
    return nodes


def write_node_file(node_path: Path, meta: Meta, body: str) -> None:
    """Write a node to disk with LF line endings.

    Args:
        node_path: Where to write the node.
        meta: The frontmatter values.
        body: The node body.
    """
    node_path.parent.mkdir(parents=True, exist_ok=True)
    node_text = format_node(meta, body)
    with open(node_path, "w", encoding="utf-8", newline="\n") as node_file:
        node_file.write(node_text)


def has_title(node: Node, title: str) -> bool:
    """Decide whether a node is about the same thing as a title.

    Args:
        node: The node to compare.
        title: The title to compare it with.

    Returns:
        True when the titles match. A node with no title of its own, known
        only by its filename, matches when the title's slug is that filename.
    """
    recorded_title = meta_text(node.meta, "title")
    if recorded_title == "" or recorded_title == node.stem:
        return slugify(title) == node.stem
    return title_key(recorded_title) == title_key(title)


def find_node(nodes: Sequence[Node], reference: str) -> Optional[Node]:
    """Find a node by its slug or by its path inside the vault.

    Args:
        nodes: The nodes to look through.
        reference: A slug, or a vault-relative path with or without `.md`.

    Returns:
        The matching node, or None.
    """
    trimmed_reference = reference.strip()
    normalized_reference = trimmed_reference.replace("\\", "/")
    if normalized_reference.endswith(".md"):
        normalized_reference = normalized_reference[:-3]
    for node in nodes:
        if node.relative_path[:-3] == normalized_reference:
            return node
    for node in nodes:
        if node.stem == normalized_reference:
            return node
    return None


# ---------------------------------------------------------------------------
# Git
# ---------------------------------------------------------------------------


def run_git(
    repository: Path, arguments: Sequence[str], timeout_seconds: float = 60
) -> Optional["subprocess.CompletedProcess[str]"]:
    """Run git in a repository without a shell.

    Args:
        repository: The repository to run in.
        arguments: The git arguments.
        timeout_seconds: How long to wait before giving up.

    Returns:
        The completed process, or None when git is missing or timed out.
    """
    command = ["git", "-C", str(repository)]
    command.extend(arguments)
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def git_output(repository: Path, arguments: Sequence[str]) -> str:
    """Run git and return its stdout, or nothing when it fails.

    Args:
        repository: The repository to run in.
        arguments: The git arguments.

    Returns:
        The stripped stdout, or an empty string on any failure.
    """
    completed = run_git(repository, arguments)
    if completed is None or completed.returncode != 0:
        return ""
    return completed.stdout.strip()


def require_git_output(repository: Path, arguments: Sequence[str], purpose: str) -> str:
    """Run git for an answer a command cannot go on without.

    Unlike git_output, a failure is never mistaken for an empty answer.

    Args:
        repository: The repository to run in.
        arguments: The git arguments.
        purpose: What the answer is for, completing "could not ...".

    Returns:
        The stripped stdout.

    Raises:
        HippoError: When git is missing, times out or fails.
    """
    completed = run_git(repository, arguments)
    if completed is None or completed.returncode != 0:
        raise HippoError(f"could not {purpose}: {git_failure_detail(completed)}")
    return completed.stdout.strip()


def has_uncommitted_changes(vault: Path) -> bool:
    """Tell whether the vault has changes git has not committed, untracked files included.

    Args:
        vault: The vault root.

    Returns:
        True when anything is modified, staged, deleted or untracked.

    Raises:
        HippoError: When git cannot tell.
    """
    status = require_git_output(vault, ["status", "--porcelain"], "check the vault for uncommitted changes")
    return status != ""


def git_folder(vault: Path) -> Optional[Path]:
    """Locate the vault's own git folder, which git never syncs.

    Args:
        vault: The vault root.

    Returns:
        The git folder, or None when the vault folder is not itself a git
        repository or git cannot say where its folder is.
    """
    # rev-parse would also find a repository enclosing the vault, so require the vault's own.
    if not (vault / ".git").exists():
        return None
    git_folder_text = git_output(vault, ["rev-parse", "--absolute-git-dir"])
    if git_folder_text == "":
        return None
    return Path(git_folder_text)


def is_rebasing(vault: Path) -> bool:
    """Tell whether git has stopped partway through a rebase of the vault.

    Args:
        vault: The vault root.

    Returns:
        True when a rebase is in progress.
    """
    folder = git_folder(vault)
    if folder is None:
        # When git cannot name its folder, look where it usually is rather than answer "no".
        folder = vault / ".git"
    has_merge_rebase = (folder / "rebase-merge").exists()
    has_apply_rebase = (folder / "rebase-apply").exists()
    return has_merge_rebase or has_apply_rebase


def current_branch(vault: Path) -> str:
    """Name the branch the vault has checked out.

    Args:
        vault: The vault root.

    Returns:
        The branch name, "HEAD" when no branch is checked out, or an empty
        string when git cannot tell.
    """
    return git_output(vault, ["rev-parse", "--abbrev-ref", "HEAD"])


# The only branch sync and captures push. Work on any other branch is merged into it first.
SYNC_BRANCH = "main"


def is_on_sync_branch(vault: Path) -> bool:
    """Tell whether the vault has the shared branch checked out.

    Args:
        vault: The vault root.

    Returns:
        True when the current branch is SYNC_BRANCH.
    """
    return current_branch(vault) == SYNC_BRANCH


# rev-parse --verify --quiet exits 1, saying nothing, when a ref does not exist.
MISSING_REF_EXIT_CODE = 1


def upstream_branch(vault: Path, branch: str) -> str:
    """Name the branch a local branch tracks, if that branch exists.

    Unlike rev-parse @{u}, which fails the same way whether there is no
    upstream or git broke, this keeps the two apart. An upstream that is
    configured but whose ref is missing, as before the first push or after
    the remote branch is deleted, counts as none, as it does for @{u}.

    Args:
        vault: The vault root.
        branch: The local branch.

    Returns:
        The upstream's full ref name, or an empty string when there is none.

    Raises:
        HippoError: When git cannot tell.
    """
    purpose = "find the branch the vault tracks"
    upstream_reference = require_git_output(
        vault, ["for-each-ref", "--format=%(upstream)", f"refs/heads/{branch}"], purpose
    )
    if upstream_reference == "":
        return ""
    verify_result = run_git(vault, ["rev-parse", "--verify", "--quiet", upstream_reference])
    if verify_result is not None and verify_result.returncode == 0:
        return upstream_reference
    if verify_result is not None and verify_result.returncode == MISSING_REF_EXIT_CODE:
        return ""
    raise HippoError(f"could not {purpose}: {git_failure_detail(verify_result)}")


def unmerged_files(vault: Path) -> List[str]:
    """List the files git has left in a conflicted state.

    Args:
        vault: The vault root.

    Returns:
        The conflicted paths, empty when there are none.

    Raises:
        HippoError: When git cannot tell.
    """
    listed_files = require_git_output(
        vault, ["diff", "--name-only", "--diff-filter=U"], "check the vault for conflicted files"
    )
    if listed_files == "":
        return []
    return listed_files.split("\n")


def git_failure_detail(completed: Optional["subprocess.CompletedProcess[str]"]) -> str:
    """Describe why a git command failed, for a message to the user.

    Args:
        completed: The finished git process, or None when it never finished.

    Returns:
        Git's own error text, or a message saying git did not respond.
    """
    if completed is None:
        return "git did not respond"
    return completed.stderr.strip() or completed.stdout.strip()


def has_remote(vault: Path) -> bool:
    """Check whether the vault repository has a remote to sync with.

    Args:
        vault: The vault root.

    Returns:
        True when at least one remote is configured.
    """
    return git_output(vault, ["remote"]) != ""


def commit_paths(vault: Path, paths: Sequence[Path], message: str) -> bool:
    """Commit only the given paths, leaving any other work in the vault untouched.

    Args:
        vault: The vault root.
        paths: The files or folders to commit, including deletions under them.
        message: The commit message.

    Returns:
        True when a commit was made, False when nothing had changed or git failed.
    """
    if not (vault / ".git").exists():
        return False
    path_arguments: List[str] = []
    for path in paths:
        path_arguments.append(str(path))
    add_command = ["add", "-A", "--"]
    add_command.extend(path_arguments)
    added = run_git(vault, add_command)
    if added is None or added.returncode != 0:
        print("hippo: warning: could not stage the change; it is saved but not committed", file=sys.stderr)
        return False
    compare_command = ["diff", "--cached", "--quiet", "--"]
    compare_command.extend(path_arguments)
    compared = run_git(vault, compare_command)
    has_nothing_to_commit = compared is not None and compared.returncode == 0
    if has_nothing_to_commit:
        return False
    commit_command = ["commit", "-q", "-m", message, "--"]
    commit_command.extend(path_arguments)
    committed = run_git(vault, commit_command)
    if committed is None or committed.returncode != 0:
        print("hippo: warning: could not commit the change; it is saved but not committed", file=sys.stderr)
        return False
    return True


def push_in_background(vault: Path) -> None:
    """Start a push that outlives this process, so a write never waits on the network.

    Args:
        vault: The vault root.
    """
    if not has_remote(vault) or not is_on_sync_branch(vault):
        return
    start_in_background(["git", "-C", str(vault), "push", "--quiet"])


def start_in_background(command: Sequence[str]) -> None:
    """Start a command that outlives this process, ignoring its output and any failure to start.

    Args:
        command: The program and its arguments.
    """
    try:
        if os.name == "nt":
            detached_process = 0x00000008
            new_process_group = 0x00000200
            subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=detached_process | new_process_group,
            )
        else:
            subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    except OSError:
        return


def save_and_share(vault: Path, paths: Sequence[Path], message: str) -> None:
    """Commit the given paths and push them in the background.

    Args:
        vault: The vault root.
        paths: The files or folders that changed.
        message: The commit message.
    """
    was_committed = commit_paths(vault, paths, message)
    if not was_committed or not has_remote(vault):
        return
    if not is_on_sync_branch(vault):
        print(
            f"hippo: committed but not pushed: the vault is not on {SYNC_BRANCH}; "
            f"merge into {SYNC_BRANCH} and run `hippo sync` to share it",
            file=sys.stderr,
        )
        return
    push_in_background(vault)


# ---------------------------------------------------------------------------
# Authorship
# ---------------------------------------------------------------------------


def resolve_model(flag_value: Optional[str]) -> str:
    """Decide which model ID to record as the author of a write.

    The session's own record wins over the flag, because models misreport
    their own names. The harness this command runs inside keeps that record;
    a command typed into a plain terminal has none.

    Args:
        flag_value: The value of --model, if given.

    Returns:
        The model ID to record.

    Raises:
        HippoError: When neither the session nor the flag names a model.
    """
    detected_harness = running_harness()
    if detected_harness is not None:
        session_model = detected_harness.session_model()
        if session_model:
            return session_model
    if flag_value is not None and flag_value.strip():
        return flag_value.strip()
    raise HippoError(
        "no model recorded for this session: pass --model <exact model ID>, "
        "or --model unknown if it truly cannot be determined"
    )


def resolve_tool(flag_value: Optional[str]) -> str:
    """Decide which harness to record as the tool a node was written in.

    Args:
        flag_value: The value of --tool, if given.

    Returns:
        The harness name, or `unknown` outside every supported harness.
    """
    if flag_value is not None and flag_value.strip():
        return flag_value.strip()
    detected_harness = running_harness()
    if detected_harness is not None:
        return detected_harness.display_name
    return "unknown"


def model_tier(model: str, models_config: Meta) -> str:
    """Look up the trust tier of a model ID.

    Args:
        model: The model ID recorded on a node.
        models_config: The loaded model tier configuration.

    Returns:
        `strong`, `standard` or `weak`. A human author counts as strong, and
        an unlisted model gets the configured default.
    """
    if model == "human":
        return "strong"
    lowercase_model = model.lower()
    tiers = models_config.get("tiers")
    if isinstance(tiers, dict):
        for tier_name in ["strong", "standard", "weak"]:
            patterns = tiers.get(tier_name)
            if not isinstance(patterns, list):
                continue
            for pattern in patterns:
                if isinstance(pattern, str) and fnmatch.fnmatchcase(lowercase_model, pattern.lower()):
                    return tier_name
    default_tier = models_config.get("default")
    if isinstance(default_tier, str) and default_tier:
        return default_tier
    return "weak"


def needs_strong_review(meta: Meta, models_config: Meta) -> bool:
    """Decide whether a node's latest author is a weak-tier model.

    Args:
        meta: The node's frontmatter.
        models_config: The loaded model tier configuration.

    Returns:
        True when the author is weak-tier and the score is not pinned.
    """
    if meta.get("confidence_pinned") is True:
        return False
    author_tier = model_tier(meta_text(meta, "author_model"), models_config)
    return author_tier == "weak"


# ---------------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------------

SECRET_PATTERNS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("GitHub fine-grained token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    ("API key", re.compile(r"\bsk-[A-Za-z0-9_-]{24,}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("JSON web token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("password assignment", re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key)\s*[:=]\s*[^\s`'\"<]{8,}")),
]


def find_secrets(scanned_text: str) -> List[str]:
    """Scan text for strings shaped like credentials.

    Args:
        scanned_text: The text to scan.

    Returns:
        The kinds of secret found, without the secret values themselves.
    """
    found_kinds: List[str] = []
    for kind, pattern in SECRET_PATTERNS:
        if pattern.search(scanned_text):
            found_kinds.append(kind)
    return found_kinds


# ---------------------------------------------------------------------------
# Building a node from command-line arguments
# ---------------------------------------------------------------------------


def read_body(arguments: argparse.Namespace) -> str:
    """Read a node body from --body, --body-file or standard input.

    Args:
        arguments: The parsed command-line arguments.

    Returns:
        The body text, ending in a single newline, or an empty string.

    Raises:
        HippoError: When the --body-file cannot be read.
    """
    body_text = ""
    if arguments.body:
        body_text = str(arguments.body)
    elif arguments.body_file:
        body_path = Path(str(arguments.body_file)).expanduser()
        try:
            body_text = body_path.read_text(encoding="utf-8")
        except OSError as error:
            raise HippoError(f"cannot read --body-file: {error}") from error
    elif not sys.stdin.isatty():
        body_text = sys.stdin.read()
    normalized_body = body_text.replace("\r\n", "\n")
    stripped_body = normalized_body.strip()
    if stripped_body == "":
        return ""
    return stripped_body + "\n"


def parse_source_argument(raw_source: str, today: datetime.date) -> Meta:
    """Parse a --source value written as `class|url-or-path|access-date`.

    Args:
        raw_source: The flag value. The access date is optional.
        today: The date to record when no access date is given.

    Returns:
        A source entry with its class, location and access date.

    Raises:
        HippoError: When the value has no location or an unknown class.
    """
    source_fields = raw_source.split("|")
    if len(source_fields) < 2 or source_fields[1].strip() == "":
        raise HippoError("--source must be written as class|url-or-path|access-date")
    source_class = source_fields[0].strip()
    if source_class not in SOURCE_CLASSES:
        allowed_text = ", ".join(SOURCE_CLASSES)
        raise HippoError(f"source class must be one of: {allowed_text}")
    location = source_fields[1].strip()
    accessed = today.isoformat()
    if len(source_fields) >= 3 and source_fields[2].strip():
        accessed = source_fields[2].strip()
    source: Meta = {"class": source_class}
    if location.startswith("http://") or location.startswith("https://"):
        source["url"] = location
    else:
        source["path"] = location
    source["accessed"] = accessed
    return source


def text_list(flag_values: Optional[Sequence[str]]) -> List[JsonValue]:
    """Copy repeated flag values into a frontmatter list.

    Args:
        flag_values: The values argparse collected, or None when the flag was unused.

    Returns:
        The non-empty values, in order.
    """
    cleaned_values: List[JsonValue] = []
    if flag_values is None:
        return cleaned_values
    for raw_value in flag_values:
        cleaned_value = raw_value.strip()
        if cleaned_value:
            cleaned_values.append(cleaned_value)
    return cleaned_values


# Obsidian reads a tag made of letters, digits, underscores, hyphens and slashes, with
# at least one character that is not a digit. Any other tag shows struck out in red.
OBSIDIAN_TAG_PATTERN = re.compile(r"[\w/-]*[^\W\d][\w/-]*")
# The characters a tag Obsidian reads may not hold, dropped to suggest a fix.
NOT_IN_OBSIDIAN_TAGS = re.compile(r"[^\w/-]")


def tag_problems(tags: Sequence[JsonValue]) -> List[str]:
    """Explain each tag Obsidian would not read.

    Args:
        tags: The tags, as written in frontmatter.

    Returns:
        One explanation per tag Obsidian cannot read, each with a suggested fix;
        empty when it reads them all.
    """
    problems: List[str] = []
    for raw_tag in tags:
        tag = str(raw_tag)
        if OBSIDIAN_TAG_PATTERN.fullmatch(tag) is not None:
            continue
        suggested_tag = NOT_IN_OBSIDIAN_TAGS.sub("", tag)
        problem = (
            f"tag {tag!r} is not one Obsidian reads: use letters, digits, _, - and /, "
            "with at least one character that is not a digit"
        )
        if OBSIDIAN_TAG_PATTERN.fullmatch(suggested_tag) is not None:
            problem += f" (try {suggested_tag!r})"
        problems.append(problem)
    return problems


def checked_tags(flag_values: Optional[Sequence[str]]) -> List[JsonValue]:
    """Copy repeated --tag values into a frontmatter list, refusing any Obsidian cannot read.

    Args:
        flag_values: The values argparse collected, or None when the flag was unused.

    Returns:
        The non-empty tags, in order.

    Raises:
        HippoError: When a tag is one Obsidian cannot read.
    """
    tags = text_list(flag_values)
    problems = tag_problems(tags)
    if problems:
        problem_text = "; ".join(problems)
        raise HippoError(f"write rejected: {problem_text}")
    return tags


def merge_lists(existing_items: Sequence[JsonValue], new_items: Sequence[JsonValue]) -> List[JsonValue]:
    """Append new items to a list, skipping any already present.

    Args:
        existing_items: The items already recorded.
        new_items: The items to add.

    Returns:
        The combined list, in first-seen order.
    """
    merged_items: List[JsonValue] = list(existing_items)
    for item in new_items:
        if item not in merged_items:
            merged_items.append(item)
    return merged_items


EVIDENCE_KEYS = ["quotes", "verified", "evidence", "sources"]


def add_evidence(meta: Meta, extra_evidence: Meta) -> None:
    """Merge more evidence into a node's frontmatter, skipping what it already has.

    Args:
        meta: The frontmatter to extend, changed in place.
        extra_evidence: Frontmatter or flag values holding evidence lists.
    """
    for evidence_key in EVIDENCE_KEYS:
        existing_items = meta_list(meta, evidence_key)
        extra_items = meta_list(extra_evidence, evidence_key)
        merged_items = merge_lists(existing_items, extra_items)
        if merged_items:
            meta[evidence_key] = merged_items


def evidence_meta(arguments: argparse.Namespace, today: datetime.date) -> Meta:
    """Collect the evidence flags of a write into frontmatter fields.

    Args:
        arguments: The parsed command-line arguments.
        today: The date to record on sources without an access date.

    Returns:
        The quotes, verification steps, other evidence and sources given.
    """
    sources: List[JsonValue] = []
    if arguments.source is not None:
        for raw_source in arguments.source:
            sources.append(parse_source_argument(raw_source, today))
    return {
        "quotes": text_list(arguments.quote),
        "verified": text_list(arguments.verified),
        "evidence": text_list(arguments.evidence),
        "sources": sources,
    }


def require_valid(meta: Meta, confidence_config: Meta) -> None:
    """Reject a write whose score breaks a guardrail.

    Args:
        meta: The frontmatter about to be written.
        confidence_config: The confidence configuration.

    Raises:
        HippoError: When any guardrail fails, listing every failure.
    """
    problems = check_guardrails(meta, confidence_config)
    if problems:
        problem_text = "; ".join(problems)
        raise HippoError(f"write rejected: {problem_text}. Fix the evidence or the score and retry.")


def require_no_secrets(node_text: str) -> None:
    """Reject a write that contains a credential-shaped string.

    Args:
        node_text: The full text about to be written.

    Raises:
        HippoError: When a secret-shaped string is found.
    """
    secret_kinds = find_secrets(node_text)
    if secret_kinds:
        kinds_text = ", ".join(secret_kinds)
        raise HippoError(f"write rejected: secret-shaped string found ({kinds_text}). The vault holds no secrets.")


# ---------------------------------------------------------------------------
# capture
# ---------------------------------------------------------------------------


RELATED_HEADING = "## Related"


def capture_body(body: str, project: str, corrects: str) -> str:
    """Add the Related section a capture needs to its body.

    Args:
        body: The durable rule, as written by the agent.
        project: The project hub slug the capture applies to, or empty.
        corrects: The slug of the existing node it corrects, or empty.

    Returns:
        The body, followed by a Related section when there is anything to link.
    """
    related_lines: List[str] = []
    if project:
        related_lines.append(f"- [[{project}]]: project this applies to")
    if corrects:
        related_lines.append(f"- [[{corrects}]]: existing node this corrects")
    if not related_lines:
        return body
    related_text = "\n".join(related_lines)
    return f"{body}\n{RELATED_HEADING}\n{related_text}\n"


def capture_answer(node_body: str) -> str:
    """Take the answer a capture states, leaving out its Related section.

    Args:
        node_body: The capture's body as written in its file, or as given.

    Returns:
        The answer, trimmed, with each run of whitespace made one space.
    """
    answer_lines: List[str] = []
    for body_line in node_body.splitlines():
        if body_line.strip() == RELATED_HEADING:
            break
        answer_lines.append(body_line)
    answer_text = " ".join(answer_lines)
    answer_words = answer_text.split()
    return " ".join(answer_words)


def recorded_change_for(node: Node, previous_meta: Meta) -> str:
    """Return the answer change a pending capture recorded against this node.

    Args:
        node: The node the capture corrects now.
        previous_meta: The pending capture's frontmatter, or an empty dict.

    Returns:
        The recorded change, or an empty string when the pending capture
        recorded none or corrected another node.
    """
    if node.stem != meta_text(previous_meta, "corrects"):
        return ""
    return meta_text(previous_meta, "answer_change")


def is_single_answer_node(node: Node) -> bool:
    """Decide whether a filed node settles one subject with one answer.

    Nodes in the nodes folder follow the node template: one idea, its answer first.
    Core nodes and hubs hold many rules each.

    Args:
        node: The filed node.

    Returns:
        True for a node in the nodes folder.
    """
    return is_in_folder(node, NODES_FOLDER)


def is_pending_capture(node: Node) -> bool:
    """Decide whether a node is a capture still waiting in the inbox.

    Args:
        node: The node to check.

    Returns:
        True for a file in `inbox/` that is not a research notice.
    """
    is_in_inbox = node.relative_path.startswith("inbox/")
    return is_in_inbox and not is_research_notice(node)


def is_research_notice(node: Node) -> bool:
    """Decide whether an inbox file is a research notice rather than a capture.

    Args:
        node: The node to check.

    Returns:
        True for a file in the research notice folder.
    """
    return is_in_folder(node, RESEARCH_NOTICE_FOLDER)


def load_pending_captures(vault: Path) -> List[Node]:
    """Read the captures waiting in the inbox, leaving research notices out.

    Args:
        vault: The vault root.

    Returns:
        The captures, sorted by path.
    """
    pending_captures: List[Node] = []
    for inbox_node in load_nodes(vault, ["inbox"]):
        if not is_research_notice(inbox_node):
            pending_captures.append(inbox_node)
    return pending_captures


def stated_answer(node: Node) -> str:
    """Take the answer a pending capture or a filed node states.

    A capture's body is its answer. A filed node states its answer in its
    first paragraph, as the node template lays out, and explains it after.

    Args:
        node: The pending capture or filed node.

    Returns:
        The answer, trimmed, with each run of whitespace made one space.
    """
    if is_pending_capture(node):
        return capture_answer(node.body)
    return first_paragraph(node.body)


def first_paragraph(body: str) -> str:
    """Take the first paragraph of a body, where a node states its answer.

    Args:
        body: A node or capture body.

    Returns:
        The first paragraph, trimmed, with each run of whitespace made one
        space; it stops early at a Related heading.
    """
    first_paragraph_lines: List[str] = []
    for body_line in body.splitlines():
        stripped_line = body_line.strip()
        is_blank = stripped_line == ""
        if is_blank and first_paragraph_lines:
            break
        if stripped_line == RELATED_HEADING:
            break
        if not is_blank:
            first_paragraph_lines.append(body_line)
    paragraph_text = " ".join(first_paragraph_lines)
    answer_words = paragraph_text.split()
    return " ".join(answer_words)


def is_same_answer(earlier: Node, new_body: str) -> bool:
    """Decide whether a new capture body states the same answer as a capture or node.

    Case, spacing and a final full stop are ignored; any other difference
    counts as a different answer.

    Args:
        earlier: The pending capture or filed node on the same subject.
        new_body: The body of the capture being written.

    Returns:
        True when the two answers match.
    """
    earlier_answer = stated_answer(earlier).casefold()
    # Against a filed node, the new body is read the same way: its answer first, any reason after.
    new_answer_text = capture_answer(new_body)
    if not is_pending_capture(earlier):
        new_answer_text = first_paragraph(new_body)
    new_answer = new_answer_text.casefold()
    return earlier_answer.rstrip(".") == new_answer.rstrip(".")


def find_repeat_target(pending_captures: Sequence[Node], same_as: str, title: str) -> Optional[Node]:
    """Find the pending capture a new capture repeats.

    Args:
        pending_captures: Every capture in the inbox.
        same_as: The capture named with --same-as, or an empty string.
        title: The new capture's title.

    Returns:
        The pending capture it repeats, or None for a first capture.

    Raises:
        HippoError: When --same-as names no pending capture or would give it
            another pending capture's title.
    """
    repeat_target: Optional[Node] = None
    if same_as:
        repeat_target = find_pending_capture(pending_captures, same_as)
        for pending_capture in pending_captures:
            is_other_capture = pending_capture.path != repeat_target.path
            if is_other_capture and title_key(pending_capture.title) == title_key(title):
                raise HippoError(
                    f"{pending_capture.relative_path} already has the title {title!r}, so nothing was written. "
                    "Pass that capture as --same-as instead."
                )
    else:
        for pending_capture in pending_captures:
            if title_key(pending_capture.title) == title_key(title):
                repeat_target = pending_capture
                break
    return repeat_target


def check_answer_label(earlier: Optional[Node], label: AnswerChange, body: str) -> None:
    """Check that a capture's answer is labeled right against the earlier one.

    The earlier answer is a pending capture's, or an ingested node's when
    the capture corrects one. A different answer must be labeled, so a
    reversal can never pass for agreement.

    Args:
        earlier: The pending capture or node on the same subject, or None.
        label: "reverses" or "restates" as given, or an empty string.
        body: The new capture's body.

    Raises:
        HippoError: When --reverses or --restates has no earlier answer,
            --reverses gives the same answer, or a different answer is
            not labeled.
    """
    if earlier is None:
        if label == "reverses":
            raise HippoError("--reverses has nothing to reverse: name the pending capture or node it changes")
        if label == "restates":
            raise HippoError("--restates has nothing to restate: name the pending capture or node it restates")
        return
    is_same = is_same_answer(earlier, body)
    if label == "reverses" and is_same:
        raise HippoError(
            f"{earlier.relative_path} already gives the same answer, so there is nothing to reverse. "
            "Nothing was written; capture again without --reverses."
        )
    if label == "" and not is_same:
        earlier_answer = stated_answer(earlier)
        raise HippoError(
            f"{earlier.relative_path} already answers this as: {earlier_answer}\n"
            "Nothing was written. Pass --reverses if my answer has changed, "
            "or --restates if it is the same answer in other words."
        )


def find_active_node(
    filed_nodes: Sequence[Node], named_reference: str, carried_reference: str, title: str
) -> Optional[Node]:
    """Find the active node a capture corrects: the one named, or else the one with its title.

    Args:
        filed_nodes: Every filed personal node, superseded ones included.
        named_reference: The slug or path given with --corrects, or an empty string.
        carried_reference: The node the pending capture already corrects, or
            an empty string. It is skipped when that node is no longer active.
        title: The capture's title.

    Returns:
        The active node, or None when none is named and no active node has
        the title.

    Raises:
        HippoError: When --corrects names no active node.
    """
    active_nodes: List[Node] = []
    for personal_node in filed_nodes:
        if meta_text(personal_node.meta, "status") != "superseded":
            active_nodes.append(personal_node)
    if named_reference:
        named_node = find_node(active_nodes, named_reference)
        if named_node is None:
            raise HippoError(f"--corrects names no active node: {named_reference}. Nothing was written.")
        return named_node
    if carried_reference:
        carried_node = find_node(active_nodes, carried_reference)
        if carried_node is not None:
            return carried_node
    for active_node in active_nodes:
        if has_title(active_node, title):
            return active_node
    return None


def answer_change_for_node(
    corrected_node: Node,
    body: str,
    capture_answer_change: AnswerChange,
    recorded_answer_change: str,
    is_label_against_node: bool,
) -> AnswerChange:
    """Work out how a capture's answer relates to the node it corrects, for ingest.

    A restatement in other words is not carried forward, since the node may
    have changed since; ingest compares the answers itself.

    Args:
        corrected_node: The active node the capture corrects.
        body: The capture's new body.
        capture_answer_change: How the new answer relates to the earlier one.
        recorded_answer_change: The change already recorded on the pending
            capture, or an empty string.
        is_label_against_node: Whether capture_answer_change was judged
            against the node itself, because no pending capture came between.

    Returns:
        "reverses" when the node's answer must change, "restates" when it
        stays, or an empty string when nothing has compared the answer with
        the node's, which ingest lists for my decision.
    """
    if is_same_answer(corrected_node, body):
        return "restates"
    if recorded_answer_change == "reverses":
        return "reverses"
    # A label judged against the pending capture speaks for the node only once that capture was compared with it.
    is_pending_compared_with_node = recorded_answer_change != ""
    if is_label_against_node or is_pending_compared_with_node:
        return capture_answer_change
    return ""


def answer_change_for_rule(
    label: AnswerChange, recorded_answer_change: str, is_label_against_node: bool
) -> AnswerChange:
    """Work out how a capture changes one rule in a core node or hub, for ingest.

    One rule among many cannot be compared here, so ingest compares it; a
    label is passed on when it speaks for that rule.

    Args:
        label: "reverses" or "restates" as given, or an empty string.
        recorded_answer_change: The change already recorded on the pending
            capture, or an empty string.
        is_label_against_node: Whether the label was given directly
            against the node, because no pending capture came between.

    Returns:
        The change to record, or an empty string when nothing speaks for it.
    """
    # A reversal recorded against the same node stays one.
    if recorded_answer_change == "reverses":
        return "reverses"
    # A label speaks for the rule when given directly against it, or through a capture already compared with it.
    is_pending_compared_with_rule = recorded_answer_change != ""
    if is_label_against_node or is_pending_compared_with_rule:
        return label
    return ""


@dataclass
class CaptureRequest:
    """What a new capture says, as plain values rather than flags or files."""

    title: str
    body: str
    # The pending capture named with --same-as, as a file name or inbox path, or empty.
    same_as: str
    # The node named with --corrects, as a slug or path, or empty.
    corrects: str
    # "reverses" or "restates" as given with --reverses or --restates, or empty.
    label: AnswerChange


@dataclass
class CaptureResolution:
    """Where a new capture fits among the inbox and the filed nodes."""

    # The pending capture this one repeats, or None for a first capture.
    repeat_target: Optional[Node]
    # The repeated capture's frontmatter, or an empty dict for a first capture.
    earlier_meta: Meta
    # The active node this capture corrects, or None.
    corrected_node: Optional[Node]
    # How the corrected node's answer must change at ingest, or empty when nothing has compared them.
    answer_change_for_ingest: AnswerChange


def resolve_capture(
    request: CaptureRequest, pending_captures: Sequence[Node], filed_nodes: Sequence[Node]
) -> CaptureResolution:
    """Decide how a new capture fits the inbox and the filed nodes: capture resolution.

    It finds the repeat, the correction, and whether the answer is a
    restatement or a reversal, and checks the capture is labeled right.

    Args:
        request: What the capture says.
        pending_captures: Every capture in the inbox.
        filed_nodes: Every filed personal node, superseded ones included.

    Returns:
        The repeated capture, the corrected node, and the change for ingest.

    Raises:
        HippoError: When --same-as or --corrects names nothing, or the
            answer is not labeled right against the earlier one.
    """
    repeat_target = find_repeat_target(pending_captures, request.same_as, request.title)
    earlier_meta: Meta = {}
    if repeat_target is not None:
        earlier_meta = repeat_target.meta
    carried_reference = meta_text(earlier_meta, "corrects")
    corrected_node = find_active_node(filed_nodes, request.corrects, carried_reference, request.title)
    # Only a single-idea node has one answer to compare with; core nodes and hubs hold many rules.
    comparable_node: Optional[Node] = None
    if corrected_node is not None and is_single_answer_node(corrected_node):
        comparable_node = corrected_node
    is_rule_in_many = repeat_target is None and corrected_node is not None and comparable_node is None
    if not is_rule_in_many:
        # A pending capture holds the latest answer; without one, the node being corrected does.
        earlier_answer_holder = repeat_target or comparable_node
        check_answer_label(earlier_answer_holder, request.label, request.body)
    is_label_against_node = repeat_target is None
    answer_change: AnswerChange = ""
    if corrected_node is not None:
        recorded_answer_change = recorded_change_for(corrected_node, earlier_meta)
        if comparable_node is None:
            answer_change = answer_change_for_rule(request.label, recorded_answer_change, is_label_against_node)
        else:
            answer_change = answer_change_for_node(
                comparable_node, request.body, request.label, recorded_answer_change, is_label_against_node
            )
    return CaptureResolution(
        repeat_target=repeat_target,
        earlier_meta=earlier_meta,
        corrected_node=corrected_node,
        answer_change_for_ingest=answer_change,
    )


def find_pending_capture(pending_captures: Sequence[Node], capture_name: str) -> Node:
    """Find the inbox capture that a --same-as value names.

    Args:
        pending_captures: Every capture in the inbox.
        capture_name: The capture's file name, or its path as `hippo pending`
            prints it (`inbox/<file name>`).

    Returns:
        The pending capture.

    Raises:
        HippoError: When no inbox file has that name.
    """
    stripped_name = capture_name.strip()
    requested_name = stripped_name.replace("\\", "/")
    if requested_name.startswith("inbox/"):
        requested_name = requested_name[len("inbox/"):]
    for inbox_node in pending_captures:
        if inbox_node.path.name == requested_name:
            return inbox_node
    raise HippoError(
        f"--same-as {capture_name}: no pending capture has that name, so nothing was written. "
        "Run `hippo pending` to list them."
    )


def command_pending(vault: Path, arguments: argparse.Namespace) -> int:
    """List everything waiting in the inbox: the captures, then the research waiting for ingest.

    `search` leaves the inbox out, so this is how a capture finds an earlier
    one that states the same rule in other words. With terms, only the
    captures and research topics mentioning any of them are shown.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.
    """
    casefolded_terms: List[str] = []
    for term in arguments.terms:
        casefolded_terms.append(term.casefold())
    shown_captures: List[Node] = []
    for inbox_node in load_pending_captures(vault):
        if mentions_any_term(inbox_node.full_text, casefolded_terms):
            shown_captures.append(inbox_node)
    print(count_phrase(len(shown_captures), "pending capture", "pending captures"))
    for position, shown_capture in enumerate(shown_captures, start=1):
        print_pending_capture(shown_capture, position)
    shown_notices: List[Node] = []
    for notice in load_nodes(vault, [RESEARCH_NOTICE_FOLDER]):
        if mentions_any_term(notice.title, casefolded_terms):
            shown_notices.append(notice)
    print()
    print(count_phrase(len(shown_notices), "research topic waiting for ingest", "research topics waiting for ingest"))
    for position, shown_notice in enumerate(shown_notices, start=1):
        print_research_notice(vault, shown_notice, position)
    return 0


def mentions_any_term(text: str, casefolded_terms: Sequence[str]) -> bool:
    """Decide whether text mentions any of the terms, ignoring case.

    Args:
        text: The text to look in.
        casefolded_terms: The terms, already casefolded; none matches everything.

    Returns:
        True when there are no terms or the text contains at least one.
    """
    if not casefolded_terms:
        return True
    casefolded_text = text.casefold()
    for term in casefolded_terms:
        if term in casefolded_text:
            return True
    return False


def print_research_notice(vault: Path, notice: Node, position: int) -> None:
    """Print one numbered research topic waiting for ingest.

    Args:
        vault: The vault root.
        notice: The research notice for the topic.
        position: Its number in the list.
    """
    print_item_title(notice.title, position)
    for event_text in notice_events(notice):
        print_wrapped(event_text, ITEM_INDENT)
    print_wrapped(noticed_topic_path(vault, notice), ITEM_INDENT, DIM_STYLE)


def print_pending_capture(capture: Node, position: int) -> None:
    """Print one numbered capture from the inbox.

    Args:
        capture: The capture to print.
        position: Its number in the list.
    """
    scope = meta_text(capture.meta, "scope") or "global"
    seen_count = as_integer(capture.meta.get("seen_count")) or 1
    details = METADATA_SEPARATOR.join([scope, f"seen {seen_count}x"])
    print_item_title(capture.title, position)
    print_wrapped(capture_answer(capture.body), ITEM_INDENT)
    print_wrapped(details, ITEM_INDENT, DIM_STYLE)
    # The path stands alone so it can be copied into --same-as.
    print_wrapped(capture.relative_path, ITEM_INDENT, DIM_STYLE)


def command_capture(vault: Path, arguments: argparse.Namespace) -> int:
    """Write one capture into the inbox, or update the capture it repeats.

    A repeat restates or, with --reverses, reverses a pending capture: the
    newer statement replaces the body, so the capture always holds my
    current answer under a title that names the subject.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.

    Raises:
        HippoError: When the body or title is blank, or resolve_capture
            refuses the capture.
    """
    today = current_date()
    confidence_config = load_config(vault, "confidence.json", default_confidence_config())
    model = resolve_model(arguments.model)
    tool = resolve_tool(arguments.tool)
    body = read_body(arguments)
    if body == "":
        raise HippoError("a capture needs a body: pass it on stdin, --body or --body-file")
    title = str(arguments.title).strip()
    if title == "":
        raise HippoError("the capture needs a title: --title is blank")
    label: AnswerChange = ""
    if arguments.reverses:
        label = "reverses"
    elif arguments.restates:
        label = "restates"
    request = CaptureRequest(
        title=title,
        body=body,
        same_as=str(arguments.same_as or ""),
        corrects=str(arguments.corrects or ""),
        label=label,
    )
    pending_captures = load_pending_captures(vault)
    filed_nodes = load_nodes(vault, PERSONAL_FOLDERS)
    resolution = resolve_capture(request, pending_captures, filed_nodes)
    repeat_target = resolution.repeat_target
    corrected_node = resolution.corrected_node
    slug = slugify(title)
    # A repeat gives the answer again, so from the earlier capture it keeps only what it does not give.
    earlier_meta = resolution.earlier_meta

    project = meta_text(earlier_meta, "project")
    if arguments.scope and arguments.scope != "project":
        # A rule restated more broadly no longer belongs to the earlier project.
        project = ""
    if arguments.project:
        project = slugify(arguments.project)
    corrects = ""
    if corrected_node is not None:
        corrects = corrected_node.stem
    scope = arguments.scope or meta_text(earlier_meta, "scope") or "global"
    tags = merge_lists(meta_list(earlier_meta, "tags"), checked_tags(arguments.tag))
    full_body = capture_body(body, project, corrects)

    # The newer title wins, so a capture filed under its answer takes its subject as a title.
    meta: Meta = {
        "title": title,
        "type": arguments.type,
        "tags": tags,
        "created": meta_text(earlier_meta, "created") or today.isoformat(),
        "updated": today.isoformat(),
        "author_model": model,
        "author_tool": tool,
        "basis": arguments.basis,
        "confidence": arguments.confidence,
        "confidence_reason": arguments.reason,
        "status": "active",
        "scope": scope,
    }
    if project:
        meta["project"] = project
    if corrects:
        meta["corrects"] = corrects
    # Ingest reads this to update the corrected node in place.
    if resolution.answer_change_for_ingest:
        meta["answer_change"] = resolution.answer_change_for_ingest
    # The earlier evidence supports the earlier answer, so a reversal drops it.
    if label != "reverses":
        add_evidence(meta, earlier_meta)
    add_evidence(meta, evidence_meta(arguments, today))

    if repeat_target is not None:
        node_path = repeat_target.path
        if label == "reverses":
            outcome_line = f"Reversed existing capture with the newer answer: {repeat_target.relative_path}"
        else:
            previous_count = as_integer(earlier_meta.get("seen_count"))
            seen_count = 2
            if previous_count is not None:
                seen_count = previous_count + 1
            meta["seen_count"] = seen_count
            outcome_line = f"Updated existing capture ({seen_count} times now): {repeat_target.relative_path}"
        commit_message = f"capture: update {slug}"
    else:
        utc_now = current_time()
        timestamp = utc_now.strftime(CAPTURE_TIMESTAMP_FORMAT)
        unique_suffix = secrets.token_hex(3)
        node_path = vault / "inbox" / f"{timestamp}-{unique_suffix}-{slug}.md"
        path_inside_vault = node_path.relative_to(vault)
        relative_path = path_inside_vault.as_posix()
        outcome_line = f"Captured: {relative_path}"
        if corrects:
            outcome_line += f" (corrects [[{corrects}]])"
        commit_message = f"capture: {slug}"

    require_valid(meta, confidence_config)
    require_no_secrets(format_node(meta, full_body))
    write_node_file(node_path, meta, full_body)
    save_and_share(vault, [node_path], commit_message)
    print(outcome_line)
    return 0


# ---------------------------------------------------------------------------
# Terminal display
# ---------------------------------------------------------------------------

# ANSI codes, applied only in a terminal that shows color.
BOLD_STYLE = "1"
DIM_STYLE = "2"
WARNING_STYLE = "33"

ITEM_INDENT = " " * 5
METADATA_SEPARATOR = " · "
FALLBACK_TERMINAL_COLUMNS = 80
FALLBACK_TERMINAL_ROWS = 24
# Longer lines are hard to read, however wide the terminal is.
MAXIMUM_TEXT_COLUMNS = 100
# A very narrow terminal still gets a few words to a line.
MINIMUM_TEXT_COLUMNS = 20


def is_terminal_output() -> bool:
    """Decide whether output goes to a person's terminal, not to an agent, pipe or file.

    Returns:
        True when standard output is a terminal.
    """
    return sys.stdout.isatty()


def is_color_output() -> bool:
    """Decide whether output may carry color codes.

    Returns:
        True in a terminal that shows color, unless NO_COLOR is set.
    """
    if not is_terminal_output() or os.environ.get("NO_COLOR"):
        return False
    # The old Windows console prints color codes as text; Windows Terminal sets WT_SESSION.
    if sys.platform == "win32":
        return "WT_SESSION" in os.environ
    return os.environ.get("TERM") != "dumb"


def styled(text: str, style: str) -> str:
    """Wrap text in a display style when the output shows color.

    Args:
        text: The text to style.
        style: The ANSI style code, or an empty string for none.

    Returns:
        The text, with style codes around it only when they apply.
    """
    if style == "" or not is_color_output():
        return text
    return f"\033[{style}m{text}\033[0m"


def print_wrapped(text: str, indent: str, style: str = "") -> None:
    """Print text at an indent, wrapped between words to fit a terminal.

    Output that is not going to a terminal stays on one line.

    Args:
        text: The text to print.
        indent: The spaces before each line.
        style: The ANSI style code, or an empty string for none.
    """
    lines = [text]
    if is_terminal_output():
        terminal_size = shutil.get_terminal_size((FALLBACK_TERMINAL_COLUMNS, FALLBACK_TERMINAL_ROWS))
        text_columns = min(terminal_size.columns, MAXIMUM_TEXT_COLUMNS) - len(indent)
        # Names and paths hold hyphens, and are only useful unbroken.
        lines = textwrap.wrap(
            text,
            width=max(text_columns, MINIMUM_TEXT_COLUMNS),
            break_long_words=False,
            break_on_hyphens=False,
        )
    for line in lines:
        print(indent + styled(line, style))


def print_item_title(title: str, position: int) -> None:
    """Print a blank line, then the title that opens a numbered list item.

    Args:
        title: The item's title.
        position: Its number in the list.
    """
    print()
    number_label = f"{position}.".rjust(len(ITEM_INDENT) - 1)
    print(f"{number_label} {styled(title, BOLD_STYLE)}")


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SearchField:
    """One part of a node that search reads, and how BM25F weighs it."""

    name: str
    # How much a match here counts against a match in the body.
    weight: float
    # BM25F's b: 0 ignores the field's length, 1 fully offsets a long field.
    length_normalization: float


SEARCH_FIELDS = (
    SearchField(name="title", weight=6.0, length_normalization=0.5),
    SearchField(name="tags", weight=3.0, length_normalization=0.3),
    SearchField(name="frontmatter", weight=1.0, length_normalization=0.5),
    SearchField(name="body", weight=1.0, length_normalization=0.75),
)
# BM25's k1: the higher it is, the more each repeat of a term adds. Above the
# usual 1.2, so a title match still counts for clearly more than a few body mentions.
TERM_FREQUENCY_SATURATION = 3.0
# The fewest letters a search word needs to match the longer words it starts.
SHORTEST_PREFIX_MATCH = 4
SUPERSEDED_RANK_WEIGHT = 0.3
# Confidence scales a hit's rank from 0.55 (score 1) to 1.0 (score 10).
CONFIDENCE_RANK_BASE = 0.5
CONFIDENCE_RANK_DIVISOR = 20
NEAR_DUPLICATE_TITLE_RATIO = 0.9
# A hit ranked below this share of the best hit's rank is a weak match. Set
# from the labeled searches in tests/test_search_quality.py and the search tests.
WEAK_MATCH_RATIO = 0.37
# Frontmatter about how a node was written, not what it says, so search skips it.
BOOKKEEPING_KEYS = (
    "created",
    "updated",
    "author_model",
    "author_tool",
    "subagent_models",
    "basis",
    "confidence",
    "confidence_reason",
    "confidence_pinned",
    "status",
    "last_verified",
    "reverify_after_days",
    "primary_floor",
    "scaffold",
)
# Words that say nothing about a search's subject, skipped unless a search has no others.
COMMON_SEARCH_WORDS = frozenset(
    (
        "a about am an and are as at be been but by can could did do does for from had has have how i "
        "if in into is it its me my of on or our should so than that the their them then there these "
        "they this those to was we were what when where which who why will with would you your"
    ).split()
)
# A run of letters or digits; hyphens, underscores and other punctuation separate words.
SEARCH_WORD_PATTERN = re.compile(r"[^\W_]+")
# Apostrophes join a word ("don't", "project's") instead of splitting it.
SEARCH_APOSTROPHES = ("'", "’")


# The fewest letters a word keeps when an ending is cut from it.
SHORTEST_WORD_STEM = 3
# Endings after which a plural takes "es", as in "branches" or "boxes".
PLURAL_ES_ENDINGS = ("s", "x", "z", "ch", "sh")
# Endings that look plural but are not, as in "class", "status" and "analysis".
NOT_PLURAL_ENDINGS = ("ss", "us", "is")
# Doubled letters that belong to the word, as in "install" and "pass".
KEPT_DOUBLE_LETTERS = "lsz"
# Endings after which cutting -ing or -ed took an e, as in "creating" and "troubled".
RESTORED_E_ENDINGS = ("at", "bl", "iz")


def split_words(text: str) -> List[str]:
    """Split text into whole, case-folded words, in order.

    Args:
        text: Any text: a search, a title, a tag or a node body.

    Returns:
        The words, repeats included.
    """
    folded_text = text.casefold()
    for apostrophe in SEARCH_APOSTROPHES:
        folded_text = folded_text.replace(apostrophe, "")
    return SEARCH_WORD_PATTERN.findall(folded_text)


def cut_ending(word: str, ending: str) -> Optional[str]:
    """Cut an ending from a word when enough of the word is left.

    Args:
        word: The word to cut.
        ending: The ending to remove.

    Returns:
        The word without the ending, or None when the word lacks the ending
        or would be left shorter than SHORTEST_WORD_STEM.
    """
    if not word.endswith(ending):
        return None
    stem = word[: len(word) - len(ending)]
    if len(stem) < SHORTEST_WORD_STEM:
        return None
    return stem


def is_consonant(word: str, position: int) -> bool:
    """Tell whether a letter is a consonant, as Porter's stemmer defines one.

    A "y" after a consonant is a vowel, as in "copy"; anywhere else, as in
    "yes" or "play", it is a consonant.

    Args:
        word: A case-folded word.
        position: The index of the letter to check.

    Returns:
        True when the letter is a consonant.
    """
    letter = word[position]
    if letter in "aeiou":
        return False
    if letter == "y" and position > 0:
        return not is_consonant(word, position - 1)
    return True


def has_vowel(stem: str) -> bool:
    """Tell whether a stem holds a vowel, so cutting "ing" from "string" is refused.

    Args:
        stem: The stem to check.

    Returns:
        True when any letter is a vowel.
    """
    for position in range(len(stem)):
        if not is_consonant(stem, position):
            return True
    return False


def syllable_count(stem: str) -> int:
    """Count a stem's vowel-then-consonant runs: Porter's measure m.

    "tree" and "by" have none, "trouble" and "oats" one, "private" two.

    Args:
        stem: The stem to measure.

    Returns:
        How many times a run of vowels is followed by a run of consonants.
    """
    run_count = 0
    previous_was_vowel = False
    for position in range(len(stem)):
        letter_is_consonant = is_consonant(stem, position)
        if letter_is_consonant and previous_was_vowel:
            run_count += 1
        previous_was_vowel = not letter_is_consonant
    return run_count


def is_short_syllable(stem: str) -> bool:
    """Tell whether a stem ends consonant, vowel, consonant, as "not" and "hop" do.

    A final w, x or y does not count, so "snow" and "box" are not short.

    Args:
        stem: The stem to check.

    Returns:
        True when the stem ends in a short syllable.
    """
    if len(stem) < 3:
        return False
    last = len(stem) - 1
    ends_consonant_vowel_consonant = (
        is_consonant(stem, last - 2) and not is_consonant(stem, last - 1) and is_consonant(stem, last)
    )
    return ends_consonant_vowel_consonant and stem[last] not in "wxy"


def has_short_core(stem: str) -> bool:
    """Tell whether a stem is one short syllable, like "not" or "mak".

    Such a stem is where a final e decides the word: "note" is not "not".

    Args:
        stem: The stem to check.

    Returns:
        True when the stem has one vowel-consonant run and ends in a short syllable.
    """
    return syllable_count(stem) == 1 and is_short_syllable(stem)


def restore_after_cut(stem: str) -> str:
    """Repair a stem after cutting -ing or -ed, as Porter's step 1b does.

    Puts back an e that the cut took ("creat" to "create", "not" to "note"),
    or drops one of a doubled last letter ("committ" to "commit").

    Args:
        stem: The word with -ing or -ed cut off.

    Returns:
        The repaired stem.
    """
    if stem.endswith(RESTORED_E_ENDINGS):
        return stem + "e"
    # "add" keeps its doubled letter: one letter less would leave too short a stem.
    is_doubled = len(stem) > SHORTEST_WORD_STEM and stem[-1] == stem[-2] and is_consonant(stem, len(stem) - 1)
    if is_doubled and stem[-1] not in KEPT_DOUBLE_LETTERS:
        return stem[:-1]
    # "us" from "used" takes its e back too, so "use" never meets the word "us".
    is_two_letter_core = len(stem) == 2 and syllable_count(stem) == 1
    if has_short_core(stem) or is_two_letter_core:
        return stem + "e"
    return stem


def word_stem(word: str) -> str:
    """Reduce a word to a stem its other forms share.

    A light stemmer built from the parts of Porter's that matter here: it
    removes plurals, -ing, -ed and a final e, so "branches" meets "branch"
    and "making" meets "make". Porter's conditions keep it from making a
    different word: "string" keeps its "ing" and "note" its e, so neither
    meets "str" or "not". The stem need not be a real word, as long as every
    form of the word reaches the same one.

    Args:
        word: A case-folded word.

    Returns:
        The stem.
    """
    stem = word
    # "tries" and "tried" both become "try". With one letter before, as in "dies", the other rules apply.
    y_stem = stem[:-3]
    is_y_form = stem.endswith(("ies", "ied")) and len(y_stem) >= 2
    plural_es_stem = cut_ending(stem, "es")
    plural_s_stem = cut_ending(stem, "s")
    if is_y_form:
        stem = y_stem + "y"
    elif plural_es_stem is not None and plural_es_stem.endswith(PLURAL_ES_ENDINGS):
        stem = plural_es_stem
    elif plural_s_stem is not None and not stem.endswith(NOT_PLURAL_ENDINGS):
        stem = plural_s_stem
    if not stem.endswith("eed"):
        for ending in ("ing", "ed"):
            cut_stem = stem[: len(stem) - len(ending)]
            if stem.endswith(ending) and has_vowel(cut_stem):
                stem = restore_after_cut(cut_stem)
                break
    # After the cut too, so "succeeded" meets "succeed": "agreed" becomes "agree", but "need" stays whole.
    if stem.endswith("eed") and syllable_count(stem[:-3]) > 0:
        stem = stem[:-1]
    # A final e after another e stays, as in "agree" and "free", and so does one that would leave under three letters.
    is_final_e_removable = stem.endswith("e") and not stem.endswith("ee") and len(stem) > SHORTEST_WORD_STEM
    if is_final_e_removable:
        stem_without_e = stem[:-1]
        is_long_enough = syllable_count(stem_without_e) > 1
        is_one_long_syllable = syllable_count(stem_without_e) == 1 and not is_short_syllable(stem_without_e)
        if is_long_enough or is_one_long_syllable:
            stem = stem_without_e
    return stem


def text_stems(text: str) -> List[str]:
    """Split text into the word stems search compares, in order.

    Args:
        text: Any text: a search, a title, a tag or a node body.

    Returns:
        The stem of each word, repeats included.
    """
    stems: List[str] = []
    for word in split_words(text):
        stems.append(word_stem(word))
    return stems


@dataclass
class SearchFields:
    """A node's word stems, counted separately for each field search weighs."""

    node: Node
    # How often each stem appears, by field name, then by stem.
    stem_counts: Dict[str, Dict[str, int]]
    # How many words each field holds, by field name.
    lengths: Dict[str, int]


@dataclass
class SearchIndex:
    """What BM25F needs to know about every searchable node at once."""

    fields: List[SearchFields]
    # The mean word count of each field across all nodes, by field name.
    average_lengths: Dict[str, float]
    # How many nodes contain each stem, in any field.
    node_counts_by_stem: Dict[str, int]


@dataclass
class SearchTerm:
    """One word of a search and the word stems in the vault it matches."""

    word: str
    # The word's own stem, then the stems in the vault that start with the word.
    stems: List[str]


def search_query_words(raw_terms: Sequence[str]) -> List[str]:
    """Split a search into the distinct words worth matching.

    Args:
        raw_terms: The search as typed, one or more words to an argument.

    Returns:
        The case-folded words in the order typed, one for each stem and
        without common ones such as "for". A search made only of common
        words keeps them all.
    """
    seen_stems: List[str] = []
    all_words: List[str] = []
    telling_words: List[str] = []
    for raw_term in raw_terms:
        for word in split_words(str(raw_term)):
            stem = word_stem(word)
            if stem in seen_stems:
                continue
            seen_stems.append(stem)
            all_words.append(word)
            if word not in COMMON_SEARCH_WORDS:
                telling_words.append(word)
    if not telling_words:
        return all_words
    return telling_words


def match_search_terms(words: Sequence[str], index: SearchIndex) -> List[SearchTerm]:
    """Find the stems in the vault that each search word matches.

    A word matches its own stem, and every stem in the vault that starts
    with the word as typed, so "repos" finds "repositories" but not
    "report". Words shorter than SHORTEST_PREFIX_MATCH match only their own
    stem, since they start too many words.

    Args:
        words: The search's words, from search_query_words.
        index: The search index.

    Returns:
        One term for each word, in the same order.
    """
    terms: List[SearchTerm] = []
    for word in words:
        own_stem = word_stem(word)
        matched_stems = [own_stem]
        if len(word) >= SHORTEST_PREFIX_MATCH:
            for vault_stem in sorted(index.node_counts_by_stem):
                if vault_stem != own_stem and vault_stem.startswith(word):
                    matched_stems.append(vault_stem)
        terms.append(SearchTerm(word=word, stems=matched_stems))
    return terms


def first_matching_line(body: str, matched_stems: Sequence[str]) -> str:
    """Pick one line of a node body to show as search context.

    Args:
        body: The node body.
        matched_stems: The word stems the search matches.

    Returns:
        The first line containing one of the stems, else the first line with any text.
    """
    first_text_line = ""
    for line in body.split("\n"):
        stripped_line = line.strip()
        if stripped_line == "" or stripped_line.startswith("#"):
            continue
        if first_text_line == "":
            first_text_line = stripped_line
        line_stems = text_stems(stripped_line)
        for matched_stem in matched_stems:
            if matched_stem in line_stems:
                return stripped_line
    return first_text_line


def node_field_texts(node: Node) -> Dict[str, str]:
    """Collect the text of each field search weighs.

    Args:
        node: The node to read.

    Returns:
        The text of the title (with the file name), tags, other frontmatter
        and body, by field name.
    """
    other_values: List[str] = []
    for key in node.meta:
        if key in ("title", "tags") or key in BOOKKEEPING_KEYS:
            continue
        other_values.append(meta_text(node.meta, key))
    return {
        "title": node.title + " " + node.stem,
        "tags": meta_text(node.meta, "tags"),
        "frontmatter": " ".join(other_values),
        "body": node.body,
    }


def index_node(node: Node) -> SearchFields:
    """Count the word stems in each field of one node.

    Args:
        node: The node to index.

    Returns:
        The node's stem counts and field lengths.
    """
    stem_counts: Dict[str, Dict[str, int]] = {}
    lengths: Dict[str, int] = {}
    for field_name, field_text in node_field_texts(node).items():
        field_stems = text_stems(field_text)
        field_counts: Dict[str, int] = {}
        for stem in field_stems:
            field_counts[stem] = field_counts.get(stem, 0) + 1
        stem_counts[field_name] = field_counts
        lengths[field_name] = len(field_stems)
    return SearchFields(node=node, stem_counts=stem_counts, lengths=lengths)


def build_search_index(nodes: Sequence[Node]) -> SearchIndex:
    """Index every node and gather the field lengths and stem counts BM25F needs.

    Args:
        nodes: Every searchable node.

    Returns:
        The index.
    """
    all_fields: List[SearchFields] = []
    total_lengths: Dict[str, int] = {}
    node_counts_by_stem: Dict[str, int] = {}
    for node in nodes:
        node_fields = index_node(node)
        all_fields.append(node_fields)
        node_stems: set[str] = set()
        for search_field in SEARCH_FIELDS:
            field_name = search_field.name
            total_lengths[field_name] = total_lengths.get(field_name, 0) + node_fields.lengths[field_name]
            node_stems.update(node_fields.stem_counts[field_name])
        for stem in node_stems:
            node_counts_by_stem[stem] = node_counts_by_stem.get(stem, 0) + 1
    average_lengths: Dict[str, float] = {}
    for search_field in SEARCH_FIELDS:
        field_name = search_field.name
        if all_fields:
            average_lengths[field_name] = total_lengths[field_name] / len(all_fields)
        else:
            average_lengths[field_name] = 0.0
    return SearchIndex(
        fields=all_fields, average_lengths=average_lengths, node_counts_by_stem=node_counts_by_stem
    )


def stem_rarity(index: SearchIndex, stem: str) -> float:
    """Weigh a stem by how few nodes contain it: BM25's inverse document frequency.

    Uses Lucene's form, which stays above zero however common the stem is.

    Args:
        index: The search index.
        stem: The stem to weigh.

    Returns:
        The weight: small for a stem in most nodes, large for a rare one.
    """
    node_count = len(index.fields)
    containing_count = index.node_counts_by_stem.get(stem, 0)
    rarity_ratio = (node_count - containing_count + 0.5) / (containing_count + 0.5)
    return math.log(1 + rarity_ratio)


def weighted_stem_frequency(node_fields: SearchFields, stem: str, index: SearchIndex) -> float:
    """Combine a stem's count in each field into one BM25F frequency.

    Each field's count is scaled by the field's weight and divided by how
    long the field is compared with the average, before saturation, so one
    word in a title and its tags is one strong match, not several.

    Args:
        node_fields: The node's indexed fields.
        stem: The stem to count.
        index: The search index.

    Returns:
        The weighted, length-normalized frequency, 0 when the stem is absent.
    """
    combined_frequency = 0.0
    for search_field in SEARCH_FIELDS:
        field_name = search_field.name
        stem_count = node_fields.stem_counts[field_name].get(stem, 0)
        if stem_count == 0:
            continue
        length_share = search_field.length_normalization
        average_length = index.average_lengths[field_name]
        relative_length = 1.0
        if average_length > 0:
            relative_length = node_fields.lengths[field_name] / average_length
        length_normalizer = (1 - length_share) + length_share * relative_length
        combined_frequency += search_field.weight * stem_count / length_normalizer
    return combined_frequency


def relevance_score(node_fields: SearchFields, terms: Sequence[SearchTerm], index: SearchIndex) -> float:
    """Score how well a node matches the search terms with BM25F.

    Titles weigh most, then tags, then other frontmatter and the body. Rare
    stems count for more than common ones, and repeats of a stem add less
    and less. A term that matches several stems scores by its best one, so
    "repos" earns the weight of a rare "repositories" in a title rather
    than that of a "repo" most nodes mention.

    Args:
        node_fields: The node's indexed fields.
        terms: The search's terms.
        index: The search index.

    Returns:
        The relevance, 0 when no term appears anywhere.
    """
    relevance = 0.0
    for term in terms:
        best_stem_score = 0.0
        for stem in term.stems:
            frequency = weighted_stem_frequency(node_fields, stem, index)
            if frequency == 0:
                continue
            saturated_frequency = frequency / (TERM_FREQUENCY_SATURATION + frequency)
            stem_score = stem_rarity(index, stem) * saturated_frequency
            best_stem_score = max(best_stem_score, stem_score)
        relevance += best_stem_score
    return relevance


@dataclass
class RankedNode:
    """A search hit and the rank it earned."""

    rank: float
    node: Node


def order_search_hits(hits: Sequence[RankedNode]) -> List[RankedNode]:
    """Order search hits: strong matches first, and personal nodes above research.

    Without the split, any personal node sharing one word with the search
    would push research on its very subject out of the results.

    Args:
        hits: The hits, in any order.

    Returns:
        Strong personal nodes, strong research, weak personal nodes, then
        weak research, each best first.
    """
    best_rank = 0.0
    for hit in hits:
        best_rank = max(best_rank, hit.rank)
    weak_below_rank = best_rank * WEAK_MATCH_RATIO

    def placement(hit: RankedNode) -> Tuple[bool, bool, float, str]:
        """Give the sort key that places one hit.

        Args:
            hit: The hit to place.

        Returns:
            Whether it is weak, whether it is research, its negated rank, then its path.
        """
        is_weak = hit.rank < weak_below_rank
        is_research = meta_text(hit.node.meta, "type") == "research"
        return (is_weak, is_research, -hit.rank, hit.node.relative_path)

    return sorted(hits, key=placement)


@dataclass
class SearchRanking:
    """The nodes a search matches, best first, and the word stems it matched on."""

    matching_nodes: List[Node]
    matched_stems: List[str]


def rank_search(nodes: Sequence[Node], words: Sequence[str]) -> SearchRanking:
    """Rank the nodes that match a search: the whole of Hippo's ranking policy.

    Relevance comes from BM25F. It is then weighed by each node's
    confidence, a superseded node is pushed down, and strong matches come
    before weak ones, with personal nodes above research at each strength.

    Args:
        nodes: Every searchable node.
        words: The search's words, as search_query_words gives them.

    Returns:
        The matching nodes, best first, with the stems they matched on.
    """
    index = build_search_index(nodes)
    terms = match_search_terms(words, index)
    matched_stems: List[str] = []
    for term in terms:
        matched_stems.extend(term.stems)
    hits: List[RankedNode] = []
    for node_fields in index.fields:
        node = node_fields.node
        relevance = relevance_score(node_fields, terms, index)
        if relevance == 0:
            continue
        confidence = meta_confidence(node.meta)
        rank = relevance * (CONFIDENCE_RANK_BASE + confidence / CONFIDENCE_RANK_DIVISOR)
        if meta_text(node.meta, "status") == "superseded":
            rank = rank * SUPERSEDED_RANK_WEIGHT
        hits.append(RankedNode(rank=rank, node=node))
    ordered_hits = order_search_hits(hits)
    ranked_nodes: List[Node] = []
    for hit in ordered_hits:
        ranked_nodes.append(hit.node)
    return SearchRanking(matching_nodes=ranked_nodes, matched_stems=matched_stems)


def command_search(vault: Path, arguments: argparse.Namespace) -> int:
    """Print the best match with its children and related nodes, then the other matches.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.
    """
    today = current_date()
    confidence_config = load_config(vault, "confidence.json", default_confidence_config())
    settings = load_settings(vault)
    lead_threshold = config_number(confidence_config, "usage", "treat_as_lead_at_or_below", 5)
    words = search_query_words(arguments.terms)
    nodes = load_nodes(vault, KNOWLEDGE_FOLDERS)
    ranking = rank_search(nodes, words)
    matching_nodes = ranking.matching_nodes
    if not matching_nodes:
        words_text = " ".join(words)
        print(f"No Hippo nodes match: {words_text}")
        return 0
    result_limit = arguments.limit
    if result_limit is None:
        result_limit = setting_number(settings, "search_result_limit")
    groups = group_search_results(matching_nodes, result_limit, nodes)
    if groups is None:
        print(f"({len(matching_nodes)} more; narrow the terms or pass --limit)")
        return 0
    context = SearchContext(
        nodes=nodes,
        matched_stems=ranking.matched_stems,
        confidence_config=confidence_config,
        lead_threshold=lead_threshold,
        today=today,
    )
    print_search_groups(groups, context)
    shown_paths: List[Path] = []
    shown_nodes = [groups.main_result] + groups.children + groups.related + groups.other_matches
    for shown_node in shown_nodes:
        shown_paths.append(shown_node.path)
    hidden_count = 0
    for matching_node in matching_nodes:
        if matching_node.path not in shown_paths:
            hidden_count += 1
    if hidden_count > 0:
        print()
        print(f"({hidden_count} more; narrow the terms or pass --limit)")
    return 0


@dataclass
class SearchGroups:
    """Search results sorted by how they connect to the best match.

    Each node is in one group only. A child or related node is listed even
    when it does not match the terms itself.
    """

    main_result: Node
    children: List[Node]
    related: List[Node]
    other_matches: List[Node]
    # Why the main result links to a node, by that node's path.
    related_reasons: Dict[Path, str]


@dataclass
class SearchContext:
    """What printing a search result needs beyond the node itself."""

    nodes: Sequence[Node]
    # The word stems the search matched, for picking a line to show.
    matched_stems: Sequence[str]
    confidence_config: Meta
    lead_threshold: int
    today: datetime.date


def group_search_results(
    matching_nodes: Sequence[Node], result_limit: int, nodes: Sequence[Node]
) -> Optional[SearchGroups]:
    """Sort search results by how they connect to the best match.

    Args:
        matching_nodes: Every node that matches, best first.
        result_limit: How many of them to show.
        nodes: Every linkable node.

    Returns:
        The grouped results, or None when the limit allows none.
    """
    limited_matches = matching_nodes[:result_limit]
    if not limited_matches:
        return None
    main_result = limited_matches[0]
    grouped_paths = [main_result.path]
    children: List[Node] = []
    for child in current_hub_children(main_result, nodes):
        if child.path not in grouped_paths:
            children.append(child)
            grouped_paths.append(child.path)
    related: List[Node] = []
    related_reasons: Dict[Path, str] = {}
    for connection in related_connections(main_result, nodes):
        related_node = connection.node
        related_reasons[related_node.path] = connection.reason
        if related_node.path not in grouped_paths:
            related.append(related_node)
            grouped_paths.append(related_node.path)
    other_matches: List[Node] = []
    for matching_node in limited_matches:
        if matching_node.path not in grouped_paths:
            other_matches.append(matching_node)
    return SearchGroups(
        main_result=main_result,
        children=order_matches_first(children, matching_nodes),
        related=order_matches_first(related, matching_nodes),
        other_matches=other_matches,
        related_reasons=related_reasons,
    )


def order_matches_first(group: Sequence[Node], matching_nodes: Sequence[Node]) -> List[Node]:
    """Order a group with its search matches first, best first.

    Args:
        group: The nodes to order.
        matching_nodes: Every node that matches, best first.

    Returns:
        The matches in ranked order, then the other nodes in their given order.
    """
    group_paths: List[Path] = []
    for node in group:
        group_paths.append(node.path)
    ordered_nodes: List[Node] = []
    ordered_paths: List[Path] = []
    for matching_node in matching_nodes:
        if matching_node.path in group_paths:
            ordered_nodes.append(matching_node)
            ordered_paths.append(matching_node.path)
    for node in group:
        if node.path not in ordered_paths:
            ordered_nodes.append(node)
    return ordered_nodes


def print_search_groups(groups: SearchGroups, context: SearchContext) -> None:
    """Print the best match, the count of each group, then the groups.

    Args:
        groups: The grouped results.
        context: The search context.
    """
    main_result = groups.main_result
    print(styled(main_result.title.upper(), BOLD_STYLE))
    print_node_description(main_result, context)
    print_node_details(main_result, "", context)
    for parent_line in parent_hub_lines(main_result, context.nodes):
        print_wrapped(parent_line, "")
    hint = full_file_hint(main_result, context)
    if hint:
        print_wrapped(hint, "")
    count_texts = [
        count_phrase(len(groups.children), "child", "children"),
        f"{len(groups.related)} related",
        count_phrase(len(groups.other_matches), "other match", "other matches"),
    ]
    print()
    print(", ".join(count_texts))
    print_result_group("CHILDREN", groups.children, groups, context)
    print_result_group("RELATED", groups.related, groups, context)
    print_result_group("OTHER MATCHES", groups.other_matches, groups, context)


def print_result_group(
    heading: str, group: Sequence[Node], groups: SearchGroups, context: SearchContext
) -> None:
    """Print one group of results as a numbered list, or nothing when it is empty.

    Only the best match shows a description, so a group lists titles and details.

    Args:
        heading: The group's heading.
        group: The nodes in the group.
        groups: All the grouped results.
        context: The search context.
    """
    if not group:
        return
    print()
    print(styled(heading, BOLD_STYLE))
    child_paths: List[Path] = []
    for child in groups.children:
        child_paths.append(child.path)
    for position, node in enumerate(group, start=1):
        print_item_title(node.title, position)
        related_reason = groups.related_reasons.get(node.path, "")
        if related_reason:
            print_wrapped(f"Why related: {related_reason}", ITEM_INDENT)
        print_node_details(node, ITEM_INDENT, context)
        # A listed child is already shown to be under the main result.
        omitted_hub: Optional[Node] = None
        if node.path in child_paths:
            omitted_hub = groups.main_result
        for parent_line in parent_hub_lines(node, context.nodes, omitted_hub):
            print_wrapped(parent_line, ITEM_INDENT)
        child_names = hub_children_line(node, context.nodes)
        if child_names:
            print_wrapped(child_names, ITEM_INDENT)


def print_node_description(node: Node, context: SearchContext) -> None:
    """Print the line of the best match's body that shows what it says.

    Args:
        node: The best match.
        context: The search context.
    """
    description = first_matching_line(node.body, context.matched_stems)
    if description:
        print_wrapped(description, "")


def full_file_hint(node: Node, context: SearchContext) -> str:
    """Say how to read the rest of a node when search shows only part of it.

    The Related section does not count as unshown, since search lists its nodes.

    Args:
        node: The node to describe.
        context: The search context.

    Returns:
        A line naming the node's file and the sections in it, or an empty
        string when search already shows all of the node's text.
    """
    description = first_matching_line(node.body, context.matched_stems)
    # A code block still counts as text, but a heading inside one is not a section.
    body_with_collapsed_code = FENCED_CODE_PATTERN.sub("```", node.body)
    section_titles: List[str] = []
    has_unshown_text = False
    is_related_section = False
    for line in body_with_collapsed_code.split("\n"):
        stripped_line = line.strip()
        if line.startswith("## "):
            section_title = line[3:].strip()
            is_related_section = stripped_line == RELATED_HEADING
            if not is_related_section:
                section_titles.append(section_title)
            continue
        if is_related_section or stripped_line == "" or stripped_line.startswith("#"):
            continue
        if stripped_line != description:
            has_unshown_text = True
    if not has_unshown_text:
        return ""
    hint = f"Open {node.relative_path} to see the full file"
    if section_titles:
        titles_text = ", ".join(section_titles)
        hint += f", including: {titles_text}"
    return hint


def print_node_details(node: Node, indent: str, context: SearchContext) -> None:
    """Print a result's metadata and warnings.

    Args:
        node: The result to print.
        indent: The spaces before each line.
        context: The search context.
    """
    confidence = meta_confidence(node.meta)
    label = meta_text(node.meta, "type") or "untyped"
    if label == "research":
        research_date = meta_text(node.meta, "last_verified") or meta_text(node.meta, "created")
        label = f"RESEARCH {research_date}"
    if meta_text(node.meta, "status") == "superseded":
        label += ", superseded"
    author_model = meta_text(node.meta, "author_model") or "unknown"
    metadata_parts = [label, f"confidence {confidence}", author_model, node.relative_path]
    print_wrapped(METADATA_SEPARATOR.join(metadata_parts), indent, DIM_STYLE)
    overdue_line = due_line(node.meta, context.confidence_config, context.today)
    if overdue_line:
        print_wrapped(overdue_line, indent, WARNING_STYLE)
    if confidence <= context.lead_threshold:
        print_wrapped("LOW CONFIDENCE: treat as a lead to verify, not a fact.", indent, WARNING_STYLE)


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------

WIKILINK_PATTERN = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
FENCED_CODE_PATTERN = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_PATTERN = re.compile(r"`[^`\n]*`")


@dataclass
class Link:
    """One wikilink from a node, with the words that explain it."""

    target: str
    reason: str


def extract_links(body: str) -> List[Link]:
    """Find the wikilinks in a node body, ignoring any inside code.

    Args:
        body: The node body.

    Returns:
        Each link with the text that follows it on its line as the reason.
    """
    without_fences = FENCED_CODE_PATTERN.sub("", body)
    links: List[Link] = []
    for line in without_fences.split("\n"):
        prose_line = INLINE_CODE_PATTERN.sub("", line)
        for match in WIKILINK_PATTERN.finditer(prose_line):
            text_after_link = prose_line[match.end() :]
            trimmed_text = text_after_link.strip()
            text_without_separator = trimmed_text.lstrip(":-– ")
            reason = text_without_separator.strip()
            links.append(Link(target=match.group(1).strip(), reason=reason))
    return links


@dataclass
class Connection:
    """A link between two nodes, seen from one of them."""

    node: Node
    reason: str


def node_parents(node: Node) -> List[str]:
    """Read the slugs of the hubs a node sits under.

    A parent may be a bare slug or a wikilink such as `[[design]]`, the form
    Obsidian draws in its graph; a wikilink is read as the slug it names.

    Args:
        node: The node to read.

    Returns:
        The non-empty `parent` entries as slugs, in the order recorded.
    """
    parent_slugs: List[str] = []
    for recorded_parent in meta_list(node.meta, "parent"):
        if not isinstance(recorded_parent, str):
            continue
        parent_text = recorded_parent.strip()
        wikilink_match = WIKILINK_PATTERN.fullmatch(parent_text)
        if wikilink_match is not None:
            linked_slug = wikilink_match.group(1)
            parent_text = linked_slug.strip()
        if parent_text:
            parent_slugs.append(parent_text)
    return parent_slugs


def is_hub(node: Node) -> bool:
    """Decide whether a node is a hub.

    Args:
        node: The node to check.

    Returns:
        True when its type is hub.
    """
    return meta_text(node.meta, "type") == "hub"


def is_research(node: Node) -> bool:
    """Decide whether a node is a research topic.

    Args:
        node: The node to check.

    Returns:
        True when its type is research.
    """
    return meta_text(node.meta, "type") == "research"


def tree_label(node: Node) -> str:
    """Name a node the way the hub tree prints it.

    Research is evidence, not my preference, so it is labeled apart from my own nodes.

    Args:
        node: A node that is not a hub.

    Returns:
        The node's slug, followed by `(research)` for a research topic.
    """
    if is_research(node):
        return f"{node.stem} (research)"
    return node.stem


def slug_order(node: Node) -> str:
    """Give the sort key that orders nodes by slug.

    Args:
        node: The node to order.

    Returns:
        The node's slug.
    """
    return node.stem


def path_order(node: Node) -> str:
    """Give the sort key that orders nodes by their path in the vault.

    Args:
        node: The node to order.

    Returns:
        The node's vault-relative path.
    """
    return node.relative_path


def parent_hubs(node: Node, nodes: Sequence[Node]) -> List[Node]:
    """Resolve the hubs a node names as its parents, skipping any that are not hubs.

    Args:
        node: The node whose parents to resolve.
        nodes: Every linkable node.

    Returns:
        The existing hubs among its parents, other than the node itself.
    """
    resolved_hubs: List[Node] = []
    for parent_slug in node_parents(node):
        parent_node = find_node(nodes, parent_slug)
        if parent_node is None or parent_node.path == node.path:
            continue
        if is_hub(parent_node):
            resolved_hubs.append(parent_node)
    return resolved_hubs


def hub_children(hub: Node, nodes: Sequence[Node]) -> List[Node]:
    """List the nodes and sub-hubs that name a hub as a parent.

    Args:
        hub: The hub to find children for.
        nodes: Every linkable node.

    Returns:
        The children, sub-hubs first, each group sorted by slug.
    """
    sub_hubs: List[Node] = []
    member_nodes: List[Node] = []
    for candidate in nodes:
        candidate_parent_paths: List[Path] = []
        for parent_hub in parent_hubs(candidate, nodes):
            candidate_parent_paths.append(parent_hub.path)
        if hub.path not in candidate_parent_paths:
            continue
        if is_hub(candidate):
            sub_hubs.append(candidate)
        else:
            member_nodes.append(candidate)
    sub_hubs.sort(key=slug_order)
    member_nodes.sort(key=slug_order)
    return sub_hubs + member_nodes


def current_hub_children(hub: Node, nodes: Sequence[Node]) -> List[Node]:
    """List a hub's children that still give a current answer.

    Args:
        hub: The hub to find children for.
        nodes: Every linkable node.

    Returns:
        The children that are not superseded, sub-hubs first, each group sorted by slug.
    """
    current_children: List[Node] = []
    for child in hub_children(hub, nodes):
        if meta_text(child.meta, "status") != "superseded":
            current_children.append(child)
    return current_children


def hub_marker(node: Node) -> str:
    """Give the marker that follows a node's name in a list of children.

    Args:
        node: The node being listed.

    Returns:
        " (hub)" for a hub, or "" for any other node.
    """
    if is_hub(node):
        return " (hub)"
    return ""


def parent_hub_lines(node: Node, nodes: Sequence[Node], omitted_hub: Optional[Node] = None) -> List[str]:
    """Name the hubs a node sits under, so a search hit leads to the nodes around it.

    Args:
        node: The node to describe.
        nodes: Every linkable node.
        omitted_hub: A hub to leave out, or None to name them all.

    Returns:
        One line per hub, counting that hub's other children that are not
        superseded. Empty when it sits under none.
    """
    parent_lines: List[str] = []
    for parent_hub in parent_hubs(node, nodes):
        if omitted_hub is not None and parent_hub.path == omitted_hub.path:
            continue
        other_node_count = 0
        for sibling in current_hub_children(parent_hub, nodes):
            if sibling.path != node.path:
                other_node_count += 1
        if other_node_count == 0:
            count_text = "no other nodes"
        else:
            count_text = count_phrase(other_node_count, "other node", "other nodes")
        parent_lines.append(f"Under: {parent_hub.stem} ({count_text})")
    return parent_lines


def hub_children_line(node: Node, nodes: Sequence[Node]) -> str:
    """Name a hub's children on one line.

    Args:
        node: The node to describe.
        nodes: Every linkable node.

    Returns:
        The line naming the children that are not superseded, or an empty
        string when the node has none.
    """
    child_labels: List[str] = []
    for child in current_hub_children(node, nodes):
        child_labels.append(child.stem + hub_marker(child))
    if not child_labels:
        return ""
    children_text = ", ".join(child_labels)
    return f"Children: {children_text}"


def related_reason_text(line: str, target: str) -> str:
    """Read why a Related line links to a node, keeping any inline code.

    Args:
        line: The line holding the link.
        target: The link's target.

    Returns:
        The text after the link, or an empty string when there is none.
    """
    for match in WIKILINK_PATTERN.finditer(line):
        if match.group(1).strip() == target:
            text_after_link = line[match.end() :]
            trimmed_text = text_after_link.strip()
            return trimmed_text.lstrip(":-– ")
    return ""


def related_connections(node: Node, nodes: Sequence[Node]) -> List[Connection]:
    """List the nodes a node's Related section links to.

    Args:
        node: The node whose section to read.
        nodes: Every linkable node.

    Returns:
        Each linked node that exists, once, with the link's reason.
    """
    connections: List[Connection] = []
    seen_paths = [node.path]
    body_without_fences = FENCED_CODE_PATTERN.sub("", node.body)
    for line in section_lines(body_without_fences, "Related"):
        for link in extract_links(line):
            target_node = find_node(nodes, link.target)
            if target_node is None or target_node.path in seen_paths:
                continue
            seen_paths.append(target_node.path)
            reason = related_reason_text(line, link.target)
            connections.append(Connection(node=target_node, reason=reason))
    return connections


def outgoing_connections(node: Node, nodes: Sequence[Node]) -> List[Connection]:
    """List the nodes a node links to, and the hubs it sits under.

    Args:
        node: The node whose links to follow.
        nodes: Every linkable node.

    Returns:
        The linked nodes and parent hubs that exist, with each link's reason.
    """
    connections: List[Connection] = []
    for link in extract_links(node.body):
        target_node = find_node(nodes, link.target)
        if target_node is not None and target_node.path != node.path:
            connections.append(Connection(node=target_node, reason=link.reason))
    for parent_hub in parent_hubs(node, nodes):
        connections.append(Connection(node=parent_hub, reason="parent hub"))
    return connections


def incoming_connections(node: Node, nodes: Sequence[Node]) -> List[Connection]:
    """List the nodes that link to a node, and its children when it is a hub.

    Args:
        node: The node to find backlinks for.
        nodes: Every linkable node.

    Returns:
        The linking nodes and children, with each link's reason.
    """
    connections: List[Connection] = []
    for other_node in nodes:
        if other_node.path == node.path:
            continue
        for link in extract_links(other_node.body):
            target_node = find_node(nodes, link.target)
            if target_node is not None and target_node.path == node.path:
                connections.append(Connection(node=other_node, reason=link.reason))
                break
    for child in hub_children(node, nodes):
        connections.append(Connection(node=child, reason="child"))
    return connections


def print_connection(connection: Connection, confidence_config: Meta, today: datetime.date) -> None:
    """Print one neighbor, with a due warning when it is expired research.

    Args:
        connection: The neighbor to print.
        confidence_config: The confidence configuration.
        today: The current date.
    """
    line = f"  {connection.node.relative_path}"
    if connection.reason:
        line += f": {connection.reason}"
    print(line)
    overdue_line = due_line(connection.node.meta, confidence_config, today)
    if overdue_line:
        print(f"    {overdue_line}")


def command_neighbors(vault: Path, arguments: argparse.Namespace) -> int:
    """Print a node's outgoing links and backlinks, one or two hops out.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.

    Raises:
        HippoError: When no node has the given name.
    """
    today = current_date()
    confidence_config = load_config(vault, "confidence.json", default_confidence_config())
    nodes = load_nodes(vault, KNOWLEDGE_FOLDERS)
    origin = find_node(nodes, arguments.node)
    if origin is None:
        raise HippoError(f"no node named {arguments.node}")
    print(f"{origin.relative_path}: {origin.title}")
    origin_due_line = due_line(origin.meta, confidence_config, today)
    if origin_due_line:
        print(origin_due_line)
    outgoing = outgoing_connections(origin, nodes)
    incoming = incoming_connections(origin, nodes)
    print("Links to:")
    for connection in outgoing:
        print_connection(connection, confidence_config, today)
    if not outgoing:
        print("  (none)")
    print("Linked from:")
    for connection in incoming:
        print_connection(connection, confidence_config, today)
    if not incoming:
        print("  (none)")
    if arguments.depth < 2:
        return 0
    shown_paths = [origin.path]
    first_hop_nodes: List[Node] = []
    for connection in outgoing + incoming:
        if connection.node.path not in shown_paths:
            shown_paths.append(connection.node.path)
            first_hop_nodes.append(connection.node)
    print("Second hop:")
    second_hop_count = 0
    for first_hop_node in first_hop_nodes:
        further_connections = outgoing_connections(first_hop_node, nodes)
        further_connections.extend(incoming_connections(first_hop_node, nodes))
        for connection in further_connections:
            if connection.node.path in shown_paths:
                continue
            shown_paths.append(connection.node.path)
            via_reason = f"via {first_hop_node.stem}"
            if connection.reason:
                via_reason += f", {connection.reason}"
            print_connection(Connection(node=connection.node, reason=via_reason), confidence_config, today)
            second_hop_count += 1
    if second_hop_count == 0:
        print("  (none)")
    return 0


# ---------------------------------------------------------------------------
# lint
# ---------------------------------------------------------------------------

# An optional drive letter covers the absolute imports bootstrap writes on Windows, and a
# `~` may sit inside a path as well as start it, as in Windows short names like RUNNER~1.
IMPORT_PATTERN = re.compile(r"(?:^|\s)@((?:[A-Za-z]:)?[A-Za-z0-9_./\\~-]+\.md)")
# Claude Code follows `@` imports at most this many hops from the file that starts the chain.
MAXIMUM_IMPORT_HOPS = 5


@dataclass
class ImportWalk:
    """The files reached by following `@` imports from one starting file.

    A file is unloaded when it is missing, unreadable or not UTF-8 text.
    """

    loaded_paths: List[Path]
    unloaded_paths: List[Path]
    loaded_line_count: int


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


def walk_imports(start_path: Path) -> ImportWalk:
    """Follow `@` imports from a file, as Claude Code does when loading memory files.

    Args:
        start_path: The file to start from, such as CLAUDE.md.

    Returns:
        The files that load, the ones that do not, and the total line count of
        the loaded files. Imports more than MAXIMUM_IMPORT_HOPS deep are not followed.
    """
    pending_entries: List[Tuple[Path, int]] = [(start_path.resolve(), 0)]
    loaded_paths: List[Path] = []
    unloaded_paths: List[Path] = []
    loaded_line_count = 0
    # Breadth-first, so each file is first reached by its shortest chain of imports.
    while pending_entries:
        current_path, hop_count = pending_entries.pop(0)
        if current_path in loaded_paths or current_path in unloaded_paths:
            continue
        file_text = read_memory_file(current_path)
        if file_text is None:
            unloaded_paths.append(current_path)
            continue
        loaded_paths.append(current_path)
        loaded_line_count += len(file_text.splitlines())
        if hop_count >= MAXIMUM_IMPORT_HOPS:
            continue
        for imported_path in import_targets(current_path, file_text):
            pending_entries.append((imported_path, hop_count + 1))
    return ImportWalk(
        loaded_paths=loaded_paths,
        unloaded_paths=unloaded_paths,
        loaded_line_count=loaded_line_count,
    )


def core_file_path(vault: Path, file_name: str) -> Path:
    """Build the path of a file in the vault's core folder.

    Args:
        vault: The vault root.
        file_name: The file's name, such as index.md.

    Returns:
        The file's path inside the core folder.
    """
    return vault / CORE_FOLDER / file_name


def core_loaded_lines(vault: Path) -> int:
    """Count the lines of rules loaded into every session through the core index node.

    The coding standards load through the core index too, but their own lines
    are left out: the budget keeps the rules short, and the standards only
    apply when writing code. Any file the standards import still counts.

    Args:
        vault: The vault root.

    Returns:
        The line count of the core index node plus every file it imports,
        apart from the coding standards.
    """
    core_walk = walk_imports(core_file_path(vault, "index.md"))
    rule_line_count = core_walk.loaded_line_count
    standards_path = core_file_path(vault, "coding-standards.md").resolve()
    if standards_path in core_walk.loaded_paths:
        standards_text = read_memory_file(standards_path)
        if standards_text is not None:
            rule_line_count -= len(standards_text.splitlines())
    return rule_line_count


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


def import_warning(vault: Path, harness: Harness) -> str:
    """Check that a harness's instructions file really loads the core rules and every core file they import.

    Claude Code skips an `@` import it cannot load without saying so, so a
    moved vault folder or an old install would silently drop them. The
    instructions file imports the core index, which imports the rest.

    Args:
        vault: The vault root.
        harness: The harness whose session is starting.

    Returns:
        One line naming what does not load and the fix, or an empty string
        when everything loads. A core file that is neither imported nor in the
        vault is not named.
    """
    instructions_path = harness.instructions_file()
    instructions_walk = walk_imports(instructions_path)
    core_index_path = core_file_path(vault, "index.md")
    is_core_index_unloaded = core_index_path.resolve() not in instructions_walk.loaded_paths
    unloaded_parts: List[str] = []
    if is_core_index_unloaded:
        unloaded_parts.append("core rules")
    relevant_names = [instructions_path.name, "index.md"]
    unloaded_imports: List[str] = []
    for file_name, description in IMPORTED_CORE_FILES:
        relevant_names.append(file_name)
        core_file = core_file_path(vault, file_name).resolve()
        # An imported file the vault lacks is among the unloaded paths, so a lost file is reported too.
        is_expected = core_file.is_file() or core_file in instructions_walk.unloaded_paths
        if is_expected and core_file not in instructions_walk.loaded_paths:
            unloaded_parts.append(description)
            unloaded_imports.append(f"`@{file_name}`")
    if not unloaded_parts:
        return ""
    unloaded_texts: List[str] = []
    for unloaded_path in instructions_walk.unloaded_paths:
        if unloaded_path.name in relevant_names:
            unloaded_texts.append(unloaded_path.as_posix())
    unloaded_detail = ""
    if unloaded_texts:
        unloaded_detail = " (cannot load " + ", ".join(unloaded_texts) + ")"
    parts_text = join_phrases(unloaded_parts)
    if is_core_index_unloaded:
        fix_text = "Run `python3 bootstrap.py` in the vault to repoint the imports, and tell the user."
    else:
        fix_text = (
            f"Check that hippo/core/index.md imports {join_phrases(unloaded_imports)}, that each exists as UTF-8 text, "
            f"and that {instructions_path.name} imports the core index within "
            f"{MAXIMUM_IMPORT_HOPS - 1} hops, and tell the user."
        )
    return f"Hippo {parts_text} are not loading{unloaded_detail}. {fix_text}"


def missing_keys(node: Node) -> List[str]:
    """List the required frontmatter keys a node lacks.

    Args:
        node: The node to check.

    Returns:
        The missing keys; research nodes are also checked for research fields.
    """
    required_keys = list(REQUIRED_KEYS)
    if meta_text(node.meta, "type") == "research":
        required_keys.extend(RESEARCH_REQUIRED_KEYS)
    missing: List[str] = []
    for key in required_keys:
        if key not in node.meta:
            missing.append(key)
            continue
        # A key with nothing after its colon parses as an empty list; an explicit "" is blank too.
        is_blank = node.meta[key] == "" or node.meta[key] == []
        if is_blank and key not in LIST_KEYS:
            missing.append(key)
    return missing


def print_hub_branch(hub: Node, nodes: Sequence[Node], depth: int, ancestor_paths: List[Path]) -> None:
    """Print a hub and, indented beneath it, everything under it.

    Args:
        hub: The hub to print.
        nodes: Every linkable node.
        depth: How many levels deep the hub sits, for its indent.
        ancestor_paths: The hubs above this one on the current branch, so a cycle stops.
    """
    indent = "  " * depth
    print(f"{indent}{hub.stem} (hub)")
    branch_paths = ancestor_paths + [hub.path]
    child_indent = "  " * (depth + 1)
    for child in hub_children(hub, nodes):
        if child.path in branch_paths:
            print(f"{child_indent}{child.stem} (cycle)")
        elif is_hub(child):
            print_hub_branch(child, nodes, depth + 1, branch_paths)
        else:
            print(f"{child_indent}{tree_label(child)}")


def top_level_hubs(nodes: Sequence[Node]) -> List[Node]:
    """List the hubs that sit under no other hub.

    Args:
        nodes: Every linkable node.

    Returns:
        The top-level hubs, sorted by slug.
    """
    root_hubs: List[Node] = []
    for node in nodes:
        if is_hub(node) and not parent_hubs(node, nodes):
            root_hubs.append(node)
    root_hubs.sort(key=slug_order)
    return root_hubs


def hub_paths_reached_from(start_hubs: Sequence[Node], nodes: Sequence[Node]) -> List[Path]:
    """Collect the paths of the start hubs and every sub-hub beneath them.

    Args:
        start_hubs: The hubs to start from.
        nodes: Every linkable node.

    Returns:
        The path of each hub reached, once each.
    """
    reached_paths: List[Path] = []
    waiting_hubs: List[Node] = list(start_hubs)
    while waiting_hubs:
        current_hub = waiting_hubs.pop()
        if current_hub.path in reached_paths:
            continue
        reached_paths.append(current_hub.path)
        for child in hub_children(current_hub, nodes):
            if is_hub(child):
                waiting_hubs.append(child)
    return reached_paths


def nodes_under_no_hub(nodes: Sequence[Node]) -> List[Node]:
    """List the nodes, research topics included, that name no hub as a parent.

    Core nodes apply everywhere and hubs are the tree itself, so neither is listed.

    Args:
        nodes: Every linkable node.

    Returns:
        The unfiled nodes and research topics, in path order.
    """
    unfiled_nodes: List[Node] = []
    for node in nodes:
        can_be_filed = is_in_folder(node, NODES_FOLDER) or is_in_folder(node, RESEARCH_FOLDER)
        if can_be_filed and not parent_hubs(node, nodes):
            unfiled_nodes.append(node)
    return unfiled_nodes


def command_tree(vault: Path, arguments: argparse.Namespace) -> int:
    """Print the hub tree, from one hub or from every top-level hub.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.

    Raises:
        HippoError: When the given name matches no node, or a node that is
            not a hub.
    """
    nodes = load_nodes(vault, KNOWLEDGE_FOLDERS)
    if arguments.hub:
        chosen_hub = find_node(nodes, arguments.hub)
        if chosen_hub is None or not is_hub(chosen_hub):
            raise HippoError(f"no hub named {arguments.hub}")
        print_hub_branch(chosen_hub, nodes, 0, [])
        return 0
    root_hubs = top_level_hubs(nodes)
    for hub in root_hubs:
        print_hub_branch(hub, nodes, 0, [])
    if not root_hubs:
        print("(no hubs)")
    reached_paths = hub_paths_reached_from(root_hubs, nodes)
    stranded_hubs: List[Node] = []
    for node in nodes:
        if is_hub(node) and node.path not in reached_paths:
            stranded_hubs.append(node)
    stranded_hubs.sort(key=slug_order)
    if stranded_hubs:
        # Hubs that only sit under each other have no top-level hub to be printed from.
        print("On a parent cycle (see hippo lint):")
        for stranded_hub in stranded_hubs:
            print_hub_branch(stranded_hub, nodes, 1, [])
    unfiled_nodes = nodes_under_no_hub(nodes)
    print("Not under any hub:")
    for unfiled_node in unfiled_nodes:
        research_label = ""
        if is_research(unfiled_node):
            research_label = " (research)"
        print(f"  {unfiled_node.relative_path}: {unfiled_node.title}{research_label}")
    if not unfiled_nodes:
        print("  (none)")
    return 0


def hubs_in_parent_cycles(nodes: Sequence[Node]) -> List[Node]:
    """Find the hubs that sit, through their parents, under themselves.

    Args:
        nodes: Every linkable node.

    Returns:
        Each hub on a parent cycle, sorted by path.
    """
    cycle_hubs: List[Node] = []
    for start_node in nodes:
        if not is_hub(start_node):
            continue
        visited_paths: List[Path] = []
        waiting_nodes: List[Node] = [start_node]
        is_on_cycle = False
        while waiting_nodes and not is_on_cycle:
            current_node = waiting_nodes.pop()
            for parent_hub in parent_hubs(current_node, nodes):
                if parent_hub.path == start_node.path:
                    is_on_cycle = True
                    break
                if parent_hub.path not in visited_paths:
                    visited_paths.append(parent_hub.path)
                    waiting_nodes.append(parent_hub)
        if is_on_cycle:
            cycle_hubs.append(start_node)
    cycle_hubs.sort(key=path_order)
    return cycle_hubs


def command_lint(vault: Path, arguments: argparse.Namespace) -> int:
    """Check the vault's structure and print every finding.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        0 when there are no errors (warnings alone pass), otherwise 1.
    """
    settings = load_settings(vault)
    confidence_config = load_config(vault, "confidence.json", default_confidence_config())
    node_line_limit = setting_number(settings, "node_line_limit")
    core_line_budget = setting_number(settings, "core_line_budget")
    all_nodes = load_nodes(vault, KNOWLEDGE_FOLDERS + ["inbox", "archive"])
    knowledge_nodes = load_nodes(vault, KNOWLEDGE_FOLDERS)
    errors: List[str] = []
    warnings: List[str] = []

    for stray_file in stray_topic_files(vault):
        errors.append(stray_file_advice(vault, stray_file))

    seen_lowercase_paths: Dict[str, str] = {}
    for node in all_nodes:
        for problem in filename_problems(node.path.name):
            errors.append(f"{node.relative_path}: filename {problem}")
        lowercase_path = node.relative_path.lower()
        if lowercase_path in seen_lowercase_paths:
            other_path = seen_lowercase_paths[lowercase_path]
            errors.append(f"{node.relative_path}: differs only by case from {other_path}")
        seen_lowercase_paths[lowercase_path] = node.relative_path
        for secret_kind in find_secrets(node.full_text):
            errors.append(f"{node.relative_path}: secret-shaped string ({secret_kind})")
        if is_research_notice(node):
            # A notice is not a capture, so it carries none of a capture's frontmatter.
            errors.extend(research_notice_problems(vault, node))
            continue
        if is_blank_core_file(node):
            continue
        missing = missing_keys(node)
        if missing:
            missing_text = ", ".join(missing)
            errors.append(f"{node.relative_path}: missing frontmatter: {missing_text}")
        allowed_statuses = PERSONAL_STATUS_VALUES
        if meta_text(node.meta, "type") == "research":
            allowed_statuses = STATUS_VALUES
        allowed_values = [("type", NODE_TYPES), ("basis", BASIS_VALUES), ("status", allowed_statuses)]
        for key, allowed in allowed_values:
            recorded_value = meta_text(node.meta, key)
            if key in node.meta and recorded_value not in allowed:
                allowed_text = ", ".join(allowed)
                errors.append(f"{node.relative_path}: {key} is {recorded_value!r}, expected one of: {allowed_text}")
        for date_key in ("created", "updated", "last_verified"):
            if date_key in node.meta and parse_date(meta_text(node.meta, date_key)) is None:
                errors.append(f"{node.relative_path}: {date_key} is not an ISO date")
        if "confidence" in node.meta:
            for problem in check_guardrails(node.meta, confidence_config):
                errors.append(f"{node.relative_path}: {problem}")
        for problem in tag_problems(meta_list(node.meta, "tags")):
            errors.append(f"{node.relative_path}: {problem}")

    seen_stems: Dict[str, str] = {}
    linked_paths: List[Path] = []
    for node in knowledge_nodes:
        if node.stem in seen_stems:
            other_path = seen_stems[node.stem]
            errors.append(f"{node.relative_path}: duplicate filename, also {other_path}; links are by filename")
        seen_stems[node.stem] = node.relative_path
        for link in extract_links(node.body):
            target_node = find_node(knowledge_nodes, link.target)
            if target_node is None:
                errors.append(f"{node.relative_path}: broken link [[{link.target}]]")
            elif target_node.path != node.path:
                # A link joins both nodes to the graph, so neither end is an orphan.
                linked_paths.append(target_node.path)
                linked_paths.append(node.path)
        for parent_slug in node_parents(node):
            parent_node = find_node(knowledge_nodes, parent_slug)
            if parent_node is not None and parent_node.path == node.path:
                errors.append(f"{node.relative_path}: parent [[{parent_slug}]] is the node itself")
            elif parent_node is None or not is_hub(parent_node):
                errors.append(f"{node.relative_path}: parent [[{parent_slug}]] is not a hub")
            else:
                linked_paths.append(parent_node.path)
                linked_paths.append(node.path)
        is_in_hubs_folder = is_in_folder(node, HUBS_FOLDER)
        is_hub_node = is_hub(node)
        if is_hub_node and not is_in_hubs_folder:
            errors.append(f"{node.relative_path}: a hub belongs in {HUBS_FOLDER}/")
        if is_in_folder(node, NODES_FOLDER) and meta_text(node.meta, "type") == "project":
            errors.append(f"{node.relative_path}: type 'project' belongs in a project hub, not in {NODES_FOLDER}/")
        if is_in_hubs_folder and not is_hub_node:
            recorded_type = meta_text(node.meta, "type")
            errors.append(f"{node.relative_path}: type is {recorded_type!r}, expected hub")

    for cycle_hub in hubs_in_parent_cycles(knowledge_nodes):
        errors.append(f"{cycle_hub.relative_path}: parent cycle; a hub cannot sit under itself")

    titled_nodes: List[Node] = []
    for node in knowledge_nodes:
        is_node_or_hub = is_in_folder(node, NODES_FOLDER) or is_in_folder(node, HUBS_FOLDER)
        if is_node_or_hub:
            line_count = len(node.full_text.splitlines())
            if line_count > node_line_limit:
                warnings.append(
                    f"{node.relative_path}: {line_count} lines, over the {node_line_limit}-line limit; split it"
                )
        can_be_orphan = is_in_folder(node, NODES_FOLDER) or is_in_folder(node, RESEARCH_FOLDER)
        if can_be_orphan and node.path not in linked_paths:
            warnings.append(f"{node.relative_path}: orphan (no links to or from it)")
        is_core_file = is_in_folder(node, CORE_FOLDER)
        if (is_node_or_hub or is_core_file) and not is_blank_core_file(node):
            titled_nodes.append(node)

    # Titles name subjects, so two active nodes with one title would answer one subject twice.
    active_subjects: Dict[str, str] = {}
    for node in titled_nodes:
        if meta_text(node.meta, "status") == "superseded":
            continue
        subject_key = title_key(node.title)
        if subject_key in active_subjects:
            other_path = active_subjects[subject_key]
            errors.append(
                f"{node.relative_path}: same subject as {other_path}; update one node in place and remove the other"
            )
        else:
            active_subjects[subject_key] = node.relative_path

    for first_index in range(len(titled_nodes)):
        first_node = titled_nodes[first_index]
        first_title = slugify(first_node.title)
        for second_node in titled_nodes[first_index + 1 :]:
            second_title = slugify(second_node.title)
            similarity = difflib.SequenceMatcher(None, first_title, second_title).ratio()
            if similarity >= NEAR_DUPLICATE_TITLE_RATIO:
                warnings.append(
                    f"{second_node.relative_path}: near-duplicate title of {first_node.relative_path}"
                )

    core_lines = core_loaded_lines(vault)
    if core_lines > core_line_budget:
        errors.append(f"core is over its line budget: {core_lines} lines loaded, budget {core_line_budget}")

    for error in errors:
        print(f"ERROR {error}")
    for warning in warnings:
        print(f"WARN  {warning}")
    checked_count = len(all_nodes)
    if not errors and not warnings:
        print(f"hippo lint: clean ({checked_count} files checked)")
    else:
        print(f"hippo lint: {len(errors)} errors, {len(warnings)} warnings ({checked_count} files checked)")
    if errors:
        return 1
    return 0


# ---------------------------------------------------------------------------
# confidence
# ---------------------------------------------------------------------------


def command_confidence(vault: Path, arguments: argparse.Namespace) -> int:
    """Validate scores against the guardrails and list nodes that need re-scoring.

    This never invents a score; it only reports.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        0 when no guardrail fails, otherwise 1.

    Raises:
        HippoError: When no node or pending capture has the given name,
            unless --all is given too.
    """
    confidence_config = load_config(vault, "confidence.json", default_confidence_config())
    models_config = load_config(vault, "models.json", default_models_config())
    all_nodes = load_nodes(vault, KNOWLEDGE_FOLDERS) + load_pending_captures(vault)
    checked_nodes = all_nodes
    if arguments.node and not arguments.all:
        single_node = find_node(all_nodes, arguments.node)
        if single_node is None:
            raise HippoError(f"no node named {arguments.node}")
        checked_nodes = [single_node]
    failure_count = 0
    review_count = 0
    for node in checked_nodes:
        if is_blank_core_file(node):
            continue
        for problem in check_guardrails(node.meta, confidence_config):
            print(f"FAIL   {node.relative_path}: {problem}")
            failure_count += 1
        if needs_strong_review(node.meta, models_config):
            author_model = meta_text(node.meta, "author_model") or "unknown"
            print(
                f"REVIEW {node.relative_path}: last written by weak-tier model {author_model}; "
                "a strong-tier model should review it"
            )
            review_count += 1
    checked_count = len(checked_nodes)
    print(
        f"hippo confidence: {failure_count} guardrail failures, "
        f"{review_count} awaiting review ({checked_count} checked)"
    )
    if failure_count > 0:
        return 1
    return 0


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


@dataclass
class InboxState:
    """How full and how stale the inbox is."""

    item_count: int
    oldest_age_days: int


def inbox_state(vault: Path, today: datetime.date) -> InboxState:
    """Measure the inbox.

    Args:
        vault: The vault root.
        today: The current date.

    Returns:
        The number of items waiting, research notices included, and the age of the oldest in days.
    """
    oldest_age_days = 0
    inbox_nodes = load_nodes(vault, ["inbox"])
    for node in inbox_nodes:
        created = parse_date(meta_text(node.meta, "created"))
        if created is None:
            continue
        age_days = (today - created).days
        if age_days > oldest_age_days:
            oldest_age_days = age_days
    return InboxState(item_count=len(inbox_nodes), oldest_age_days=oldest_age_days)


def command_status(vault: Path, arguments: argparse.Namespace) -> int:
    """Print the inbox size, sync state and last consolidation date.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.
    """
    today = current_date()
    inbox = inbox_state(vault, today)
    print(f"Vault: {vault}")
    print(f"Hippo version: {installed_version(vault) or 'unknown'}")
    print(f"Inbox: {inbox.item_count} items, oldest {inbox.oldest_age_days} days")
    branch = current_branch(vault)
    upstream: Optional[str] = None
    if branch != "":
        try:
            upstream = upstream_branch(vault, branch)
        except HippoError:
            upstream = None
    if upstream is None:
        print("Unpushed commits: unknown (git could not tell)")
    elif upstream:
        unpushed_count = git_output(vault, ["rev-list", "--count", "@{u}..HEAD"]) or "0"
        print(f"Unpushed commits: {unpushed_count}")
    else:
        print("Unpushed commits: unknown (this branch has no upstream)")
    ingest_date = last_ingest_date(vault)
    if ingest_date:
        print(f"Last consolidation: {ingest_date}")
    else:
        print("Last consolidation: never")
    research_notices = load_nodes(vault, [RESEARCH_NOTICE_FOLDER])
    if research_notices:
        print("Research waiting for ingest:")
        for notice in research_notices:
            print(f"  {noticed_topic_path(vault, notice)}")
    return 0


# ---------------------------------------------------------------------------
# Research
# ---------------------------------------------------------------------------


@dataclass
class ReportInput:
    """Everything an agent supplies when saving a research report."""

    topic_title: str
    question: str
    answer: str
    method: str
    body: str
    confidence: int
    reason: str
    has_primary_floor: bool
    reverify_days: Optional[int]
    evidence: Meta
    tags: List[JsonValue]
    subagent_models: List[JsonValue]
    related_lines: List[str]
    model: str
    tool: str
    is_scaffold: bool


def section_lines(body: str, heading: str) -> List[str]:
    """Read the non-empty lines under one `##` heading of a node body.

    Args:
        body: The node body.
        heading: The heading text, without the `##`.

    Returns:
        The lines between that heading and the next, without blank lines.
    """
    lines: List[str] = []
    is_inside_section = False
    for line in body.split("\n"):
        line_heading = section_heading(line)
        if line_heading is not None:
            is_inside_section = line_heading == heading
            continue
        if is_inside_section and line.strip():
            lines.append(line.rstrip())
    return lines


def section_heading(line: str) -> Optional[str]:
    """Read the text of a `##` heading line.

    Args:
        line: One line of a node body.

    Returns:
        The heading text, or None when the line is not a `##` heading.
    """
    if not line.startswith("## "):
        return None
    return line[3:].strip()


def require_same_topic(topic_node: Node, topic_reference: str) -> None:
    """Refuse a topic reference that only shares a slug with an existing topic.

    Two different titles can share a slug, so the slug alone cannot say
    which topic the caller means.

    Args:
        topic_node: The node of the topic whose folder the reference resolves to.
        topic_reference: The topic as the caller named it: its title or its bare slug.

    Raises:
        HippoError: When the reference is a different title from the topic's own.
    """
    is_named_by_slug = topic_reference.strip() == topic_node.stem
    is_same_title = title_key(topic_reference) == title_key(topic_node.title)
    if is_named_by_slug or is_same_title:
        return
    raise HippoError(
        f"{RESEARCH_FOLDER}/{topic_node.stem}/ holds a different topic, {topic_node.title!r}. "
        f"Name it by that title or by its slug, or give a new topic a title "
        "that differs in its ASCII letters or digits."
    )


def plain_fragment(text: str) -> str:
    """Reduce plain text to the hyphenated form used to match part of a topic.

    This is not slugify, whose placeholder and reserved-name prefixes are
    for filenames and would match topics by accident.

    Args:
        text: A reference or a topic title.

    Returns:
        The lowercase letters and digits of the text joined by hyphens, or
        an empty string when the text has none.
    """
    lowercase_text = text.lower()
    hyphenated_text = re.sub(r"[^a-z0-9]+", "-", lowercase_text)
    return hyphenated_text.strip("-")


def topic_folders(vault: Path) -> List[Path]:
    """List the research topic folders in name order.

    Args:
        vault: The vault root.

    Returns:
        Every folder directly under the research folder, or an empty list without one.
    """
    research_folder = vault / RESEARCH_FOLDER
    found_folders: List[Path] = []
    if not research_folder.is_dir():
        return found_folders
    for candidate in sorted(research_folder.iterdir()):
        if candidate.is_dir():
            found_folders.append(candidate)
    return found_folders


def recorded_topic_title(vault: Path, topic_folder: Path) -> str:
    """Read the title a topic's node records.

    Args:
        vault: The vault root.
        topic_folder: The topic folder.

    Returns:
        The title, or an empty string when the folder has no topic node.
    """
    topic_path = topic_folder / f"{topic_folder.name}.md"
    topic_node = read_node(vault, topic_path)
    if topic_node is None:
        return ""
    return topic_node.title


def find_named_topic(vault: Path, reference: str) -> Optional[Path]:
    """Find the research topic a reference names outright.

    A folder name is the topic's stable identifier, so it wins. Otherwise
    the reference is taken as a title and compared with the title each
    topic node records: a topic retitled by hand keeps its folder name, so its
    folder cannot be derived from its title.

    Args:
        vault: The vault root.
        reference: The topic as the caller named it: a folder name or a title.

    Returns:
        The topic folder, or None when no topic has that name or title.

    Raises:
        HippoError: When more than one topic records the title.
    """
    stripped_reference = reference.strip()
    all_folders = topic_folders(vault)
    for topic_folder in all_folders:
        if topic_folder.name == stripped_reference:
            return topic_folder
    wanted_key = title_key(reference)
    if wanted_key == "":
        return None
    titled_folders: List[Path] = []
    for topic_folder in all_folders:
        recorded_title = recorded_topic_title(vault, topic_folder)
        if title_key(recorded_title) == wanted_key:
            titled_folders.append(topic_folder)
    if len(titled_folders) > 1:
        folder_names: List[str] = []
        for titled_folder in titled_folders:
            folder_names.append(titled_folder.name)
        shared_by = ", ".join(folder_names)
        raise HippoError(
            f"more than one research topic is titled {stripped_reference!r}: {shared_by}. "
            "Name the one you mean by its folder name."
        )
    if len(titled_folders) == 1:
        return titled_folders[0]
    return None


def find_topic_folder(vault: Path, reference: str) -> Path:
    """Find a research topic folder by its name, its title or a unique fragment.

    A folder name wins, then the title a topic's node records. Failing
    both, a fragment is matched against every folder name and recorded
    title, but only when it is plain ASCII letters, digits, spaces, hyphens
    and underscores. Any other reference loses characters when it is
    slugified, so what is left of it could match an unrelated topic.

    Args:
        vault: The vault root.
        reference: The topic as the caller named it.

    Returns:
        The topic folder.

    Raises:
        HippoError: When no topic, or more than one, matches, or when the
            reference only shares a slug with a different topic.
    """
    named_folder = find_named_topic(vault, reference)
    if named_folder is not None:
        return named_folder
    research_folder = vault / RESEARCH_FOLDER
    topic_slug = slugify(reference)
    exact_folder = research_folder / topic_slug
    if exact_folder.is_dir():
        exact_topic_node = read_node(vault, exact_folder / f"{topic_slug}.md")
        if exact_topic_node is not None:
            require_same_topic(exact_topic_node, reference)
        return exact_folder
    stripped_reference = reference.strip()
    is_plain_reference = re.fullmatch(r"[A-Za-z0-9 _-]+", stripped_reference) is not None
    reference_fragment = plain_fragment(stripped_reference)
    can_match_part = is_plain_reference and reference_fragment != ""
    partial_matches: List[Path] = []
    topic_names: List[str] = []
    for candidate in topic_folders(vault):
        topic_names.append(candidate.name)
        if not can_match_part:
            continue
        recorded_title = recorded_topic_title(vault, candidate)
        title_fragment = plain_fragment(recorded_title)
        if reference_fragment in candidate.name or reference_fragment in title_fragment:
            partial_matches.append(candidate)
    if len(partial_matches) == 1:
        return partial_matches[0]
    known_topics = ", ".join(topic_names) or "none yet"
    raise HippoError(f"no single research topic matches {reference!r}. Topics: {known_topics}")


@dataclass
class ResearchTopic:
    """A research topic: its folder and the one node holding its frontmatter and report."""

    folder: Path
    node: Node

    @property
    def slug(self) -> str:
        """Return the topic's folder name, its stable identifier.

        Returns:
            The folder name.
        """
        return self.folder.name


def read_research_topic(vault: Path, topic_folder: Path) -> Optional[ResearchTopic]:
    """Read the research topic in a folder, if the folder holds one.

    Args:
        vault: The vault root.
        topic_folder: The topic folder, which need not exist.

    Returns:
        The topic, or None when the folder has no topic node.
    """
    topic_path = topic_folder / f"{topic_folder.name}.md"
    if not topic_path.is_file():
        return None
    topic_node = read_node(vault, topic_path)
    if topic_node is None:
        return None
    return ResearchTopic(folder=topic_folder, node=topic_node)


def open_research_topic(vault: Path, reference: str) -> ResearchTopic:
    """Open an existing research topic by its folder name, its title or a unique fragment.

    Args:
        vault: The vault root.
        reference: The topic as the caller named it.

    Returns:
        The topic.

    Raises:
        HippoError: When no single topic matches, or the topic has no node.
    """
    topic_folder = find_topic_folder(vault, reference)
    topic = read_research_topic(vault, topic_folder)
    if topic is None:
        raise HippoError(f"research topic {topic_folder.name} has no {topic_folder.name}.md")
    return topic


def split_related_section(body: str) -> Tuple[str, List[str]]:
    """Take the `## Related` section out of a report body.

    A topic node keeps one Related section, after the report, so links a
    report brings with it join the ones the topic already has.

    Args:
        body: The report body as the agent supplied it.

    Returns:
        The body without its Related section, and that section's lines.
    """
    related_lines = section_lines(body, "Related")
    kept_lines: List[str] = []
    is_inside_related = False
    for line in body.split("\n"):
        line_heading = section_heading(line)
        if line_heading is not None:
            is_inside_related = line_heading == "Related"
        if not is_inside_related:
            kept_lines.append(line)
    kept_body = "\n".join(kept_lines)
    return kept_body.strip("\n"), related_lines


def merge_related_lines(kept_lines: Sequence[str], added_lines: Sequence[str], skipped_target: str = "") -> List[str]:
    """Add Related links to the ones a topic already has, skipping repeats.

    Args:
        kept_lines: The Related lines the topic already has, kept first and in order.
        added_lines: The Related lines to add after them.
        skipped_target: A node slug whose links are dropped from the added lines,
            such as the topic's own; empty to drop none.

    Returns:
        The merged Related lines.
    """
    merged_lines = list(kept_lines)
    skipped_link = f"[[{skipped_target}]]"
    for added_line in added_lines:
        is_skipped = skipped_target != "" and skipped_link in added_line
        if not is_skipped and added_line not in merged_lines:
            merged_lines.append(added_line)
    return merged_lines


def build_topic_body(question: str, answer: str, report_body: str, related_lines: Sequence[str]) -> str:
    """Write the body of a research topic node: question, short answer, report, then links.

    Args:
        question: The question the topic answers.
        answer: The current short answer.
        report_body: The full report, without a Related section.
        related_lines: The lines of the Related section.

    Returns:
        The node body.
    """
    body_lines = [
        f"**Question:** {question}",
        "",
        f"**Short answer:** {answer}",
        "",
        report_body,
    ]
    if related_lines:
        body_lines.append("")
        body_lines.append("## Related")
        body_lines.extend(related_lines)
    return "\n".join(body_lines) + "\n"


def save_research_report(
    vault: Path,
    confidence_config: Meta,
    report_input: ReportInput,
    topic_folder: Path,
) -> Path:
    """Write a topic's one node, replacing any report it held before.

    Args:
        vault: The vault root.
        confidence_config: The confidence configuration.
        report_input: What the agent supplied for this report.
        topic_folder: The topic's folder, which need not exist yet. A topic
            retitled by hand keeps its original folder name.

    Returns:
        The topic folder that changed.

    Raises:
        HippoError: When the folder holds a different topic, a guardrail
            fails or a secret is found; nothing is written.
    """
    today = current_date()
    today_text = today.isoformat()
    topic_slug = topic_folder.name
    topic_path = topic_folder / f"{topic_slug}.md"
    existing_topic = read_research_topic(vault, topic_folder)
    existing_node: Optional[Node] = None
    topic_title = report_input.topic_title
    if existing_topic is not None:
        # Two different titles can share a slug; only the same topic may replace a report.
        require_same_topic(existing_topic.node, topic_title)
        existing_node = existing_topic.node
        topic_title = existing_node.title

    existing_meta: Optional[Meta] = None
    if existing_node is not None:
        existing_meta = existing_node.meta
    legacy_report_stem = ""
    if existing_meta is not None:
        legacy_report_stem = meta_text(existing_meta, LEGACY_REPORT_KEY)
    legacy_report_path = topic_folder / f"{legacy_report_stem}.md"
    if legacy_report_stem != "" and legacy_report_path.is_file():
        # Writing now would leave the dated report beside a node that no longer names it.
        raise HippoError(
            f"{vault_relative_text(vault, topic_path)} is still in the old two-file layout; "
            "run `hippo research-migrate` first, then save the report again"
        )
    window_days = reverify_window_days(confidence_config, existing_meta, report_input.reverify_days)

    question = report_input.question
    if question == "" and existing_meta is not None:
        question = meta_text(existing_meta, "question")

    topic_meta: Meta
    if existing_meta is not None:
        # Kept from before: the title, the creation date, tags and any hand-added keys.
        topic_meta = dict(existing_meta)
        topic_meta["tags"] = merge_lists(meta_list(existing_meta, "tags"), report_input.tags)
    else:
        topic_meta = {
            "title": topic_title,
            "type": "research",
            "tags": report_input.tags,
            "created": today_text,
        }
    # The evidence a report rests on belongs to that report, so the old one's goes with it.
    # A legacy key naming no report that still exists has nothing left to migrate.
    replaced_keys = ["primary_floor", "scaffold", "subagent_models", LEGACY_REPORT_KEY]
    replaced_keys.extend(EVIDENCE_KEYS)
    for replaced_key in replaced_keys:
        topic_meta.pop(replaced_key, None)
    topic_meta["updated"] = today_text
    topic_meta["author_model"] = report_input.model
    topic_meta["author_tool"] = report_input.tool
    topic_meta["basis"] = "researched"
    topic_meta["confidence"] = report_input.confidence
    topic_meta["confidence_reason"] = report_input.reason
    topic_meta["status"] = "active"
    topic_meta["topic"] = topic_slug
    topic_meta["question"] = question
    topic_meta["answer"] = report_input.answer
    topic_meta["last_verified"] = today_text
    topic_meta["reverify_after_days"] = window_days
    # `sources` is set even when empty, because research requires the key.
    topic_meta["sources"] = meta_list(report_input.evidence, "sources")
    topic_meta["method"] = report_input.method
    if report_input.has_primary_floor:
        topic_meta["primary_floor"] = True
    if report_input.is_scaffold:
        topic_meta["scaffold"] = True
    if report_input.subagent_models:
        topic_meta["subagent_models"] = report_input.subagent_models
    add_evidence(topic_meta, report_input.evidence)
    require_valid(topic_meta, confidence_config)

    report_body, report_related_lines = split_related_section(report_input.body)
    existing_related_lines: List[str] = []
    if existing_node is not None:
        existing_related_lines = section_lines(existing_node.body, "Related")
    added_related_lines = report_related_lines + report_input.related_lines
    related_lines = merge_related_lines(existing_related_lines, added_related_lines)
    topic_body = build_topic_body(question, report_input.answer, report_body, related_lines)

    require_no_secrets(format_node(topic_meta, topic_body))
    write_node_file(topic_path, topic_meta, topic_body)
    return topic_folder


def report_input_from_arguments(
    arguments: argparse.Namespace, topic_title: str, question: str, can_scaffold: bool
) -> ReportInput:
    """Gather a report's fields from the command line.

    Args:
        arguments: The parsed command-line arguments.
        topic_title: The topic's title.
        question: The question, or empty to keep the topic's existing one.
        can_scaffold: Whether a call without a body reserves the topic instead of failing.

    Returns:
        The report input.

    Raises:
        HippoError: When a field a report cannot do without is missing.
    """
    body = read_body(arguments)
    answer = str(arguments.answer or "").strip()
    method = str(arguments.method or "").strip()
    reason = str(arguments.reason or "").strip()
    confidence = as_integer(arguments.confidence)
    has_primary_floor = bool(arguments.primary_floor)
    is_scaffold = body == "" and can_scaffold
    if is_scaffold:
        # No findings yet: reserve the topic with the lowest score until a report is saved.
        answer = answer or "Not answered yet."
        method = method or "not started"
        reason = "scaffold only, no findings recorded yet"
        confidence = 1
        has_primary_floor = False
        body = "No findings recorded yet. Save the report with `hippo research-new` and a body.\n"
    if body == "":
        raise HippoError("a research report needs a body: pass it on stdin, --body or --body-file")
    required_fields = [("--answer", answer), ("--method", method), ("--reason", reason)]
    for flag_name, flag_text in required_fields:
        if flag_text == "":
            raise HippoError(f"a research report needs {flag_name}")
    if confidence is None:
        raise HippoError("a research report needs --confidence")
    related_lines: List[str] = []
    if arguments.related is not None:
        for raw_line in arguments.related:
            slug_text, _separator, reason_text = str(raw_line).partition(":")
            related_lines.append(f"- [[{slug_text.strip()}]]: {reason_text.strip()}")
    return ReportInput(
        topic_title=topic_title,
        question=question,
        answer=answer,
        method=method,
        body=body,
        confidence=confidence,
        reason=reason,
        has_primary_floor=has_primary_floor,
        reverify_days=arguments.reverify_days,
        evidence=evidence_meta(arguments, current_date()),
        tags=checked_tags(arguments.tag),
        subagent_models=text_list(arguments.subagent_model),
        related_lines=related_lines,
        model=resolve_model(arguments.model),
        tool=resolve_tool(arguments.tool),
        is_scaffold=is_scaffold,
    )


def stray_topic_files(vault: Path) -> List[Path]:
    """List the markdown files in research topic folders besides each topic's own node.

    Older Hippo kept a dated report beside the topic node; the topic node now
    holds the report itself.

    Args:
        vault: The vault root.

    Returns:
        Every such file, in path order.
    """
    stray_files: List[Path] = []
    for topic_folder in topic_folders(vault):
        topic_file_name = f"{topic_folder.name}.md"
        for candidate in sorted(topic_folder.glob("*.md")):
            if candidate.name != topic_file_name:
                stray_files.append(candidate)
    return stray_files


def is_legacy_report(vault: Path, stray_file: Path) -> bool:
    """Tell whether a stray file is the dated report its topic node still names.

    Args:
        vault: The vault root.
        stray_file: A markdown file in a topic folder besides the topic's node.

    Returns:
        Whether research-migrate can merge it.
    """
    topic = read_research_topic(vault, stray_file.parent)
    if topic is None:
        return False
    named_report = meta_text(topic.node.meta, LEGACY_REPORT_KEY)
    return named_report == stray_file.stem


def stray_file_advice(vault: Path, stray_file: Path) -> str:
    """Say what to do about a stray file in a research topic folder.

    Args:
        vault: The vault root.
        stray_file: A markdown file in a topic folder besides the topic's node.

    Returns:
        The finding, starting with the file's path in the vault.
    """
    stray_text = vault_relative_text(vault, stray_file)
    topic_file_name = f"{stray_file.parent.name}.md"
    if is_legacy_report(vault, stray_file):
        return (
            f"{stray_text}: a research topic is one file, {topic_file_name}; "
            "run `hippo research-migrate` to merge this old dated report into it"
        )
    return (
        f"{stray_text}: a research topic is one file, {topic_file_name}, and it does not name this one; "
        "move or delete it"
    )


@dataclass
class TopicMerge:
    """One old two-file topic, merged in memory and ready to write."""

    topic_node: Node
    merged_meta: Meta
    merged_body: str
    report_path: Path


def plan_topic_merge(vault: Path, topic: ResearchTopic) -> Optional[TopicMerge]:
    """Merge a topic's old dated report into its node in memory, writing nothing.

    The node keeps its frontmatter, which already carried the report's
    evidence, and gains the report's text between its short answer and its
    Related links. The report's link back to the topic is dropped.

    Args:
        vault: The vault root.
        topic: A topic whose node may still name a dated report.

    Returns:
        The merge, or None when the topic names no report that exists.

    Raises:
        HippoError: When the merged node would hold a secret.
    """
    report_stem = meta_text(topic.node.meta, LEGACY_REPORT_KEY)
    if report_stem == "":
        return None
    report_path = topic.folder / f"{report_stem}.md"
    report_node = read_node(vault, report_path)
    if report_node is None:
        return None
    merged_meta: Meta = dict(topic.node.meta)
    merged_meta.pop(LEGACY_REPORT_KEY, None)
    report_subagents = meta_list(report_node.meta, "subagent_models")
    if report_subagents and "subagent_models" not in merged_meta:
        merged_meta["subagent_models"] = report_subagents
    report_body, report_related_lines = split_related_section(report_node.body)
    topic_related_lines = section_lines(topic.node.body, "Related")
    related_lines = merge_related_lines(topic_related_lines, report_related_lines, topic.slug)
    question = meta_text(merged_meta, "question")
    answer = meta_text(merged_meta, "answer")
    merged_body = build_topic_body(question, answer, report_body, related_lines)
    require_no_secrets(format_node(merged_meta, merged_body))
    return TopicMerge(
        topic_node=topic.node,
        merged_meta=merged_meta,
        merged_body=merged_body,
        report_path=report_path,
    )


def command_research_migrate(vault: Path, arguments: argparse.Namespace) -> int:
    """Merge every topic still in the old layout, an index beside a dated report, into one node.

    Every topic is merged in memory and checked first, so one that fails
    leaves the whole vault as it was.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.
    """
    planned_merges: List[TopicMerge] = []
    for topic_folder in topic_folders(vault):
        topic = read_research_topic(vault, topic_folder)
        if topic is None:
            continue
        topic_merge = plan_topic_merge(vault, topic)
        if topic_merge is not None:
            planned_merges.append(topic_merge)
    changed_folders: List[Path] = []
    for topic_merge in planned_merges:
        topic_node = topic_merge.topic_node
        write_node_file(topic_node.path, topic_merge.merged_meta, topic_merge.merged_body)
        topic_merge.report_path.unlink()
        changed_folders.append(topic_node.path.parent)
        print(f"Merged {topic_merge.report_path.name} into {topic_node.relative_path}")
    if changed_folders:
        save_and_share(vault, changed_folders, "research: merge each topic into one node")
    else:
        print("Research: nothing to merge; every topic is already one node.")
    for stray_file in stray_topic_files(vault):
        print(f"Left alone: {stray_file_advice(vault, stray_file)}")
    return 0


def notice_events(notice: Node) -> List[str]:
    """Read the dated events a research notice records, oldest first.

    Args:
        notice: The research notice.

    Returns:
        Each event as `<date>: <what happened>`, without its list marker.
    """
    events: List[str] = []
    for body_line in notice.body.splitlines():
        if body_line.startswith(NOTICE_EVENT_PREFIX):
            event_text = body_line[len(NOTICE_EVENT_PREFIX):]
            events.append(event_text)
    return events


def write_research_notice(vault: Path, topic: ResearchTopic, event: str) -> Path:
    """Leave a notice in the inbox that a research topic needs filing at ingest.

    One topic has one notice: a later event adds a dated line to it.

    Args:
        vault: The vault root.
        topic: The research topic that changed.
        event: What happened to it, such as "report saved".

    Returns:
        The path of the notice.
    """
    today_text = current_date().isoformat()
    notice_path = vault / RESEARCH_NOTICE_FOLDER / f"{topic.slug}.md"
    created_text = today_text
    event_lines: List[str] = []
    existing_notice: Optional[Node] = None
    if notice_path.is_file():
        existing_notice = read_node(vault, notice_path)
    if existing_notice is not None:
        created_text = meta_text(existing_notice.meta, "created") or today_text
        for earlier_event in notice_events(existing_notice):
            event_lines.append(f"{NOTICE_EVENT_PREFIX}{earlier_event}")
    event_lines.append(f"{NOTICE_EVENT_PREFIX}{today_text}: {event}")
    notice_meta: Meta = {
        "title": topic.node.title,
        "type": RESEARCH_NOTICE_TYPE,
        "created": created_text,
        "updated": today_text,
        "research": topic.slug,
    }
    instruction = (
        f"Review [[{topic.slug}]] at the next /hippo-ingest: "
        "file it under its hubs, link it, and count it toward new hubs."
    )
    event_text = "\n".join(event_lines)
    notice_body = f"{instruction}\n\n{event_text}\n"
    require_no_secrets(format_node(notice_meta, notice_body))
    write_node_file(notice_path, notice_meta, notice_body)
    return notice_path


def noticed_topic_folder(vault: Path, notice: Node) -> Optional[Path]:
    """Find the research topic folder a notice names.

    The name is matched against the existing topic folders, so a notice can
    never point outside the research folder.

    Args:
        vault: The vault root.
        notice: The research notice.

    Returns:
        The topic's folder, or None when no topic has that name.
    """
    topic_slug = meta_text(notice.meta, "research")
    for topic_folder in topic_folders(vault):
        if topic_folder.name == topic_slug:
            return topic_folder
    return None


def noticed_topic_path(vault: Path, notice: Node) -> str:
    """Name the topic node a notice points at, for status and pending to print.

    Args:
        vault: The vault root.
        notice: The research notice.

    Returns:
        The topic node's vault-relative path, or the notice's own path,
        marked, when its topic is gone.
    """
    topic_folder = noticed_topic_folder(vault, notice)
    if topic_folder is None:
        return f"{notice.relative_path} (its topic is gone)"
    topic_path = topic_folder / f"{topic_folder.name}.md"
    return vault_relative_text(vault, topic_path)


def research_notice_problems(vault: Path, notice: Node) -> List[str]:
    """Check a research notice's type and the topic it names.

    Args:
        vault: The vault root.
        notice: The research notice.

    Returns:
        One line per problem, each starting with the notice's path.
    """
    problems: List[str] = []
    recorded_type = meta_text(notice.meta, "type")
    if recorded_type != RESEARCH_NOTICE_TYPE:
        problems.append(f"{notice.relative_path}: type is {recorded_type!r}, expected {RESEARCH_NOTICE_TYPE}")
    topic_folder = noticed_topic_folder(vault, notice)
    topic: Optional[ResearchTopic] = None
    if topic_folder is not None:
        topic = read_research_topic(vault, topic_folder)
    if topic is None:
        topic_slug = meta_text(notice.meta, "research")
        problems.append(f"{notice.relative_path}: names no research topic [[{topic_slug}]]")
    return problems


def command_research_new(vault: Path, arguments: argparse.Namespace) -> int:
    """Save a research report into its topic folder, creating the topic if needed.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.

    Raises:
        HippoError: When --topic is blank.
    """
    confidence_config = load_config(vault, "confidence.json", default_confidence_config())
    topic_title = str(arguments.topic).strip()
    if topic_title == "":
        raise HippoError("the research topic needs a title: --topic is blank")
    question = str(arguments.question).strip()
    report_input = report_input_from_arguments(arguments, topic_title, question, can_scaffold=True)
    named_folder = find_named_topic(vault, topic_title)
    topic_folder = vault / RESEARCH_FOLDER / slugify(topic_title)
    if named_folder is not None:
        topic_folder = named_folder
    existing_topic = read_research_topic(vault, topic_folder)
    # Refused before the scaffold check, so a colliding title never reads as an existing topic.
    if existing_topic is not None:
        require_same_topic(existing_topic.node, topic_title)
    if report_input.is_scaffold and existing_topic is not None:
        topic_slug = existing_topic.slug
        print(f"Research topic already exists: {RESEARCH_FOLDER}/{topic_slug}/. Nothing was changed.")
        print(f"Read it with `hippo research-read {topic_slug}`, or pass a body to replace its report.")
        return 0
    topic_folder = save_research_report(vault, confidence_config, report_input, topic_folder)
    topic_path = topic_folder / f"{topic_folder.name}.md"
    relative_path = vault_relative_text(vault, topic_path)
    if report_input.is_scaffold:
        save_and_share(vault, [topic_folder], f"research: {topic_folder.name}")
        print(f"Research topic scaffolded: {relative_path}")
        print("Save the findings with `hippo research-new`, the same --topic, and the report as the body.")
        return 0
    saved_topic = open_research_topic(vault, topic_folder.name)
    notice_path = write_research_notice(vault, saved_topic, "report saved")
    save_and_share(vault, [topic_folder, notice_path], f"research: {topic_folder.name}")
    print(f"Research saved: {relative_path}")
    notice_text = vault_relative_text(vault, notice_path)
    print(f"Left for the next /hippo-ingest to file under hubs and link: {notice_text}")
    return 0


def command_research_read(vault: Path, arguments: argparse.Namespace) -> int:
    """Print a topic's node and its sources, flagging it when it is due.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.
    """
    today = current_date()
    confidence_config = load_config(vault, "confidence.json", default_confidence_config())
    topic = open_research_topic(vault, arguments.topic)
    topic_node = topic.node
    overdue_line = due_line(topic_node.meta, confidence_config, today)
    if overdue_line:
        print(overdue_line)
        print(f"Run: hippo research-verify {topic.slug} --outcome unchanged|changed|failed")
        print()
    confidence = meta_confidence(topic_node.meta)
    author_model = meta_text(topic_node.meta, "author_model") or "unknown"
    last_verified = meta_text(topic_node.meta, "last_verified")
    print(f"{topic_node.relative_path}  [RESEARCH {last_verified}, confidence {confidence}, {author_model}]")
    for source in meta_list(topic_node.meta, "sources"):
        if isinstance(source, dict):
            location = source.get("url") or source.get("path")
            print(f"source: {source.get('class')} {location} (accessed {source.get('accessed')})")
    print()
    print(topic_node.body.rstrip("\n"))
    return 0


@dataclass
class VerificationRun:
    """What one research-verify run changes on a topic's frontmatter."""

    # The evidence given in this run, added to what the topic already records.
    given_evidence: Meta
    # Whether the run restates the official-source floor, which each run must do to keep it.
    keeps_primary_floor: bool
    model: str
    tool: str
    # A new score, or None to keep the topic's own.
    confidence: Optional[int]
    # The reason for a new score, or empty when the score is kept.
    reason: str
    # The run's date, as an ISO date.
    today_text: str
    # Whether the outcome is unchanged, which restarts the window.
    is_unchanged: bool


def apply_verification(node_meta: Meta, verification: VerificationRun) -> Meta:
    """Apply one verification run's edits to a copy of a topic node's frontmatter.

    Args:
        node_meta: The topic's frontmatter, left unchanged.
        verification: What the run changes.

    Returns:
        The edited copy.
    """
    meta: Meta = dict(node_meta)
    add_evidence(meta, verification.given_evidence)
    meta.pop("primary_floor", None)
    if verification.keeps_primary_floor:
        meta["primary_floor"] = True
    meta["author_model"] = verification.model
    meta["author_tool"] = verification.tool
    if verification.confidence is not None:
        meta["confidence"] = verification.confidence
        meta["confidence_reason"] = verification.reason
    meta["updated"] = verification.today_text
    if verification.is_unchanged:
        meta["last_verified"] = verification.today_text
    return meta


def command_research_verify(vault: Path, arguments: argparse.Namespace) -> int:
    """Record the outcome of re-verifying a research topic.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.

    Raises:
        HippoError: When a changed outcome has a missing or blank --change, a
            failed outcome has no --note, or an unchanged or failed outcome
            has --confidence without --reason.
    """
    today_text = current_date().isoformat()
    confidence_config = load_config(vault, "confidence.json", default_confidence_config())
    topic = open_research_topic(vault, arguments.topic)
    topic_node = topic.node
    topic_name = topic.slug

    if arguments.outcome == "changed":
        if not arguments.change or not str(arguments.change).strip():
            raise HippoError("a changed outcome needs --change saying what changed")
        change = str(arguments.change).strip()
        commit_message = f"research: verify {topic_name} (changed): {change}"
        require_no_secrets(commit_message)
        report_input = report_input_from_arguments(arguments, topic_node.title, "", can_scaffold=False)
        changed_folder = save_research_report(vault, confidence_config, report_input, topic.folder)
        changed_topic = open_research_topic(vault, changed_folder.name)
        notice_path = write_research_notice(vault, changed_topic, f"re-verified, changed: {change}")
        save_and_share(vault, [changed_folder, notice_path], commit_message)
        print(f"Research updated: a new report replaces the old one in {topic_node.relative_path}")
        notice_text = vault_relative_text(vault, notice_path)
        print(
            f"Left for the next /hippo-ingest, which checks the nodes that relied on the old conclusion: "
            f"{notice_text}. Do not edit those nodes directly."
        )
        return 0

    model = resolve_model(arguments.model)
    if arguments.outcome == "failed" and not arguments.note:
        raise HippoError("a failed outcome needs --note saying why it could not be verified")
    if arguments.confidence is not None and not arguments.reason:
        raise HippoError("re-scoring needs --reason naming the evidence")
    tool = resolve_tool(arguments.tool)
    commit_message = f"research: verify {topic_name} ({arguments.outcome})"
    if arguments.note:
        commit_message += f": {arguments.note}"
    require_no_secrets(commit_message)

    given_evidence = evidence_meta(arguments, current_date())
    # The floor claims the official source was read in this run, so each run restates it.
    keeps_primary_floor = arguments.outcome == "unchanged" and bool(arguments.primary_floor)
    verification = VerificationRun(
        given_evidence=given_evidence,
        keeps_primary_floor=keeps_primary_floor,
        model=model,
        tool=tool,
        confidence=arguments.confidence,
        reason=str(arguments.reason or ""),
        today_text=today_text,
        is_unchanged=arguments.outcome == "unchanged",
    )
    topic_meta = apply_verification(topic_node.meta, verification)
    require_valid(topic_meta, confidence_config)
    require_no_secrets(format_node(topic_meta, topic_node.body))
    write_node_file(topic_node.path, topic_meta, topic_node.body)
    save_and_share(vault, [topic.folder], commit_message)
    if arguments.outcome == "unchanged":
        print(f"Research re-verified: {topic_name} is good until its next window.")
    else:
        print(
            f"WARNING: {topic_name} could not be re-verified and is past its window. "
            "Tell the user before relying on it."
        )
    return 0


# ---------------------------------------------------------------------------
# context: the session-start block
# ---------------------------------------------------------------------------


HOOK_INPUT_TIMEOUT_SECONDS = 5.0


def read_hook_input() -> Meta:
    """Read the JSON a hook receives on standard input.

    Claude Code writes the hook input and closes the stream at once. When
    `hippo context` runs by hand from a shell whose input stays open, the read
    would never end, so it is given up on after HOOK_INPUT_TIMEOUT_SECONDS.

    Returns:
        The hook input, or an empty object when there is none, it is not JSON,
        or it did not arrive in time.
    """
    if sys.stdin.isatty():
        return {}
    received_text: list[str] = []
    input_stream = sys.stdin

    def read_all_input() -> None:
        """Read standard input to its end into received_text."""
        received_text.append(input_stream.read())

    reader_thread = threading.Thread(target=read_all_input, daemon=True)
    reader_thread.start()
    reader_thread.join(HOOK_INPUT_TIMEOUT_SECONDS)
    if reader_thread.is_alive() or not received_text:
        return {}
    return parse_json_object(received_text[0])


def fast_forward_vault(vault: Path, timeout_seconds: int) -> None:
    """Bring in remote changes if that can be done quickly and without a merge.

    A fetch that is cut off by the timeout leaves the repository intact, and
    a fast-forward never rewrites local work.

    Args:
        vault: The vault root.
        timeout_seconds: The most time the fetch may take.
    """
    if not has_remote(vault):
        return
    fetched = run_git(vault, ["fetch", "--quiet"], timeout_seconds=timeout_seconds)
    if fetched is None or fetched.returncode != 0:
        return
    run_git(vault, ["merge", "--ff-only", "--quiet", "@{u}"], timeout_seconds=timeout_seconds)


def normalized_remote(remote_text: str) -> str:
    """Write a repository's address one way, however it was cloned.

    `git@host:owner/repo.git`, `ssh://git@host/owner/repo` and
    `https://host/owner/repo` all become `host/owner/repo`.

    Args:
        remote_text: A remote URL, or a hub's `repo` pattern.

    Returns:
        The lowercase address without its scheme, sign-in name or `.git`.
    """
    trimmed_remote = remote_text.strip()
    lowercase_remote = trimmed_remote.lower()
    location = lowercase_remote
    host_end = ":"
    if "://" in lowercase_remote:
        location = lowercase_remote.split("://", 1)[1]
        host_end = "/"
    # Only a URL, or an SSH address with a `:` after its host, can hold a sign-in name.
    host_part, separator, path = location.partition(host_end)
    if separator != "" and "/" not in host_part:
        host = host_part.rsplit("@", 1)[-1]
        location = host + separator + path
    slashed_address = location.replace(":", "/")
    trimmed_address = slashed_address.rstrip("/")
    if trimmed_address.endswith(".git"):
        trimmed_address = trimmed_address[:-4]
    return trimmed_address


def find_project_hub(vault: Path, working_directory: Path) -> Optional[Node]:
    """Match a working directory to a project hub by remote URL or directory name.

    A project hub is a hub with `repo` patterns; topic hubs have none and never match.
    A pattern names the whole remote, or its last parts, such as `owner/repo`.

    Args:
        vault: The vault root.
        working_directory: The session's working directory.

    Returns:
        The hub whose `repo` patterns match, or None.
    """
    repository_root = working_directory
    top_level = git_output(working_directory, ["rev-parse", "--show-toplevel"])
    if top_level:
        repository_root = Path(top_level)
    directory_name = repository_root.name.lower()
    remote_url = git_output(working_directory, ["remote", "get-url", "origin"])
    repository_address = normalized_remote(remote_url)
    for hub in load_nodes(vault, [HUBS_FOLDER]):
        for pattern in meta_list(hub.meta, "repo"):
            if not isinstance(pattern, str):
                continue
            trimmed_pattern = pattern.strip()
            folder_pattern = trimmed_pattern.lower()
            if folder_pattern.endswith(".git"):
                folder_pattern = folder_pattern[:-4]
            if folder_pattern != "" and folder_pattern == directory_name:
                return hub
            pattern_address = normalized_remote(pattern)
            if pattern_address == "":
                continue
            if repository_address == pattern_address or repository_address.endswith("/" + pattern_address):
                return hub
    return None


def project_hub_lines(vault: Path, hub: Node) -> List[str]:
    """Write the session-start lines for a project hub.

    Args:
        vault: The vault root.
        hub: The project hub of the session's repository.

    Returns:
        The hub's heading and body, then its current children by title and
        path when it has any, ending with an empty line.
    """
    hub_block_lines: List[str] = [f"# Hippo project hub: {hub.title} ({hub.relative_path})", hub.body.strip()]
    nodes = load_nodes(vault, KNOWLEDGE_FOLDERS)
    children = current_hub_children(hub, nodes)
    if children:
        hub_block_lines.append("")
        hub_block_lines.append("Nodes under this hub:")
    for child in children:
        hub_block_lines.append(f"- {child.title}{hub_marker(child)}: {child.relative_path}")
    hub_block_lines.append("")
    return hub_block_lines


def cli_command_text(interpreter: str, script_path: PurePath) -> str:
    """Write the command that runs this CLI, readable as one command line.

    Args:
        interpreter: The Python interpreter to run it with.
        script_path: The path of this script.

    Returns:
        The interpreter and the script with forward slashes, each in double
        quotes when it contains a space. Windows accepts forward slashes,
        and the Git Bash shell Claude Code uses there reads a backslash as
        an escape.
    """
    quoted_parts: List[str] = []
    for path_text in (interpreter, str(script_path)):
        part = path_text.replace("\\", "/")
        if " " in part:
            quoted_parts.append(f'"{part}"')
        else:
            quoted_parts.append(part)
    return " ".join(quoted_parts)


NOTICE_SOURCES = ("startup", "resume")


def is_session_start_hook(hook_input: Meta) -> bool:
    """Tell whether the SessionStart hook ran this command, rather than a person.

    Args:
        hook_input: The hook input, empty when the command runs by hand.

    Returns:
        True when the input names the SessionStart event.
    """
    return meta_text(hook_input, "hook_event_name") == "SessionStart"


def session_start_notice(vault: Path, hub: Optional[Node], inbox_item_count: int, has_loading_warning: bool) -> str:
    """Write the one line shown to me when a session starts, so I can see Hippo loaded.

    Args:
        vault: The vault root.
        hub: The project hub of the session's repository, or None.
        inbox_item_count: How many items wait in the inbox, research notices included.
        has_loading_warning: Whether CLAUDE.md fails to load the core rules or a file they import.

    Returns:
        The notice, on one line.
    """
    if hub is None:
        hub_text = "no project hub"
    else:
        hub_text = f"project hub {hub.title}"
    if inbox_item_count == 1:
        inbox_text = "1 inbox item"
    else:
        inbox_text = f"{inbox_item_count} inbox items"
    notice = f"Hippo loaded: vault {vault.as_posix()}, {hub_text}, {inbox_text}."
    if has_loading_warning:
        notice += " Warning: some of Hippo's core files are not loading; run `hippo context` for details."
    return notice


def print_not_loaded_notice(reason: str, harness: Harness) -> None:
    """Print the session-start hook output that tells me Hippo did not load.

    Args:
        reason: Why it did not load; runs of whitespace, line breaks included,
            are collapsed to single spaces so the notice stays on one line.
        harness: The harness whose hook ran.
    """
    reason_words = reason.split()
    one_line_reason = " ".join(reason_words)
    notice = f"Hippo not loaded: {one_line_reason}"
    print(json.dumps(harness.session_start_output(notice, "")))


@dataclass
class SessionStart:
    """What a session start gathered, before any of it is printed."""

    # The session-start block for Claude, one line each.
    context_lines: List[str]
    # The one line shown to me, or empty when there is nothing to show.
    notice: str


def run_session_start(vault: Path, hook_input: Meta, harness: Harness) -> SessionStart:
    """Do a session start's work and gather what it will show, printing nothing.

    It exports the session's model and transcript, fast-forwards the vault
    on a fresh launch, and, only when the hook ran it as Claude Code
    launched or resumed, looks for a new version of Hippo.

    Args:
        vault: The vault root, which exists.
        hook_input: The hook input, empty when the command runs by hand.
        harness: The harness whose session is starting.

    Returns:
        The context lines and the notice.
    """
    is_run_by_hook = is_session_start_hook(hook_input)
    settings = load_settings(vault)
    source = meta_text(hook_input, "source") or "startup"
    harness.remember_session(hook_input)
    if source == "startup":
        fast_forward_vault(vault, setting_number(settings, "pull_timeout_seconds"))
    working_directory = Path(meta_text(hook_input, "cwd") or os.getcwd())
    hub = find_project_hub(vault, working_directory)
    context_lines: List[str] = []
    # A resumed session still has the command and the project hub in its transcript.
    if source != "resume":
        # The `hippo` command bootstrap writes names itself, so the agent runs the command the allow rule permits.
        raw_command = os.environ.get("HIPPO_COMMAND", "")
        command_text = raw_command.strip()
        if not command_text:
            script_path = Path(__file__).resolve()
            command_text = cli_command_text(sys.executable, script_path)
        context_lines.append(f"Hippo CLI, written `hippo` in nodes and skills: {command_text}")
        vault_line = f"Hippo vault, the folder that paths in `hippo` output are relative to: {vault.as_posix()}"
        context_lines.append(vault_line)
        if hub is not None:
            context_lines.extend(project_hub_lines(vault, hub))
    loading_warning = import_warning(vault, harness)
    if loading_warning:
        context_lines.append(loading_warning)
    inbox = inbox_state(vault, current_date())
    item_threshold = setting_number(settings, "inbox_reminder_items")
    day_threshold = setting_number(settings, "inbox_reminder_days")
    is_over_threshold = inbox.item_count >= item_threshold or inbox.oldest_age_days >= day_threshold
    if inbox.item_count > 0 and is_over_threshold:
        context_lines.append(
            f"Hippo: {inbox.item_count} inbox items, oldest {inbox.oldest_age_days} days. "
            "Run /hippo-ingest."
        )
    notice = ""
    if is_run_by_hook and source in NOTICE_SOURCES:
        has_loading_warning = loading_warning != ""
        notice = session_start_notice(vault, hub, inbox.item_count, has_loading_warning)
        new_version_notice = update_notice(vault)
        if new_version_notice:
            notice += f" {new_version_notice}"
    return SessionStart(context_lines=context_lines, notice=notice)


def print_context(vault: Path, hook_input: Meta, harness: Harness) -> None:
    """Print the session-start block for the current session.

    Run by hand, the block is printed as plain text. Run by the session-start
    hook, it is printed the way the harness reads hook output: for Claude
    Code, the block goes to Claude as additionalContext, and when Claude
    Code was just launched or resumed, a one-line notice is shown to me as
    systemMessage.

    Args:
        vault: The vault root.
        hook_input: The hook input, empty when the command runs by hand.
        harness: The harness whose session is starting.
    """
    is_run_by_hook = is_session_start_hook(hook_input)
    if not vault.is_dir():
        if is_run_by_hook:
            print_not_loaded_notice(
                f"vault folder {vault.as_posix()} not found. "
                "Correct or unset HIPPO_HOME, or re-run bootstrap.py.",
                harness,
            )
        return
    session_start = run_session_start(vault, hook_input, harness)
    if not is_run_by_hook:
        for context_line in session_start.context_lines:
            print(context_line)
        return
    context_text = "\n".join(session_start.context_lines)
    print(json.dumps(harness.session_start_output(session_start.notice, context_text)))


def hook_harness(arguments: argparse.Namespace) -> Harness:
    """Find the harness a hook command names with --harness.

    Args:
        arguments: The parsed command-line arguments of `context` or `precompact`.

    Returns:
        The harness's adapter.

    Raises:
        HippoError: When no supported harness has that name.
    """
    harness = harness_named(arguments.harness)
    if harness is None:
        raise HippoError(f"no supported harness is named {arguments.harness!r}")
    return harness


def command_context(vault: Path, arguments: argparse.Namespace) -> int:
    """Print the session-start block, never failing the session.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        Always 0: a broken vault must not break session start.
    """
    harness = hook_harness(arguments)
    hook_input = read_hook_input()
    try:
        print_context(vault, hook_input, harness)
    except Exception as error:  # noqa: BLE001 - a session must start even when the vault is broken
        # Nothing is printed before the block is complete, so stdout is still empty here.
        if is_session_start_hook(hook_input):
            print_not_loaded_notice(f"`hippo context` failed with {type(error).__name__}: {error}", harness)
    return 0


PRECOMPACT_INSTRUCTIONS = """\
Keep a section in the summary titled "Hippo: not yet captured".
In it, list every correction, repeated instruction, lasting preference and unrecorded decision \
from this session that has not been saved with `hippo capture`, each with my exact words.
Write "none" there when everything was captured.
"""


def command_precompact(vault: Path, arguments: argparse.Namespace) -> int:
    """Print instructions for the compaction summary, never failing the session.

    The PreCompact hook runs this. It writes no file: it asks the summary
    to keep what the capture rule has not saved yet, so the rule can still
    act on it after compaction.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        Always 0: a broken vault must not block compaction.
    """
    harness = hook_harness(arguments)
    if vault.is_dir():
        print(harness.precompact_output(PRECOMPACT_INSTRUCTIONS), end="")
    return 0


# ---------------------------------------------------------------------------
# sync
# ---------------------------------------------------------------------------


def print_conflicting_files(conflicting_files: Sequence[str]) -> None:
    """Print the files a sync could not reconcile.

    Args:
        conflicting_files: The conflicted paths.
    """
    if not conflicting_files:
        return
    print("Conflicting files:")
    for conflicting_file in conflicting_files:
        print(f"  {conflicting_file}")


def command_sync(vault: Path, arguments: argparse.Namespace) -> int:
    """Pull with a rebase, then push; stop cleanly on a conflict.

    Only SYNC_BRANCH is synced, so a feature branch never reaches the remote.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        0 when the vault is in sync, 1 when it could not be synced.

    Raises:
        HippoError: When the vault is not a git repository or has no remote.
    """
    if not (vault / ".git").exists():
        raise HippoError(f"{vault} is not a git repository")
    if not has_remote(vault):
        raise HippoError("the vault has no git remote to sync with")
    branch = current_branch(vault)
    if branch != SYNC_BRANCH:
        checked_out = "a detached HEAD" if branch == "HEAD" else branch
        print(f"Sync skipped: the vault is on {checked_out}, and Hippo syncs only from {SYNC_BRANCH}.")
        print(f"Check out {SYNC_BRANCH}, after merging any work on this branch into it, and sync again.")
        return 1
    upstream = upstream_branch(vault, branch)
    if upstream:
        pulled = run_git(vault, ["pull", "--rebase", "--autostash"], timeout_seconds=120)
        if pulled is None or pulled.returncode != 0:
            if is_rebasing(vault):
                try:
                    commit_conflicts = unmerged_files(vault)
                except HippoError:
                    # The list is only for the message; the rebase must be aborted either way.
                    commit_conflicts = []
                run_git(vault, ["rebase", "--abort"])
                print("Sync stopped: conflict between local and remote commits.")
                print_conflicting_files(commit_conflicts)
                print("The rebase was aborted and the vault is exactly as it was.")
                print(
                    "To resolve: run `git pull --rebase` in the vault, fix the files, "
                    "`git add` them, `git rebase --continue`, then sync again."
                )
                return 1
            print(f"Sync failed: could not pull. {git_failure_detail(pulled)}")
            return 1
        stash_conflicts = unmerged_files(vault)
        if stash_conflicts:
            print("Sync stopped: conflict between your uncommitted edits and remote changes.")
            print_conflicting_files(stash_conflicts)
            print(
                "Remote changes are in, and git has marked the conflict in those files. Your edits "
                "are also untouched in `git stash list`. Resolve by hand, then sync again. "
                "Nothing was pushed."
            )
            return 1
        push_arguments = ["push"]
    else:
        push_arguments = ["push", "-u", "origin", branch]
    pushed = run_git(vault, push_arguments, timeout_seconds=120)
    if pushed is None or pushed.returncode != 0:
        print(f"Pulled, but could not push. {git_failure_detail(pushed)}")
        return 1
    print("Hippo is in sync.")
    return 0


# ---------------------------------------------------------------------------
# update
# ---------------------------------------------------------------------------

# Where new versions of Hippo are published. Its releases each carry RELEASE_PACKAGE_NAME.
RELEASE_REPOSITORY = "jhigginsGH/hippo"
RELEASES_PAGE_URL = f"https://github.com/{RELEASE_REPOSITORY}/releases"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{RELEASE_REPOSITORY}/releases/latest"
RELEASE_DOWNLOAD_PREFIX = f"https://github.com/{RELEASE_REPOSITORY}/releases/download/"
RELEASE_PACKAGE_NAME = "hippo.zip"
VERSION_FILE_NAME = "VERSION"
# Lists Hippo's own files and their hashes as installed. Only a vault made from the template has it.
FILE_LIST_PATH = "config/hippo-files.json"
# The one shipped file an update merges, since a user may keep private files out of git with it.
IGNORE_FILE_PATH = ".gitignore"
# The one file under KNOWLEDGE_ROOT that is Hippo's own; everything else there is the user's.
HIPPO_RULES_PATH = f"{CORE_FOLDER}/index.md"
PROTECTED_FOLDERS = [KNOWLEDGE_ROOT, "inbox", "archive"]
UPDATE_CHECK_FILE_NAME = "hippo-update-check.json"
VERSION_PATTERN = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
DOWNLOAD_TIMEOUT_SECONDS = 15
# Session start waits on the version lookup, so it gives up much sooner than a download.
UPDATE_CHECK_TIMEOUT_SECONDS = 3
MAXIMUM_DOWNLOAD_BYTES = 20_000_000

Version = Tuple[int, int, int]


@dataclass
class Release:
    """One published version of Hippo."""

    version: str
    notes: str
    package_url: str


@dataclass
class ReleasePackage:
    """The files a release holds."""

    files: Dict[str, bytes]
    file_list: bytes


@dataclass
class FileChange:
    """One of Hippo's files that an update writes or removes."""

    path_text: str
    # The vault's copy before the update, or "new" for a file the installed version did not have.
    vault_copy: VaultCopy


@dataclass
class UpdatePlan:
    """What an update does to each of Hippo's own files that differs from the new version."""

    # Files to write, whether they are as installed, edited, deleted or new.
    writes: List[FileChange]
    # Files the new version no longer has.
    removals: List[FileChange]
    # What an edited ignore file becomes with the lines of Hippo's it lacks, or None when it lacks none.
    merged_ignore_file: Optional[bytes]
    # Whether an edited ignore file stays although the new version has none.
    is_ignore_file_kept: bool
    # The user's own files, each where the new version needs to put a file or folder.
    blocking_paths: List[str]


def parse_version(version_text: str) -> Optional[Version]:
    """Read a version number such as 1.2.0 or v1.2.0.

    Args:
        version_text: The text to read.

    Returns:
        The three numbers, or None when the text is not a version.
    """
    match = VERSION_PATTERN.match(version_text.strip())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def installed_version(vault: Path) -> str:
    """Read the version of Hippo in this vault.

    Args:
        vault: The vault root.

    Returns:
        The version, or an empty string when none is recorded.
    """
    try:
        version_text = (vault / VERSION_FILE_NAME).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    return version_text.strip()


def is_newer_version(candidate: str, installed: str) -> bool:
    """Tell whether one version is newer than another.

    Args:
        candidate: The version that may be newer.
        installed: The version to compare it with.

    Returns:
        True when both are versions and the candidate is the higher one.
    """
    candidate_version = parse_version(candidate)
    installed_version_numbers = parse_version(installed)
    if candidate_version is None or installed_version_numbers is None:
        return False
    return candidate_version > installed_version_numbers


def is_template_vault(vault: Path) -> bool:
    """Tell whether a vault was made from the template, so updates apply to it.

    Args:
        vault: The vault root.

    Returns:
        True when the vault lists Hippo's own files.
    """
    return (vault / FILE_LIST_PATH).is_file()


def require_template_vault(vault: Path) -> None:
    """Refuse to go on in a vault updates do not apply to.

    Args:
        vault: The vault root.

    Raises:
        HippoError: When the vault was not made from the template.
    """
    if not is_template_vault(vault):
        raise HippoError(f"this vault has no {FILE_LIST_PATH}, so it was not made from the Hippo template")


def download(url: str, timeout_seconds: float = DOWNLOAD_TIMEOUT_SECONDS) -> bytes:
    """Fetch a URL: the only place Hippo makes HTTP requests, all for its releases.

    Args:
        url: The address to fetch.
        timeout_seconds: How long to wait for the server before giving up.

    Returns:
        The response body.

    Raises:
        HippoError: When the fetch fails or the body is too large.
    """
    request = urllib.request.Request(url, headers={"User-Agent": "hippo"})
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            body = response.read(MAXIMUM_DOWNLOAD_BYTES + 1)
    except (OSError, http.client.HTTPException) as error:
        raise HippoError(f"could not fetch {url}: {error}") from error
    if not isinstance(body, bytes) or len(body) > MAXIMUM_DOWNLOAD_BYTES:
        raise HippoError(f"{url} is too large to be a Hippo release")
    return body


def latest_release(timeout_seconds: float = DOWNLOAD_TIMEOUT_SECONDS) -> Release:
    """Look up the newest published version of Hippo.

    Args:
        timeout_seconds: How long to wait for GitHub before giving up.

    Returns:
        The release.

    Raises:
        HippoError: When it cannot be fetched or is not a Hippo release.
    """
    response_body = download(LATEST_RELEASE_URL, timeout_seconds)
    response_text = response_body.decode("utf-8", errors="replace")
    release_values = parse_json_object(response_text)
    tag_name = release_values.get("tag_name")
    if not isinstance(tag_name, str) or parse_version(tag_name) is None:
        raise HippoError("the latest Hippo release has no version number")
    notes = release_values.get("body")
    notes_text = notes.strip() if isinstance(notes, str) else ""
    package_url = ""
    for asset in meta_list(release_values, "assets"):
        if not isinstance(asset, dict) or asset.get("name") != RELEASE_PACKAGE_NAME:
            continue
        asset_url = asset.get("browser_download_url")
        if isinstance(asset_url, str) and asset_url.startswith(RELEASE_DOWNLOAD_PREFIX):
            package_url = asset_url
    if package_url == "":
        raise HippoError(f"Hippo release {tag_name} has no {RELEASE_PACKAGE_NAME} to download")
    return Release(version=tag_name.lstrip("v"), notes=notes_text, package_url=package_url)


def file_hash(content: bytes) -> str:
    """Hash a file's content, ignoring how its lines end.

    Args:
        content: The file's bytes.

    Returns:
        The SHA-256 hash, in hexadecimal.
    """
    normalized_content = content.replace(b"\r\n", b"\n")
    return hashlib.sha256(normalized_content).hexdigest()


def is_hippo_file(path_text: str) -> bool:
    """Tell whether an update may write a path, so a release can never touch the user's own files.

    Args:
        path_text: The path inside the vault, with forward slashes.

    Returns:
        True for a plain relative path outside git's folder and the user's knowledge.
    """
    path_parts = path_text.split("/")
    for path_part in path_parts:
        # An empty part covers absolute paths; filename_problems covers "..", backslashes and drive letters.
        if path_part == "" or filename_problems(path_part):
            return False
        if path_part.lower() == ".git":
            return False
    if path_text == HIPPO_RULES_PATH:
        return True
    return path_parts[0].lower() not in PROTECTED_FOLDERS


def parse_file_list(file_list: bytes) -> Dict[str, str]:
    """Read a list of Hippo's own files.

    Args:
        file_list: The content of FILE_LIST_PATH.

    Returns:
        Each file's path and hash.

    Raises:
        HippoError: When the list is malformed or names a file that is not Hippo's.
    """
    list_text = file_list.decode("utf-8", errors="replace")
    list_values = parse_json_object(list_text)
    listed_files = list_values.get("files")
    if not isinstance(listed_files, dict) or not listed_files:
        raise HippoError(f"{FILE_LIST_PATH} does not list Hippo's files")
    file_hashes: Dict[str, str] = {}
    for path_text, hash_value in listed_files.items():
        if not isinstance(hash_value, str) or not is_hippo_file(path_text):
            raise HippoError(f"{FILE_LIST_PATH} names a file an update may not touch: {path_text}")
        file_hashes[path_text] = hash_value
    return file_hashes


def read_release_package(package_bytes: bytes) -> ReleasePackage:
    """Read a release's files, checking each against the release's own list.

    Args:
        package_bytes: The downloaded zip file.

    Returns:
        The files. Nothing else in the zip is read.

    Raises:
        HippoError: When the zip is damaged or does not match its list.
    """
    files: Dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(package_bytes)) as package:
            total_bytes = 0
            for entry in package.infolist():
                total_bytes += entry.file_size
            if total_bytes > MAXIMUM_DOWNLOAD_BYTES:
                raise HippoError("the release unpacks to more than a Hippo release should")
            file_list = package.read(FILE_LIST_PATH)
            file_hashes = parse_file_list(file_list)
            for path_text, expected_hash in file_hashes.items():
                content = package.read(path_text)
                if file_hash(content) != expected_hash:
                    raise HippoError(f"the release is damaged: {path_text} does not match its list")
                files[path_text] = content
    except (zipfile.BadZipFile, zlib.error, KeyError, RuntimeError, NotImplementedError, EOFError) as error:
        raise HippoError(f"the release is damaged: {error}") from error
    return ReleasePackage(files=files, file_list=file_list)


def current_hash(vault: Path, path_text: str) -> str:
    """Hash one of the vault's files.

    Args:
        vault: The vault root.
        path_text: The path inside the vault.

    Returns:
        The hash, or an empty string when there is no such file.
    """
    vault_file = vault / path_text
    if not vault_file.is_file():
        return ""
    return file_hash(vault_file.read_bytes())


def is_my_setting(path_text: str) -> bool:
    """Tell whether a path is one of the user's own settings files.

    The whole folder counts, so this version already protects settings that later versions add.

    Args:
        path_text: The path inside the vault, with forward slashes.

    Returns:
        True for a path inside MY_SETTINGS_FOLDER.
    """
    # Some filesystems ignore case, so another spelling can name the same file.
    lowercase_path = path_text.lower()
    return lowercase_path.startswith(f"{MY_SETTINGS_FOLDER}/")


def ignore_file_lines(content: bytes) -> List[str]:
    """List the lines of an ignore file, without blank ones.

    Args:
        content: The file's content.

    Returns:
        The lines, comments included, without the space at their ends.
    """
    file_text = content.decode("utf-8-sig", errors="replace")
    lines: List[str] = []
    for line in file_text.splitlines():
        trimmed_line = line.rstrip()
        if trimmed_line != "":
            lines.append(trimmed_line)
    return lines


def merge_ignore_file(my_content: bytes, new_content: bytes) -> bytes:
    """Add the lines an edited ignore file lacks from the new version's.

    They go above the user's lines, which stay as they are. Git follows the
    last line that matches a path, so the user's lines still decide, except
    that git cannot bring back a file inside a folder one of Hippo's lines
    ignores. A line starting with "!" is never added, since it could
    expose a file that is ignored outside this file. Hippo's lines are its
    own, so one the user removed comes back.

    Args:
        my_content: The vault's edited copy.
        new_content: The new version's copy.

    Returns:
        The merged content, or the vault's copy unchanged when it lacks nothing.
    """
    my_lines = ignore_file_lines(my_content)
    added_lines: List[str] = []
    for new_line in ignore_file_lines(new_content):
        if new_line not in my_lines and not new_line.startswith("!"):
            added_lines.append(new_line)
    if not added_lines:
        return my_content
    line_ending = "\r\n" if b"\r\n" in my_content else "\n"
    added_text = line_ending.join(added_lines) + line_ending
    added_content = added_text.encode("utf-8")
    # Git skips a byte order mark only at the very start, so it must not end up in the middle.
    my_content_without_mark = my_content.removeprefix(codecs.BOM_UTF8)
    return added_content + my_content_without_mark


def file_in_place_of_folder(vault: Path, path_text: str) -> str:
    """Find a file standing where a path needs a folder.

    Args:
        vault: The vault root.
        path_text: The path inside the vault, with forward slashes.

    Returns:
        The file's path inside the vault, or an empty string when every
        folder above the path exists or can be created.
    """
    path_parts = path_text.split("/")
    folder_names_above = path_parts[:-1]
    folder_text = ""
    for folder_name in folder_names_above:
        folder_text = f"{folder_text}/{folder_name}" if folder_text else folder_name
        folder = vault / folder_text
        if folder.exists() and not folder.is_dir():
            return folder_text
    return ""


def compare_vault_copy(hash_now: str, installed_hash: str) -> VaultCopy:
    """Compare the vault's copy of a file with the installed version's.

    Args:
        hash_now: The hash of the vault's copy, or an empty string when it is missing.
        installed_hash: The hash the installed version shipped, or an empty
            string when it had no such file.

    Returns:
        How the vault's copy compares.
    """
    if installed_hash == "":
        return "new"
    if hash_now == installed_hash:
        return "as installed"
    if hash_now == "":
        return "deleted"
    return "edited"


def plan_removals(
    plan: UpdatePlan, vault: Path, new_files: Dict[str, bytes], installed_hashes: Dict[str, str]
) -> None:
    """Add to a plan the installed files the new version no longer has.

    Args:
        plan: The plan to add to.
        vault: The vault root.
        new_files: The new version's files.
        installed_hashes: Each file's hash as the installed version shipped it.
    """
    for path_text, installed_hash in sorted(installed_hashes.items()):
        hash_now = current_hash(vault, path_text)
        if path_text in new_files or hash_now == "" or is_my_setting(path_text):
            continue
        vault_copy = compare_vault_copy(hash_now, installed_hash)
        if vault_copy == "edited" and path_text == IGNORE_FILE_PATH:
            plan.is_ignore_file_kept = True
            continue
        plan.removals.append(FileChange(path_text, vault_copy))


def plan_update(vault: Path, new_files: Dict[str, bytes], installed_hashes: Dict[str, str]) -> UpdatePlan:
    """Work out what each of Hippo's files needs to match the new version.

    The user's settings files are only added when missing, never replaced or
    removed. An ignore file the user edited keeps its lines, since losing one
    would let the update's commit push files they keep out of git, and gets
    back every line of Hippo's it lacks, whether or not the release changed
    the file. VERSION is left out, since it is written last, once
    everything else is in place.

    Args:
        vault: The vault root.
        new_files: The new version's files.
        installed_hashes: Each file's hash as the installed version shipped it.

    Returns:
        The plan.
    """
    plan = UpdatePlan(writes=[], removals=[], merged_ignore_file=None, is_ignore_file_kept=False, blocking_paths=[])
    # Removals come first, so a file about to go is never taken for one of the user's in the way.
    plan_removals(plan, vault, new_files, installed_hashes)
    outgoing_paths: List[str] = []
    for removal in plan.removals:
        outgoing_paths.append(removal.path_text)
    for path_text, content in sorted(new_files.items()):
        if path_text == VERSION_FILE_NAME:
            continue
        hash_now = current_hash(vault, path_text)
        new_hash = file_hash(content)
        installed_hash = installed_hashes.get(path_text, "")
        vault_path = vault / path_text
        is_present = vault_path.exists()
        if is_my_setting(path_text):
            # Added whenever it is missing, whether or not the release changed it.
            is_left_alone = is_present
        elif path_text == IGNORE_FILE_PATH:
            # Brought back whenever a line is missing, whether or not the release changed it.
            is_left_alone = new_hash == hash_now
        else:
            # A file the release did not change stays as it is here, edited, deleted or neither.
            is_left_alone = new_hash in (hash_now, installed_hash)
        if is_left_alone:
            continue
        blocking_file = file_in_place_of_folder(vault, path_text)
        if blocking_file in outgoing_paths:
            blocking_file = ""
        # A folder in place of one of Hippo's files is the user's too.
        is_users_own = is_present and (installed_hash == "" or not vault_path.is_file())
        if blocking_file == "" and is_users_own:
            blocking_file = path_text
        if blocking_file != "":
            if blocking_file not in plan.blocking_paths:
                plan.blocking_paths.append(blocking_file)
            continue
        vault_copy = compare_vault_copy(hash_now, installed_hash)
        if vault_copy == "edited" and path_text == IGNORE_FILE_PATH:
            my_content = vault_path.read_bytes()
            merged_content = merge_ignore_file(my_content, content)
            if merged_content != my_content:
                plan.merged_ignore_file = merged_content
            continue
        plan.writes.append(FileChange(path_text, vault_copy))
    return plan


def require_inside_vault(vault: Path, path_texts: Sequence[str]) -> None:
    """Refuse to update through a link that leads out of the vault.

    Args:
        vault: The vault root.
        path_texts: The paths the update would write or remove.

    Raises:
        HippoError: When a path resolves to somewhere outside the vault.
    """
    resolved_vault = vault.resolve()
    for path_text in path_texts:
        resolved_path = (vault / path_text).resolve()
        if resolved_vault not in resolved_path.parents:
            raise HippoError(f"{path_text} leads outside the vault, so nothing was updated")


def write_bytes(target_file: Path, content: bytes) -> None:
    """Write a file, creating the folders above it.

    Args:
        target_file: The file to write.
        content: What to write.
    """
    target_file.parent.mkdir(parents=True, exist_ok=True)
    target_file.write_bytes(content)


def print_paths(heading: str, path_texts: Sequence[str]) -> None:
    """Print a list of files under a heading, or nothing when the list is empty.

    Args:
        heading: What the files have in common.
        path_texts: The files.
    """
    if not path_texts:
        return
    print(heading)
    for path_text in path_texts:
        print(f"  {path_text}")


def paths_with_copy(changes: Sequence[FileChange], vault_copy: VaultCopy) -> List[str]:
    """List the changed files whose copy in the vault was in a given state.

    Args:
        changes: The changes to look through.
        vault_copy: The state to look for.

    Returns:
        The paths of the matching files, in the order given.
    """
    matching_paths: List[str] = []
    for change in changes:
        if change.vault_copy == vault_copy:
            matching_paths.append(change.path_text)
    return matching_paths


def print_user_changes(plan: UpdatePlan) -> None:
    """Print the files edited in or deleted from this vault, and what the update did with each.

    Args:
        plan: The update plan.
    """
    overwritten_edits = paths_with_copy(plan.writes, "edited")
    removed_edits = paths_with_copy(plan.removals, "edited")
    restored_paths = paths_with_copy(plan.writes, "deleted")
    print_paths("Edited in this vault, and replaced. Git history has your version:", overwritten_edits)
    print_paths(
        "Edited in this vault, and removed as no longer part of Hippo. Git history has your version:", removed_edits
    )
    if plan.merged_ignore_file is not None:
        print_paths("Edited in this vault, and kept, with Hippo's missing lines added above yours:", [IGNORE_FILE_PATH])
    if plan.is_ignore_file_kept:
        print_paths("Edited in this vault, and kept, though no longer part of Hippo:", [IGNORE_FILE_PATH])
    print_paths("Deleted from this vault, and restored:", restored_paths)


def tracked_file_tags(vault: Path, path_texts: Sequence[str]) -> Dict[str, str]:
    """Look up how git tracks some of the vault's files.

    Args:
        vault: The vault root.
        path_texts: The paths inside the vault to look up.

    Returns:
        The tag `git ls-files -v` gives each tracked path. Untracked paths are left out.

    Raises:
        HippoError: When git cannot say.
    """
    listing = require_git_output(vault, ["ls-files", "-v", "-z", "--"] + list(path_texts), "check which files git tracks")
    tags: Dict[str, str] = {}
    for entry in listing.split("\0"):
        # Each entry is a one-letter tag, a space and the path.
        tag, _separator, path_text = entry.partition(" ")
        if path_text != "":
            tags[path_text] = tag
    return tags


def require_recoverable(vault: Path, changed_paths: Sequence[str]) -> None:
    """Refuse an update that git could not undo, or could not commit.

    The vault has no uncommitted changes by now, but `git status` says nothing
    about an ignored file, or one git was told to skip or assume is unchanged.
    For any other tracked file, the last commit holds the vault's version,
    unless the file is a link, of which git holds only where it points.
    An untracked file or a link counts even when it is as installed, since
    undoing the update could delete it or leave the new version's content.

    Args:
        vault: The vault root.
        changed_paths: Every path the update writes or removes.

    Raises:
        HippoError: When git hides such a file or has no copy of its content.
    """
    tags = tracked_file_tags(vault, changed_paths)
    hidden_paths: List[str] = []
    for path_text, tag in tags.items():
        # "S" marks a file to skip, and a lowercase letter one assumed to be unchanged.
        if tag == "S" or tag.islower():
            hidden_paths.append(path_text)
    if hidden_paths:
        hidden_text = ", ".join(hidden_paths)
        raise HippoError(
            "git was told to ignore changes to Hippo files the new version changes, so nothing was updated; run "
            "`git update-index --no-skip-worktree <file>` and `git update-index --no-assume-unchanged <file>` "
            f"for each, then update again: {hidden_text}"
        )
    unsaved_paths: List[str] = []
    for path_text in changed_paths:
        vault_path = vault / path_text
        is_untracked = vault_path.exists() and path_text not in tags
        if is_untracked or vault_path.is_symlink():
            unsaved_paths.append(path_text)
    if unsaved_paths:
        unsaved_text = ", ".join(unsaved_paths)
        raise HippoError(
            "the new version replaces or removes Hippo files, and git may have no copy of your version, since each "
            "is untracked or a link to another file; nothing was updated; commit each one as an ordinary file with "
            f"`git add --force`, then update again: {unsaved_text}"
        )


def stage_written_files(vault: Path, writes: Sequence[FileChange]) -> None:
    """Stage the files an update wrote, even ones an ignore rule matches.

    Without this, an ignored file would be missing from the commit that says
    the new version is installed, and so from the user's other machines. The
    user's settings files are left to their ignore rules.

    Args:
        vault: The vault root.
        writes: The files the update wrote.

    Raises:
        HippoError: When git cannot stage them.
    """
    staged_paths: List[str] = []
    for write in writes:
        if not is_my_setting(write.path_text):
            staged_paths.append(write.path_text)
    if staged_paths:
        require_git_output(vault, ["add", "--force", "--"] + staged_paths, "stage the new files")


def apply_update(vault: Path, release: Release, package: ReleasePackage) -> None:
    """Bring Hippo's own files to a new version, and print what changed.

    Args:
        vault: The vault root.
        release: The new version.
        package: Its files.

    Raises:
        HippoError: When the vault has no usable git folder, a file of the
            user's is in the way, the update would leave the vault or change
            a file git has no copy of, or a file cannot be written or staged.
    """
    # Git history is what keeps the edits an update replaces.
    if git_folder(vault) is None:
        raise HippoError(f"{vault} is not a git repository, so nothing was updated")
    version_content = package.files.get(VERSION_FILE_NAME, b"")
    version_text = version_content.decode("utf-8", errors="replace")
    if version_text.strip() != release.version:
        raise HippoError(f"the release is damaged: its {VERSION_FILE_NAME} file does not say {release.version}")
    installed_list = (vault / FILE_LIST_PATH).read_bytes()
    installed_hashes = parse_file_list(installed_list)
    plan = plan_update(vault, package.files, installed_hashes)
    if plan.blocking_paths:
        blocking_text = ", ".join(plan.blocking_paths)
        raise HippoError(
            f"the new version needs paths where you have your own files, so nothing was updated; move or rename yours first: {blocking_text}"
        )
    changed_paths = [FILE_LIST_PATH, VERSION_FILE_NAME]
    if plan.merged_ignore_file is not None:
        changed_paths.append(IGNORE_FILE_PATH)
    for change in plan.removals + plan.writes:
        changed_paths.append(change.path_text)
    require_inside_vault(vault, changed_paths)
    require_recoverable(vault, changed_paths)
    try:
        # Removals go first, since a new file may need a folder where an old file was.
        for removal in plan.removals:
            (vault / removal.path_text).unlink()
            print(f"removed  {removal.path_text}")
        for write in plan.writes:
            write_bytes(vault / write.path_text, package.files[write.path_text])
            print(f"updated  {write.path_text}")
        if plan.merged_ignore_file is not None:
            write_bytes(vault / IGNORE_FILE_PATH, plan.merged_ignore_file)
            print(f"merged   {IGNORE_FILE_PATH}")
        stage_written_files(vault, plan.writes)
        write_bytes(vault / FILE_LIST_PATH, package.file_list)
        # Last, so an update that stops partway never reports itself as installed.
        write_bytes(vault / VERSION_FILE_NAME, version_content)
    except (OSError, HippoError) as error:
        raise HippoError(
            f"the update stopped partway: {error}; undo it with `git reset --hard` and `git clean -fd` in the vault, then update again"
        ) from error
    print_user_changes(plan)
    print(f"Hippo's files are now at {release.version}. Nothing is committed yet.")


def print_release_notes(release: Release) -> None:
    """Print a release's notes and where to read every other version's.

    Args:
        release: The release.
    """
    print()
    print(release.notes or "No release notes.")
    print()
    print(f"Notes for every version: {RELEASES_PAGE_URL}")


def command_update(vault: Path, arguments: argparse.Namespace) -> int:
    """Install the newest version unless only checking, then show its notes.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.

    Raises:
        HippoError: When this vault cannot be updated or the release cannot be used.
    """
    require_template_vault(vault)
    current_version = installed_version(vault)
    if parse_version(current_version) is None:
        raise HippoError(f"the vault's {VERSION_FILE_NAME} file does not hold a version; restore it, then update again")
    release = latest_release()
    record_update_check(vault, release.version)
    if not is_newer_version(release.version, current_version):
        print(f"Hippo {current_version} is up to date.")
        return 0
    print(f"Hippo {release.version} is available. This vault has {current_version}.")
    if arguments.check:
        print_release_notes(release)
        return 0
    if has_uncommitted_changes(vault):
        raise HippoError("the vault has uncommitted changes; commit or set them aside, then update again")
    print()
    package_bytes = download(release.package_url)
    package = read_release_package(package_bytes)
    apply_update(vault, release, package)
    print_release_notes(release)
    return 0


def read_update_check(vault: Path) -> Meta:
    """Read what this machine's last successful check for a new version found.

    Args:
        vault: The vault root.

    Returns:
        The latest version found, empty when none is recorded.
    """
    check_file = machine_file_path(vault, UPDATE_CHECK_FILE_NAME)
    if check_file is None:
        return {}
    return read_json_file(check_file)


def record_update_check(vault: Path, latest_version: str) -> None:
    """Record the newest version a check found, on this machine only.

    Args:
        vault: The vault root.
        latest_version: The newest version known.
    """
    check_file = machine_file_path(vault, UPDATE_CHECK_FILE_NAME)
    if check_file is None:
        return
    check_values = {"latest_version": latest_version}
    check_file.write_text(json.dumps(check_values) + "\n", encoding="utf-8")


def latest_release_by_deadline(deadline_seconds: float) -> Optional[Release]:
    """Look up the newest published version of Hippo, giving up at a hard deadline.

    The socket timeout alone does not cover the DNS lookup or a slow
    trickle of data, so the lookup runs in a worker thread that is
    abandoned when the deadline passes. The thread is a daemon, so it
    never keeps the process alive.

    Args:
        deadline_seconds: The longest to wait for the lookup.

    Returns:
        The release, or None when the lookup failed or missed the deadline.
    """
    found_releases: List[Release] = []

    def look_up() -> None:
        """Run the lookup, keeping the release it finds."""
        try:
            found_release = latest_release(timeout_seconds=deadline_seconds)
        except HippoError:
            return
        found_releases.append(found_release)

    worker = threading.Thread(target=look_up, daemon=True)
    worker.start()
    worker.join(deadline_seconds)
    if not found_releases:
        return None
    return found_releases[0]


def update_notice(vault: Path) -> str:
    """Write the notice that a new version is out, looking for one at every session start.

    The lookup runs while the session starts, so the session that finds a
    new version is the one that mentions it. It waits at most
    UPDATE_CHECK_TIMEOUT_SECONDS, however the network fails. When it fails,
    such as offline, the version the last successful lookup found is used.

    Args:
        vault: The vault root.

    Returns:
        The notice, or an empty string when there is nothing to say or the
        user turned the check off.
    """
    if not is_template_vault(vault):
        return ""
    try:
        is_check_on = is_update_check_on(vault)
    except HippoError as error:
        # The file is only ever edited to turn the check off, so say what is wrong and stay off the network.
        return f"Hippo did not look for a new version: {error}."
    if not is_check_on:
        return ""
    last_check = read_update_check(vault)
    latest_version = meta_text(last_check, "latest_version")
    release = latest_release_by_deadline(UPDATE_CHECK_TIMEOUT_SECONDS)
    if release is not None:
        latest_version = release.version
        # Recorded only after a successful lookup, so a failed one keeps the version found last time.
        try:
            record_update_check(vault, latest_version)
        except OSError:
            pass
    if not is_newer_version(latest_version, installed_version(vault)):
        return ""
    return f"Hippo {latest_version} is available; run /hippo-update."


# ---------------------------------------------------------------------------
# Ingest helpers
# ---------------------------------------------------------------------------


TRANSCRIPT_TRIGGER_PATTERN = re.compile(
    r"^\s*no[,.! ]"
    r"|\bi (?:already )?told you\b"
    r"|\bagain\b"
    r"|\b(?:like|as) i said\b"
    r"|\bfrom now on\b"
    r"|\bi (?:always|never|prefer)\b"
    r"|\b(?:always|never) use\b"
    r"|\bstop (?:doing|using)\b"
    r"|\bremember (?:that|this)\b",
    re.IGNORECASE,
)
TRANSCRIPT_TRIGGER_WINDOW_CHARACTERS = 1500
TRANSCRIPT_LINE_CHARACTERS = 400
TRANSCRIPT_CANDIDATE_LIMIT = 200
SESSION_LABEL_CHARACTERS = 8
# Kept inside the vault's .git folder: local to this clone, so to this machine, and never synced.
TRANSCRIPT_MARK_FILE_NAME = "hippo-transcript-scan.json"


@dataclass
class TranscriptCandidate:
    """One line I typed that reads like a correction or a lasting preference."""

    said_at: datetime.datetime
    said_on: str
    project_name: str
    session_label: str
    shown_text: str


@dataclass
class TranscriptScanResult:
    """What a scan of this machine's session transcripts found."""

    candidates: List[TranscriptCandidate]
    withheld_count: int


@dataclass
class EntryVerdict:
    """What one transcript entry contributes to a scan."""

    candidate: Optional[TranscriptCandidate]
    # A matching line that looks like it holds a secret, which is counted, never shown.
    is_withheld: bool


@dataclass
class TranscriptWindow:
    """The span of time a transcript scan covers."""

    starts_at: datetime.datetime
    ends_at: datetime.datetime
    # False for a --days scan, which ignores the mark and so must not move it.
    is_recordable: bool


def count_phrase(count: int, singular: str, plural: str) -> str:
    """Write a count with the noun form that agrees with it.

    Args:
        count: The number of things.
        singular: The noun for one thing.
        plural: The noun for any other number.

    Returns:
        The count and noun, such as "1 line" or "3 lines".
    """
    if count == 1:
        return f"{count} {singular}"
    return f"{count} {plural}"


def last_ingest_commit_field(vault: Path, field_format: str) -> str:
    """Read one field of the newest consolidation commit in the vault.

    Args:
        vault: The vault root.
        field_format: A `git log --format` placeholder, such as `%cs` or `%H`.

    Returns:
        The field, or an empty string when the vault has never been consolidated.
    """
    # --basic-regexp keeps the parentheses literal whatever grep.patternType the user set.
    return git_output(vault, ["log", "-1", f"--format={field_format}", "--basic-regexp", "--grep=^chore(ingest):"])


def last_ingest_date(vault: Path) -> str:
    """Find the date of the newest consolidation commit in the vault.

    Args:
        vault: The vault root.

    Returns:
        The commit date as YYYY-MM-DD, or an empty string when the vault
        has never been consolidated.
    """
    return last_ingest_commit_field(vault, "%cs")


def command_auto_memory(vault: Path, arguments: argparse.Namespace) -> int:
    """List the memory files every supported harness keeps on this machine, for harvesting.

    The files are only listed. Reading them and deciding what is durable is
    left to the agent running the ingest, and nothing here edits them.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.
    """
    for harness in all_harnesses():
        list_memory_files(harness)
    return 0


def list_memory_files(harness: Harness) -> None:
    """Print one harness's memory files, each with the day it last changed, then a count.

    Args:
        harness: The harness whose memory files to list.
    """
    listed_count = 0
    for memory_path in harness.memory_files():
        try:
            modified_at = memory_path.stat().st_mtime
        except OSError:
            continue
        if not memory_path.is_file():
            continue
        modified_on = datetime.date.fromtimestamp(modified_at)
        print(f"{modified_on.isoformat()}  {memory_path.as_posix()}")
        listed_count += 1
    files_phrase = count_phrase(listed_count, "auto memory file", "auto memory files")
    print(f"{files_phrase} under {harness.memory_folder().as_posix()}")


def parse_timestamp(timestamp_text: str) -> Optional[datetime.datetime]:
    """Read an ISO 8601 timestamp, treating one without a time zone as UTC.

    Args:
        timestamp_text: The timestamp, such as `2026-12-07T10:00:00.000Z`.

    Returns:
        The moment it names, or None when the text is not a timestamp.
    """
    normalized_text = timestamp_text.strip()
    if normalized_text.endswith("Z"):
        normalized_text = normalized_text[:-1] + "+00:00"
    try:
        moment = datetime.datetime.fromisoformat(normalized_text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment


def machine_file_path(vault: Path, file_name: str) -> Optional[Path]:
    """Locate a file kept on this machine only, inside the vault's git folder, which is never synced.

    Args:
        vault: The vault root.
        file_name: The file's name.

    Returns:
        The file's path, or None when the vault folder is not itself a git
        repository.
    """
    folder = git_folder(vault)
    if folder is None:
        return None
    return folder / file_name


def read_transcript_mark(vault: Path) -> Optional[datetime.datetime]:
    """Read the moment up to which this machine's transcripts were last scanned.

    Args:
        vault: The vault root.

    Returns:
        The recorded moment, or None when no scan was recorded.
    """
    mark_path = machine_file_path(vault, TRANSCRIPT_MARK_FILE_NAME)
    if mark_path is None:
        return None
    mark_values = read_json_file(mark_path)
    scanned_through = mark_values.get("scanned_through")
    if not isinstance(scanned_through, str):
        return None
    return parse_timestamp(scanned_through)


def record_transcript_mark(vault: Path, mark_text: str) -> int:
    """Record that this machine's transcripts were scanned up to a moment.

    Args:
        vault: The vault root.
        mark_text: The timestamp the scan printed.

    Returns:
        The exit code.

    Raises:
        HippoError: When the text is not a timestamp.
    """
    scanned_through = parse_timestamp(mark_text)
    if scanned_through is None:
        raise HippoError(f"--mark-scanned needs an ISO 8601 timestamp, such as the one the scan printed; got {mark_text!r}")
    if scanned_through > current_time():
        raise HippoError(f"--mark-scanned {mark_text} is in the future, so it would skip lines not yet typed")
    mark_path = machine_file_path(vault, TRANSCRIPT_MARK_FILE_NAME)
    if mark_path is None:
        raise HippoError(f"{vault} is not a git repository, so there is nowhere to keep the scan mark")
    mark_values = {"scanned_through": scanned_through.isoformat()}
    mark_path.write_text(json.dumps(mark_values) + "\n", encoding="utf-8")
    print(f"Recorded: transcripts on this machine are scanned through {scanned_through.isoformat()}.")
    return 0


def folder_names(folder_location: str) -> List[str]:
    """Split a path written for any operating system into its folder names.

    Args:
        folder_location: A path using forward or backward slashes.

    Returns:
        The non-empty parts of the path, in order.
    """
    path_parts = re.split(r"[\\/]", folder_location)
    names: List[str] = []
    for path_part in path_parts:
        if path_part:
            names.append(path_part)
    return names


def is_excluded_directory(working_directory: str, excluded_names: List[str]) -> bool:
    """Decide whether a working directory lies inside a project that must never be scanned.

    A project matches anywhere in the path, so its subfolders and worktrees
    are covered too.

    Args:
        working_directory: The `cwd` a transcript entry records.
        excluded_names: Casefolded project folder names that are never scanned.

    Returns:
        True when any folder in the path is an excluded project.
    """
    for folder_name in folder_names(working_directory):
        if folder_name.casefold() in excluded_names:
            return True
    return False


def shorten_to_one_line(message_text: str) -> str:
    """Collapse a message onto one line and cut it to the display length.

    Args:
        message_text: The text I typed.

    Returns:
        The text on one line, ending in an ellipsis when it was cut.
    """
    words = message_text.split()
    single_line = " ".join(words)
    if len(single_line) <= TRANSCRIPT_LINE_CHARACTERS:
        return single_line
    cut_line = single_line[:TRANSCRIPT_LINE_CHARACTERS]
    return cut_line.rstrip() + " ..."


def session_label(transcript_entry: TranscriptEntry, transcript_path: Path) -> str:
    """Name a session briefly, so a candidate line can be traced back to it.

    Args:
        transcript_entry: One entry of the session's transcript.
        transcript_path: The session's transcript file.

    Returns:
        The start of the session ID, or of the file's name when the entry records none.
    """
    session_id = transcript_entry.session_id
    if session_id == "":
        session_id = transcript_path.stem
    return session_id[:SESSION_LABEL_CHARACTERS]


def project_name_of(transcript_entry: TranscriptEntry, transcript_path: Path) -> str:
    """Name the project a transcript entry was typed in.

    Args:
        transcript_entry: One entry of a session transcript.
        transcript_path: The session's transcript file.

    Returns:
        The last folder of the entry's working directory, or the name of
        the folder holding the transcript when the entry records none.
    """
    project_names = folder_names(transcript_entry.working_directory)
    if project_names:
        return project_names[-1]
    return transcript_path.parent.name


def judge_entry(transcript_entry: TranscriptEntry, transcript_path: Path, window: TranscriptWindow) -> EntryVerdict:
    """Decide whether one transcript entry is a candidate line.

    Args:
        transcript_entry: One entry of a session transcript.
        transcript_path: The session's transcript file.
        window: The span of time the scan covers.

    Returns:
        A verdict holding the candidate when the entry is a line I typed
        inside the window that reads like a correction, or marking it
        withheld when such a line looks like it holds a secret.
    """
    no_candidate = EntryVerdict(candidate=None, is_withheld=False)
    message_text = transcript_entry.typed_text
    if message_text == "":
        return no_candidate
    said_at = parse_timestamp(transcript_entry.timestamp_text)
    # A line that cannot be placed in time would come back in every scan.
    if said_at is None:
        return no_candidate
    is_inside_window = window.starts_at < said_at <= window.ends_at
    if not is_inside_window:
        return no_candidate
    trigger_window = message_text[:TRANSCRIPT_TRIGGER_WINDOW_CHARACTERS]
    if TRANSCRIPT_TRIGGER_PATTERN.search(trigger_window) is None:
        return no_candidate
    if find_secrets(message_text):
        return EntryVerdict(candidate=None, is_withheld=True)
    local_moment = said_at.astimezone()
    candidate = TranscriptCandidate(
        said_at=said_at,
        said_on=local_moment.date().isoformat(),
        project_name=project_name_of(transcript_entry, transcript_path),
        session_label=session_label(transcript_entry, transcript_path),
        shown_text=shorten_to_one_line(message_text),
    )
    return EntryVerdict(candidate=candidate, is_withheld=False)


def scan_transcript(
    harness: Harness,
    transcript_path: Path,
    window: TranscriptWindow,
    excluded_names: List[str],
    scan_result: TranscriptScanResult,
) -> None:
    """Add the candidate lines of one session transcript to a scan result.

    A session that enters an excluded project at any point adds nothing,
    including lines read before it got there.

    Args:
        harness: The harness that wrote the transcript.
        transcript_path: The session's transcript file.
        window: The span of time the scan covers.
        excluded_names: Casefolded project folder names that are never scanned.
        scan_result: The result to add candidates and counts to.
    """
    if harness.is_excluded_transcript(transcript_path, excluded_names):
        return
    session_candidates: List[TranscriptCandidate] = []
    session_withheld_count = 0
    for transcript_entry in harness.read_transcript(transcript_path):
        if is_excluded_directory(transcript_entry.working_directory, excluded_names):
            return
        verdict = judge_entry(transcript_entry, transcript_path, window)
        if verdict.is_withheld:
            session_withheld_count += 1
        if verdict.candidate is not None:
            session_candidates.append(verdict.candidate)
    scan_result.withheld_count += session_withheld_count
    scan_result.candidates.extend(session_candidates)


def transcript_window(vault: Path, settings: Meta, window_days: Optional[int]) -> TranscriptWindow:
    """Decide which span of time a transcript scan covers.

    Args:
        vault: The vault root.
        settings: The loaded vault settings.
        window_days: The --days value, if given.

    Returns:
        The window: from the recorded mark when there is one and --days is
        not given, otherwise from local midnight that many days back, up to
        now. Only a window that did not come from --days may be recorded.
    """
    ends_at = current_time()
    look_back_days = window_days
    if window_days is None:
        recorded_mark = read_transcript_mark(vault)
        if recorded_mark is not None:
            return TranscriptWindow(starts_at=recorded_mark, ends_at=ends_at, is_recordable=True)
        look_back_days = setting_number(settings, "transcript_scan_days")
    if look_back_days is None or look_back_days < 0:
        look_back_days = 0
    first_day = current_date() - datetime.timedelta(days=look_back_days)
    local_midnight = datetime.datetime.combine(first_day, datetime.time.min)
    starts_at = local_midnight.astimezone()
    return TranscriptWindow(starts_at=starts_at, ends_at=ends_at, is_recordable=window_days is None)


def candidate_moment(candidate: TranscriptCandidate) -> datetime.datetime:
    """Give the moment a candidate line was typed, for sorting.

    Args:
        candidate: The candidate line.

    Returns:
        When the line was typed.
    """
    return candidate.said_at


def print_scan_result(scan_result: TranscriptScanResult, window: TranscriptWindow) -> None:
    """Print the oldest candidate lines of a scan, up to the cap, and a summary.

    Past the cap, only the oldest lines are shown and the mark offered stops
    a second before the first line left out, so the rest wait for the next scan.

    Args:
        scan_result: What the scan found.
        window: The span of time the scan covered.
    """
    sorted_candidates = sorted(scan_result.candidates, key=candidate_moment)
    shown_candidates = sorted_candidates[:TRANSCRIPT_CANDIDATE_LIMIT]
    is_capped = len(sorted_candidates) > TRANSCRIPT_CANDIDATE_LIMIT
    shown_sessions: List[str] = []
    for candidate in shown_candidates:
        print(f"{candidate.said_on}  {candidate.project_name}  (session {candidate.session_label})")
        print(f"  > {candidate.shown_text}")
        if candidate.session_label not in shown_sessions:
            shown_sessions.append(candidate.session_label)
    lines_phrase = count_phrase(len(shown_candidates), "candidate line", "candidate lines")
    sessions_phrase = count_phrase(len(shown_sessions), "session", "sessions")
    local_start = window.starts_at.astimezone()
    print(f"{lines_phrase} from {sessions_phrase} since {local_start.isoformat(timespec='seconds')}.")
    if scan_result.withheld_count > 0:
        withheld_phrase = count_phrase(scan_result.withheld_count, "line", "lines")
        print(f"{withheld_phrase} withheld: they look like they hold a secret.")
    if not window.is_recordable:
        print("Not recordable: a --days scan ignores the mark, so it leaves the mark where it is.")
        return
    marked_through = window.ends_at
    if is_capped:
        unshown_count = len(sorted_candidates) - TRANSCRIPT_CANDIDATE_LIMIT
        if unshown_count == 1:
            print("1 newer candidate line is not shown; scan again after recording this one.")
        else:
            print(f"{unshown_count} newer candidate lines are not shown; scan again after recording this one.")
        # Stop a whole second before the first unshown line, since the mark is
        # printed to the second: a shown line may come up again, none is lost.
        first_unshown = sorted_candidates[TRANSCRIPT_CANDIDATE_LIMIT]
        unshown_second = first_unshown.said_at.replace(microsecond=0)
        marked_through = unshown_second - datetime.timedelta(seconds=1)
    mark_text = marked_through.isoformat(timespec="seconds")
    print(f"Once every line above is decided, record the scan with: hippo transcript-scan --mark-scanned {mark_text}")


def command_transcript_scan(vault: Path, arguments: argparse.Namespace) -> int:
    """Print lines I typed in recent sessions that read like corrections.

    This is the opt-in safety net behind /hippo-ingest: it finds corrections
    the live capture rule may have missed. It reads only this machine's
    transcripts, prints only my own matching lines, and writes nothing to
    the vault. With --mark-scanned it only records how far the scan got.

    Args:
        vault: The vault root.
        arguments: The parsed command-line arguments.

    Returns:
        The exit code.
    """
    if arguments.mark_scanned is not None:
        return record_transcript_mark(vault, arguments.mark_scanned)
    settings = load_settings(vault)
    window = transcript_window(vault, settings, arguments.days)
    excluded_names = excluded_project_names(vault)
    scan_result = TranscriptScanResult(candidates=[], withheld_count=0)
    for harness in all_harnesses():
        for transcript_path in harness.transcript_files():
            try:
                modified_at = transcript_path.stat().st_mtime
            except OSError:
                continue
            if modified_at < window.starts_at.timestamp():
                continue
            scan_transcript(harness, transcript_path, window, excluded_names, scan_result)
    print_scan_result(scan_result, window)
    return 0


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def add_write_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the flags every write subcommand shares.

    Args:
        parser: The subcommand parser to extend.
    """
    parser.add_argument("--model", help="exact model ID of the writing agent; the session's record wins when present")
    parser.add_argument("--tool", help="harness the node is written in (default: detected)")
    parser.add_argument("--body", help="node body, as an alternative to stdin")
    parser.add_argument("--body-file", help="file holding the node body")
    parser.add_argument("--quote", action="append", help="the user's own words, verbatim (repeatable)")
    parser.add_argument("--verified", action="append", help="a verification step that was run (repeatable)")
    parser.add_argument("--evidence", action="append", help="other supporting evidence (repeatable)")
    parser.add_argument("--source", action="append", help="class|url-or-path|access-date (repeatable)")
    parser.add_argument("--tag", action="append", help="tag (repeatable)")


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser with every subcommand.

    Returns:
        The configured parser.
    """
    parser = argparse.ArgumentParser(prog="hippo", description="A git-synced markdown brain.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    capture_parser = subparsers.add_parser("capture", help="write one capture into the inbox")
    capture_parser.add_argument("--type", required=True, choices=CAPTURE_TYPES)
    capture_parser.add_argument("--title", required=True)
    capture_parser.add_argument("--project", help="slug of the project hub this applies to")
    capture_parser.add_argument("--scope", help="global (the default), a language, or project")
    capture_parser.add_argument("--corrects", help="slug of the existing node this corrects")
    capture_parser.add_argument(
        "--same-as", metavar="INBOX_PATH", help="pending capture on the same subject, to update instead"
    )
    repeat_kind = capture_parser.add_mutually_exclusive_group()
    repeat_kind.add_argument(
        "--reverses", action="store_true", help="my answer changed: replace it and its evidence"
    )
    repeat_kind.add_argument(
        "--restates", action="store_true", help="the same answer in other words: update it, count the repeat"
    )
    capture_parser.add_argument("--basis", required=True, choices=BASIS_VALUES)
    capture_parser.add_argument("--confidence", required=True, type=int)
    capture_parser.add_argument("--reason", required=True, help="one line naming the evidence")
    add_write_arguments(capture_parser)

    pending_parser = subparsers.add_parser(
        "pending", help="list the captures, then the research, waiting in the inbox"
    )
    pending_parser.add_argument("terms", nargs="*")

    search_parser = subparsers.add_parser("search", help="ranked search over the vault")
    search_parser.add_argument("terms", nargs="+")
    search_parser.add_argument("--limit", type=int)

    neighbors_parser = subparsers.add_parser("neighbors", help="outgoing links and backlinks")
    neighbors_parser.add_argument("node")
    neighbors_parser.add_argument("--depth", type=int, choices=[1, 2], default=1)

    tree_parser = subparsers.add_parser("tree", help="the hub tree, and nodes under no hub")
    tree_parser.add_argument("hub", nargs="?", default="", help="print only this hub's branch")

    subparsers.add_parser("lint", help="check links, frontmatter, sizes and secrets")

    confidence_parser = subparsers.add_parser("confidence", help="validate confidence scores")
    confidence_parser.add_argument("node", nargs="?")
    confidence_parser.add_argument("--all", action="store_true")

    subparsers.add_parser("status", help="inbox, sync and consolidation state")
    harness_names: List[str] = []
    for harness in all_harnesses():
        harness_names.append(harness.name)
    context_parser = subparsers.add_parser("context", help="print the session-start block (used by the hook)")
    precompact_parser = subparsers.add_parser("precompact", help="print instructions for the compaction summary (used by the hook)")
    for hook_parser in (context_parser, precompact_parser):
        # Hooks written before --harness existed were all Claude Code's.
        hook_parser.add_argument("--harness", choices=harness_names, default="claude", help="the harness whose hook runs this")
    subparsers.add_parser("sync", help="pull with a rebase, then push")
    update_parser = subparsers.add_parser("update", help="install the newest version of Hippo in this vault, replacing any edited file it changes except .gitignore, which it merges")
    update_parser.add_argument("--check", action="store_true", help="show the newest version's notes without installing it")
    subparsers.add_parser("auto-memory", help="list the memory files each harness keeps on this machine")
    transcript_scan_parser = subparsers.add_parser(
        "transcript-scan", help="print lines I typed in recent sessions that read like corrections"
    )
    transcript_scan_parser.add_argument("--days", type=int, help="look back this many days instead of to the last mark")
    transcript_scan_parser.add_argument(
        "--mark-scanned", metavar="TIMESTAMP", help="record that lines up to this moment are decided, and scan nothing"
    )

    research_new_parser = subparsers.add_parser("research-new", help="save a research report under its topic")
    research_new_parser.add_argument("--topic", required=True)
    research_new_parser.add_argument("--question", required=True)
    add_report_arguments(research_new_parser)

    subparsers.add_parser("research-migrate", help="merge topics from the old two-file layout into one node each")

    research_read_parser = subparsers.add_parser("research-read", help="print a topic, flagging it when due")
    research_read_parser.add_argument("topic")

    research_verify_parser = subparsers.add_parser("research-verify", help="record a re-verification outcome")
    research_verify_parser.add_argument("topic")
    research_verify_parser.add_argument("--outcome", required=True, choices=["unchanged", "changed", "failed"])
    research_verify_parser.add_argument("--note", help="what was checked, or why it could not be")
    research_verify_parser.add_argument("--change", help="one line saying what changed (changed outcome)")
    add_report_arguments(research_verify_parser)
    return parser


def add_report_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the flags that describe a research report.

    Args:
        parser: The subcommand parser to extend.
    """
    parser.add_argument("--answer", help="the short answer, shown at the top of the topic")
    parser.add_argument("--method", help="one line: what was searched and how deep")
    parser.add_argument("--confidence", type=int)
    parser.add_argument("--reason", help="one line naming the evidence")
    parser.add_argument(
        "--primary-floor",
        action="store_true",
        help="the primary official source was fetched and read in this run, about its own subject, current version",
    )
    parser.add_argument("--subagent-model", action="append", help="model of a subagent that helped (repeatable)")
    parser.add_argument("--related", action="append", help="slug: why it is related (repeatable)")
    parser.add_argument("--reverify-days", type=int, help="re-verification window for this topic")
    add_write_arguments(parser)


COMMANDS = {
    "capture": command_capture,
    "search": command_search,
    "pending": command_pending,
    "neighbors": command_neighbors,
    "tree": command_tree,
    "lint": command_lint,
    "confidence": command_confidence,
    "status": command_status,
    "context": command_context,
    "precompact": command_precompact,
    "sync": command_sync,
    "update": command_update,
    "auto-memory": command_auto_memory,
    "transcript-scan": command_transcript_scan,
    "research-new": command_research_new,
    "research-read": command_research_read,
    "research-migrate": command_research_migrate,
    "research-verify": command_research_verify,
}


WRITING_COMMANDS = ["capture", "research-new", "research-verify", "research-migrate"]


def require_vault_repository(vault: Path) -> None:
    """Refuse to write when the vault folder is not a git repository.

    Without this, a mistyped HIPPO_HOME would be created and filled with
    nodes that are never committed or synced.

    Args:
        vault: The vault root.

    Raises:
        HippoError: When the vault folder is missing or is not a git repository.
    """
    if (vault / ".git").exists():
        return
    raise HippoError(
        f"{vault} is not a git repository, so nothing was written. "
        "Run the CLI from a clone of the vault, and correct or unset HIPPO_HOME if it is set."
    )


def main(argument_list: Optional[Sequence[str]] = None) -> int:
    """Run the CLI.

    Args:
        argument_list: The arguments after the program name; defaults to sys.argv.

    Returns:
        The process exit code.
    """
    parser = build_parser()
    try:
        arguments = parser.parse_args(argument_list)
    except SystemExit as exit_request:
        if isinstance(exit_request.code, int):
            return exit_request.code
        return 2
    vault = vault_home()
    command = COMMANDS[arguments.command]
    try:
        if arguments.command in WRITING_COMMANDS:
            require_vault_repository(vault)
        return command(vault, arguments)
    except HippoError as error:
        print(f"hippo: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")
    sys.exit(main())
