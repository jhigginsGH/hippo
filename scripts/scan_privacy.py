"""Scan the files git tracks for personal data before it is published.

CI scans every tracked file on each pull request. The pre-commit hook in
.githooks/ runs --staged, which scans only the files a commit changes.

It reads each file as it is staged, so `git add` a change before scanning it.
Binary files are skipped. A report names the file, the line and the kind of
data, never the data itself, since CI's logs are public. A term from --terms is
named, so give that option only where the output stays private.
"""

from __future__ import annotations

import argparse
import codecs
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import List, Optional, Sequence

from build_file_list import FileListError, load_hippo

# Addresses that are meant to be in the repository, in lower case.
ALLOWED_EMAILS = ["git@github.com"]

# Every address at these domains, or at a subdomain of one, may be in the repository.
ALLOWED_EMAIL_DOMAINS = [
    # Reserved for examples, so no one's address is there. The tests commit as example.invalid.
    "example.com",
    "example.invalid",
    "example.net",
    "example.org",
    # GitHub's stand-ins for people who keep their address private.
    "users.noreply.github.com",
]

FINDINGS_ADVICE = """
Take the personal data out, or use a placeholder such as someone@example.com or /home/me.
An address or user name that is meant to be public goes in the allow-lists at the top of
scripts/scan_privacy.py. A made-up token in a test passes when it is split in two: "ghp_" + "a1B2..."."""

# The length limits keep a long line without an address from taking quadratic time.
# An address does not start right after a backslash: "\n@me.md" in code is a newline, then an import.
EMAIL_PATTERN = re.compile(r"(?<!\\)[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,}")

# The names that stand for anyone in an example home folder, in lower case.
PLACEHOLDER_USER_NAMES = [
    "me",
    "someone",
    "user",
    "username",
    "you",
    # Made-up names in the tests: "First Last", an accented name, and Windows' short form of a CI account.
    "first",
    "josé",
    "runner~1",
]

# Web addresses are taken out before looking for paths: https://example.com/home/page is not a home folder.
# The match stops at anything but plain address characters, so a home folder after a "?" or a "," is still seen.
WEB_ADDRESS_PATTERN = re.compile(r"https?://[\w./:~%@+-]+")

# A home folder and the name in it. The name starts with a letter or digit, so "<name>" and "$USER"
# are not one. It does not end with a dot, which is the end of a sentence.
HOME_PATH_PATTERN = re.compile(
    r"""
    (?:
        # Any system. The case must match, so a web route such as /api/users/42 is not a home folder.
        [\\/](?:home|Users)
        # Windows ignores case. Git Bash and WSL write its drives as /c and /mnt/c.
        | (?:[A-Za-z]:|[\\/][A-Za-z])[\\/]+(?i:users)
    )
    [\\/]+
    (?P<user_name>\w(?:[\w.~-]*[\w~-])?)
    """,
    re.VERBOSE,
)

# Hippo's secret patterns that are not access tokens. This one also matches harmless code, such as
# `secret = load_secret()`.
IGNORED_SECRET_KINDS = ["password assignment"]


class ScanError(Exception):
    """A problem that stops the scan from running."""


@dataclass(frozen=True)
class StagedFile:
    """A file in git's index."""

    path_text: str
    object_id: str


@dataclass(frozen=True)
class PrivateTerm:
    """A word or phrase from the extra terms file."""

    text: str
    pattern: "re.Pattern[str]"


@dataclass(frozen=True)
class Finding:
    """One kind of personal data found on one line."""

    path_text: str
    line_number: int
    kind: str


def run_git(repository: Path, git_arguments: Sequence[str], input_bytes: bytes = b"") -> bytes:
    """Run a git command.

    Args:
        repository: The folder to run it in.
        git_arguments: The arguments after `git`.
        input_bytes: What to send to its standard input.

    Returns:
        Its standard output.

    Raises:
        ScanError: When git fails.
    """
    command = ["git", *git_arguments]
    completed = subprocess.run(command, cwd=repository, input=input_bytes, capture_output=True, check=False)
    if completed.returncode != 0:
        error_text = completed.stderr.decode("utf-8", errors="replace")
        raise ScanError(f"git {git_arguments[0]} failed: {error_text.strip()}")
    return completed.stdout


