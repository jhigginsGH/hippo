"""Tests for bootstrap.py: wiring a machine's Claude Code config to the vault and back."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest import mock

from harnesses import install_support
from harnesses.claude import install as claude_install
from tests.support import REPOSITORY_ROOT

BOOTSTRAP_PATH = REPOSITORY_ROOT / "bootstrap.py"
TEST_PYTHON = "/opt/python/bin/python3"
OLD_PYTHON = "/usr/bin/python3"
# How the Windows registry marks plain text, and text holding %VARIABLES%.
PLAIN_TEXT_TYPE = 1
EXPANDABLE_TEXT_TYPE = 2
COMMAND_RULE = "Bash(hippo *)"
# The allow rule older versions wrote, for the launcher in the config folder.
LAUNCHER_RULE = "Bash(~/.claude/hippo-run *)"
# The ask rules version 0.1.1 and older installed.
OLD_ASK_RULES = [
    "Bash(hippo update)",
    "Bash(hippo update *)",
    "Bash(*/hippo update)",
    "Bash(*/hippo update *)",
]


def hippo_hook(subcommand: str) -> str:
    """Write the hook command bootstrap adds for Claude Code.

    Args:
        subcommand: The CLI subcommand the hook runs.

    Returns:
        The command.
    """
    return f'"$HOME/.local/bin/hippo" {subcommand} --harness claude'


def launcher_hook(subcommand: str) -> str:
    """Write the hook command older versions added, which ran a launcher in the config folder.

    Args:
        subcommand: The CLI subcommand the hook runs.

    Returns:
        The command.
    """
    return f'"$HOME/.claude/hippo-run" {subcommand}'


def load_bootstrap_module() -> ModuleType:
    """Import bootstrap.py as a module, since it is not on the import path.

    Returns:
        The loaded bootstrap module.

    Raises:
        ImportError: When bootstrap.py cannot be loaded.
    """
    module_spec = importlib.util.spec_from_file_location("hippo_bootstrap", BOOTSTRAP_PATH)
    if module_spec is None or module_spec.loader is None:
        raise ImportError(f"Cannot load {BOOTSTRAP_PATH}")
    module = importlib.util.module_from_spec(module_spec)
    sys.modules["hippo_bootstrap"] = module
    module_spec.loader.exec_module(module)
    return module


bootstrap = load_bootstrap_module()


def make_directory_link(target: Path, link: Path) -> None:
    """Make a directory link as bootstrap would: a symlink, or a junction where symlinks need rights.

    Windows without Developer Mode refuses symlinks, so bootstrap falls back to a
    directory junction there. A junction needs its target to exist when it is made,
    so a missing target, and any missing folders above it, are made for that moment and
    removed again, leaving the link dangling as a symlink would.

    Args:
        target: The folder the link points at, which need not exist.
        link: Where the link goes.

    Raises:
        OSError: When the symlink is refused on a system other than Windows,
            or neither a symlink nor a junction can be made on Windows.
    """
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except OSError:
        if os.name != "nt":
            raise
    first_missing_folder: Path | None = None
    folder_to_check = target
    while not folder_to_check.exists():
        first_missing_folder = folder_to_check
        folder_to_check = folder_to_check.parent
    if first_missing_folder is not None:
        target.mkdir(parents=True)
    is_junction_made = install_support.create_junction(target, link)
    if first_missing_folder is not None:
        shutil.rmtree(first_missing_folder)
    if not is_junction_made:
        raise OSError(f"could not link {link} to {target}")


def report_mentions(report: list[str], *words: str) -> bool:
    """Tell whether one report line contains every given word.

    Args:
        report: The lines bootstrap reported.
        *words: The words to look for together.

    Returns:
        True when some line contains all of them.
    """
    for line in report:
        has_every_word = True
        for word in words:
            if word not in line:
                has_every_word = False
        if has_every_word:
            return True
    return False


class BootstrapTestCase(unittest.TestCase):
    """Runs bootstrap against a throwaway home holding a vault and a Claude config folder."""

    def setUp(self) -> None:
        """Build a home with a vault that has two skills, the CLI and the harness adapters, and an empty config folder."""
        temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_folder.cleanup)
        self.home = Path(temporary_folder.name)
        self.vault = self.home / "projects" / "hippo"
        for skill_name in ("hippo", "hippo-capture"):
            skill_folder = self.vault / "skills" / skill_name
            skill_folder.mkdir(parents=True)
            (skill_folder / "SKILL.md").write_text(f"---\nname: {skill_name}\n---\n", encoding="utf-8")
        (self.vault / "bin").mkdir()
        shutil.copy(REPOSITORY_ROOT / "bin" / "hippo.py", self.vault / "bin")
        ignore_caches = shutil.ignore_patterns("__pycache__")
        shutil.copytree(REPOSITORY_ROOT / "harnesses", self.vault / "harnesses", ignore=ignore_caches)
        (self.vault / "hippo" / "core").mkdir(parents=True)
        # Not a working repository, so bootstrap keeps its machine record in this folder.
        (self.vault / ".git").mkdir()
        self.machine_record_file = self.vault / ".git" / "hippo-harnesses.json"
        self.config = self.home / ".claude"
        self.config.mkdir()
        self.installer = claude_install.ClaudeInstaller()
        # Keeps bootstrap's search for older installs off the real config folder.
        environment_patch = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.config)})
        environment_patch.start()
        self.addCleanup(environment_patch.stop)
        # Keeps the CLI off the vault the surrounding shell names. Stopping the patch restores it.
        os.environ.pop("HIPPO_HOME", None)
        self.is_uninstall_done = False
        # Keeps the tests off the real user PATH on Windows.
        read_patch = mock.patch.object(bootstrap, "read_user_path", return_value=None)
        read_patch.start()
        self.addCleanup(read_patch.stop)
        write_patch = mock.patch.object(bootstrap, "write_user_path")
        write_patch.start()
        self.addCleanup(write_patch.stop)

    def install(self) -> list[str]:
        """Run the install step with the test's paths.

        Returns:
            The report lines.
        """
        return bootstrap.install(self.vault, self.config, self.home, TEST_PYTHON, self.installer)

    def uninstall(self) -> list[str]:
        """Run the uninstall step with the test's paths, noting whether it finished.

        Returns:
            The report lines.
        """
        report: list[str] = []
        self.is_uninstall_done = bootstrap.uninstall(self.vault, self.config, self.home, self.installer, report)
        return report

    def check(self, interpreter: str) -> list[install_support.CheckLine]:
        """Run the setup check for the test's Claude Code config folder.

        Args:
            interpreter: The interpreter the hooks run.

        Returns:
            The check lines.
        """
        targets = [bootstrap.HarnessTarget(self.installer, self.config)]
        check_lines: list[install_support.CheckLine] = bootstrap.setup_check(self.vault, self.home, interpreter, targets)
        return check_lines

    def read_settings(self) -> dict[str, object]:
        """Read the config folder's settings.json.

        Returns:
            The parsed settings.
        """
        settings_text = (self.config / "settings.json").read_text(encoding="utf-8")
        parsed_settings: object = json.loads(settings_text)
        if not isinstance(parsed_settings, dict):
            self.fail("settings.json is not a JSON object")
        settings: dict[str, object] = {}
        for key, value in parsed_settings.items():
            settings[str(key)] = value
        return settings

    def write_settings(self, settings: dict[str, object]) -> None:
        """Write the config folder's settings.json.

        Args:
            settings: The settings to write.
        """
        (self.config / "settings.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")

    def hook_events(self) -> list[str]:
        """List the hook events settings.json names.

        Returns:
            The event names, in file order.
        """
        settings = self.read_settings()
        hooks = settings.get("hooks", {})
        assert isinstance(hooks, dict)
        event_names: list[str] = []
        for event_name in hooks:
            event_names.append(str(event_name))
        return event_names

    def backups_of(self, file_name: str) -> list[Path]:
        """List the timestamped backups bootstrap made of one config file.

        Args:
            file_name: The config file's name, such as settings.json.

        Returns:
            The backup files.
        """
        return sorted(self.config.glob(f"{file_name}.bak.hippo-*"))

    def hook_commands(self, event_name: str) -> list[list[str]]:
        """Collect the command and arguments of every hook for one event.

        Args:
            event_name: The hook event, such as SessionStart.

        Returns:
            One list per hook: its command followed by its arguments.
        """
        settings = self.read_settings()
        hooks = settings["hooks"]
        assert isinstance(hooks, dict)
        groups = hooks.get(event_name, [])
        assert isinstance(groups, list)
        commands: list[list[str]] = []
        for group in groups:
            assert isinstance(group, dict)
            group_hooks = group["hooks"]
            assert isinstance(group_hooks, list)
            for hook in group_hooks:
                assert isinstance(hook, dict)
                command_line = [str(hook["command"])]
                hook_arguments = hook.get("args", [])
                assert isinstance(hook_arguments, list)
                for argument in hook_arguments:
                    command_line.append(str(argument))
                commands.append(command_line)
        return commands

    def allow_rules(self) -> list[str]:
        """Read the allow rules from settings.json.

        Returns:
            The rules in order.
        """
        settings = self.read_settings()
        permissions = settings["permissions"]
        assert isinstance(permissions, dict)
        allow_list = permissions["allow"]
        assert isinstance(allow_list, list)
        rules: list[str] = []
        for rule in allow_list:
            assert isinstance(rule, str)
            rules.append(rule)
        return rules


class SkillLinkTests(BootstrapTestCase):
    """Each vault skill is linked into the config folder's skills folder."""

    def test_every_skill_is_linked_to_the_vault(self) -> None:
        """Both skills end up readable through the config folder, pointing at the vault."""
        self.install()
        for skill_name in ("hippo", "hippo-capture"):
            link = self.config / "skills" / skill_name
            self.assertEqual(link.resolve(), (self.vault / "skills" / skill_name).resolve())

    def test_the_research_skill_is_installed_with_hippos_own(self) -> None:
        """The vault's real hippo-research skill reaches the config folder under its own name, license included."""
        ignore_caches = shutil.ignore_patterns("__pycache__")
        research_source = REPOSITORY_ROOT / "skills" / "hippo-research"
        shutil.copytree(research_source, self.vault / "skills" / "hippo-research", ignore=ignore_caches)
        self.install()
        installed_skill = self.config / "skills" / "hippo-research"
        installed_text = (installed_skill / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("\nname: hippo-research\n", installed_text)
        self.assertTrue((installed_skill / "LICENSE").is_file())

    def test_a_folder_that_is_not_ours_is_left_alone(self) -> None:
        """A real skill folder with the same name is kept and reported, never replaced."""
        own_skill = self.config / "skills" / "hippo"
        own_skill.mkdir(parents=True)
        (own_skill / "SKILL.md").write_text("mine\n", encoding="utf-8")
        report = self.install()
        self.assertEqual((own_skill / "SKILL.md").read_text(encoding="utf-8"), "mine\n")
        self.assertFalse(install_support.is_link(own_skill))
        self.assertTrue(report_mentions(report, "left alone", "hippo"))

    def test_copies_when_links_are_not_allowed(self) -> None:
        """Without symlink or junction rights the skill is copied, marked, and refreshed on the next run."""
        with mock.patch.object(bootstrap.os, "symlink", side_effect=OSError("not permitted")):
            with mock.patch.object(install_support, "create_junction", return_value=False):
                self.install()
                source_skill = self.vault / "skills" / "hippo" / "SKILL.md"
                source_skill.write_text("updated\n", encoding="utf-8")
                report = self.install()
        copied_skill = self.config / "skills" / "hippo"
        self.assertFalse(install_support.is_link(copied_skill))
        self.assertTrue((copied_skill / install_support.COPY_MARKER).exists())
        self.assertEqual((copied_skill / "SKILL.md").read_text(encoding="utf-8"), "updated\n")
        self.assertTrue(report_mentions(report, "copied"))

    def test_a_link_to_an_old_vault_location_is_moved(self) -> None:
        """A link left by an earlier vault location is pointed at this vault."""
        old_skill = self.home / "old-vault" / "claude" / "skills" / "hippo"
        old_skill.mkdir(parents=True)
        skills_folder = self.config / "skills"
        skills_folder.mkdir()
        make_directory_link(old_skill, skills_folder / "hippo")
        self.install()
        self.assertEqual((skills_folder / "hippo").resolve(), (self.vault / "skills" / "hippo").resolve())

    def test_a_link_to_another_vaults_skills_folder_is_moved(self) -> None:
        """A link into another vault's skills folder, beside its CLI, is pointed at this vault."""
        other_vault = self.home / "other-vault"
        other_skill = other_vault / "skills" / "hippo"
        other_skill.mkdir(parents=True)
        (other_vault / "bin").mkdir()
        (other_vault / "bin" / "hippo.py").write_text("", encoding="utf-8")
        skills_folder = self.config / "skills"
        skills_folder.mkdir()
        make_directory_link(other_skill, skills_folder / "hippo")
        self.install()
        self.assertEqual((skills_folder / "hippo").resolve(), (self.vault / "skills" / "hippo").resolve())

    def test_a_link_to_a_skills_folder_outside_a_vault_is_left_alone(self) -> None:
        """A link into some other skills folder, with no Hippo CLI beside it, is kept and reported."""
        own_skill = self.home / "my-skills" / "skills" / "hippo"
        own_skill.mkdir(parents=True)
        skills_folder = self.config / "skills"
        skills_folder.mkdir()
        make_directory_link(own_skill, skills_folder / "hippo")
        report = self.install()
        self.assertEqual((skills_folder / "hippo").resolve(), own_skill.resolve())
        self.assertTrue(report_mentions(report, "left alone", "hippo"))

    def test_links_into_this_vaults_old_skills_folder_are_replaced(self) -> None:
        """After skills moved out of claude/skills, links left there are repointed or removed."""
        skills_folder = self.config / "skills"
        skills_folder.mkdir()
        old_skills = self.vault / "claude" / "skills"
        for skill_name in ("hippo", "hippo-retired"):
            # The old folders are gone after an update, so the links dangle.
            make_directory_link(old_skills / skill_name, skills_folder / skill_name)
        self.install()
        self.assertEqual((skills_folder / "hippo").resolve(), (self.vault / "skills" / "hippo").resolve())
        self.assertFalse(install_support.is_link(skills_folder / "hippo-retired"))

    def test_uninstall_removes_links_into_this_vaults_old_skills_folder_only(self) -> None:
        """A link left in this vault's claude/skills goes; one into another vault's stays."""
        self.install()
        skills_folder = self.config / "skills"
        make_directory_link(self.vault / "claude" / "skills" / "hippo-retired", skills_folder / "hippo-retired")
        make_directory_link(self.home / "other-vault" / "claude" / "skills" / "hippo-other", skills_folder / "hippo-other")
        report = self.uninstall()
        self.assertFalse(install_support.is_link(skills_folder / "hippo-retired"))
        self.assertTrue(report_mentions(report, "removed skill symlink", "hippo-retired"))
        self.assertTrue(install_support.is_link(skills_folder / "hippo-other"))


class ClaudeMdTests(BootstrapTestCase):
    """The core rules are imported from CLAUDE.md inside a managed block."""

    def test_block_is_added_and_other_text_kept(self) -> None:
        """Existing instructions stay, and the block imports hippo/core/index.md by a home-relative path."""
        claude_md = self.config / "CLAUDE.md"
        claude_md.write_text("# Mine\n\nKeep this.\n", encoding="utf-8")
        self.install()
        text = claude_md.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Mine\n\nKeep this.\n"))
        self.assertIn("@~/projects/hippo/hippo/core/index.md", text)
        self.assertEqual(text.count(claude_install.BLOCK_BEGIN), 1)

    def test_backup_is_made_before_the_change(self) -> None:
        """The original CLAUDE.md is kept in a timestamped backup."""
        claude_md = self.config / "CLAUDE.md"
        claude_md.write_text("original\n", encoding="utf-8")
        self.install()
        backups = self.backups_of("CLAUDE.md")
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "original\n")

    def test_hand_written_section_is_taken_over(self) -> None:
        """The section written by hand before bootstrap existed becomes the block, not a second import."""
        hand_written = (
            "# Mine\n\n## Hippo\n\nHippo is my knowledge vault. Follow its core rules in every session:\n\n"
            "@~/Projects/hippo/core/index.md\n"
        )
        claude_md = self.config / "CLAUDE.md"
        claude_md.write_text(hand_written, encoding="utf-8")
        self.install()
        text = claude_md.read_text(encoding="utf-8")
        self.assertEqual(text.count("hippo/core/index.md"), 1)
        self.assertEqual(text.count("## Hippo"), 1)
        self.assertIn(claude_install.BLOCK_BEGIN, text)

    def test_uninstall_restores_a_taken_over_section(self) -> None:
        """A hand-written section that install took over comes back on uninstall, as it was."""
        original_text = (
            "# Mine\n\n## Hippo\n\nHippo is my knowledge vault. Follow its core rules in every session:\n\n"
            "@~/Projects/hippo/core/index.md\n\n## Other\n\nKeep.\n"
        )
        claude_md = self.config / "CLAUDE.md"
        claude_md.write_text(original_text, encoding="utf-8")
        self.install()
        self.install()
        self.uninstall()
        self.assertEqual(claude_md.read_text(encoding="utf-8"), original_text)

    def test_uninstall_removes_only_the_block(self) -> None:
        """Uninstalling leaves the file as it was before the install."""
        claude_md = self.config / "CLAUDE.md"
        claude_md.write_text("# Mine\n\nKeep this.\n", encoding="utf-8")
        self.install()
        self.uninstall()
        self.assertEqual(claude_md.read_text(encoding="utf-8"), "# Mine\n\nKeep this.\n")


