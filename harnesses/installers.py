"""The installers bootstrap.py can wire a machine with, one per supported harness.

To add a harness, add its installer as `harnesses/<name>/install.py`, a
subclass of `harnesses.install_support.Installer`, and list it in INSTALLER_CLASSES.
"""

from __future__ import annotations

from typing import List, Optional, Type

from harnesses.claude.install import ClaudeInstaller
from harnesses.install_support import Installer

INSTALLER_CLASSES: List[Type[Installer]] = [ClaudeInstaller]


def all_installers() -> List[Installer]:
    """Make one installer for every harness Hippo supports.

    Returns:
        The installers, in INSTALLER_CLASSES order.
    """
    installers: List[Installer] = []
    for installer_class in INSTALLER_CLASSES:
        installers.append(installer_class())
    return installers


def installer_named(name: str) -> Optional[Installer]:
    """Find the installer for a harness by its short name.

    Args:
        name: The short name, such as `claude`.

    Returns:
        The installer, or None when no supported harness has that name.
    """
    for installer in all_installers():
        if installer.name == name:
            return installer
    return None
