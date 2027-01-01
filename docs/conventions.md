# Code conventions

How Hippo's code is written, for you or an agent working for you to read before changing it. [CONTRIBUTING.md](../CONTRIBUTING.md) covers the workflow: forks, branches, running the checks and pull requests.

Each section ends with what CI, the checks on your pull request, catches. Reviewers look for the rest.

## User settings

A setting belongs to the user when it records their own choice, such as whether Hippo looks for new versions.

**Give each user setting its own JSON file in `config/my-settings/`, holding one key.** An update adds a file that is missing and never replaces or removes one that exists, so a new version can add a setting without touching the user's choices. Two settings in one file would break that: the second could never reach a user who already has the file. For the same reason, a default you change later reaches only users who lack the file.

To add one, follow the update check:

1. Add the file, holding the default. `config/my-settings/update-check.json` holds `{"update_check": true}`. The whole folder is already [named as shipped](#new-files).
2. In `bin/hippo.py`, name its path and key in a `MySetting`, beside `UPDATE_CHECK_SETTING`.
3. Write a function that reads it with `read_my_setting`, as `is_update_check_on` does. When the file is missing, `read_my_setting` returns `None`, and your function returns the default the file ships with. When the value has the wrong type, your function raises a `HippoError`.
4. Where your function is called, decide what happens on that error, as described below.
5. Test the setting when it is changed, missing and unreadable, and describe it in `MANUAL.md`.

**Treat a file that exists but can't be read as an error, never as the default.** Otherwise a typing mistake would silently undo the user's choice. `read_my_setting` raises a `HippoError` for a file that is not valid JSON or lacks the key. Do whatever could not go against the user's choice, and tell them what is wrong with the file: an unreadable list of excluded projects stops the transcript scan, and an unreadable `update-check.json` skips the lookup.

CI: `tests/test_update.py` checks that an update adds a missing file in this folder and never replaces or removes one, which covers new settings too. Nothing checks that a setting has a file of its own, or that the code's default matches the file's.

## Hippo's own thresholds

Size budgets, reminder counts and limits such as how many results a search shows are Hippo's to tune, not the user's.

**Keep them together in `config/settings.json`, each with the same value in `DEFAULT_SETTINGS` in `bin/hippo.py`.** Read one with `setting_number`, which uses `DEFAULT_SETTINGS` for a value that is missing or not a whole number. A mismatch would make Hippo behave differently depending on whether the file is there.

These differ from user settings in two ways:

- An update replaces the file when the release changes it, even if the user edited it. That is why a user's own choice never goes here.
- A missing or mistyped value falls back to the default without an error, since no choice of the user's is lost.

Not every number belongs in the file. The confidence rules have their own, `config/confidence.json`, and a technical cap such as `MAXIMUM_DOWNLOAD_BYTES` stays a named constant beside the code that uses it.

CI: `scripts/test_core_files.py` fails when the file and `DEFAULT_SETTINGS` differ.

## Dependencies

**Use only Python's standard library, on Python 3.9 or newer, and make it work on Linux, macOS and Windows.** Users run Hippo with the Python they already have, with nothing to install. `write_text_with_lf` in `harnesses/install_support.py` shows the care this takes: `Path.write_text` can't set line endings until Python 3.10, so it uses `open` instead.

CI: the tests run on all three systems, on Python 3.9 and 3.13, with no packages installed.

## Harnesses

A harness is the agent program a session runs in, such as Claude Code.

**Put anything specific to one harness in its adapter, never in the CLI,** so each harness can be added or changed without affecting the others. The CLI asks the adapter instead: `resolve_model` calls `session_model()` without knowing where each harness records its model. `harnesses/base.py` defines what an adapter provides, `harnesses/claude/` is the one to copy, and `harnesses/__init__.py` and `harnesses/installers.py` say how to list a new one.

`bin/hippo.py` still breaks this rule in a few places, so a harness that differs from Claude Code there needs a change to the CLI too. Don't copy them:

- `walk_imports` follows `@` imports by Claude Code's rules.
- The session-start code reads the names Claude Code gives its hook input, such as `hook_event_name` in `is_session_start_hook`.
- `--harness` defaults to `claude`, for hooks written before the flag existed.

CI: the tests check that every installer has a matching adapter. Nothing catches harness code in the CLI.

## New files

**Name every new file as shipped or kept,** in `SHIPPED_PATHS` or `KEPT_PATHS` in `scripts/build_file_list.py`, so nothing reaches users' vaults by accident. An entry ending in a slash covers its whole folder, and `KEPT_PATHS` wins when both match. So a new file in `skills/`, `templates/`, `harnesses/`, `tests/` or `config/my-settings/` ships without a new entry, and one in `docs/` or `scripts/` stays here.

CI: `scripts/build_file_list.py --names` fails on a file that neither list covers. It can't tell that a file is covered by the wrong one.

## Tests

**Run the CLI against a throwaway vault, and never touch a real vault or harness setup.** Contributors run the tests on the machine where they use Hippo every day.

- For the CLI, extend `VaultTestCase` in `tests/support.py`. It makes a temporary git vault, points `HIPPO_HOME` and `CLAUDE_CONFIG_DIR` at temporary folders, and fixes the date. Call commands with `run_cli`.
- For bootstrap, extend `BootstrapTestCase` in `tests/test_bootstrap.py`, and call its `install`, `uninstall` and `check`, which pass a temporary home folder. It does not replace the real home folder, so a test that calls `bootstrap.main` goes in `MainTests`, which does. Anywhere else, it would point your own `hippo` command at the clone. It leaves `HIPPO_HOME` alone too, so clear that in a test that runs the real CLI.
- For updates, extend `UpdateTestCase` in `tests/test_update.py`, which answers every download from a `FakeReleaseServer`, so no test goes online.

Put a test of something that stays in this repository, such as `README.md` or a release script, in `scripts/`, since `tests/` ships to users' vaults. `scripts/test_core_files.py` is one.

CI: runs every test in `tests/` and `scripts/`. Nothing checks that a test stays in its temporary folder or offline.

## Personal data

**Use placeholders in examples, and split a made-up token in two,** so real personal data never hides among invented data. `someone@example.com` and `/home/me` pass the privacy scan, and so does `"ghp_" + "a1B2..."`, as in `scripts/test_scan_privacy.py`.

CI: `scripts/scan_privacy.py` fails on an email address, home-folder path or access token. The pre-commit hook runs the same scan. [CONTRIBUTING.md](../CONTRIBUTING.md#make-your-fork) says how to turn it on and how to allow a value that is meant to be public.

## Coding standards

Readability comes before brevity: a person should be able to read the code from top to bottom without unpacking clever expressions.

- **Give each meaningful step its own named variable instead of chaining calls,** so a reader sees the data at each stage. `current_date` in `bin/hippo.py` names `utc_moment`, then `local_moment`.
- **Use a plain `for` loop instead of a comprehension,** so each item and condition has a line of its own. `excluded_project_names` in `bin/hippo.py` builds its list this way.
- **Name each variable for exactly what it holds, without abbreviations,** so no one has to look up what it means: `loaded_line_count` in `walk_imports`, not `n`.
- **Give every function a Google-style docstring,** with `Args:`, `Returns:` and `Raises:` sections where they apply, so a caller needn't read the body. `read_my_setting` has all three. A few older functions lack `Raises:`.
- **Type every signature, and pass `mypy --strict` without `Any` or `# type: ignore`,** so mistakes show before the code runs. For a value of unknown shape, narrow it with `isinstance`, as `as_integer` in `bin/hippo.py` does.

CI: `mypy --strict` runs on `bin/hippo.py`, `bootstrap.py`, `harnesses/` and `scripts/`, and fails on an untyped signature. It doesn't cover `tests/`, and it accepts an explicit `Any` or a `# type: ignore` that hides a real error. Nothing checks the other rules.

## Docs

**Address the reader as "you" in `README.md` and `MANUAL.md`, and use the terms in `GLOSSARY.md`,** so the docs, the code and the agent call each thing by one name. Each glossary entry lists the words to avoid. The setup prompts in the README are the exception: they say "I" and "my", because the reader pastes them to their agent.

CI: nothing checks this.