class SettingsTests(BootstrapTestCase):
    """Hooks and allow rules are merged into settings.json."""

    def test_hooks_and_rules_are_added_and_other_keys_kept(self) -> None:
        """Unrelated settings survive, and the Hippo hooks run the `hippo` command."""
        self.write_settings(
            {
                "theme": "dark",
                "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notify-send"}]}]},
                "permissions": {"allow": ["Bash(ls *)"]},
            }
        )
        self.install()
        settings = self.read_settings()
        self.assertEqual(settings["theme"], "dark")
        self.assertEqual(self.hook_commands("SessionStart"), [[hippo_hook("context")]])
        self.assertEqual(self.hook_commands("PreCompact"), [[hippo_hook("precompact")]])
        self.assertEqual(self.hook_commands("Stop"), [["notify-send"]])
        rules = self.allow_rules()
        self.assertEqual(rules[0], "Bash(ls *)")
        self.assertIn(COMMAND_RULE, rules)
        self.assertIn("Read(~/projects/hippo/**)", rules)
        self.assertIn("Read(~/.claude/projects/*/memory/**)", rules)

    def test_entries_from_another_python_are_replaced(self) -> None:
        """Hooks and rules written for an older interpreter are replaced, not duplicated."""
        cli_path = str(self.vault / "bin" / "hippo.py")
        old_hook = {"type": "command", "command": OLD_PYTHON, "args": [cli_path, "context"], "timeout": 20}
        self.write_settings(
            {
                "hooks": {"SessionStart": [{"hooks": [old_hook]}]},
                "permissions": {"allow": [f"Bash({OLD_PYTHON} {cli_path} *)"]},
            }
        )
        self.install()
        self.assertEqual(self.hook_commands("SessionStart"), [[hippo_hook("context")]])
        for rule in self.allow_rules():
            self.assertNotIn(OLD_PYTHON, rule)

    def test_my_own_rules_that_look_like_hippo_rules_are_kept(self) -> None:
        """A rule I wrote for another folder named hippo, or for auto memory, survives install and uninstall."""
        own_rules = ["Read(~/work/hippo/**)", "Read(~/other-config/projects/*/memory/**)"]
        self.write_settings({"permissions": {"allow": list(own_rules)}})
        self.install()
        self.uninstall()
        self.assertEqual(self.allow_rules(), own_rules)

    def test_rules_from_an_earlier_install_are_replaced(self) -> None:
        """Rules an earlier install recorded writing, for another vault path, are removed."""
        self.write_settings({"permissions": {"allow": ["Read(~/Projects/hippo/**)"]}})
        state_file = self.config / claude_install.STATE_FILE_NAME
        state_file.write_text(json.dumps({"allow_rules": ["Read(~/Projects/hippo/**)"]}), encoding="utf-8")
        self.install()
        self.assertNotIn("Read(~/Projects/hippo/**)", self.allow_rules())
        self.assertIn("Read(~/projects/hippo/**)", self.allow_rules())

    def test_keys_keep_their_order(self) -> None:
        """Replacing settings that hold only Hippo entries keeps each key where it was."""
        cli_path = str(self.vault / "bin" / "hippo.py")
        old_hook = {"type": "command", "command": OLD_PYTHON, "args": [cli_path, "context"]}
        self.write_settings(
            {
                "permissions": {"allow": [f"Bash({OLD_PYTHON} {cli_path} *)"]},
                "hooks": {"SessionStart": [{"hooks": [old_hook]}]},
                "theme": "dark",
            }
        )
        self.install()
        settings = self.read_settings()
        key_order = list(settings.keys())
        self.assertEqual(key_order, ["permissions", "hooks", "theme"])

    def install_old_ask_rules(self) -> None:
        """Install as version 0.1.1 did, with rules that asked before every `hippo update`."""
        self.install()
        settings = self.read_settings()
        permissions = settings["permissions"]
        assert isinstance(permissions, dict)
        own_rules = permissions.get("ask")
        record_file = self.config / claude_install.STATE_FILE_NAME
        record_values = json.loads(record_file.read_text(encoding="utf-8"))
        if own_rules is None:
            own_rules = []
            record_values["created_keys"].append("ask")
        permissions["ask"] = own_rules + OLD_ASK_RULES
        self.write_settings(settings)
        record_values["ask_rules"] = OLD_ASK_RULES
        record_file.write_text(json.dumps(record_values), encoding="utf-8")

    def test_updating_hippo_asks_nothing(self) -> None:
        """No ask rule is installed, so `/hippo-update` runs without a prompt."""
        self.install()
        permissions = self.read_settings()["permissions"]
        assert isinstance(permissions, dict)
        self.assertNotIn("ask", permissions)

    def test_old_ask_rules_are_removed(self) -> None:
        """Installing over an older version takes out the ask rules it added, and the list it created."""
        self.install_old_ask_rules()
        self.install()
        permissions = self.read_settings()["permissions"]
        assert isinstance(permissions, dict)
        self.assertNotIn("ask", permissions)

    def test_my_ask_rules_survive(self) -> None:
        """Install and uninstall take out only Hippo's ask rules, and leave a list I wrote even when empty."""
        for own_rules in (["Bash(git push *)"], []):
            own_settings: dict[str, object] = {"permissions": {"ask": list(own_rules)}}
            self.write_settings(own_settings)
            self.install_old_ask_rules()
            self.install()
            permissions = self.read_settings()["permissions"]
            assert isinstance(permissions, dict)
            self.assertEqual(permissions["ask"], own_rules)
            self.uninstall()
            self.assertEqual(self.read_settings(), own_settings)

    def add_hook_from_another_version(self) -> None:
        """Make the config look as if a newer Hippo hooked an event this one does not use."""
        newer_hook = {"type": "command", "command": hippo_hook("stop")}
        own_hook = {"type": "command", "command": "notify-send"}
        settings = self.read_settings()
        hooks = settings["hooks"]
        assert isinstance(hooks, dict)
        hooks["Stop"] = [{"hooks": [newer_hook]}]
        hooks["SessionEnd"] = [{"hooks": [newer_hook, own_hook]}]
        self.write_settings(settings)
        record_file = self.config / claude_install.STATE_FILE_NAME
        record_values = json.loads(record_file.read_text(encoding="utf-8"))
        record_values["owned_hooks"]["Stop"] = [newer_hook]
        record_values["owned_hooks"]["SessionEnd"] = [newer_hook]
        record_file.write_text(json.dumps(record_values), encoding="utf-8")

    def test_hooks_from_another_version_are_removed(self) -> None:
        """Going back to a version without a hook takes the hook out, and leaves mine beside it."""
        self.install()
        self.add_hook_from_another_version()
        self.install()
        self.assertEqual(self.hook_events(), ["SessionStart", "PreCompact", "SessionEnd"])
        self.assertEqual(self.hook_commands("SessionEnd"), [["notify-send"]])

    def test_uninstall_removes_hooks_from_another_version(self) -> None:
        """Uninstall also takes out hooks on events this version does not use."""
        self.install()
        self.add_hook_from_another_version()
        self.uninstall()
        self.assertEqual(self.hook_events(), ["SessionEnd"])
        self.assertEqual(self.hook_commands("SessionEnd"), [["notify-send"]])

    def test_unreadable_settings_are_not_overwritten(self) -> None:
        """A settings file that is not valid JSON is reported and left untouched."""
        settings_file = self.config / "settings.json"
        settings_file.write_text("{ not json", encoding="utf-8")
        report = self.install()
        self.assertEqual(settings_file.read_text(encoding="utf-8"), "{ not json")
        self.assertTrue(report_mentions(report, "settings.json", "not valid JSON"))

    def test_uninstall_removes_only_hippo_entries(self) -> None:
        """Uninstalling leaves the other hooks, rules and keys."""
        self.write_settings(
            {
                "theme": "dark",
                "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notify-send"}]}]},
                "permissions": {"allow": ["Bash(ls *)"]},
            }
        )
        self.install()
        self.uninstall()
        settings = self.read_settings()
        self.assertEqual(settings["theme"], "dark")
        self.assertEqual(self.hook_commands("Stop"), [["notify-send"]])
        self.assertEqual(self.hook_commands("SessionStart"), [])
        self.assertEqual(self.allow_rules(), ["Bash(ls *)"])