def find_repository() -> Path:
    """Find the top folder of the repository the scan was started in.

    Returns:
        The repository's top folder.

    Raises:
        ScanError: When the current folder is not in a repository.
    """
    top_folder_output = run_git(Path.cwd(), ["rev-parse", "--show-toplevel"])
    top_folder_line = top_folder_output.decode("utf-8")
    top_folder_text = top_folder_line.rstrip("\r\n")
    return Path(top_folder_text)


def split_entries(listing: bytes) -> List[str]:
    """Split a git listing whose entries each end in a NUL byte.

    Args:
        listing: The output of a git command run with -z.

    Returns:
        The entries, in git's order.
    """
    # A path that is not UTF-8 is still worth scanning, so its odd bytes are kept as escapes.
    listing_text = listing.decode("utf-8", errors="surrogateescape")
    entries: List[str] = []
    for entry in listing_text.split("\0"):
        if entry != "":
            entries.append(entry)
    return entries


def tracked_files(repository: Path) -> List[StagedFile]:
    """List every file in git's index.

    Args:
        repository: The repository to list.

    Returns:
        The files, in git's order.

    Raises:
        ScanError: When git fails.
    """
    listing = run_git(repository, ["ls-files", "--stage", "-z"])
    files: List[StagedFile] = []
    for entry in split_entries(listing):
        # Each entry reads "<mode> <object id> <stage>", a tab, then the path.
        details, path_text = entry.split("\t", 1)
        _mode, object_id, _stage = details.split(" ")
        files.append(StagedFile(path_text, object_id))
    return files


def changed_files(repository: Path) -> List[StagedFile]:
    """List the files the next commit adds or changes.

    Args:
        repository: The repository to list.

    Returns:
        The files, in git's order, without the ones the commit deletes.

    Raises:
        ScanError: When git fails.
    """
    listing = run_git(repository, ["diff", "--cached", "--name-only", "--no-renames", "--diff-filter=d", "-z"])
    changed_paths = set(split_entries(listing))
    files: List[StagedFile] = []
    for file in tracked_files(repository):
        if file.path_text in changed_paths:
            files.append(file)
    return files


def read_contents(repository: Path, files: Sequence[StagedFile]) -> List[bytes]:
    """Read the staged content of several files with one git command.

    Args:
        repository: The repository that holds them.
        files: The files to read.

    Returns:
        Each file's content, in the order given.

    Raises:
        ScanError: When git fails or lacks one of the files.
    """
    request_text = ""
    for file in files:
        request_text += f"{file.object_id}\n"
    output = run_git(repository, ["cat-file", "--batch"], request_text.encode("ascii"))
    contents: List[bytes] = []
    position = 0
    for file in files:
        # Each answer is a "<object id> blob <size>" line, the content, then a newline.
        header_end = output.index(b"\n", position)
        header_words = output[position:header_end].split(b" ")
        if len(header_words) != 3:
            raise ScanError(f"git has no content for {file.path_text}")
        _object_id, _object_type, size_text = header_words
        content_start = header_end + 1
        content_end = content_start + int(size_text)
        contents.append(output[content_start:content_end])
        position = content_end + 1
    return contents


def decode_text(content: bytes) -> Optional[str]:
    """Decode a file's content, unless it is binary.

    Args:
        content: The file's bytes.

    Returns:
        The text, or None for a binary file.
    """
    # Windows PowerShell writes UTF-16, whose NUL bytes would otherwise pass for a binary file's.
    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return content.decode("utf-16", errors="replace")
    if b"\0" in content:
        return None
    return content.decode("utf-8", errors="replace")


def read_terms(terms_path: Path) -> List[PrivateTerm]:
    """Read the extra terms to scan for, one per line.

    Blank lines and lines starting with # are left out. A term matches in any
    case, and only as whole words, so a name does not match inside a longer
    one. An underscore ends a word.

    Args:
        terms_path: The terms file.

    Returns:
        The terms, in the file's order.

    Raises:
        ScanError: When the file cannot be read.
    """
    try:
        # utf-8-sig drops the byte order mark that Notepad can add.
        terms_text = terms_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise ScanError(f"could not read the terms file {terms_path}: {error}") from error
    terms: List[PrivateTerm] = []
    for line in terms_text.splitlines():
        term_text = line.strip()
        if term_text == "" or term_text.startswith("#"):
            continue
        pattern = re.compile(rf"(?<![^\W_]){re.escape(term_text)}(?![^\W_])", re.IGNORECASE)
        terms.append(PrivateTerm(term_text, pattern))
    return terms


