"""Bootstrap's installer for Claude Code: CLAUDE.md, settings.json and the skills folder."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Container, Dict, List, Literal, Optional, Sequence

from harnesses.claude import ClaudeHarness, claude_config_folder
from harnesses.install_support import (
    COMMAND_NAME,
    GENERATED_MARKER,
    CheckLine,
    Installer,
    JsonObject,
    has_entries,
    home_relative_path,
    hook_command,
    is_link,
    link_skills,
    link_target,
    remove_link,
    skill_sources,
    unlink_skills,
    write_if_changed,
    write_text_with_lf,
)

HookMap = Dict[str, List[JsonObject]]

# The markers around the block bootstrap writes into CLAUDE.md.
BLOCK_BEGIN = "<!-- hippo:begin, managed by the vault's bootstrap.py -->"
BLOCK_END = "<!-- hippo:end -->"
# The record of what bootstrap added to Claude Code's config folder.
STATE_FILE_NAME = "hippo-bootstrap.json"
# The per-harness script older versions wrote to run the CLI, removed now that every hook runs `hippo`.
LAUNCHER_NAME = "hippo-run"
# The vault folder older versions kept skills in, when Hippo supported only Claude Code.
OLD_SKILLS_FOLDER = ("claude", "skills")
# The name Claude Code's hooks pass to the CLI as --harness: the adapter's own.
HARNESS_NAME = ClaudeHarness.name
# The vault's core nodes, relative to the vault; matches CORE_FOLDER in bin/hippo.py.
CORE_FOLDER = "hippo/core"

# A `## Hippo` section I wrote by hand before bootstrap managed one.
HAND_WRITTEN_SECTION = re.compile(
    r"## Hippo\n\nHippo is my knowledge vault\. Follow its core rules in every session:\n\n@[^\n]*/core/index\.md\n"
)


HOOK_SUBCOMMANDS = {"SessionStart": "context", "PreCompact": "precompact"}


CREATABLE_ENTRIES = ("CLAUDE.md", "settings.json", "skills")


def rule_path(path: Path, home: Path) -> str:
    """Write a path the way a Claude Code Read permission rule names it.

    Args:
        path: The file or folder.
        home: The home directory.

    Returns:
        `~/...` under home; otherwise `//` followed by the absolute path, with a
        Windows drive written as a lower-case letter (`//c/Users/...`).
    """
    try:
        relative_part = path.relative_to(home)
    except ValueError:
        absolute_text = path.as_posix()
        if path.drive:
            drive_letter = path.drive[0].lower()
            remainder = absolute_text[len(path.drive):]
            return f"//{drive_letter}{remainder}"
        return "/" + absolute_text
    return "~/" + relative_part.as_posix()


def launcher_path(config_folder: Path) -> Path:
    """Locate the launcher an older version wrote.

    Args:
        config_folder: The Claude Code config folder.

    Returns:
        The path of the hippo-run script.
    """
    return config_folder / LAUNCHER_NAME


def remove_old_launcher(config_folder: Path, report: List[str]) -> None:
    """Delete the launcher an older version wrote, which the `hippo` command replaces.

    A file of that name that bootstrap did not write is left alone.

    Args:
        config_folder: The Claude Code config folder.
        report: Lines describing what was done.
    """
    launcher = launcher_path(config_folder)
    if not launcher.is_file():
        return
    launcher_text = launcher.read_text(encoding="utf-8", errors="replace")
    if GENERATED_MARKER not in launcher_text:
        return
    launcher.unlink()
    report.append(f"removed {LAUNCHER_NAME}: the hooks now run the `hippo` command")


def block_pattern() -> re.Pattern[str]:
    """Match the managed block with the blank line written before it.

    Returns:
        The compiled pattern.
    """
    return re.compile(r"\n?" + re.escape(BLOCK_BEGIN) + r".*?" + re.escape(BLOCK_END) + r"\n?", re.DOTALL)


def managed_block(vault: Path, home: Path) -> str:
    """Write the CLAUDE.md block that imports the core rules.

    The core index imports the coding standards itself, so they load in
    every harness that loads the core rules and need no import here.

    Args:
        vault: The vault root.
        home: The home directory.

    Returns:
        The block, from its begin marker to its end marker and a final newline.
    """
    core_import = home_relative_path(vault / CORE_FOLDER / "index.md", home)
    block_lines = [
        BLOCK_BEGIN,
        "## Hippo",
        "",
        "Hippo is my knowledge vault. Follow its core rules in every session:",
        "",
        f"@{core_import}",
    ]
    block_lines.append(BLOCK_END)
    return "\n".join(block_lines) + "\n"


def clear_links_blocking_skills(vault: Path, skills_folder: Path) -> None:
    """Make way for links to the vault's skills where a link into an old skills folder has their name.

    The old folder can be this vault's, or belong to a vault that has since moved.

    Args:
        vault: The vault root.
        skills_folder: The config folder's skills folder.
    """
    for source in skill_sources(vault):
        link = skills_folder / source.name
        if not is_link(link) or link_target(link) == link_target(source):
            continue
        target_folder = link_target(link).parent
        if target_folder.parts[-2:] == OLD_SKILLS_FOLDER:
            remove_link(link)


def remove_links_into_old_skills(vault: Path, skills_folder: Path, report: List[str]) -> None:
    """Remove the links left into this vault's old skills folder.

    Args:
        vault: The vault root.
        skills_folder: The config folder's skills folder.
        report: Lines describing what was done.
    """
    if not skills_folder.is_dir():
        return
    old_vault_skills = link_target(vault.joinpath(*OLD_SKILLS_FOLDER))
    for entry in sorted(skills_folder.iterdir()):
        if is_link(entry) and link_target(entry).parent == old_vault_skills:
            remove_link(entry)
            report.append(f"removed skill symlink {entry.name}")


def install_claude_md(vault: Path, config_folder: Path, home: Path, report: List[str]) -> Optional[str]:
    """Add or refresh the block importing the core rules in CLAUDE.md.

    A section written by hand before this script existed, in the same words,
    is taken over rather than imported a second time.

    Args:
        vault: The vault root.
        config_folder: The Claude Code config folder.
        home: The home directory.
        report: Lines describing what was done.

    Returns:
        The hand-written section this run took over, for uninstall to put
        back; None when nothing was taken over.
    """
    claude_md = config_folder / "CLAUDE.md"
    taken_over_section: Optional[str] = None
    old_text = ""
    if claude_md.exists():
        old_text = claude_md.read_text(encoding="utf-8")
    block = managed_block(vault, home)
    existing_block = block_pattern().search(old_text)
    hand_written_section = HAND_WRITTEN_SECTION.search(old_text)
    if existing_block is not None:
        before_block = old_text[: existing_block.start()]
        after_block = old_text[existing_block.end():]
        if before_block == "":
            new_text = block + after_block
        else:
            new_text = before_block + "\n" + block + after_block
    elif hand_written_section is not None:
        taken_over_section = hand_written_section.group(0)
        before_section = old_text[: hand_written_section.start()]
        after_section = old_text[hand_written_section.end():]
        new_text = before_section + block + after_section
    elif old_text == "":
        new_text = block
    else:
        separator = "\n" if old_text.endswith("\n") else "\n\n"
        new_text = old_text + separator + block
    write_if_changed(claude_md, new_text, report)
    return taken_over_section


def uninstall_claude_md(
    config_folder: Path, was_created: bool, taken_over_section: Optional[str], report: List[str]
) -> None:
    """Remove the managed block from CLAUDE.md, leaving the rest as it was.

    A hand-written section install took over is put back in the block's
    place. A CLAUDE.md that install created, and that holds nothing else, is deleted.

    Args:
        config_folder: The Claude Code config folder.
        was_created: Whether install created the file.
        taken_over_section: The hand-written section install replaced, if any.
        report: Lines describing what was done.
    """
    claude_md = config_folder / "CLAUDE.md"
    if not claude_md.exists():
        return
    old_text = claude_md.read_text(encoding="utf-8")
    existing_block = block_pattern().search(old_text)
    if existing_block is not None and taken_over_section is not None:
        block_text = existing_block.group(0)
        leading_newline = "\n" if block_text.startswith("\n") else ""
        restored_section = leading_newline + taken_over_section
        new_text = old_text[: existing_block.start()] + restored_section + old_text[existing_block.end():]
    else:
        new_text = block_pattern().sub("", old_text, count=1)
    if was_created and new_text.strip() == "":
        claude_md.unlink()
        report.append("removed CLAUDE.md, which bootstrap created")
        return
    write_if_changed(claude_md, new_text, report)


def fill_placeholders(value: object, replacements: Dict[str, str]) -> object:
    """Replace `{name}` placeholders in every string of a JSON value.

    Args:
        value: The JSON value, from the settings fragment.
        replacements: Each placeholder name and its text.

    Returns:
        A copy of the value with every placeholder filled.
    """
    if isinstance(value, str):
        filled_text = value
        for placeholder_name, replacement_text in replacements.items():
            filled_text = filled_text.replace("{" + placeholder_name + "}", replacement_text)
        return filled_text
    if isinstance(value, list):
        filled_items: List[object] = []
        for item in value:
            filled_items.append(fill_placeholders(item, replacements))
        return filled_items
    if isinstance(value, dict):
        filled_object: JsonObject = {}
        for key, item in value.items():
            filled_object[str(key)] = fill_placeholders(item, replacements)
        return filled_object
    return value


def load_fragment(vault: Path, config_folder: Path, home: Path) -> JsonObject:
    """Read harnesses/claude/settings.fragment.json and fill in its paths.

    Args:
        vault: The vault root.
        config_folder: The Claude Code config folder.
        home: The home directory.

    Returns:
        The hooks and permissions to merge.

    Raises:
        ValueError: When the fragment is not a JSON object.
    """
    fragment_file = vault / "harnesses" / "claude" / "settings.fragment.json"
    fragment_text = fragment_file.read_text(encoding="utf-8")
    fragment_template: object = json.loads(fragment_text)
    replacements = {
        "hook_command": hook_command(),
        "vault": rule_path(vault, home),
        "config": rule_path(config_folder, home),
    }
    fragment = fill_placeholders(fragment_template, replacements)
    if not isinstance(fragment, dict):
        raise ValueError("harnesses/claude/settings.fragment.json is not a JSON object")
    return fragment


def as_object(value: object) -> Optional[JsonObject]:
    """Narrow a JSON value to an object.

    Args:
        value: Any JSON value.

    Returns:
        The value when it is an object, otherwise None.
    """
    if isinstance(value, dict):
        return value
    return None


def as_list(value: object) -> List[object]:
    """Narrow a JSON value to a list.

    Args:
        value: Any JSON value.

    Returns:
        The value when it is a list, otherwise an empty list.
    """
    if isinstance(value, list):
        return value
    return []


def names_machine_program(command_text: str) -> bool:
    """Tell whether a command or rule names a program bootstrap writes on each machine.

    That is the `hippo` command in ~/.local/bin, or the launcher older
    versions wrote in a config folder. Neither exists once uninstall is done.

    Args:
        command_text: The hook command or permission rule, with forward slashes.

    Returns:
        True when it names either, by path.
    """
    names_command = f"/.local/bin/{COMMAND_NAME}" in command_text
    names_launcher = f"/{LAUNCHER_NAME}" in command_text
    return names_command or names_launcher


def names_hippo_program(command_text: str) -> bool:
    """Tell whether a command or rule names the Hippo CLI, the `hippo` command or an old launcher, from any vault.

    Args:
        command_text: The hook command or permission rule.

    Returns:
        True when it names bin/hippo.py or a machine program, with either kind of slash.
    """
    normalized_text = command_text.replace("\\", "/")
    return "bin/hippo.py" in normalized_text or names_machine_program(normalized_text)


def is_machine_hook(event_name: str, hook: object) -> bool:
    """Tell whether a hook is Hippo's own for its event and runs a machine program.

    Args:
        event_name: The hook event, such as SessionStart.
        hook: One hook entry from settings.json.

    Returns:
        True for a hook that stops working once uninstall removes the program it runs.
    """
    hook_object = as_object(hook) or {}
    command_text = str(hook_object.get("command", ""))
    normalized_text = command_text.replace("\\", "/")
    return is_hippo_hook(event_name, hook) and names_machine_program(normalized_text)


def groups_without_machine_hooks(event_name: str, groups: List[JsonObject]) -> List[JsonObject]:
    """Leave out the hooks that run a machine program, and any group that holds nothing else.

    Args:
        event_name: The hook event, such as SessionStart.
        groups: The event's hook groups.

    Returns:
        The groups that still work once the machine programs are gone.
    """
    kept_groups: List[JsonObject] = []
    for group in groups:
        kept_hooks: List[object] = []
        for hook in as_list(group.get("hooks")):
            if not is_machine_hook(event_name, hook):
                kept_hooks.append(hook)
        if kept_hooks:
            kept_group = dict(group)
            kept_group["hooks"] = kept_hooks
            kept_groups.append(kept_group)
    return kept_groups


def is_machine_rule(rule: object) -> bool:
    """Tell whether a permission rule covers running a machine program by its path.

    Args:
        rule: One permission rule from settings.json.

    Returns:
        True for a Bash rule naming the `hippo` command or an older version's hippo-run launcher by its path.
    """
    if not isinstance(rule, str) or not rule.startswith("Bash("):
        return False
    normalized_rule = rule.replace("\\", "/")
    return names_machine_program(normalized_rule)


def is_hippo_hook(event_name: str, hook: object) -> bool:
    """Tell whether a hook is Hippo's own for its event, from any vault or interpreter.

    Args:
        event_name: The hook event, such as SessionStart.
        hook: One hook entry from settings.json.

    Returns:
        True when the event is one Hippo hooks and the hook runs the CLI's
        subcommand for it, whatever flags follow; a hook of mine that runs the
        CLI otherwise is not Hippo's.
    """
    subcommand = HOOK_SUBCOMMANDS.get(event_name)
    hook_object = as_object(hook)
    if subcommand is None or hook_object is None:
        return False
    command_text = str(hook_object.get("command", ""))
    command_parts = command_text.split()
    for argument in as_list(hook_object.get("args")):
        command_parts.append(str(argument))
    # The subcommand follows the program: the CLI, the `hippo` command or an old launcher.
    for part_index, command_part in enumerate(command_parts[:-1]):
        if names_hippo_program(command_part):
            next_part = command_parts[part_index + 1]
            return next_part.strip("\"'") == subcommand
    return False


def is_stale_cli_rule(rule: str, current_rules: Sequence[str]) -> bool:
    """Tell whether an allow rule runs the CLI with another interpreter or path than this run's.

    Args:
        rule: One allow rule from settings.json.
        current_rules: The rules this run writes.

    Returns:
        True for a Bash rule naming the CLI, the command or an old launcher by path that this run does not write.
    """
    if rule in current_rules:
        return False
    return rule.startswith("Bash(") and names_hippo_program(rule)


def fragment_rule_texts(fragment: JsonObject, list_name: Literal["allow", "ask"]) -> List[str]:
    """List the permission rules of one kind that a fragment writes.

    Args:
        fragment: The filled-in settings fragment.
        list_name: The kind of rule, `allow` or `ask`.

    Returns:
        The rules as text.
    """
    fragment_permissions = as_object(fragment.get("permissions")) or {}
    rule_texts: List[str] = []
    for rule in as_list(fragment_permissions.get(list_name)):
        rule_texts.append(str(rule))
    return rule_texts


def fragment_hooks(fragment: JsonObject) -> HookMap:
    """List the hooks a fragment writes, by event.

    Args:
        fragment: The filled-in settings fragment.

    Returns:
        Each event's hooks.
    """
    hooks_by_event: HookMap = {}
    fragment_events = as_object(fragment.get("hooks")) or {}
    for event_name, groups in fragment_events.items():
        event_hooks: List[JsonObject] = []
        for group in as_list(groups):
            group_object = as_object(group) or {}
            for hook in as_list(group_object.get("hooks")):
                hook_object = as_object(hook)
                if hook_object is not None:
                    event_hooks.append(hook_object)
        hooks_by_event[event_name] = event_hooks
    return hooks_by_event


class BootstrapRecord:
    """What bootstrap added, created, replaced or took over on this machine, so it can undo exactly that."""

    def __init__(self) -> None:
        """Start an empty record."""
        self.owned_rules: List[str] = []
        self.owned_ask_rules: List[str] = []
        self.replaced_rules: List[str] = []
        self.owned_hooks: HookMap = {}
        self.replaced_groups: HookMap = {}
        self.created_keys: List[str] = []
        self.created_files: List[str] = []
        self.taken_over_section: Optional[str] = None
        # Read from records older versions wrote; bootstrap's machine record now holds it.
        self.added_path_folder: Optional[str] = None

    def to_json(self) -> JsonObject:
        """Write the record as a JSON object.

        Returns:
            The record, with the keys read_record understands.
        """
        record_object: JsonObject = {
            "allow_rules": self.owned_rules,
            "ask_rules": self.owned_ask_rules,
            "replaced_rules": self.replaced_rules,
            "owned_hooks": self.owned_hooks,
            "replaced_groups": self.replaced_groups,
            "created_files": self.created_files,
            "created_keys": self.created_keys,
        }
        if self.taken_over_section is not None:
            record_object["taken_over_section"] = self.taken_over_section
        return record_object


def json_texts(value: object) -> List[str]:
    """Read a JSON list of text.

    Args:
        value: A JSON value.

    Returns:
        Its items as text; empty when it is not a list.
    """
    texts: List[str] = []
    for item in as_list(value):
        texts.append(str(item))
    return texts


def json_hook_map(value: object) -> HookMap:
    """Read a JSON object mapping events to lists of hook objects.

    Args:
        value: A JSON value.

    Returns:
        Each event's hooks; empty when the value has another shape.
    """
    hooks_by_event: HookMap = {}
    events = as_object(value) or {}
    for event_name, hooks in events.items():
        event_hooks: List[JsonObject] = []
        for hook in as_list(hooks):
            hook_object = as_object(hook)
            if hook_object is not None:
                event_hooks.append(hook_object)
        hooks_by_event[event_name] = event_hooks
    return hooks_by_event


def read_record(config_folder: Path) -> BootstrapRecord:
    """Read what earlier runs recorded.

    Args:
        config_folder: The Claude Code config folder.

    Returns:
        The record; empty when there is none or it is unreadable.
    """
    record = BootstrapRecord()
    record_file = config_folder / STATE_FILE_NAME
    if not record_file.exists():
        return record
    record_text = record_file.read_text(encoding="utf-8")
    try:
        parsed_record: object = json.loads(record_text)
    except json.JSONDecodeError:
        return record
    record_object = as_object(parsed_record) or {}
    record.owned_rules = json_texts(record_object.get("allow_rules"))
    record.owned_ask_rules = json_texts(record_object.get("ask_rules"))
    record.replaced_rules = json_texts(record_object.get("replaced_rules"))
    record.owned_hooks = json_hook_map(record_object.get("owned_hooks"))
    record.replaced_groups = json_hook_map(record_object.get("replaced_groups"))
    record.created_files = json_texts(record_object.get("created_files"))
    record.created_keys = json_texts(record_object.get("created_keys"))
    section_text = record_object.get("taken_over_section")
    if isinstance(section_text, str):
        record.taken_over_section = section_text
    path_folder = record_object.get("added_path_folder")
    if isinstance(path_folder, str):
        record.added_path_folder = path_folder
    return record


def write_record(config_folder: Path, record: BootstrapRecord) -> None:
    """Save the record, without a backup, when it changed.

    Args:
        config_folder: The Claude Code config folder.
        record: What bootstrap owns.
    """
    record_file = config_folder / STATE_FILE_NAME
    record_text = json.dumps(record.to_json(), indent=2) + "\n"
    if record_file.exists() and record_file.read_text(encoding="utf-8") == record_text:
        return
    write_text_with_lf(record_file, record_text)


def read_settings(settings_file: Path, report: List[str]) -> Optional[JsonObject]:
    """Read settings.json, refusing to go on when it cannot be parsed.

    Args:
        settings_file: The settings file.
        report: Lines describing what was done.

    Returns:
        The parsed settings (empty when the file is missing), or None when it
        is not a JSON object.
    """
    if not settings_file.exists():
        return {}
    settings_text = settings_file.read_text(encoding="utf-8")
    try:
        parsed_settings: object = json.loads(settings_text)
    except json.JSONDecodeError:
        report.append("left alone settings.json: it is not valid JSON; fix it and run bootstrap again")
        return None
    settings = as_object(parsed_settings)
    if settings is None:
        report.append("left alone settings.json: it is not valid JSON for settings; fix it and run bootstrap again")
    return settings


def write_settings(settings_file: Path, settings: JsonObject, report: List[str]) -> None:
    """Write settings.json in two-space JSON when it changed.

    Args:
        settings_file: The settings file.
        settings: The settings to write.
        report: Lines describing what was done.
    """
    settings_text = json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
    write_if_changed(settings_file, settings_text, report)


def add_unique(items: List[JsonObject], item: JsonObject) -> None:
    """Append a JSON object unless an equal one is already there.

    Args:
        items: The list, in place.
        item: The object to add.
    """
    if item not in items:
        items.append(item)


def remove_hooks(settings: JsonObject, event_name: str, owned_hooks: List[JsonObject], keep_hooks: List[JsonObject]) -> List[JsonObject]:
    """Remove bootstrap's hooks, and stale Hippo hooks, from one event, in place.

    Groups left empty are removed; the event itself is kept.

    Args:
        settings: The parsed settings.json.
        event_name: The hook event.
        owned_hooks: The hooks earlier runs recorded adding to this event.
        keep_hooks: Hippo hooks to keep as they are, such as mine that equal this run's.

    Returns:
        The Hippo hooks removed that bootstrap did not own, which were mine,
        each in a group carrying its old group's other settings, such as a matcher.
    """
    replaced_groups: List[JsonObject] = []
    hooks = as_object(settings.get("hooks"))
    if hooks is None or event_name not in hooks:
        return replaced_groups
    kept_groups: List[object] = []
    for group in as_list(hooks[event_name]):
        group_object = as_object(group)
        if group_object is None:
            kept_groups.append(group)
            continue
        kept_hooks: List[object] = []
        for hook in as_list(group_object.get("hooks")):
            hook_object = as_object(hook)
            is_owned = hook_object is not None and hook_object in owned_hooks
            is_kept = hook_object is not None and hook_object in keep_hooks
            if is_owned:
                continue
            if hook_object is not None and is_hippo_hook(event_name, hook) and not is_kept:
                replaced_group: JsonObject = {}
                for group_key, group_value in group_object.items():
                    if group_key != "hooks":
                        replaced_group[group_key] = group_value
                replaced_group["hooks"] = [hook_object]
                replaced_groups.append(replaced_group)
                continue
            kept_hooks.append(hook)
        if kept_hooks:
            group_object["hooks"] = kept_hooks
            kept_groups.append(group_object)
    hooks[event_name] = kept_groups
    return replaced_groups


def event_hooks(settings: JsonObject, event_name: str) -> List[JsonObject]:
    """List the hooks settings.json has for one event.

    Args:
        settings: The parsed settings.json.
        event_name: The hook event.

    Returns:
        The event's hooks, across its groups.
    """
    found_hooks: List[JsonObject] = []
    hooks = as_object(settings.get("hooks")) or {}
    for group in as_list(hooks.get(event_name)):
        group_object = as_object(group) or {}
        for hook in as_list(group_object.get("hooks")):
            hook_object = as_object(hook)
            if hook_object is not None:
                found_hooks.append(hook_object)
    return found_hooks


def append_hook_groups(settings: JsonObject, event_name: str, new_hooks: List[JsonObject]) -> None:
    """Add each hook to an event, in a group of its own.

    Args:
        settings: The parsed settings.json, in place.
        event_name: The hook event.
        new_hooks: The hooks to add.
    """
    if not new_hooks:
        return
    hooks = as_object(settings.get("hooks"))
    if hooks is None:
        hooks = {}
        settings["hooks"] = hooks
    event_groups = as_list(hooks.get(event_name))
    for hook in new_hooks:
        event_groups.append({"hooks": [hook]})
    hooks[event_name] = event_groups


def append_groups(settings: JsonObject, event_name: str, new_groups: List[JsonObject]) -> None:
    """Add hook groups to an event as they are, keeping their matchers.

    Args:
        settings: The parsed settings.json, in place.
        event_name: The hook event.
        new_groups: The groups to add.
    """
    if not new_groups:
        return
    hooks = as_object(settings.get("hooks"))
    if hooks is None:
        hooks = {}
        settings["hooks"] = hooks
    event_groups = as_list(hooks.get(event_name))
    for group in new_groups:
        event_groups.append(group)
    hooks[event_name] = event_groups


def allow_list(settings: JsonObject) -> List[object]:
    """Find the allow list in settings, creating it when missing.

    Args:
        settings: The parsed settings.json, in place.

    Returns:
        The allow list, which edits change in settings.
    """
    permissions = as_object(settings.get("permissions"))
    if permissions is None:
        permissions = {}
        settings["permissions"] = permissions
    allow_rules = as_list(permissions.get("allow"))
    permissions["allow"] = allow_rules
    return allow_rules


def install_ask_rules(settings: JsonObject, wanted_rules: List[str], record: BootstrapRecord) -> None:
    """Replace the ask rules an earlier run added with this run's, updating the record.

    Args:
        settings: The parsed settings.json, in place.
        wanted_rules: The ask rules this run writes.
        record: What bootstrap owns, updated in place.
    """
    permissions = as_object(settings.get("permissions"))
    if permissions is None:
        permissions = {}
        settings["permissions"] = permissions
    if "ask" not in permissions and "ask" not in record.created_keys:
        record.created_keys.append("ask")
    ask_rules: List[object] = []
    for rule in as_list(permissions.get("ask")):
        if rule not in record.owned_ask_rules:
            ask_rules.append(rule)
    added_rules: List[str] = []
    for rule_text in wanted_rules:
        if rule_text not in ask_rules:
            ask_rules.append(rule_text)
            added_rules.append(rule_text)
    record.owned_ask_rules = added_rules
    if ask_rules or "ask" not in record.created_keys:
        permissions["ask"] = ask_rules
    else:
        permissions.pop("ask", None)


def uninstall_ask_rules(settings: JsonObject, record: BootstrapRecord) -> None:
    """Remove the ask rules bootstrap added, and any that cover a machine program by its path.

    Args:
        settings: The parsed settings.json, in place.
        record: What bootstrap owns.
    """
    permissions = as_object(settings.get("permissions"))
    if permissions is None or "ask" not in permissions:
        return
    kept_rules: List[object] = []
    for rule in as_list(permissions["ask"]):
        if rule not in record.owned_ask_rules and not is_machine_rule(rule):
            kept_rules.append(rule)
    if kept_rules or "ask" not in record.created_keys:
        permissions["ask"] = kept_rules
    else:
        del permissions["ask"]


def remove_unused_hooks(settings: JsonObject, owned_hooks: HookMap, used_events: Container[str]) -> None:
    """Remove hooks another version of Hippo added to events this version does not use.

    Args:
        settings: The parsed settings.json, in place.
        owned_hooks: The hooks earlier runs recorded adding.
        used_events: The events this version hooks, which are left alone.
    """
    hooks = as_object(settings.get("hooks"))
    if hooks is None:
        return
    for event_name, recorded_hooks in owned_hooks.items():
        if event_name in used_events or not hooks.get(event_name):
            continue
        remove_hooks(settings, event_name, recorded_hooks, [])
        if hooks[event_name] == []:
            del hooks[event_name]


def drop_emptied(settings: JsonObject, had_hooks: bool, had_allow: bool) -> None:
    """Remove the hook events, allow list and containers that bootstrap emptied.

    Args:
        settings: The parsed settings.json, in place.
        had_hooks: Whether settings had a hooks object before bootstrap touched it.
        had_allow: Whether settings had an allow list before bootstrap touched it.
    """
    hooks = as_object(settings.get("hooks"))
    if hooks is not None:
        for event_name in HOOK_SUBCOMMANDS:
            if hooks.get(event_name) == []:
                del hooks[event_name]
        if not hooks and not had_hooks:
            del settings["hooks"]
    permissions = as_object(settings.get("permissions"))
    if permissions is None:
        return
    if permissions.get("allow") == [] and not had_allow:
        del permissions["allow"]
        if not permissions:
            del settings["permissions"]


def empty_hippo_events(settings: JsonObject) -> Dict[str, bool]:
    """Note which Hippo events I had left present but empty, before bootstrap touches them.

    Args:
        settings: The parsed settings.json.

    Returns:
        For each Hippo event, whether it was present with no groups.
    """
    hooks = as_object(settings.get("hooks")) or {}
    is_empty_by_event: Dict[str, bool] = {}
    for event_name in HOOK_SUBCOMMANDS:
        is_empty_by_event[event_name] = event_name in hooks and hooks[event_name] == []
    return is_empty_by_event


def keep_my_empty_events(settings: JsonObject, was_empty: Dict[str, bool]) -> None:
    """Put back Hippo events I had left empty, which drop_emptied would remove.

    Args:
        settings: The parsed settings.json, in place.
        was_empty: For each Hippo event, whether it was present and empty before.
    """
    hooks = as_object(settings.get("hooks"))
    for event_name, is_empty_before in was_empty.items():
        if not is_empty_before:
            continue
        if hooks is None:
            hooks = {}
            settings["hooks"] = hooks
        if event_name not in hooks:
            hooks[event_name] = []


def install_settings(fragment: JsonObject, config_folder: Path, record: BootstrapRecord, report: List[str]) -> None:
    """Merge the Hippo hooks and permission rules into settings.json, updating the record.

    Bootstrap's earlier entries are replaced. A Hippo entry I wrote that
    equals this run's stays mine; one for another interpreter or path is
    replaced and recorded, so uninstall puts it back.

    Args:
        fragment: The filled-in settings fragment.
        config_folder: The Claude Code config folder.
        record: What bootstrap owns, updated in place.
        report: Lines describing what was done.
    """
    settings_file = config_folder / "settings.json"
    settings = read_settings(settings_file, report)
    if settings is None:
        return
    had_hooks = "hooks" in settings
    permissions_before = as_object(settings.get("permissions")) or {}
    had_allow = "allow" in permissions_before
    was_empty = empty_hippo_events(settings)
    current_hooks = fragment_hooks(fragment)
    remove_unused_hooks(settings, record.owned_hooks, current_hooks)
    owned_hooks: HookMap = {}
    for event_name, wanted_hooks in current_hooks.items():
        recorded_hooks = record.owned_hooks.get(event_name, [])
        replaced_groups = remove_hooks(settings, event_name, recorded_hooks, wanted_hooks)
        replaced_for_event = record.replaced_groups.setdefault(event_name, [])
        for replaced_group in replaced_groups:
            add_unique(replaced_for_event, replaced_group)
        present_hooks = event_hooks(settings, event_name)
        missing_hooks: List[JsonObject] = []
        for hook in wanted_hooks:
            if hook not in present_hooks:
                missing_hooks.append(hook)
        append_hook_groups(settings, event_name, missing_hooks)
        owned_hooks[event_name] = missing_hooks
    record.owned_hooks = owned_hooks
    current_rules = fragment_rule_texts(fragment, "allow")
    allow_rules = allow_list(settings)
    kept_rules: List[object] = []
    for rule in allow_rules:
        if isinstance(rule, str) and rule in record.owned_rules:
            continue
        if isinstance(rule, str) and is_stale_cli_rule(rule, current_rules):
            if rule not in record.replaced_rules:
                record.replaced_rules.append(rule)
            continue
        kept_rules.append(rule)
    added_rules: List[str] = []
    for rule in current_rules:
        if rule not in kept_rules:
            kept_rules.append(rule)
            added_rules.append(rule)
    allow_rules[:] = kept_rules
    record.owned_rules = added_rules
    wanted_ask_rules = fragment_rule_texts(fragment, "ask")
    install_ask_rules(settings, wanted_ask_rules, record)
    if not had_hooks and "hooks" in settings and "hooks" not in record.created_keys:
        record.created_keys.append("hooks")
    if not had_allow and "allow" not in record.created_keys:
        record.created_keys.append("allow")
    drop_emptied(settings, had_hooks=had_hooks, had_allow=had_allow)
    keep_my_empty_events(settings, was_empty)
    write_settings(settings_file, settings, report)


def uninstall_settings(config_folder: Path, record: BootstrapRecord, report: List[str]) -> bool:
    """Remove bootstrap's hooks and rules from settings.json and put back what they replaced.

    Hooks that run the `hippo` command or an old launcher go even when this
    machine did not record them: they can arrive in a settings.json synced
    from another machine, and would fail once uninstall is done. A
    settings.json that install created, and that holds nothing else, is deleted.

    Args:
        config_folder: The Claude Code config folder.
        record: What bootstrap owns.
        report: Lines describing what was done.

    Returns:
        False when settings.json had to be left alone, so the record must be kept.
    """
    settings_file = config_folder / "settings.json"
    if not settings_file.exists():
        return True
    settings = read_settings(settings_file, report)
    if settings is None:
        return False
    was_empty = empty_hippo_events(settings)
    remove_unused_hooks(settings, record.owned_hooks, HOOK_SUBCOMMANDS)
    uninstall_ask_rules(settings, record)
    for event_name in HOOK_SUBCOMMANDS:
        recorded_hooks = record.owned_hooks.get(event_name, [])
        replaced_groups = record.replaced_groups.get(event_name, [])
        restored_groups = groups_without_machine_hooks(event_name, replaced_groups)
        hooks = as_object(settings.get("hooks"))
        if hooks is None or event_name not in hooks:
            append_groups(settings, event_name, restored_groups)
            continue
        kept_groups: List[object] = []
        for group in as_list(hooks[event_name]):
            group_object = as_object(group)
            if group_object is None:
                kept_groups.append(group)
                continue
            kept_hooks: List[object] = []
            for hook in as_list(group_object.get("hooks")):
                if hook in recorded_hooks or is_machine_hook(event_name, hook):
                    continue
                kept_hooks.append(hook)
            if kept_hooks:
                group_object["hooks"] = kept_hooks
                kept_groups.append(group_object)
        hooks[event_name] = kept_groups
        append_groups(settings, event_name, restored_groups)
    permissions = as_object(settings.get("permissions"))
    if permissions is not None and "allow" in permissions:
        kept_rules: List[object] = []
        for rule in as_list(permissions["allow"]):
            if isinstance(rule, str) and rule in record.owned_rules:
                continue
            if is_machine_rule(rule):
                continue
            kept_rules.append(rule)
        permissions["allow"] = kept_rules
    if record.replaced_rules:
        allow_rules = allow_list(settings)
        for rule in record.replaced_rules:
            if rule not in allow_rules and not is_machine_rule(rule):
                allow_rules.append(rule)
    drop_emptied(
        settings,
        had_hooks="hooks" not in record.created_keys,
        had_allow="allow" not in record.created_keys,
    )
    keep_my_empty_events(settings, was_empty)
    if "settings.json" in record.created_files and not settings:
        settings_file.unlink()
        report.append("removed settings.json, which bootstrap created")
        return True
    write_settings(settings_file, settings, report)
    return True


def hooks_are_wired(config_folder: Path) -> bool:
    """Tell whether settings.json runs the Hippo hooks through the `hippo` command.

    Args:
        config_folder: The Claude Code config folder.

    Returns:
        True when every Hippo event has a hook running the command for Claude Code.
    """
    settings = read_settings(config_folder / "settings.json", [])
    if settings is None:
        return False
    for event_name, subcommand in HOOK_SUBCOMMANDS.items():
        wanted_command = f"{hook_command()} {subcommand} --harness {HARNESS_NAME}"
        has_hippo_hook = False
        for hook in event_hooks(settings, event_name):
            if hook.get("command") == wanted_command:
                has_hippo_hook = True
        if not has_hippo_hook:
            return False
    return True


class ClaudeInstaller(Installer):
    """Wires Claude Code's config folder to the vault."""

    name = ClaudeHarness.name
    display_name = ClaudeHarness.display_name

    def config_folder(self, home: Path) -> Path:
        """Locate Claude Code's configuration folder.

        Args:
            home: The home directory.

        Returns:
            The folder claude_config_folder finds under home.
        """
        return claude_config_folder(home)

    def is_detected(self, home: Path) -> bool:
        """Tell whether Claude Code seems to be on this machine.

        Args:
            home: The home directory.

        Returns:
            True when the `claude` program is on PATH or its config folder exists.
        """
        if shutil.which("claude") is not None:
            return True
        return self.config_folder(home).is_dir()

    def is_installed(self, config_folder: Path) -> bool:
        """Tell whether bootstrap has wired this config folder.

        Args:
            config_folder: The Claude Code config folder.

        Returns:
            True when bootstrap's record is in it.
        """
        return (config_folder / STATE_FILE_NAME).exists()

    def path_folder_from_old_record(self, config_folder: Path) -> Optional[str]:
        """Read the Windows PATH entry older versions noted in this folder's record.

        Args:
            config_folder: The Claude Code config folder.

        Returns:
            The folder bootstrap added to the user PATH, or None when the record notes none.
        """
        return read_record(config_folder).added_path_folder

    def install(self, vault: Path, config_folder: Path, home: Path, report: List[str]) -> None:
        """Link the skills, import the core rules from CLAUDE.md and merge the settings.

        Args:
            vault: The vault root.
            config_folder: The Claude Code config folder.
            home: The home directory.
            report: Lines describing what was done.

        Raises:
            ValueError: When the settings fragment is not a JSON object.
        """
        config_folder.mkdir(parents=True, exist_ok=True)
        fragment = load_fragment(vault, config_folder, home)
        record = read_record(config_folder)
        missing_entries: List[str] = []
        for entry_name in CREATABLE_ENTRIES:
            if not (config_folder / entry_name).exists():
                missing_entries.append(entry_name)
        skills_folder = config_folder / "skills"
        clear_links_blocking_skills(vault, skills_folder)
        remove_links_into_old_skills(vault, skills_folder, report)
        link_skills(vault, skills_folder, report)
        taken_over_section = install_claude_md(vault, config_folder, home, report)
        if taken_over_section is not None:
            record.taken_over_section = taken_over_section
        remove_old_launcher(config_folder, report)
        install_settings(fragment, config_folder, record, report)
        for entry_name in missing_entries:
            is_newly_created = (config_folder / entry_name).exists()
            if is_newly_created and entry_name not in record.created_files:
                record.created_files.append(entry_name)
        write_record(config_folder, record)

    def uninstall(self, vault: Path, config_folder: Path, home: Path, report: List[str]) -> bool:
        """Remove the skill links, the CLAUDE.md block, the settings and the record.

        It needs neither the CLI nor the settings fragment, so it works on a
        broken vault. The record is kept when settings.json had to be left alone.

        Args:
            vault: The vault root.
            config_folder: The Claude Code config folder.
            home: The home directory.
            report: Lines describing what was done.

        Returns:
            True when settings.json was unwired, so the record is gone too.
        """
        record = read_record(config_folder)
        skills_folder = config_folder / "skills"
        remove_links_into_old_skills(vault, skills_folder, report)
        unlink_skills(vault, skills_folder, report)
        was_skills_folder_created = "skills" in record.created_files
        if was_skills_folder_created and skills_folder.is_dir() and not is_link(skills_folder):
            if not has_entries(skills_folder):
                skills_folder.rmdir()
                report.append("removed the skills folder, which bootstrap created")
        was_claude_md_created = "CLAUDE.md" in record.created_files
        uninstall_claude_md(config_folder, was_claude_md_created, record.taken_over_section, report)
        is_settings_done = uninstall_settings(config_folder, record, report)
        if not is_settings_done:
            return False
        record_file = config_folder / STATE_FILE_NAME
        if record_file.exists():
            record_file.unlink()
        remove_old_launcher(config_folder, report)
        return True

    def check(self, vault: Path, config_folder: Path, home: Path) -> List[CheckLine]:
        """Describe the skills, CLAUDE.md and settings.json, each checked against the real state.

        Args:
            vault: The vault root.
            config_folder: The Claude Code config folder.
            home: The home directory.

        Returns:
            One line each for the skills, CLAUDE.md and settings.json.
        """
        check_lines: List[CheckLine] = []
        sources = skill_sources(vault)
        linked_count = 0
        for source in sources:
            if (config_folder / "skills" / source.name / "SKILL.md").is_file():
                linked_count += 1
        skills_location = home_relative_path(config_folder / "skills", home)
        if linked_count == len(sources):
            check_lines.append(CheckLine(f"skills     {linked_count} of {len(sources)} in {skills_location}", True))
        else:
            check_lines.append(CheckLine(f"skills     NOT all present: {linked_count} of {len(sources)} in {skills_location}", False))
        claude_md = config_folder / "CLAUDE.md"
        claude_md_text = ""
        if claude_md.exists():
            claude_md_text = claude_md.read_text(encoding="utf-8")
        if BLOCK_BEGIN in claude_md_text:
            check_lines.append(CheckLine("CLAUDE.md  imports the core rules", True))
        else:
            check_lines.append(CheckLine("CLAUDE.md  does NOT import the core rules", False))
        if hooks_are_wired(config_folder):
            check_lines.append(CheckLine(f"settings   session-start and pre-compaction hooks run `{COMMAND_NAME}`", True))
        else:
            check_lines.append(CheckLine("settings   hooks NOT wired: see the lines above", False))
        return check_lines