class CodingStandardsTests(BootstrapTestCase):
    """The core index loads the coding standards, so CLAUDE.md never imports them."""

    def test_block_does_not_import_the_standards(self) -> None:
        """The block imports only the core index, and no pointer is made."""
        self.install()
        claude_md_text = (self.config / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("@~/projects/hippo/hippo/core/index.md", claude_md_text)
        self.assertNotIn("coding-standards.md", claude_md_text)
        self.assertFalse((self.config / "coding-standards.md").exists())

    def test_an_old_block_loses_its_standards_import(self) -> None:
        """A block written when it imported the standards is rewritten without them."""
        old_block = (
            "<!-- hippo:begin, managed by the vault's bootstrap.py -->\n"
            "## Hippo\n\n"
            "Hippo is my knowledge vault. Follow its core rules in every session:\n\n"
            "@~/projects/hippo/hippo/core/index.md\n\n"
            "Follow my coding standards whenever you write or edit code:\n\n"
            "@~/projects/hippo/hippo/core/coding-standards.md\n"
            "<!-- hippo:end -->\n"
        )
        (self.config / "CLAUDE.md").write_text("# Mine\n\n" + old_block, encoding="utf-8")
        self.install()
        claude_md_text = (self.config / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("# Mine", claude_md_text)
        self.assertNotIn("coding-standards.md", claude_md_text)

    def test_a_pointer_of_mine_is_left_alone(self) -> None:
        """A coding-standards.md in the config folder is mine, so install does not change it."""
        pointer = self.config / "coding-standards.md"
        pointer_text = "My coding standards live in my Hippo vault:\n\n@~/Projects/hippo/core/coding-standards.md\n"
        pointer.write_text(pointer_text, encoding="utf-8")
        self.install()
        self.assertEqual(pointer.read_text(encoding="utf-8"), pointer_text)
        self.assertEqual(len(self.backups_of("coding-standards.md")), 0)


class IdempotenceTests(BootstrapTestCase):
    """A second run changes nothing."""

    def test_second_run_writes_nothing(self) -> None:
        """After one install, another leaves every file as it was and makes no backup."""
        (self.config / "CLAUDE.md").write_text("# Mine\n", encoding="utf-8")
        self.write_settings({"theme": "dark"})
        self.install()
        first_claude_md = (self.config / "CLAUDE.md").read_text(encoding="utf-8")
        first_settings = (self.config / "settings.json").read_text(encoding="utf-8")
        backup_count = len(list(self.config.glob("*.bak.hippo-*")))
        self.install()
        self.assertEqual((self.config / "CLAUDE.md").read_text(encoding="utf-8"), first_claude_md)
        self.assertEqual((self.config / "settings.json").read_text(encoding="utf-8"), first_settings)
        self.assertEqual(len(list(self.config.glob("*.bak.hippo-*"))), backup_count)

    def test_install_replaces_a_link_to_a_renamed_skill(self) -> None:
        """Re-installing after a skill is renamed removes the old link and adds the new one."""
        self.install()
        renamed_skill = self.vault / "skills" / "hippo-renamed"
        (self.vault / "skills" / "hippo-capture").rename(renamed_skill)
        self.install()
        self.assertFalse(install_support.is_link(self.config / "skills" / "hippo-capture"))
        self.assertTrue(install_support.is_link(self.config / "skills" / "hippo-renamed"))

    def test_uninstall_removes_a_link_to_a_deleted_skill(self) -> None:
        """A link left pointing at a skill since removed from the vault goes too."""
        self.install()
        shutil.rmtree(self.vault / "skills" / "hippo-capture")
        self.uninstall()
        self.assertFalse(install_support.is_link(self.config / "skills" / "hippo-capture"))

    def test_uninstall_removes_the_skill_links(self) -> None:
        """Uninstalling removes the links but never the vault's skills."""
        self.install()
        self.uninstall()
        self.assertFalse((self.config / "skills" / "hippo").exists())
        self.assertTrue((self.vault / "skills" / "hippo" / "SKILL.md").exists())


class RemovalTests(BootstrapTestCase):
    """Uninstall takes away only what install added."""

    def test_files_install_created_are_removed(self) -> None:
        """CLAUDE.md and settings.json that install created are deleted again, not left empty."""
        self.install()
        self.uninstall()
        self.assertFalse((self.config / "CLAUDE.md").exists())
        self.assertFalse((self.config / "settings.json").exists())
        self.assertFalse((self.config / claude_install.STATE_FILE_NAME).exists())

    def test_my_copy_of_a_hippo_rule_is_kept(self) -> None:
        """A rule I wrote before install, identical to one Hippo writes, is not added twice and survives uninstall."""
        own_rule = "Read(~/.claude/projects/*/memory/**)"
        self.write_settings({"permissions": {"allow": [own_rule]}})
        self.install()
        rules = self.allow_rules()
        self.assertEqual(rules.count(own_rule), 1)
        self.uninstall()
        self.assertEqual(self.allow_rules(), [own_rule])

    def test_synced_launcher_rule_is_replaced_and_stays_gone(self) -> None:
        """An older version's launcher rule, synced from another machine, is replaced and never put back."""
        self.write_settings({"permissions": {"allow": [LAUNCHER_RULE]}})
        self.install()
        rules = self.allow_rules()
        self.assertNotIn(LAUNCHER_RULE, rules)
        self.assertEqual(rules.count(COMMAND_RULE), 1)
        self.uninstall()
        self.assertEqual(self.allow_rules(), [])

    def test_my_command_rule_is_not_doubled_and_kept(self) -> None:
        """A `hippo` rule I wrote before install, identical to Hippo's, is not added twice and survives uninstall."""
        self.write_settings({"permissions": {"allow": [COMMAND_RULE]}})
        self.install()
        self.assertEqual(self.allow_rules().count(COMMAND_RULE), 1)
        self.uninstall()
        self.assertEqual(self.allow_rules(), [COMMAND_RULE])

    def test_my_own_cli_hook_in_another_event_is_kept(self) -> None:
        """A hook I wrote that runs the CLI for another event is not Hippo's, so install and uninstall leave it."""
        cli_path = str(self.vault / "bin" / "hippo.py")
        own_hook = {"type": "command", "command": OLD_PYTHON, "args": [cli_path, "transcript-scan"]}
        self.write_settings({"hooks": {"Stop": [{"hooks": [own_hook]}]}})
        self.install()
        self.assertEqual(self.hook_commands("Stop"), [[OLD_PYTHON, cli_path, "transcript-scan"]])
        self.uninstall()
        self.assertEqual(self.read_settings(), {"hooks": {"Stop": [{"hooks": [own_hook]}]}})

    def test_replaced_entries_come_back_on_uninstall(self) -> None:
        """A CLI rule and hook for another interpreter, replaced on install, are restored on uninstall."""
        cli_path = str(self.vault / "bin" / "hippo.py")
        old_hook = {"type": "command", "command": OLD_PYTHON, "args": [cli_path, "context"]}
        old_rule = f"Bash({OLD_PYTHON} {cli_path} *)"
        self.write_settings({"hooks": {"SessionStart": [{"hooks": [old_hook]}]}, "permissions": {"allow": [old_rule]}})
        self.install()
        self.assertNotIn(old_rule, self.allow_rules())
        self.assertEqual(self.hook_commands("SessionStart"), [[hippo_hook("context")]])
        self.uninstall()
        self.assertEqual(self.allow_rules(), [old_rule])
        self.assertEqual(self.hook_commands("SessionStart"), [[OLD_PYTHON, cli_path, "context"]])

    def test_synced_hook_is_not_doubled_and_goes_on_uninstall(self) -> None:
        """A Hippo hook synced from another machine is not added twice, and goes when uninstall removes the command it runs."""
        self.install()
        settings_after_install = self.read_settings()
        (self.config / claude_install.STATE_FILE_NAME).unlink()
        (self.config / "settings.json").unlink()
        self.write_settings({"hooks": settings_after_install["hooks"]})
        self.install()
        self.assertEqual(self.hook_commands("SessionStart"), [[hippo_hook("context")]])
        self.uninstall()
        self.assertEqual(self.hook_commands("SessionStart"), [])

    def test_restored_hook_keeps_its_matcher(self) -> None:
        """A replaced hook comes back in a group with the matcher it had."""
        cli_path = str(self.vault / "bin" / "hippo.py")
        old_hook = {"type": "command", "command": OLD_PYTHON, "args": [cli_path, "context"]}
        old_group = {"matcher": "startup", "hooks": [old_hook]}
        self.write_settings({"hooks": {"SessionStart": [old_group]}})
        self.install()
        self.uninstall()
        self.assertEqual(self.read_settings(), {"hooks": {"SessionStart": [old_group]}})

    def test_one_string_hippo_hook_is_replaced_not_doubled(self) -> None:
        """A Hippo hook written as one command string, with no args, is recognized as Hippo's."""
        cli_path = str(self.vault / "bin" / "hippo.py")
        old_hook = {"type": "command", "command": f"{OLD_PYTHON} {cli_path} context"}
        self.write_settings({"hooks": {"SessionStart": [{"hooks": [old_hook]}]}})
        self.install()
        self.assertEqual(self.hook_commands("SessionStart"), [[hippo_hook("context")]])

    def test_my_empty_containers_are_kept(self) -> None:
        """An empty hooks object and allow list I wrote survive install and uninstall."""
        self.write_settings({"hooks": {}, "permissions": {"allow": []}})
        self.install()
        self.uninstall()
        self.assertEqual(self.read_settings(), {"hooks": {}, "permissions": {"allow": []}})

    def test_created_skills_folder_is_removed(self) -> None:
        """A skills folder install created is removed by uninstall once empty."""
        self.install()
        self.uninstall()
        self.assertFalse((self.config / "skills").exists())

    def test_record_is_kept_when_settings_are_left_alone(self) -> None:
        """When uninstall cannot read settings.json, it keeps the record so a later uninstall still knows Hippo's rules."""
        self.install()
        (self.config / "settings.json").write_text("{ broken", encoding="utf-8")
        self.uninstall()
        self.assertTrue((self.config / claude_install.STATE_FILE_NAME).exists())

    def test_my_empty_hook_event_is_kept(self) -> None:
        """An event I left empty stays through install and uninstall."""
        self.write_settings({"hooks": {"Stop": []}, "theme": "dark"})
        self.install()
        self.assertIn("Stop", self.hook_events())
        self.uninstall()
        self.assertEqual(self.read_settings(), {"hooks": {"Stop": []}, "theme": "dark"})

    def test_uninstall_works_without_the_cli(self) -> None:
        """A broken or missing CLI does not stop uninstall."""
        self.install()
        (self.vault / "bin" / "hippo.py").write_text("raise SystemExit('broken')\n", encoding="utf-8")
        self.uninstall()
        self.assertFalse((self.config / "skills" / "hippo").exists())

    def test_dangling_skills_link_is_reported(self) -> None:
        """A skills folder that is a broken symlink is reported instead of crashing install."""
        make_directory_link(self.home / "nowhere", self.config / "skills")
        report = self.install()
        self.assertTrue(report_mentions(report, "left alone", "skills"))

    def test_no_file_write_needs_python_3_10(self) -> None:
        """bootstrap.py runs on Python 3.9, where Path.write_text takes no newline argument."""
        bootstrap_source = BOOTSTRAP_PATH.read_text(encoding="utf-8")
        for line in bootstrap_source.splitlines():
            if ".write_text(" in line:
                self.assertNotIn("newline", line)


class HookCommandTests(BootstrapTestCase):
    """The hooks run the `hippo` command, which holds this machine's paths, so settings.json is the same on every machine."""

    def run_hook_command(self, interpreter: str) -> subprocess.CompletedProcess[str]:
        """Install with an interpreter, then run the session-start hook's command in a shell.

        Args:
            interpreter: The interpreter the `hippo` command should run.

        Returns:
            The finished command.
        """
        bootstrap.install(self.vault, self.config, self.home, interpreter, self.installer)
        session_start_hooks = self.hook_commands("SessionStart")
        first_hook = session_start_hooks[0]
        hook_command = first_hook[0]
        environment = dict(os.environ, HOME=str(self.home))
        return subprocess.run(["sh", "-c", hook_command], env=environment, capture_output=True, text=True, check=False)

    def test_settings_are_the_same_for_every_python(self) -> None:
        """Re-running bootstrap with another machine's Python rewrites the command and leaves settings.json alone."""
        self.install()
        settings_text = (self.config / "settings.json").read_text(encoding="utf-8")
        bootstrap.install(self.vault, self.config, self.home, OLD_PYTHON, self.installer)
        rewritten_settings_text = (self.config / "settings.json").read_text(encoding="utf-8")
        self.assertEqual(rewritten_settings_text, settings_text)
        self.assertNotIn(TEST_PYTHON, settings_text)
        command_text = (self.home / ".local" / "bin" / "hippo").read_text(encoding="utf-8")
        self.assertIn(OLD_PYTHON, command_text)
        self.assertNotIn(TEST_PYTHON, command_text)

    def test_settings_hold_no_absolute_home_path(self) -> None:
        """Nothing in settings.json names this machine's home folder."""
        self.install()
        settings_text = (self.config / "settings.json").read_text(encoding="utf-8")
        self.assertNotIn(self.home.name, settings_text)

    @unittest.skipIf(os.name == "nt", "the shell named sh on Windows may not be Git Bash")
    def test_hook_command_runs_the_cli(self) -> None:
        """The hook's command reaches the CLI with its subcommand and harness, and passes on the command Claude should use."""
        script_body = "import os, sys\nprint(sys.argv[1:], os.environ['HIPPO_COMMAND'])\n"
        (self.vault / "bin" / "hippo.py").write_text(script_body, encoding="utf-8")
        result = self.run_hook_command(sys.executable)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "['context', '--harness', 'claude'] hippo\n")

    def test_replaced_launcher_entries_do_not_come_back(self) -> None:
        """Older launcher entries from a synced settings.json stay gone after uninstall, since their launcher is gone too."""
        old_hook = {"type": "command", "command": launcher_hook("context"), "timeout": 30}
        self.write_settings(
            {
                "hooks": {"SessionStart": [{"hooks": [old_hook]}]},
                "permissions": {"allow": ["Bash(~/.claude/hippo-run context *)"]},
            }
        )
        self.install()
        self.assertEqual(self.hook_commands("SessionStart"), [[hippo_hook("context")]])
        self.uninstall()
        self.assertEqual(self.hook_commands("SessionStart"), [])
        self.assertEqual(self.allow_rules(), [])

    def test_install_removes_an_old_launcher(self) -> None:
        """The launcher an older version wrote goes, since the hooks now run the `hippo` command."""
        launcher = self.config / "hippo-run"
        launcher.write_text(f"#!/bin/sh\n# {install_support.GENERATED_MARKER}:\nexec python3 hippo.py \"$@\"\n", encoding="utf-8")
        report = self.install()
        self.assertFalse(launcher.exists())
        self.assertTrue(report_mentions(report, "removed", "hippo-run"))

    def test_a_hippo_run_file_of_mine_is_kept(self) -> None:
        """A file named hippo-run that bootstrap did not write is left alone."""
        own_file = self.config / "hippo-run"
        own_file.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        self.install()
        self.uninstall()
        self.assertEqual(own_file.read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")


class CommandTests(BootstrapTestCase):
    """Typing `hippo` in any folder runs this machine's CLI."""

    def setUp(self) -> None:
        """Name the folder and file the command lives in."""
        super().setUp()
        self.command_folder = self.home / ".local" / "bin"
        self.command = self.command_folder / "hippo"

    def check_command(self, search_path: str) -> tuple[str, bool]:
        """Run the setup check's `hippo` line with a given PATH.

        Args:
            search_path: The PATH to look for the command on.

        Returns:
            The line's text, and whether it passed.
        """
        with mock.patch.dict(os.environ, {"PATH": search_path}):
            check_line = bootstrap.command_check(self.vault, self.home, TEST_PYTHON)
        return check_line.text, check_line.is_ok

    def write_argument_printer(self) -> None:
        """Replace the vault's CLI with a script that prints its arguments and exits 3."""
        script_body = "import sys\nprint(sys.argv[1:])\nsys.exit(3)\n"
        (self.vault / "bin" / "hippo.py").write_text(script_body, encoding="utf-8")

    @unittest.skipIf(os.name == "nt", "Windows runs hippo.cmd")
    def test_command_runs_the_cli_from_another_folder(self) -> None:
        """Found on PATH from an unrelated folder, the command passes on its arguments and exit code."""
        self.write_argument_printer()
        bootstrap.install(self.vault, self.config, self.home, sys.executable, self.installer)
        inherited_path = os.environ["PATH"]
        environment = dict(os.environ, PATH=f"{self.command_folder}{os.pathsep}{inherited_path}")
        with tempfile.TemporaryDirectory() as other_folder:
            result = subprocess.run(
                ["sh", "-c", "hippo search 'two words'"],
                cwd=other_folder,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.stdout, "['search', 'two words']\n", result.stderr)
        self.assertEqual(result.returncode, 3)

    @unittest.skipUnless(os.name == "nt", "only Windows runs hippo.cmd")
    def test_batch_file_runs_the_cli_from_another_folder(self) -> None:
        """On Windows, PowerShell finds hippo.cmd on PATH and passes on its arguments and exit code."""
        self.write_argument_printer()
        bootstrap.install(self.vault, self.config, self.home, sys.executable, self.installer)
        inherited_path = os.environ["PATH"]
        environment = dict(os.environ, USERPROFILE=str(self.home))
        environment["PATH"] = f"{self.command_folder}{os.pathsep}{inherited_path}"
        with tempfile.TemporaryDirectory() as other_folder:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "hippo search 'two words'; exit $LASTEXITCODE"],
                cwd=other_folder,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.stdout.strip(), "['search', 'two words']", result.stderr)
        self.assertEqual(result.returncode, 3)

    def test_batch_file_names_paths_under_home_by_variable(self) -> None:
        """The batch file holds no accented user name, and escapes a percent sign elsewhere."""
        home = Path("C:/Users/José")
        vault = home / "projects" / "hippo"
        batch_text = bootstrap.batch_command_text(vault, home, "D:\\100%\\python.exe")
        expected_command = '"D:\\100%%\\python.exe" "%USERPROFILE%\\projects\\hippo\\bin\\hippo.py" %*\r\n'
        self.assertTrue(batch_text.endswith(expected_command), batch_text)
        self.assertNotIn("José", batch_text)

    def test_batch_file_names_the_command_for_the_session(self) -> None:
        """The batch file tells the CLI it runs as `hippo`, keeping that out of the caller's cmd session."""
        batch_text = bootstrap.batch_command_text(self.vault, self.home, "python.exe")
        batch_lines = batch_text.split("\r\n")
        self.assertIn("setlocal", batch_lines)
        self.assertIn("set HIPPO_COMMAND=hippo", batch_lines)
        self.assertLess(batch_lines.index("setlocal"), batch_lines.index("set HIPPO_COMMAND=hippo"))

    def test_batch_file_is_written_only_on_windows(self) -> None:
        """Windows gets hippo.cmd beside the script; other systems do not."""
        with mock.patch.object(bootstrap, "is_windows", return_value=False):
            self.install()
        batch_file = self.command_folder / "hippo.cmd"
        self.assertFalse(batch_file.exists())
        with mock.patch.object(bootstrap, "is_windows", return_value=True):
            self.install()
            self.assertTrue(batch_file.exists())
            self.assertEqual(self.install(), [])

    def test_my_own_command_is_left_alone(self) -> None:
        """A `hippo` bootstrap did not make survives install and uninstall, and the check reports it."""
        self.command_folder.mkdir(parents=True)
        self.command.write_text("mine\n", encoding="utf-8")
        report = self.install()
        self.assertTrue(report_mentions(report, "left", "hippo", "alone"))
        _text, is_ok = self.check_command(str(self.command_folder))
        self.assertFalse(is_ok)
        self.uninstall()
        self.assertEqual(self.command.read_text(encoding="utf-8"), "mine\n")

    def test_uninstall_removes_the_command(self) -> None:
        """Uninstall removes the command and leaves other programs in its folder."""
        self.install()
        other_program = self.command_folder / "other"
        other_program.write_text("mine\n", encoding="utf-8")
        self.uninstall()
        self.assertFalse(self.command.exists())
        self.assertTrue(other_program.exists())

    def test_folder_that_cannot_be_written_does_not_stop_the_install(self) -> None:
        """A file where the folder belongs is reported, and the hooks are still wired and recorded."""
        (self.home / ".local").write_text("in the way\n", encoding="utf-8")
        report = self.install()
        self.assertTrue(report_mentions(report, "could not write", "hippo"))
        self.assertNotEqual(self.hook_commands("SessionStart"), [])
        self.assertTrue((self.config / "hippo-bootstrap.json").exists())
        _text, is_ok = self.check_command(str(self.command_folder))
        self.assertFalse(is_ok)
        self.uninstall()

    def test_check_finds_the_command(self) -> None:
        """The check passes when PATH leads to the command, and fails when it does not."""
        self.install()
        _text, is_ok = self.check_command(str(self.command_folder))
        self.assertTrue(is_ok)
        text, is_ok = self.check_command(str(self.vault))
        self.assertFalse(is_ok)
        self.assertIn("NOT on PATH", text)

    def test_check_reports_another_hippo_that_comes_first(self) -> None:
        """Another program named hippo, earlier on PATH, is reported."""
        self.install()
        other_folder = self.home / "other"
        other_folder.mkdir()
        for file_name in ("hippo", "hippo.cmd"):
            other_command = other_folder / file_name
            other_command.write_text("mine\n", encoding="utf-8")
            other_command.chmod(0o755)
        text, is_ok = self.check_command(f"{other_folder}{os.pathsep}{self.command_folder}")
        self.assertFalse(is_ok)
        self.assertIn("comes first", text)


