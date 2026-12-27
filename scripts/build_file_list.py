"""Build config/hippo-files.json, the list of files `hippo update` installs.

Every committed file must be named in SHIPPED_PATHS or KEPT_PATHS, so a new
file cannot ship to users, or be left out, by accident. CI runs --names on
every pull request and push, and --check, which fails when the list is out of
date, on pull requests into main. The list hashes the files on disk, so build
it from a clean checkout.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Dict, List, Optional, Sequence

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]

# The files a release installs into users' vaults. A path ending in a slash covers its folder,
# so a new skill, template or test ships unless KEPT_PATHS names it.
SHIPPED_PATHS = [
    ".gitattributes",
    ".gitignore",
    "GLOSSARY.md",
    "MANUAL.md",
    "VERSION",
    "bin/hippo.py",
    "bootstrap.py",
    "config/confidence.json",
    "config/models.json",
    # An update adds these where they are missing, and never replaces one.
    "config/my-settings/",
    "config/settings.json",
    "harnesses/",
    "hippo/core/index.md",
    "skills/",
    "templates/",
    "tests/",
]

# The files that stay in this repository. These win over SHIPPED_PATHS.
KEPT_PATHS = [
    # Users fill in their own starter core files, knowledge folders and inbox.
    "archive/",
    "hippo/core/coding-standards.md",
    "hippo/core/me.md",
    "hippo/core/my-rules.md",
    "hippo/core/style.md",
    "hippo/core/workflow.md",
    "hippo/hubs/",
    "hippo/nodes/",
    "hippo/research/",
    "inbox/",
    # This repository's own files.
    ".githooks/",
    ".github/",
    "CONTRIBUTING.md",
    "LICENSE",
    "README.md",
    "RELEASE_NOTES.md",
    "config/hippo-files.json",
    "docs/",
    "scripts/",
]


class FileListError(Exception):
    """A problem that stops the list from being built."""


def load_hippo() -> ModuleType:
    """Import bin/hippo.py, whose rules decide which files an update may write.

    Returns:
        The hippo module.

    Raises:
        FileListError: When it cannot be loaded.
    """
    module_spec = importlib.util.spec_from_file_location("hippo_cli", REPOSITORY_ROOT / "bin" / "hippo.py")
    if module_spec is None or module_spec.loader is None:
        raise FileListError("could not load bin/hippo.py")
    module = importlib.util.module_from_spec(module_spec)
    sys.modules["hippo_cli"] = module
    module_spec.loader.exec_module(module)
    return module


def is_covered(path_text: str, listed_paths: Sequence[str]) -> bool:
    """Tell whether a list names a file or a folder it is in.

    Args:
        path_text: The file's path, with forward slashes.
        listed_paths: Files, and folders ending in a slash.

    Returns:
        True when the file is covered.
    """
    for listed_path in listed_paths:
        if path_text == listed_path:
            return True
        if listed_path.endswith("/") and path_text.startswith(listed_path):
            return True
    return False


def tracked_paths(repository: Path) -> List[str]:
    """List the files git tracks in a repository.

    Args:
        repository: The repository to list.

    Returns:
        Their paths, with forward slashes.

    Raises:
        FileListError: When git fails.
    """
    command = ["git", "-C", str(repository), "ls-files", "-z"]
    completed = subprocess.run(command, capture_output=True, check=False)
    if completed.returncode != 0:
        error_text = completed.stderr.decode("utf-8", errors="replace")
        raise FileListError(f"git ls-files failed: {error_text.strip()}")
    listing_text = completed.stdout.decode("utf-8")
    paths: List[str] = []
    for path_text in listing_text.split("\0"):
        if path_text != "":
            paths.append(path_text)
    return paths


def shipped_paths(paths: Sequence[str]) -> List[str]:
    """Pick the files a release installs.

    Args:
        paths: Every tracked file.

    Returns:
        The shipped files, in the order given.

    Raises:
        FileListError: When a file is named in neither list.
    """
    shipped: List[str] = []
    unlisted: List[str] = []
    for path_text in paths:
        is_kept = is_covered(path_text, KEPT_PATHS)
        is_shipped = is_covered(path_text, SHIPPED_PATHS)
        if is_kept:
            continue
        if is_shipped:
            shipped.append(path_text)
        else:
            unlisted.append(path_text)
    if unlisted:
        unlisted_text = ", ".join(unlisted)
        raise FileListError(f"add each of these to SHIPPED_PATHS or KEPT_PATHS in scripts/build_file_list.py: {unlisted_text}")
    return shipped


def build_file_list(repository: Path, hippo: ModuleType) -> bytes:
    """Build the list of shipped files and their hashes.

    Args:
        repository: The repository whose tracked files are listed.
        hippo: The hippo module, for its file rules and hash.

    Returns:
        The list as JSON, ending in a newline.

    Raises:
        FileListError: When a file is unlisted, or `hippo update` would refuse one.
    """
    all_paths = tracked_paths(repository)
    shipped = shipped_paths(all_paths)
    sorted_shipped = sorted(shipped)
    file_hashes: Dict[str, str] = {}
    for path_text in sorted_shipped:
        if not hippo.is_hippo_file(path_text):
            raise FileListError(f"hippo update would refuse {path_text}")
        content = (repository / path_text).read_bytes()
        file_hashes[path_text] = hippo.file_hash(content)
    list_text = json.dumps({"files": file_hashes}, indent=2) + "\n"
    return list_text.encode("utf-8")


def is_list_current(repository: Path, hippo: ModuleType) -> bool:
    """Tell whether a repository's committed file list matches its files.

    Args:
        repository: The repository to check.
        hippo: The hippo module, for its file rules and hash.

    Returns:
        True when rebuilding the list would change nothing.

    Raises:
        FileListError: When the list cannot be built.
    """
    new_list = build_file_list(repository, hippo)
    list_path: Path = repository / hippo.FILE_LIST_PATH
    if not list_path.is_file():
        return False
    raw_list = list_path.read_bytes()
    current_list = raw_list.replace(b"\r\n", b"\n")
    return current_list == new_list


def check_names(repository: Path) -> int:
    """Check that every tracked file is named as shipped or kept.

    Args:
        repository: The repository to check.

    Returns:
        The exit code: 0 when every file is named.

    Raises:
        FileListError: When a file is named in neither list.
    """
    all_paths = tracked_paths(repository)
    shipped_paths(all_paths)
    print("Every file is named in SHIPPED_PATHS or KEPT_PATHS.")
    return 0


def check_list(repository: Path, hippo: ModuleType) -> int:
    """Check that the committed file list is up to date.

    Args:
        repository: The repository to check.
        hippo: The hippo module, for its file rules and hash.

    Returns:
        The exit code: 0 when the list is current, 1 when it is stale.

    Raises:
        FileListError: When the list cannot be built.
    """
    if not is_list_current(repository, hippo):
        print(f"{hippo.FILE_LIST_PATH} is out of date: run python3 scripts/build_file_list.py and commit it.", file=sys.stderr)
        return 1
    print(f"{hippo.FILE_LIST_PATH} is up to date.")
    return 0


def write_list(repository: Path, hippo: ModuleType) -> int:
    """Rebuild the file list from the files on disk and write it.

    Args:
        repository: The repository to list.
        hippo: The hippo module, for its file rules and hash.

    Returns:
        The exit code: 0 once written.

    Raises:
        FileListError: When the list cannot be built.
    """
    new_list = build_file_list(repository, hippo)
    list_path: Path = repository / hippo.FILE_LIST_PATH
    list_path.write_bytes(new_list)
    print(f"Wrote {hippo.FILE_LIST_PATH}.")
    return 0


def main(argument_list: Optional[Sequence[str]] = None) -> int:
    """Write the file list, or check the file names or the list.

    Args:
        argument_list: The command-line arguments, or None for sys.argv.

    Returns:
        The exit code: 0 on success, 1 when a check fails or the list cannot be built.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="fail when the list is out of date, without writing it")
    modes.add_argument("--names", action="store_true", help="fail when a file is named in neither list")
    arguments = parser.parse_args(argument_list)
    try:
        if arguments.names:
            return check_names(REPOSITORY_ROOT)
        hippo = load_hippo()
        if arguments.check:
            return check_list(REPOSITORY_ROOT, hippo)
        return write_list(REPOSITORY_ROOT, hippo)
    except (FileListError, OSError) as error:
        print(f"build_file_list: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