def is_allowed_email(email_address: str) -> bool:
    """Tell whether an email address is meant to be in the repository.

    Args:
        email_address: The address, in any case.

    Returns:
        True when the allow-list names it or its domain.
    """
    lowercase_address = email_address.lower()
    if lowercase_address in ALLOWED_EMAILS:
        return True
    _local_part, domain = lowercase_address.split("@")
    for allowed_domain in ALLOWED_EMAIL_DOMAINS:
        if domain == allowed_domain or domain.endswith(f".{allowed_domain}"):
            return True
    return False


def has_personal_email(line: str) -> bool:
    """Tell whether a line holds an email address the allow-list does not name.

    Args:
        line: The line to scan.

    Returns:
        True when it does.
    """
    for email_match in EMAIL_PATTERN.finditer(line):
        if not is_allowed_email(email_match.group()):
            return True
    return False


def has_personal_home_path(line: str) -> bool:
    """Tell whether a line holds a path into a real person's home folder.

    Args:
        line: The line to scan.

    Returns:
        True when it does.
    """
    line_without_web_addresses = WEB_ADDRESS_PATTERN.sub("", line)
    for path_match in HOME_PATH_PATTERN.finditer(line_without_web_addresses):
        user_name = path_match.group("user_name")
        if user_name.lower() not in PLACEHOLDER_USER_NAMES:
            return True
    return False


def kinds_in_line(line: str, hippo: ModuleType, terms: Sequence[PrivateTerm]) -> List[str]:
    """Name each kind of personal data on a line.

    Args:
        line: The line to scan.
        hippo: The hippo module, for its token patterns.
        terms: The extra terms to look for.

    Returns:
        The kinds found, without the data itself unless it is an extra term.
    """
    kinds: List[str] = []
    if has_personal_email(line):
        kinds.append("email address")
    if has_personal_home_path(line):
        kinds.append("home-folder path")
    secret_kinds: List[str] = hippo.find_secrets(line)
    for secret_kind in secret_kinds:
        if secret_kind not in IGNORED_SECRET_KINDS:
            kinds.append(secret_kind)
    for term in terms:
        if term.pattern.search(line):
            kinds.append(f'private term "{term.text}"')
    return kinds


def scan_files(repository: Path, files: Sequence[StagedFile], hippo: ModuleType, terms: Sequence[PrivateTerm]) -> List[Finding]:
    """Find the personal data in several files.

    Args:
        repository: The repository that holds them.
        files: The files to scan.
        hippo: The hippo module, for its token patterns.
        terms: The extra terms to look for.

    Returns:
        What was found, in file and line order.

    Raises:
        ScanError: When a file cannot be read.
    """
    findings: List[Finding] = []
    contents = read_contents(repository, files)
    for file, content in zip(files, contents):
        text = decode_text(content)
        if text is None:
            continue
        for line_number, line in enumerate(text.split("\n"), start=1):
            for kind in kinds_in_line(line, hippo, terms):
                findings.append(Finding(file.path_text, line_number, kind))
    return findings


def main(argument_list: Optional[Sequence[str]] = None) -> int:
    """Scan the repository in the current folder and report what is found.

    Args:
        argument_list: The command-line arguments, or None for sys.argv.

    Returns:
        The exit code: 0 when nothing is found, 1 when something is, 2 when the scan cannot run.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true", help="scan only the files the next commit adds or changes")
    parser.add_argument("--terms", type=Path, metavar="FILE", help="also scan for the terms in this file, one per line")
    arguments = parser.parse_args(argument_list)
    try:
        hippo = load_hippo()
        terms: List[PrivateTerm] = []
        if arguments.terms is not None:
            terms = read_terms(arguments.terms)
        repository = find_repository()
        if arguments.staged:
            files = changed_files(repository)
        else:
            files = tracked_files(repository)
        findings = scan_files(repository, files, hippo, terms)
    except (ScanError, FileListError, OSError) as error:
        print(f"scan_privacy: {error}", file=sys.stderr)
        return 2
    for finding in findings:
        print(f"{finding.path_text}:{finding.line_number}: {finding.kind}", file=sys.stderr)
    if findings:
        print(FINDINGS_ADVICE, file=sys.stderr)
        return 1
    print(f"No personal data found in {len(files)} files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