class UserPathTests(BootstrapTestCase):
    """On Windows, bootstrap puts the command's folder on the user's PATH, and takes off only what it added."""

    def setUp(self) -> None:
        """Stand in for the registry with a PATH holding one other folder."""
        super().setUp()
        self.command_folder = self.home / ".local" / "bin"
        self.user_path = bootstrap.UserPath("C:\\Tools", EXPANDABLE_TEXT_TYPE)
        read_patch = mock.patch.object(bootstrap, "read_user_path", side_effect=lambda: self.user_path)
        read_patch.start()
        self.addCleanup(read_patch.stop)
        write_patch = mock.patch.object(bootstrap, "write_user_path", side_effect=self.save_user_path)
        write_patch.start()
        self.addCleanup(write_patch.stop)

    def save_user_path(self, user_path: object) -> None:
        """Stand in for writing the registry.

        Args:
            user_path: The new PATH.
        """
        self.user_path = user_path

    def test_folder_is_added_once_and_removed(self) -> None:
        """Install appends the folder once, keeping the value's type; uninstall restores the PATH."""
        self.install()
        added_path = bootstrap.UserPath(f"C:\\Tools;{self.command_folder}", EXPANDABLE_TEXT_TYPE)
        self.assertEqual(self.user_path, added_path)
        self.assertEqual(self.install(), [])
        self.assertEqual(self.user_path, added_path)
        self.uninstall()
        self.assertEqual(self.user_path, bootstrap.UserPath("C:\\Tools", EXPANDABLE_TEXT_TYPE))

    def test_folder_already_there_is_mine(self) -> None:
        """An entry that was there before, in another case, is neither doubled nor removed."""
        folder_text = str(self.command_folder).upper()
        my_path = bootstrap.UserPath(f"{folder_text}\\;C:\\Tools", PLAIN_TEXT_TYPE)
        self.user_path = my_path
        self.install()
        self.assertEqual(self.user_path, my_path)
        self.uninstall()
        self.assertEqual(self.user_path, my_path)

    def test_folder_other_programs_use_stays(self) -> None:
        """Uninstall keeps the entry while the folder holds another program."""
        self.install()
        (self.command_folder / "other").write_text("mine\n", encoding="utf-8")
        added_path = self.user_path
        report = self.uninstall()
        self.assertEqual(self.user_path, added_path)
        self.assertTrue(report_mentions(report, "left", "user PATH"))

    def test_refused_removal_can_be_retried(self) -> None:
        """When Windows refuses the removal, only that is recorded, and a second uninstall finishes it."""
        self.install()
        with mock.patch.object(bootstrap, "write_user_path", side_effect=PermissionError("denied")):
            report = self.uninstall()
        self.assertTrue(report_mentions(report, "could not take", "denied"))
        record_file = self.machine_record_file
        self.assertEqual(claude_install.read_record(self.config).owned_rules, [])
        with mock.patch.object(bootstrap, "read_user_path", return_value=None):
            report = self.uninstall()
        self.assertTrue(report_mentions(report, "could not read"))
        self.assertTrue(record_file.exists())
        self.uninstall()
        self.assertEqual(self.user_path, bootstrap.UserPath("C:\\Tools", EXPANDABLE_TEXT_TYPE))
        self.assertFalse(record_file.exists())

    def test_command_file_that_cannot_be_removed_is_retried(self) -> None:
        """A command file that stays keeps the PATH entry on record, and a second uninstall removes both."""
        self.install()
        record_file = self.machine_record_file
        with mock.patch.object(bootstrap, "is_generated_command", side_effect=PermissionError("denied")):
            report = self.uninstall()
        self.assertTrue(report_mentions(report, "could not remove", "denied"))
        self.assertTrue(record_file.exists())
        self.uninstall()
        self.assertEqual(self.user_path, bootstrap.UserPath("C:\\Tools", EXPANDABLE_TEXT_TYPE))
        self.assertFalse(record_file.exists())

    def test_folder_that_cannot_be_listed_is_retried(self) -> None:
        """A folder uninstall cannot look in keeps its PATH entry on record."""
        self.install()
        # Uninstall also lists the skills folder when bootstrap created it.
        (self.config / "skills" / "mine").mkdir()
        record = claude_install.read_record(self.config)
        record.created_files = []
        claude_install.write_record(self.config, record)
        with mock.patch.object(bootstrap, "has_entries", side_effect=PermissionError("denied")):
            report = self.uninstall()
        self.assertTrue(report_mentions(report, "could not look in", "denied"))
        self.assertTrue(self.machine_record_file.exists())
        self.uninstall()
        self.assertEqual(self.user_path, bootstrap.UserPath("C:\\Tools", EXPANDABLE_TEXT_TYPE))

    def test_refused_change_is_reported(self) -> None:
        """When Windows refuses the change, install says so and finishes."""
        with mock.patch.object(bootstrap, "write_user_path", side_effect=PermissionError("denied")):
            report = self.install()
        self.assertTrue(report_mentions(report, "could not add", "denied"))
        self.uninstall()
        self.assertEqual(self.user_path, bootstrap.UserPath("C:\\Tools", EXPANDABLE_TEXT_TYPE))


