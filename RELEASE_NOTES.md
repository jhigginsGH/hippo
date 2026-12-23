# Hippo 0.2.0

What you said about yourself and your writing style now loads into every session. From the next update on, updates install without stopping to ask you.

## Do this by hand

- **Set these two settings again if you changed them.** `update_check` and `transcript_scan_excluded_projects` have moved out of `config/settings.json`, and the values you set there no longer do anything. Once this version is installed, set them in their own files, commit the change and run `hippo sync`:
  - `config/my-settings/update-check.json`
  - `config/my-settings/transcript-scan-excluded-projects.json`

  Until you do, Hippo looks on GitHub for new versions, and `/hippo-ingest --scan-transcripts` reads every project's sessions, including ones you had excluded.
- **Check `core_line_budget` if you edited `config/settings.json`.** This update keeps your copy, and Claude merges the new version into it. The budget should now be at least 200, up from 150, because `me.md` and `style.md` count toward it.
- **Shorten `my-rules.md`, `me.md` or `style.md` if `hippo lint` says core is over its line budget.** You can also let `/hippo-ingest` propose what to move out.

## New

- **Your interview answers are always used.** `me.md` and `style.md` in `hippo/core/` load into every session, and Claude reads `workflow.md` before it plans, commits, reviews or picks a skill.
- **You're told when a core file isn't loading.** The warning at session start now covers your rules, `me.md` and `style.md` too. If you deleted one on purpose, add it back as a blank file to stop the warning.
- **Promoted rules go where they belong.** `/hippo-ingest` files a rule in the core file on its topic, and in `my-rules.md` only when it fits none.

## New from the next update on

This update still runs the old way, with its questions. After it:

- **`/hippo-update` runs from start to finish.** It installs, commits and pushes the new version, then shows you what changed. It stops to ask only where your own commit rules call for it, and puts the old version back if the install fails. `hippo update` no longer has a permission prompt of its own.
- **Updates replace the Hippo files a release changes, even ones you edited.** That includes `config/settings.json`. The report names each edited file it replaced, and git history keeps your version. If git has no copy of your edit, the update stops before it changes anything and says what to do.
- **Two kinds of file keep your changes.** Updates never replace a file in `config/my-settings/`, which holds the two settings above. A `.gitignore` you edited keeps your lines, and gets back any of Hippo's own that are missing, including ones you removed on purpose.

## Fixed

- `hippo lint` and `hippo confidence` no longer fail on a core file you left blank.
