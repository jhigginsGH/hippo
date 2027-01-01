#!/usr/bin/env python3
"""Wire this machine's agent harnesses to the Hippo vault, or unwire them with --uninstall.

Run it from the vault with the Python interpreter the hooks should use:

    python3 bootstrap.py              # Linux and macOS
    py -3 bootstrap.py                # Windows

In a terminal it asks which harnesses to wire, ticking the ones it finds;
`--harness NAME`, repeatable, names them instead. Run with neither, as the
update skill does, it rewires the harnesses this machine already has. It
lists those in the vault's git folder, so the list never syncs to another
machine, and `--uninstall --harness NAME` unwires just one of them.

It is safe to run again at any time: it changes only what differs, and backs
up each config file with a timestamp before changing it. Python 3 standard
library only, for Linux, macOS and Windows.

Each harness's own config is written by its installer in `harnesses/`;
this script does the machine-wide parts: the `hippo` command, the Windows
PATH entry and the checks.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
from pathlib import Path, PurePath, PureWindowsPath
from typing import Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

from harnesses.install_support import (
    COMMAND_NAME,
    GENERATED_MARKER,
    CheckLine,
    Installer,
    JsonObject,
    cli_path,
    command_folder,
    has_entries,
    home_relative_path,
    write_text_with_lf,
)
from harnesses.installers import all_installers, installer_named


MINIMUM_PYTHON = (3, 9)
CLI_CHECK_TIMEOUT_SECONDS = 60
# The machine record's file, in the vault's git folder.
MACHINE_RECORD_NAME = "hippo-harnesses.json"


class HarnessEntry(NamedTuple):
    """One harness wired on this machine, as the machine record lists it."""

    # The harness's short name, such as `claude`.
    name: str
    # The absolute path of the config folder bootstrap wired.
    config_folder: str


class HarnessTarget(NamedTuple):
    """One harness to wire, unwire or check, with the config folder it uses."""

    installer: Installer
    config_folder: Path


class MachineRecord:
    """What bootstrap wired on this machine: each harness with its config folder, and the PATH entry it added."""

    def __init__(self) -> None:
        """Start an empty record."""
        self.harnesses: List[HarnessEntry] = []
        self.added_path_folder: Optional[str] = None

    def add_harness(self, name: str, config_folder: Path) -> None:
        """List a harness as wired, once.

        Args:
            name: The harness's short name.
            config_folder: The config folder bootstrap wired.
        """
        entry = HarnessEntry(name, folder_text(config_folder))
        if entry not in self.harnesses:
            self.harnesses.append(entry)

    def remove_harness(self, name: str, config_folder: Path) -> None:
        """Take a harness off the list.

        Args:
            name: The harness's short name.
            config_folder: The config folder bootstrap unwired.
        """
        removed_entry = HarnessEntry(name, folder_text(config_folder))
        kept_entries: List[HarnessEntry] = []
        for entry in self.harnesses:
            if entry != removed_entry:
                kept_entries.append(entry)
        self.harnesses = kept_entries

    def is_empty(self) -> bool:
        """Tell whether the record holds nothing left to undo.

        Returns:
            True when no harness is wired and no PATH entry waits to be removed.
        """
        return not self.harnesses and self.added_path_folder is None

    def to_json(self) -> JsonObject:
        """Write the record as a JSON object.

        Returns:
            The record, with the keys read_machine_record understands.
        """
        harness_objects: List[JsonObject] = []
        for entry in self.harnesses:
            harness_objects.append({"name": entry.name, "config_folder": entry.config_folder})
        record_object: JsonObject = {"harnesses": harness_objects}
        if self.added_path_folder is not None:
            record_object["added_path_folder"] = self.added_path_folder
        return record_object


class UserPath(NamedTuple):
    """The PATH Windows keeps for the current user."""

    text: str
    registry_type: int


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def is_within(path: PurePath, folder: PurePath) -> bool:
    """Tell whether a path is a folder or sits inside it, ignoring case where the system does.

    Args:
        path: The path to check.
        folder: The folder that may hold it.

    Returns:
        True when the path is the folder or below it; False otherwise,
        including when the two are on different drives.
    """
    normalized_path = PurePath(os.path.normcase(str(path)))
    normalized_folder = PurePath(os.path.normcase(str(folder)))
    try:
        normalized_path.relative_to(normalized_folder)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------
# The `hippo` command
# ---------------------------------------------------------------------------


def is_windows() -> bool:
    """Tell whether this machine runs Windows.

    Returns:
        True on Windows.
    """
    return sys.platform == "win32"


def shell_command_text(vault: Path, interpreter: str) -> str:
    """Write the `hippo` script for Linux, macOS and Git Bash, which every harness's hooks run too.

    It holds this machine's paths, so the hooks and rules that name it are
    the same on every machine. HIPPO_COMMAND tells the CLI to name `hippo`
    as the command in its session-start block.

    Args:
        vault: The vault root.
        interpreter: The Python interpreter that runs the CLI.

    Returns:
        The text of a script that runs the vault's CLI.
    """
    # Git Bash on Windows reads a backslash as an escape.
    interpreter_path = interpreter.replace("\\", "/")
    quoted_interpreter = shlex.quote(interpreter_path)
    quoted_cli = shlex.quote(cli_path(vault).as_posix())
    script_lines = [
        "#!/bin/sh",
        f"# Runs the Hippo CLI from any folder. {GENERATED_MARKER}:",
        "# do not edit it or sync it between machines; re-run bootstrap.py instead.",
        f"HIPPO_COMMAND={COMMAND_NAME}",
        "export HIPPO_COMMAND",
        f'exec {quoted_interpreter} {quoted_cli} "$@"',
    ]
    return "\n".join(script_lines) + "\n"


def batch_path(path_text: str, home: Path) -> str:
    """Write a path the way a batch file names it.

    Args:
        path_text: The path of a file.
        home: The home directory.

    Returns:
        The path in double quotes. Under home it starts with %USERPROFILE%,
        because cmd misreads an accented user name written in the file.
    """
    windows_path = PureWindowsPath(path_text)
    try:
        relative_part = windows_path.relative_to(PureWindowsPath(str(home)))
    except ValueError:
        escaped_path = str(windows_path).replace("%", "%%")
        return f'"{escaped_path}"'
    escaped_part = str(relative_part).replace("%", "%%")
    return f'"%USERPROFILE%\\{escaped_part}"'


def batch_command_text(vault: Path, home: Path, interpreter: str) -> str:
    """Write the `hippo.cmd` file for PowerShell and cmd, which cannot run the shell script.

    Args:
        vault: The vault root.
        home: The home directory.
        interpreter: The Python interpreter that runs the CLI.

    Returns:
        The text of the batch file, with Windows line endings.
    """
    quoted_interpreter = batch_path(interpreter, home)
    quoted_cli = batch_path(str(cli_path(vault)), home)
    batch_lines = [
        "@echo off",
        f"rem Runs the Hippo CLI from any folder. {GENERATED_MARKER}:",
        "rem do not edit it or sync it between machines; re-run bootstrap.py instead.",
        "setlocal",
        f"set HIPPO_COMMAND={COMMAND_NAME}",
        f"{quoted_interpreter} {quoted_cli} %*",
    ]
    return "\r\n".join(batch_lines) + "\r\n"


def command_texts(vault: Path, home: Path, interpreter: str) -> Dict[Path, str]:
    """Write every file the `hippo` command needs on this machine.

    Args:
        vault: The vault root.
        home: The home directory.
        interpreter: The Python interpreter that runs the CLI.

    Returns:
        Each file's path and the text it should hold.
    """
    folder = command_folder(home)
    wanted_text_by_file = {folder / COMMAND_NAME: shell_command_text(vault, interpreter)}
    if is_windows():
        wanted_text_by_file[folder / f"{COMMAND_NAME}.cmd"] = batch_command_text(vault, home, interpreter)
    return wanted_text_by_file


def is_generated_command(command_file: Path) -> bool:
    """Tell whether bootstrap wrote a command file.

    Args:
        command_file: The file to check.

    Returns:
        True when it is a regular file, not a link, that holds bootstrap's marker.
    """
    if command_file.is_symlink() or not command_file.is_file():
        return False
    file_text = command_file.read_text(encoding="utf-8", errors="replace")
    return GENERATED_MARKER in file_text


def command_is_current(command_file: Path, wanted_text: str) -> bool:
    """Tell whether a command file is executable and holds the wanted text.

    Args:
        command_file: The file to check.
        wanted_text: The text it should hold.

    Returns:
        True when nothing needs rewriting.
    """
    try:
        if not is_generated_command(command_file):
            return False
        # Bytes, because reading as text would hide the line endings.
        present_bytes = command_file.read_bytes()
    except OSError:
        return False
    return present_bytes == wanted_text.encode("utf-8") and os.access(command_file, os.X_OK)


def write_command(command_file: Path, wanted_text: str, report: List[str]) -> None:
    """Write one command file when it is missing or out of date, leaving a file of mine alone.

    Args:
        command_file: The file to write.
        wanted_text: The text it should hold.
        report: Lines describing what was done.

    Raises:
        OSError: When the file or its folder cannot be read or written.
    """
    if command_is_current(command_file, wanted_text):
        return
    if os.path.lexists(command_file) and not is_generated_command(command_file):
        report.append(f"left {command_file} alone: bootstrap did not make it")
        return
    command_file.parent.mkdir(parents=True, exist_ok=True)
    write_text_with_lf(command_file, wanted_text)
    command_file.chmod(0o755)
    report.append(f"wrote {command_file}")


def write_commands(vault: Path, home: Path, interpreter: str, report: List[str]) -> None:
    """Write the `hippo` command's files, reporting one that cannot be written so the rest of the install goes on.

    Args:
        vault: The vault root.
        home: The home directory.
        interpreter: The Python interpreter that runs the CLI.
        report: Lines describing what was done.
    """
    wanted_text_by_file = command_texts(vault, home, interpreter)
    for command_file, wanted_text in wanted_text_by_file.items():
        try:
            write_command(command_file, wanted_text, report)
        except OSError as error:
            report.append(f"could not write {command_file}: {error}")


def remove_commands(home: Path, report: List[str]) -> bool:
    """Remove the `hippo` command's files that bootstrap wrote.

    Args:
        home: The home directory.
        report: Lines describing what was done.

    Returns:
        False when a file could not be removed, so the removal should be tried again.
    """
    is_every_file_gone = True
    folder = command_folder(home)
    for command_file in (folder / COMMAND_NAME, folder / f"{COMMAND_NAME}.cmd"):
        try:
            if is_generated_command(command_file):
                command_file.unlink()
                report.append(f"removed {command_file}")
        except OSError as error:
            report.append(f"could not remove {command_file}: {error}")
            is_every_file_gone = False
    return is_every_file_gone


def read_user_path() -> Optional[UserPath]:
    """Read the PATH Windows keeps for the current user.

    Returns:
        The PATH, empty when the user has none; None off Windows or when it
        cannot be read safely.
    """
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as registry_key:
            path_value, registry_type = winreg.QueryValueEx(registry_key, "Path")
    except FileNotFoundError:
        return UserPath("", winreg.REG_EXPAND_SZ)
    except OSError:
        return None
    if not isinstance(path_value, str):
        return None
    return UserPath(path_value, registry_type)


def write_user_path(user_path: UserPath) -> None:
    """Save the PATH Windows keeps for the current user, and tell running programs it changed.

    Args:
        user_path: The new PATH.

    Raises:
        OSError: When Windows refuses the change.
    """
    if sys.platform != "win32":
        return
    import ctypes
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment") as registry_key:
        winreg.SetValueEx(registry_key, "Path", 0, user_path.registry_type, user_path.text)
    # Without this broadcast, terminals opened from the desktop keep the old PATH until the next sign-in.
    all_windows = 0xFFFF
    setting_changed = 0x001A
    abort_if_hung = 0x0002
    timeout_milliseconds = 5000
    ctypes.windll.user32.SendMessageTimeoutW(
        all_windows, setting_changed, 0, "Environment", abort_if_hung, timeout_milliseconds, None
    )


def is_path_entry(entry: str, folder: Path) -> bool:
    """Tell whether one entry of a Windows PATH names a folder.

    Args:
        entry: The entry, perhaps quoted or holding %VARIABLES%.
        folder: The folder.

    Returns:
        True when both are the same path, ignoring case and a trailing slash.
    """
    trimmed_entry = entry.strip()
    unquoted_entry = trimmed_entry.strip('"')
    expanded_entry = os.path.expandvars(unquoted_entry)
    return PureWindowsPath(expanded_entry) == PureWindowsPath(str(folder))


def add_to_user_path(folder: Path, record: MachineRecord, report: List[str]) -> None:
    """Add a folder to the user's Windows PATH when it is not there; do nothing elsewhere.

    Args:
        folder: The folder to add.
        record: What bootstrap owns; notes the folder when it is added.
        report: Lines describing what was done.
    """
    user_path = read_user_path()
    if user_path is None:
        return
    for entry in user_path.text.split(";"):
        if is_path_entry(entry, folder):
            return
    separator = ""
    if user_path.text and not user_path.text.endswith(";"):
        separator = ";"
    new_text = f"{user_path.text}{separator}{folder}"
    try:
        write_user_path(UserPath(new_text, user_path.registry_type))
    except OSError as error:
        report.append(f"could not add {folder} to your user PATH: {error}")
        return
    record.added_path_folder = str(folder)
    report.append(f"added {folder} to your user PATH; open a new terminal to use it")


def remove_from_user_path(record: MachineRecord, report: List[str]) -> bool:
    """Take the folder bootstrap added off the user's Windows PATH, unless other programs now use it.

    Args:
        record: What bootstrap owns.
        report: Lines describing what was done.

    Returns:
        False when the folder or the PATH could not be read or changed, so
        the removal should be tried again.
    """
    if record.added_path_folder is None:
        return True
    folder = Path(record.added_path_folder)
    try:
        is_folder_in_use = folder.is_dir() and has_entries(folder)
    except OSError as error:
        report.append(f"could not look in {folder} to take it off your user PATH: {error}")
        return False
    if is_folder_in_use:
        report.append(f"left {folder} on your user PATH: it holds other programs")
        return True
    user_path = read_user_path()
    if user_path is None:
        report.append(f"could not read your user PATH to take {folder} off it")
        return False
    kept_entries: List[str] = []
    for entry in user_path.text.split(";"):
        if not is_path_entry(entry, folder):
            kept_entries.append(entry)
    new_text = ";".join(kept_entries)
    if new_text == user_path.text:
        return True
    try:
        write_user_path(UserPath(new_text, user_path.registry_type))
    except OSError as error:
        report.append(f"could not take {folder} off your user PATH: {error}")
        return False
    report.append(f"took {folder} off your user PATH")
    return True


def command_check(vault: Path, home: Path, interpreter: str) -> CheckLine:
    """Check that typing `hippo` runs this machine's Hippo.

    Args:
        vault: The vault root.
        home: The home directory.
        interpreter: The Python interpreter that runs the CLI.

    Returns:
        The line for the setup check.
    """
    wanted_text_by_file = command_texts(vault, home, interpreter)
    for command_file, wanted_text in wanted_text_by_file.items():
        if not command_is_current(command_file, wanted_text):
            return CheckLine(f"command    `{COMMAND_NAME}` NOT installed: {command_file} is missing or not Hippo's", False)
    search_path = os.environ.get("PATH", "")
    # A PATH entry added by this run is not in this process's environment yet.
    user_path = read_user_path()
    if user_path is not None:
        expanded_user_path = os.path.expandvars(user_path.text)
        search_path = f"{search_path}{os.pathsep}{expanded_user_path}"
    folder = command_folder(home)
    found_command = shutil.which(COMMAND_NAME, path=search_path)
    if found_command is None:
        return CheckLine(f"command    `{COMMAND_NAME}` NOT on PATH: add {folder} to PATH, then open a new terminal", False)
    found_folder = Path(found_command).parent
    if not found_folder.samefile(folder):
        return CheckLine(f"command    `{COMMAND_NAME}` does NOT run Hippo: {found_command} comes first on PATH", False)
    return CheckLine(f"command    `{COMMAND_NAME}` works in any folder", True)


# ---------------------------------------------------------------------------
# Install, uninstall and checks
# ---------------------------------------------------------------------------


def folder_text(folder: Path) -> str:
    """Write a folder as the absolute path the machine record compares.

    Args:
        folder: The folder, absolute or relative to the working folder.

    Returns:
        Its absolute path, normalized but with links left as they are.
    """
    return os.path.abspath(str(folder))


def git_folder(vault: Path) -> Path:
    """Find the vault's git folder, which never syncs to another machine.

    Args:
        vault: The vault root.

    Returns:
        The folder git keeps the vault's repository in, or `.git` in the
        vault when git cannot say.
    """
    command = ["git", "-C", str(vault), "rev-parse", "--absolute-git-dir"]
    try:
        git_result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
    except OSError:
        return vault / ".git"
    folder_path_text = git_result.stdout.strip()
    if git_result.returncode != 0 or folder_path_text == "":
        return vault / ".git"
    return Path(folder_path_text)


def machine_record_path(vault: Path) -> Path:
    """Locate the machine record.

    Args:
        vault: The vault root.

    Returns:
        The record's file in the vault's git folder.
    """
    return git_folder(vault) / MACHINE_RECORD_NAME


def record_from_old_installs(home: Path) -> MachineRecord:
    """Build the machine record for a machine wired before bootstrap kept one.

    Args:
        home: The home directory.

    Returns:
        Each harness whose installer finds its own earlier install, and the
        PATH entry an installer's old record holds.
    """
    machine_record = MachineRecord()
    for installer in all_installers():
        config_folder = installer.config_folder(home)
        if not installer.is_installed(config_folder):
            continue
        machine_record.add_harness(installer.name, config_folder)
        old_path_folder = installer.path_folder_from_old_record(config_folder)
        if old_path_folder is not None and machine_record.added_path_folder is None:
            machine_record.added_path_folder = old_path_folder
    return machine_record


def read_machine_record(vault: Path, home: Path) -> MachineRecord:
    """Read what bootstrap wired on this machine.

    Args:
        vault: The vault root.
        home: The home directory.

    Returns:
        The record; on a machine wired before bootstrap kept one, what the
        harnesses' own records show.

    Raises:
        ValueError: When the record's file is not a JSON object.
    """
    record_file = machine_record_path(vault)
    if not record_file.exists():
        return record_from_old_installs(home)
    record_text = record_file.read_text(encoding="utf-8")
    try:
        record_object: object = json.loads(record_text)
    except ValueError as error:
        raise ValueError(f"{record_file} is not valid JSON ({error}); fix or delete it, then run bootstrap again") from error
    if not isinstance(record_object, dict):
        raise ValueError(f"{record_file} is not a JSON object; fix or delete it, then run bootstrap again")
    machine_record = MachineRecord()
    raw_harnesses = record_object.get("harnesses")
    if isinstance(raw_harnesses, list):
        for raw_entry in raw_harnesses:
            if not isinstance(raw_entry, dict):
                continue
            harness_name = raw_entry.get("name")
            config_folder_text = raw_entry.get("config_folder")
            if isinstance(harness_name, str) and isinstance(config_folder_text, str):
                machine_record.harnesses.append(HarnessEntry(harness_name, config_folder_text))
    path_folder = record_object.get("added_path_folder")
    if isinstance(path_folder, str):
        machine_record.added_path_folder = path_folder
    return machine_record


def write_machine_record(vault: Path, machine_record: MachineRecord) -> None:
    """Save the machine record, or delete it once it holds nothing to undo.

    Args:
        vault: The vault root.
        machine_record: What bootstrap wired on this machine.
    """
    record_file = machine_record_path(vault)
    if machine_record.is_empty():
        if record_file.exists():
            record_file.unlink()
        return
    record_text = json.dumps(machine_record.to_json(), indent=2) + "\n"
    write_text_with_lf(record_file, record_text)


def recorded_targets(machine_record: MachineRecord, wanted_names: Optional[Set[str]]) -> Tuple[List[HarnessTarget], List[str]]:
    """Turn the machine record's entries into harnesses to wire, unwire or check.

    Args:
        machine_record: What bootstrap wired on this machine.
        wanted_names: The harness names to keep, or None for every one.

    Returns:
        The targets, in record order, and the names of recorded harnesses
        this version of Hippo does not support.
    """
    targets: List[HarnessTarget] = []
    unsupported_names: List[str] = []
    for entry in machine_record.harnesses:
        if wanted_names is not None and entry.name not in wanted_names:
            continue
        installer = installer_named(entry.name)
        if installer is None:
            unsupported_names.append(entry.name)
            continue
        targets.append(HarnessTarget(installer, Path(entry.config_folder)))
    return targets, unsupported_names


def install(vault: Path, config_folder: Path, home: Path, interpreter: str, installer: Installer) -> List[str]:
    """Wire a harness's config folder to the vault, list it in the machine record, and put the `hippo` command on PATH.

    Args:
        vault: The vault root.
        config_folder: The harness's configuration folder.
        home: The home directory.
        interpreter: The Python interpreter the hooks run.
        installer: The harness's installer.

    Returns:
        Lines describing what was done; empty when nothing needed changing.

    Raises:
        ValueError: When the harness's settings fragment is not a JSON object.
    """
    report: List[str] = []
    # Read before the installer rewrites its own record, which older versions kept the PATH entry in.
    machine_record = read_machine_record(vault, home)
    installer.install(vault, config_folder, home, report)
    machine_record.add_harness(installer.name, config_folder)
    write_commands(vault, home, interpreter, report)
    add_to_user_path(command_folder(home), machine_record, report)
    write_machine_record(vault, machine_record)
    return report


def remove_machine_command(home: Path, machine_record: MachineRecord, report: List[str]) -> bool:
    """Remove the `hippo` command and the PATH entry bootstrap added for it.

    Args:
        home: The home directory.
        machine_record: What bootstrap wired on this machine; forgets the
            PATH entry once it is gone.
        report: Lines describing what was done.

    Returns:
        False when a file or the PATH entry could not be removed, so a second uninstall should retry it.
    """
    is_command_gone = remove_commands(home, report)
    # A leftover command file would look like another program using the folder.
    is_command_undone = is_command_gone and remove_from_user_path(machine_record, report)
    if is_command_undone:
        machine_record.added_path_folder = None
    return is_command_undone


def uninstall(vault: Path, config_folder: Path, home: Path, installer: Installer, report: List[str]) -> bool:
    """Remove what install added for one harness and put back what it replaced, leaving everything else as it was.

    The `hippo` command stays while any other harness is wired, or while this
    one could not be fully undone. Whatever could not be removed stays in the
    machine record, so running uninstall again retries it.

    Args:
        vault: The vault root.
        config_folder: The harness's configuration folder.
        home: The home directory.
        installer: The harness's installer.
        report: Lines describing what was done.

    Returns:
        True when the harness, and the command if it was the last one, are fully unwired.
    """
    # Read before the installer deletes its own record, which older versions kept the PATH entry in.
    machine_record = read_machine_record(vault, home)
    is_harness_done = installer.uninstall(vault, config_folder, home, report)
    if not is_harness_done:
        write_machine_record(vault, machine_record)
        return False
    machine_record.remove_harness(installer.name, config_folder)
    is_command_done = True
    if not machine_record.harnesses:
        is_command_done = remove_machine_command(home, machine_record, report)
    write_machine_record(vault, machine_record)
    return is_command_done


def git_setting(vault: Path, setting_name: str) -> str:
    """Read one git setting as the vault sees it.

    Args:
        vault: The vault root.
        setting_name: The setting, such as user.email.

    Returns:
        Its value, or an empty string when unset or git fails.
    """
    command = ["git", "-C", str(vault), "config", "--get", setting_name]
    try:
        git_result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
    except OSError:
        return ""
    return git_result.stdout.strip()


def onedrive_roots() -> List[Path]:
    """List the OneDrive folders Windows names in the environment.

    Returns:
        Each OneDrive root that is set; empty off Windows.
    """
    roots: List[Path] = []
    for variable_name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        raw_root = os.environ.get(variable_name, "")
        root_text = raw_root.strip()
        if root_text:
            roots.append(Path(root_text))
    return roots


def onedrive_warnings(vault: PurePath, roots: Sequence[PurePath]) -> List[str]:
    """Warn when OneDrive syncs the vault.

    Args:
        vault: The vault root.
        roots: The OneDrive folders.

    Returns:
        One warning when the vault sits in OneDrive; otherwise none.
    """
    for root in roots:
        if is_within(vault, root):
            return [
                f"the vault is inside OneDrive ({root}); OneDrive syncing a git repository corrupts it, "
                "so move it or exclude the folder"
            ]
    return []


def hippo_home_warnings(vault: Path) -> List[str]:
    """Warn when HIPPO_HOME sends the CLI to a different vault than this one.

    Args:
        vault: The vault root bootstrap runs in.

    Returns:
        One warning when HIPPO_HOME names another folder; otherwise none.
    """
    raw_hippo_home = os.environ.get("HIPPO_HOME", "")
    hippo_home = raw_hippo_home.strip()
    if hippo_home == "":
        return []
    named_vault = Path(hippo_home).expanduser()
    # samefile, because resolve() keeps the case it was given on macOS, which ignores case.
    if named_vault.exists() and named_vault.samefile(vault):
        return []
    return [f"HIPPO_HOME is set to {hippo_home}, so the CLI uses that vault, not {vault}; unset it or correct it"]


def check_prerequisites(vault: Path) -> Tuple[List[str], List[str]]:
    """Check what bootstrap and the CLI need.

    Args:
        vault: The vault root.

    Returns:
        The blocking problems, which stop the install, and the warnings.
    """
    problems: List[str] = []
    warnings: List[str] = []
    if sys.version_info < MINIMUM_PYTHON:
        running_version = platform.python_version()
        problems.append(f"Python {MINIMUM_PYTHON[0]}.{MINIMUM_PYTHON[1]} or newer is needed; this is {running_version}")
    if shutil.which("git") is None:
        problems.append("git is not on PATH; install it, then run bootstrap again")
    if not (vault / ".git").exists():
        problems.append(f"{vault} is not a git clone of the vault")
    if problems:
        return problems, warnings
    for setting_name in ("user.name", "user.email"):
        if git_setting(vault, setting_name) == "":
            warnings.append(f"git {setting_name} is not set, so captures cannot commit: git config --global {setting_name} ...")
    if shutil.which("rg") is None:
        warnings.append("rg (ripgrep) is not installed; search still works without it")
    warnings.extend(hippo_home_warnings(vault))
    resolved_vault = vault.resolve()
    roots = onedrive_roots()
    warnings.extend(onedrive_warnings(resolved_vault, roots))
    return problems, warnings


def cli_runs(vault: Path, interpreter: str) -> bool:
    """Tell whether the CLI starts and reports the vault's status.

    Args:
        vault: The vault root.
        interpreter: The Python interpreter the hooks run.

    Returns:
        True when `hippo status` exits successfully in time.
    """
    command = [interpreter, str(cli_path(vault)), "status"]
    try:
        status_result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
            timeout=CLI_CHECK_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return status_result.returncode == 0


def target_heading(target: HarnessTarget, home: Path) -> str:
    """Name a harness and the config folder it uses, for bootstrap's output.

    Args:
        target: The harness and its config folder.
        home: The home directory, written as `~` in the folder.

    Returns:
        Text such as `Claude Code in ~/.claude`.
    """
    folder_location = home_relative_path(target.config_folder, home)
    return f"{target.installer.display_name} in {folder_location}"


def print_unsupported_warnings(unsupported_names: Sequence[str]) -> None:
    """Warn about recorded harnesses this version of Hippo cannot wire or unwire.

    Args:
        unsupported_names: The recorded names no installer has.
    """
    for unsupported_name in unsupported_names:
        print(f"WARNING  {unsupported_name} is on record but this version of Hippo does not support it; left as it is")


def setup_check(vault: Path, home: Path, interpreter: str, targets: Sequence[HarnessTarget]) -> List[CheckLine]:
    """Describe the finished setup, each line checked against the real state.

    Args:
        vault: The vault root.
        home: The home directory.
        interpreter: The Python interpreter the hooks run.
        targets: The harnesses wired on this machine.

    Returns:
        One line each for the vault and the CLI, a heading and the harness's
        own lines for each harness, and one line for the `hippo` command.
    """
    check_lines: List[CheckLine] = [CheckLine(f"vault      {vault}", True)]
    if cli_runs(vault, interpreter):
        check_lines.append(CheckLine("CLI        runs", True))
    else:
        check_lines.append(CheckLine(f"CLI        does NOT run: {interpreter} {cli_path(vault)} status", False))
    for target in targets:
        check_lines.append(CheckLine(f"harness    {target_heading(target, home)}", True))
        check_lines.extend(target.installer.check(vault, target.config_folder, home))
    check_lines.append(command_check(vault, home, interpreter))
    return check_lines


def is_interactive() -> bool:
    """Tell whether someone at a terminal can answer bootstrap's checklist.

    Returns:
        True when both standard input and standard output are a terminal.
    """
    return sys.stdin.isatty() and sys.stdout.isatty()


def choose_harnesses(installers: Sequence[Installer], ticked_names: Set[str]) -> List[Installer]:
    """Ask which harnesses to wire with a numbered checklist, until at least one is ticked.

    Args:
        installers: Every supported harness's installer.
        ticked_names: The harnesses ticked to start with.

    Returns:
        The ticked harnesses' installers, in checklist order.

    Raises:
        EOFError: When standard input closes before an answer.
    """
    ticked = set(ticked_names)
    while True:
        print("Choose the harnesses to wire to Hippo:")
        number = 0
        for installer in installers:
            number += 1
            mark = " "
            if installer.name in ticked:
                mark = "x"
            print(f"  {number}. [{mark}] {installer.display_name} ({installer.name})")
        raw_answer = input("Type a number to tick or untick it, or press Enter to go on: ")
        answer = raw_answer.strip()
        if answer == "":
            chosen_installers: List[Installer] = []
            for installer in installers:
                if installer.name in ticked:
                    chosen_installers.append(installer)
            if chosen_installers:
                return chosen_installers
            print("Nothing is ticked: tick at least one harness, or press Ctrl+C to stop.")
            continue
        if not answer.isdigit() or not 1 <= int(answer) <= len(installers):
            print(f"{answer!r} is not a number from 1 to {len(installers)}.")
            continue
        chosen_name = installers[int(answer) - 1].name
        if chosen_name in ticked:
            ticked.remove(chosen_name)
        else:
            ticked.add(chosen_name)


def install_targets(chosen_installers: Sequence[Installer], machine_record: MachineRecord, home: Path) -> List[HarnessTarget]:
    """Pick the config folders to wire for the chosen harnesses.

    Args:
        chosen_installers: The harnesses to wire.
        machine_record: What bootstrap wired on this machine.
        home: The home directory.

    Returns:
        For each chosen harness, every config folder it has on record, then
        the folder its environment names now when that is not on record.
    """
    targets: List[HarnessTarget] = []
    for installer in chosen_installers:
        recorded, _ = recorded_targets(machine_record, {installer.name})
        targets.extend(recorded)
        current_folder_text = folder_text(installer.config_folder(home))
        is_current_folder_recorded = False
        for recorded_target in recorded:
            # Installers compare by identity, so compare the folders.
            if folder_text(recorded_target.config_folder) == current_folder_text:
                is_current_folder_recorded = True
        if not is_current_folder_recorded:
            targets.append(HarnessTarget(installer, Path(current_folder_text)))
    return targets


def print_report(heading: str, report: Sequence[str]) -> None:
    """Print what bootstrap did for one harness under a heading.

    Args:
        heading: The harness and its config folder.
        report: Lines describing what was done.
    """
    print(heading)
    if not report:
        print("  Nothing needed changing.")
    for line in report:
        print(f"  {line}")


def run_uninstall(vault: Path, home: Path, harness_names: Optional[List[str]]) -> int:
    """Unwire the named harnesses, or every one on record, and remove the `hippo` command with the last.

    Args:
        vault: The vault root.
        home: The home directory.
        harness_names: The harnesses --harness named, or None for every one.

    Returns:
        The process exit code: 1 when something could not be undone.
    """
    machine_record = read_machine_record(vault, home)
    wanted_names: Optional[Set[str]] = None
    if harness_names:
        wanted_names = set(harness_names)
    targets, unsupported_names = recorded_targets(machine_record, wanted_names)
    print_unsupported_warnings(unsupported_names)
    if wanted_names is not None:
        for wanted_name in sorted(wanted_names):
            is_targeted = False
            for target in targets:
                if target.installer.name == wanted_name:
                    is_targeted = True
            if not is_targeted:
                print(f"{wanted_name} is not wired to Hippo on this machine; nothing to remove for it.")
    is_everything_done = True
    for target in targets:
        report: List[str] = []
        is_target_done = uninstall(vault, target.config_folder, home, target.installer, report)
        print_report(f"{target_heading(target, home)}:", report)
        if not is_target_done:
            is_everything_done = False
    if not targets and wanted_names is None and not machine_record.harnesses:
        # Nothing is wired, so only a leftover command or PATH entry can remain.
        report = []
        is_everything_done = remove_machine_command(home, machine_record, report)
        write_machine_record(vault, machine_record)
        for line in report:
            print(line)
    if not is_everything_done:
        print("Hippo is NOT fully unwired: fix what is listed above, then run --uninstall again.")
        return 1
    print("Done. The vault itself was not touched.")
    return 0


def choose_targets(
    named_harnesses: Optional[List[str]],
    installers: Sequence[Installer],
    machine_record: MachineRecord,
    home: Path,
) -> List[HarnessTarget]:
    """Decide which harnesses to wire: the named ones, the checklist's in a terminal, or else the recorded ones.

    Args:
        named_harnesses: The harnesses --harness named, or None.
        installers: Every supported harness's installer.
        machine_record: What bootstrap wired on this machine.
        home: The home directory.

    Returns:
        The harnesses to wire, each with its config folder; empty when
        none were named, nobody can be asked and none are recorded.

    Raises:
        EOFError: When standard input closes during the checklist.
        KeyboardInterrupt: When I stop the checklist with Ctrl+C.
    """
    if named_harnesses:
        named_installers: List[Installer] = []
        for installer in installers:
            if installer.name in named_harnesses:
                named_installers.append(installer)
        return install_targets(named_installers, machine_record, home)
    if not is_interactive():
        recorded, unsupported_names = recorded_targets(machine_record, None)
        print_unsupported_warnings(unsupported_names)
        return recorded
    ticked_names: Set[str] = set()
    for entry in machine_record.harnesses:
        ticked_names.add(entry.name)
    for installer in installers:
        if installer.is_detected(home):
            ticked_names.add(installer.name)
    chosen_installers = choose_harnesses(installers, ticked_names)
    chosen_names: Set[str] = set()
    for installer in chosen_installers:
        chosen_names.add(installer.name)
    for entry in machine_record.harnesses:
        if entry.name not in chosen_names:
            print(f"{entry.name} stays wired; to remove it, run bootstrap.py --uninstall --harness {entry.name}")
    return install_targets(chosen_installers, machine_record, home)


def vault_root() -> Path:
    """Locate the vault this copy of bootstrap belongs to.

    Returns:
        The folder bootstrap.py is in.
    """
    return Path(__file__).resolve().parent


def main(argument_list: Optional[List[str]] = None) -> int:
    """Run bootstrap from the command line.

    Args:
        argument_list: The arguments after the program name; defaults to sys.argv.

    Returns:
        The process exit code.
    """
    installers = all_installers()
    harness_names: List[str] = []
    for installer in installers:
        harness_names.append(installer.name)
    parser = argparse.ArgumentParser(description="Wire the agent harnesses on this machine to the Hippo vault.")
    parser.add_argument("--uninstall", action="store_true", help="remove what bootstrap added")
    parser.add_argument("--python", default=sys.executable, help="interpreter the hooks run (default: this one)")
    parser.add_argument(
        "--harness",
        action="append",
        choices=harness_names,
        help="a harness to wire or unwire; repeat for more (default: ask in a terminal, else this machine's)",
    )
    arguments = parser.parse_args(argument_list)
    vault = vault_root()
    home = Path.home()
    interpreter = str(arguments.python)
    if arguments.uninstall:
        return run_uninstall(vault, home, arguments.harness)
    problems, warnings = check_prerequisites(vault)
    for problem in problems:
        print(f"MISSING  {problem}")
    if problems:
        print("Nothing was changed.")
        return 1
    for warning in warnings:
        print(f"WARNING  {warning}")
    machine_record = read_machine_record(vault, home)
    try:
        targets = choose_targets(arguments.harness, installers, machine_record, home)
    except (EOFError, KeyboardInterrupt):
        print("\nNothing was changed.")
        return 1
    if not targets:
        names_text = ", ".join(harness_names)
        print(
            "No harness is wired to Hippo on this machine yet, so there is nothing to rewire. "
            f"Run bootstrap in a terminal to choose, or name one with --harness ({names_text})."
        )
        return 1
    for target in targets:
        report = install(vault, target.config_folder, home, interpreter, target.installer)
        print_report(f"{target_heading(target, home)}:", report)
    print("Hippo setup check:")
    wired_record = read_machine_record(vault, home)
    wired_targets, _ = recorded_targets(wired_record, None)
    has_problem = False
    for check_line in setup_check(vault, home, interpreter, wired_targets):
        print(f"  {check_line.text}")
        if not check_line.is_ok:
            has_problem = True
    if has_problem:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