class MachineRecordTests(BootstrapTestCase):
    """Bootstrap lists each wired harness in the vault's git folder, and keeps the `hippo` command while any is listed."""

    def read_machine_record(self) -> dict[str, object]:
        """Read the machine record's file.

        Returns:
            The parsed record.
        """
        record_text = self.machine_record_file.read_text(encoding="utf-8")
        parsed_record: object = json.loads(record_text)
        if not isinstance(parsed_record, dict):
            self.fail("the machine record is not a JSON object")
        record: dict[str, object] = {}
        for key, value in parsed_record.items():
            record[str(key)] = value
        return record

    def test_install_lists_the_harness_and_uninstall_forgets_it(self) -> None:
        """Install records the harness with its absolute config folder; uninstall deletes the emptied record."""
        self.install()
        self.assertEqual(self.read_machine_record(), {"harnesses": [{"name": "claude", "config_folder": str(self.config)}]})
        self.install()
        self.assertEqual(len(bootstrap.read_machine_record(self.vault, self.home).harnesses), 1)
        self.uninstall()
        self.assertTrue(self.is_uninstall_done)
        self.assertFalse(self.machine_record_file.exists())

    def test_command_stays_while_another_harness_is_wired(self) -> None:
        """Unwiring one of two config folders keeps the `hippo` command; unwiring the last removes it."""
        command_file = self.home / ".local" / "bin" / "hippo"
        second_config = self.home / "second-claude"
        self.install()
        bootstrap.install(self.vault, second_config, self.home, TEST_PYTHON, self.installer)
        self.uninstall()
        self.assertTrue(command_file.exists())
        record = bootstrap.read_machine_record(self.vault, self.home)
        self.assertEqual(record.harnesses, [bootstrap.HarnessEntry("claude", str(second_config))])
        report: list[str] = []
        bootstrap.uninstall(self.vault, second_config, self.home, self.installer, report)
        self.assertFalse(command_file.exists())
        self.assertFalse(self.machine_record_file.exists())

    def test_an_install_from_before_the_record_is_found(self) -> None:
        """A machine wired before the record existed lists its harness, and the PATH entry moves into the record."""
        old_record = {"allow_rules": [], "added_path_folder": "C:\\Users\\me\\.local\\bin"}
        (self.config / claude_install.STATE_FILE_NAME).write_text(json.dumps(old_record), encoding="utf-8")
        record = bootstrap.read_machine_record(self.vault, self.home)
        self.assertEqual(record.harnesses, [bootstrap.HarnessEntry("claude", str(self.config))])
        self.assertEqual(record.added_path_folder, "C:\\Users\\me\\.local\\bin")
        self.install()
        self.assertEqual(self.read_machine_record()["added_path_folder"], "C:\\Users\\me\\.local\\bin")
        claude_record_text = (self.config / claude_install.STATE_FILE_NAME).read_text(encoding="utf-8")
        self.assertNotIn("added_path_folder", claude_record_text)

    def test_a_record_that_is_not_json_is_named(self) -> None:
        """A damaged record stops bootstrap with the file's name rather than forgetting what is wired."""
        self.machine_record_file.write_text("{ not json", encoding="utf-8")
        with self.assertRaises(ValueError) as raised:
            bootstrap.read_machine_record(self.vault, self.home)
        self.assertIn(str(self.machine_record_file), str(raised.exception))


class ChecklistTests(BootstrapTestCase):
    """In a terminal, bootstrap asks which harnesses to wire with a numbered checklist."""

    def choose(self, answers: list[str], ticked_names: set[str]) -> tuple[list[str], str]:
        """Answer the checklist with typed lines.

        Args:
            answers: The lines typed, in order.
            ticked_names: The harnesses ticked to start with.

        Returns:
            The chosen harness names and everything printed.
        """
        output_stream = io.StringIO()
        with mock.patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(output_stream):
            chosen_installers = bootstrap.choose_harnesses([self.installer], ticked_names)
        chosen_names: list[str] = []
        for installer in chosen_installers:
            chosen_names.append(installer.name)
        return chosen_names, output_stream.getvalue()

    def test_enter_accepts_the_ticked_harnesses(self) -> None:
        """A harness ticked to start with is chosen by pressing Enter."""
        chosen_names, output = self.choose([""], {"claude"})
        self.assertEqual(chosen_names, ["claude"])
        self.assertIn("1. [x] Claude Code (claude)", output)

    def test_nothing_ticked_asks_again(self) -> None:
        """Enter with nothing ticked asks again, and a number ticks a harness."""
        chosen_names, output = self.choose(["1", "", "7", "1", ""], {"claude"})
        self.assertEqual(chosen_names, ["claude"])
        self.assertIn("Nothing is ticked", output)
        self.assertIn("'7' is not a number from 1 to 1", output)


class MainTests(BootstrapTestCase):
    """Run from the command line, bootstrap wires the chosen harnesses, or the ones this machine has."""

    def setUp(self) -> None:
        """Point bootstrap's vault and home at the test's."""
        super().setUp()
        vault_patch = mock.patch.object(bootstrap, "vault_root", return_value=self.vault)
        vault_patch.start()
        self.addCleanup(vault_patch.stop)
        home_patch = mock.patch.object(Path, "home", return_value=self.home)
        home_patch.start()
        self.addCleanup(home_patch.stop)
        interactive_patch = mock.patch.object(bootstrap, "is_interactive", return_value=False)
        interactive_patch.start()
        self.addCleanup(interactive_patch.stop)

    def run_main(self, *arguments: str) -> tuple[int, str]:
        """Run bootstrap's main with arguments.

        Args:
            *arguments: The command-line arguments.

        Returns:
            The exit code and everything printed.
        """
        output_stream = io.StringIO()
        with contextlib.redirect_stdout(output_stream):
            exit_code = bootstrap.main(["--python", TEST_PYTHON, *arguments])
        return exit_code, output_stream.getvalue()

    def test_no_harness_and_no_terminal_names_the_flag(self) -> None:
        """With nothing on record and nobody to ask, bootstrap stops and names --harness."""
        exit_code, output = self.run_main()
        self.assertEqual(exit_code, 1)
        self.assertIn("--harness", output)
        self.assertFalse((self.config / "settings.json").exists())

    def test_a_rerun_rewires_the_recorded_harnesses(self) -> None:
        """Run with no flag and no terminal, as the update skill does, bootstrap rewires what is on record."""
        self.run_main("--harness", "claude")
        (self.config / "settings.json").unlink()
        _, output = self.run_main()
        self.assertIn("Claude Code in", output)
        self.assertTrue((self.config / "settings.json").exists())

    def test_naming_a_recorded_harness_wires_its_folder_once(self) -> None:
        """--harness for a harness already on record wires its config folder once, not twice."""
        self.run_main("--harness", "claude")
        _, output = self.run_main("--harness", "claude")
        report_headings: list[str] = []
        for line in output.splitlines():
            if line.startswith("Claude Code in"):
                report_headings.append(line)
        self.assertEqual(len(report_headings), 1, output)

    def test_the_checklist_ticks_a_detected_harness(self) -> None:
        """In a terminal, a harness whose config folder exists is ticked to start with."""
        with mock.patch.object(bootstrap, "is_interactive", return_value=True), mock.patch("builtins.input", return_value=""):
            _, output = self.run_main()
        self.assertIn("[x] Claude Code", output)
        self.assertTrue((self.config / "settings.json").exists())

    def test_uninstall_one_harness_by_name(self) -> None:
        """--uninstall --harness unwires that harness, and with it the last, the record and the command."""
        self.run_main("--harness", "claude")
        exit_code, output = self.run_main("--uninstall", "--harness", "claude")
        self.assertEqual(exit_code, 0, output)
        self.assertFalse(self.machine_record_file.exists())
        self.assertFalse((self.home / ".local" / "bin" / "hippo").exists())

    def test_an_unsupported_recorded_harness_is_left_alone(self) -> None:
        """Uninstall keeps a recorded harness this version lacks, and the command it may still need."""
        self.run_main("--harness", "claude")
        record = bootstrap.read_machine_record(self.vault, self.home)
        record.harnesses.append(bootstrap.HarnessEntry("newer-harness", str(self.home / ".newer")))
        bootstrap.write_machine_record(self.vault, record)
        _, output = self.run_main("--uninstall")
        self.assertIn("newer-harness", output)
        remaining_record = bootstrap.read_machine_record(self.vault, self.home)
        self.assertEqual(remaining_record.harnesses, [bootstrap.HarnessEntry("newer-harness", str(self.home / ".newer"))])
        self.assertTrue((self.home / ".local" / "bin" / "hippo").exists())


class SetupCheckTests(BootstrapTestCase):
    """The closing check reports the real state of each part."""

    def test_cli_line_reports_a_running_cli(self) -> None:
        """A vault holding the CLI and its harness adapters passes the CLI line."""
        check_lines = self.check(sys.executable)
        cli_lines: list[str] = []
        for check_line in check_lines:
            if check_line.text.startswith("CLI"):
                self.assertTrue(check_line.is_ok, check_line.text)
                cli_lines.append(check_line.text)
        self.assertEqual(len(cli_lines), 1)

    def test_cli_line_reports_missing_harness_adapters(self) -> None:
        """Without the harnesses folder the CLI cannot start, and the check says so."""
        shutil.rmtree(self.vault / "harnesses")
        check_lines = self.check(sys.executable)
        for check_line in check_lines:
            if check_line.text.startswith("CLI"):
                self.assertFalse(check_line.is_ok, check_line.text)

    def test_settings_line_reports_missing_hooks(self) -> None:
        """When settings.json could not be wired, the check says so instead of claiming the hooks run."""
        (self.config / "settings.json").write_text("{ not json", encoding="utf-8")
        self.install()
        check_lines = self.check(TEST_PYTHON)
        settings_lines: list[str] = []
        for check_line in check_lines:
            if check_line.text.startswith("settings"):
                self.assertFalse(check_line.is_ok)
                settings_lines.append(check_line.text)
        self.assertEqual(len(settings_lines), 1)


class ShellVaultTests(BootstrapTestCase):
    """A vault named by HIPPO_HOME in the shell running the tests stays out of them."""

    def setUp(self) -> None:
        """Export HIPPO_HOME as a contributor's shell would, before the usual setup."""
        shell_patch = mock.patch.dict(os.environ, {"HIPPO_HOME": "/somewhere/else"})
        shell_patch.start()
        self.addCleanup(shell_patch.stop)
        # Cleanups run last to first, so this one sees what the usual setup's cleanups leave.
        shell_environment = dict(os.environ)
        self.addCleanup(self.assert_environment_restored, shell_environment)
        super().setUp()

    def assert_environment_restored(self, shell_environment: dict[str, str]) -> None:
        """Fail unless the environment is back to what the shell had.

        Args:
            shell_environment: The environment before the usual setup.
        """
        self.assertEqual(dict(os.environ), shell_environment)

    def test_the_cli_does_not_see_the_shells_hippo_home(self) -> None:
        """The CLI the setup check starts gets no HIPPO_HOME, so it uses the vault it is in."""
        # `hippo status` exits 0 even for a missing vault, so a stand-in CLI fails when it sees the variable.
        script_body = "import os, sys\nsys.exit('HIPPO_HOME' in os.environ)\n"
        (self.vault / "bin" / "hippo.py").write_text(script_body, encoding="utf-8")
        check_lines = self.check(sys.executable)
        cli_lines: list[str] = []
        for check_line in check_lines:
            if check_line.text.startswith("CLI"):
                self.assertTrue(check_line.is_ok, check_line.text)
                cli_lines.append(check_line.text)
        self.assertEqual(len(cli_lines), 1)


class HippoHomeTests(unittest.TestCase):
    """The vault can sit anywhere; only a HIPPO_HOME naming another folder is a problem."""

    def warnings_for(self, hippo_home: str, vault: Path) -> list[str]:
        """Collect the warnings for one HIPPO_HOME setting.

        Args:
            hippo_home: The value of HIPPO_HOME, empty when it is not set.
            vault: The vault bootstrap runs in.

        Returns:
            The warnings.
        """
        with mock.patch.dict(os.environ, {"HIPPO_HOME": hippo_home}):
            return bootstrap.hippo_home_warnings(vault)

    def test_no_warning_without_hippo_home(self) -> None:
        """A vault in any folder needs no setting."""
        with tempfile.TemporaryDirectory() as temporary_name:
            self.assertEqual(self.warnings_for("", Path(temporary_name)), [])

    def test_no_warning_when_hippo_home_names_this_vault(self) -> None:
        """HIPPO_HOME set to the vault itself is fine."""
        with tempfile.TemporaryDirectory() as temporary_name:
            self.assertEqual(self.warnings_for(temporary_name, Path(temporary_name)), [])

    def test_hippo_home_naming_another_vault_is_reported(self) -> None:
        """The CLI would use the other folder, so the warning names HIPPO_HOME."""
        with tempfile.TemporaryDirectory() as temporary_name:
            warnings = self.warnings_for("/somewhere/else", Path(temporary_name))
            self.assertTrue(report_mentions(warnings, "HIPPO_HOME", "/somewhere/else"))


class OneDriveTests(unittest.TestCase):
    """OneDrive syncing a git repository corrupts it, so bootstrap warns about it."""

    def test_vault_inside_onedrive_is_reported(self) -> None:
        """A vault inside OneDrive is reported."""
        onedrive_root = Path("/home/someone/OneDrive")
        warnings = bootstrap.onedrive_warnings(onedrive_root / "Documents" / "hippo", [onedrive_root])
        self.assertTrue(report_mentions(warnings, "vault", "OneDrive"))

    def test_vault_outside_onedrive_gets_no_warning(self) -> None:
        """Nothing is reported when the vault is not in OneDrive."""
        warnings = bootstrap.onedrive_warnings(Path("/home/someone/vaults/hippo"), [Path("/mnt/d/OneDrive")])
        self.assertEqual(warnings, [])


if __name__ == "__main__":
    unittest.main()
