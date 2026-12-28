# Hippo user manual

How to use Hippo day to day. `README.md` covers installing, and `GLOSSARY.md` defines each term.

## At a glance

Hippo is your knowledge vault: markdown files, called **nodes**, about you, your projects and your preferences, kept in a private git repo and synced between your machines. Claude Code reads it so you don't repeat yourself, and writes to it when you correct it or state something lasting.

**What runs on its own**

- Every session loads Hippo's core rules (`hippo/core/index.md`), your own rules (`hippo/core/my-rules.md`, which win where the two differ), what you said about yourself (`me.md`), your writing style (`style.md`) and your coding standards (`coding-standards.md`).
- Claude reads your workflow (`hippo/core/workflow.md`) before it first plans, commits or reviews work in a session, or chooses a skill.
- When Claude Code launches or resumes a session, a "Hippo loaded" line names the vault, the project hub of the repo you're in (if it has one) and the inbox count. Except on a resume, Claude also gets that hub and the titles of the nodes under it at each session start.
- On launch, the vault pulls any remote changes that fast-forward.
- Claude captures what you correct or state, and pushes each capture to your vault.
- Before a compaction, the summary lists anything not yet captured, so it isn't lost.

**What you do**

- Run `/hippo-ingest` about once a week.
- Approve or turn down what ingest and `/hippo-link` propose.
- Answer when a node conflicts with something you just said.

## How knowledge flows

1. **Capture.** You correct Claude or state a lasting preference. Claude writes one file into `inbox/` and tells you in one line: "Noted in Hippo: ...".
2. **Inbox.** Captures wait there. They aren't searched and change no node yet.
3. **Ingest.** `/hippo-ingest` proposes what to do with each capture: merge it into a node, make a new node, or discard it. Nothing changes until you approve.
4. **Use.** Later sessions find the node with `hippo search` and the `hippo` skill.

Each subject has exactly one node. A changed answer replaces the old one, and git keeps the history.

## Capturing

Claude captures without being asked when you:

- correct it, or repeat an instruction you already gave
- state a lasting preference, convention or fact ("I always", "from now on", "I prefer")
- make a decision whose reason the repo doesn't record
- make the same review comment twice

One-off instructions, anything the repo's own docs say, and secrets stay out. A capture that looks like a secret is refused.

To capture something in your own words, type `/hippo-capture <text>`.

**Titles name the subject, not the answer.** "Package manager for JS projects", never "Use pnpm". That way a later change of mind updates the same node.

**Changing your mind.** Just say the new answer. Claude records it as a reversal of the pending capture or node, and ingest replaces the old answer. Until you ingest, a new session can still read the old answer, so ingest soon after an important change.

**Checking and removing captures.** `hippo pending [terms]` lists what is waiting in the inbox. To drop a capture, say so at ingest, which records it in `archive/discarded.txt` so it isn't offered again. To drop one sooner, ask Claude to delete the inbox file, then commit and sync the deletion; deleting it only locally won't stick, since captures are pushed as soon as they are made.

## Finding things

- **Ask naturally.** When a task touches your preferences, a past decision or another project, Claude searches Hippo on its own.
- **Ask directly.** `/hippo <question>` answers with the node it used and its confidence.
- **From a terminal.** `hippo search <terms>` ranks your nodes above research. It matches whole words and their other forms (`repos` finds "repositories") but knows no synonyms, so use the words a node would use. `hippo neighbors <node>` shows a node's links, and `hippo tree` shows your hubs.

A node at confidence 5 or below is a lead, not a fact: Claude says so and checks it before relying on it.

## Ingesting: `/hippo-ingest`

Ingest turns the inbox into lasting knowledge. Only you can start it. It:

1. Syncs the vault and collects this machine's Claude Code auto memory as captures.
2. Plans what to do with each capture: merge into a node, add a new node or an item on a project hub, promote a firm global rule to the core file on its topic, or discard it.
3. Files new research under its hubs and links it to related nodes.
4. Re-checks low-confidence nodes and suggests hubs for topics that 3 or more nodes share.
5. Shows the whole plan as one numbered list and waits.
6. Applies what you approved, runs the checks, shows the diff, and commits after you approve it.

Answer the plan with "all", "none", the numbers to apply, or numbers with edits. A capture you turn down, or leave out of your answer, is discarded and not offered again. A proposed discard you refuse, and a conflict you leave undecided, stay in the inbox.

`/hippo-ingest --scan-transcripts` also looks through your recent sessions for corrections that were never captured, and asks which to keep. To keep a project's sessions out of that scan, add its folder name to the list in `config/my-settings/transcript-scan-excluded-projects.json`, such as `["client-work"]`.

## Linking nodes: `/hippo-link`

`/hippo-link`, or `/hippo-link <node or folder>`, suggests connections, each with a reason:

- **Links** between related nodes that aren't linked yet
- **Parents:** nodes that belong under an existing hub
- **Hubs:** a new hub for a topic 3 or more nodes share

Answer "all", "none" or the numbers to keep. What you turn down is not suggested again.

## Hubs

A hub is a node for one topic, in `hippo/hubs/`, that groups the nodes on it into a tree:

```
frontend-design (hub)
  layout (hub)
    grid-systems
  color-theory
```

A node joins a hub by naming it in its own `parent:` list, such as `parent: ["[[frontend-design]]"]`, and can have several parents. A node under a sub-hub names that sub-hub rather than the hubs above it, and still shows under them through the sub-hub. The hub doesn't list its children: `hippo tree frontend-design` builds the list, so it never goes stale. Ingest and `/hippo-link` propose new hubs as topics grow, and you approve each one. To start one by hand, copy `templates/hub.md`.

### Project hubs

A project hub is a hub with a `repo:` list. When a session starts in a repo whose remote or folder name is on that list, Claude gets the hub, and the "Hippo loaded" line names it. It holds only what the repo doesn't say: your intent, your preferences for that project, and links to the repo's own docs.

- To make one, ask Claude to create it from `templates/project.md`, with the repo's remote and folder name in `repo:`. Write the remote as `github.com/owner/repo`: it matches that exact repo, cloned over HTTPS or SSH.
- A rule for one project is captured with `--scope project --project <slug>` and lands on its hub at ingest.
- The repo's `GLOSSARY.md`, ADRs and other docs stay in the repo.

## Research

Research that isn't tied to one repo is kept as one node per topic in `hippo/research/`: the question, the short answer and the full report.

- `/hippo-research <question>` researches against primary sources in the background and saves the report.
- Claude reads what exists before researching, and saves substantial research when it's done. The next ingest files it under its hubs.
- After 30 days a topic is due for re-verification. Claude re-checks its sources before using it, unless you say "skip it".

Research is evidence, never your preference: it never overrides a node in your own words.

## Confidence

Every node carries a confidence from 1 to 10 and a one-line reason:

| Score | Evidence |
| --- | --- |
| 9–10 | Your own words, quoted; verified by running it; or the current primary official source |
| 8 | Primary source read directly, or consistent observation across your code |
| 6–7 | Agreeing reputable secondary sources, or one clear observation |
| 4–5 | One secondary source, community answers, or a reasonable inference |
| 1–3 | Unsourced, outdated, a guess, or contradicted |

The CLI refuses a score its evidence can't support. `hippo confidence --all` checks the whole vault.

## Your workflow skills

A skill of your own can carry a Hippo step, so Hippo is used whenever the skill runs. Which skills get one depends on how you work. For example:

- **A planning skill** searches Hippo before asking you a question, and captures a preference you reveal.
- **A coding skill** searches Hippo for your conventions on the language and libraries involved.
- **A review skill** checks the change against your coding standards, and captures a review comment you repeat.

[Prompt 1](README.md#prompt-1-set-up-hippo) in `README.md` reads your skills and suggests a step for each one that would benefit. For a skill that a plugin or another source updates, put the step in `hippo/core/my-rules.md` instead, since an update would overwrite your edit.

## CLI reference

Run `hippo <command>` in any folder. Arguments in `<>` are required, and those in `[]` are optional. Add `--help` to any command for its options.

| Command | What it does |
| --- | --- |
| `capture` | Write one capture into the inbox, then commit and push it |
| `pending [terms]` | List the captures and research waiting in the inbox |
| `search <terms>` | Ranked search over nodes and research |
| `neighbors <node>` | A node's links, backlinks, parent hubs and children |
| `tree [hub]` | The hub tree, plus nodes under no hub |
| `status` | Hippo's version, inbox size, sync state and research waiting for ingest |
| `sync` | Pull with a rebase, then push (only on `main`) |
| `lint` | Check links, frontmatter, sizes and secrets |
| `confidence [node]` | Check confidence scores against their evidence, for one node or the whole vault |
| `research-new`, `research-read`, `research-verify` | Save, read and re-verify research |
| `update [--check]` | Install the newest version, or only show its notes |
| `auto-memory`, `transcript-scan` | Used by ingest |
| `context`, `precompact`, `research-migrate` | Used by the hooks and updates |

In PowerShell and cmd, an argument containing `%`, `^` or `!` may arrive changed; Git Bash passes it through as typed.

## Setting up another machine

Clone your vault and run bootstrap in it. On Windows, use `py -3` in place of `python3`.

```
git clone <your vault's repository URL> hippo
cd hippo
python3 bootstrap.py
```

Bootstrap asks which agent harnesses to connect, then ends with a check. Fix any line that says NOT. Running it again is always safe.

- The vault can be in any folder. If you sync `~/.claude` between machines, keep the vault in the same folder on each, restore `~/.claude` before running bootstrap, and leave `hippo-bootstrap.json` out of the sync.
- Git's name and email must be set, since captures are commits.
- On Windows, keep the vault out of OneDrive, which corrupts git repos.
- To skip the checklist, name the harness: `python3 bootstrap.py --harness claude`.
- Where links aren't allowed, skills are copied instead; re-run bootstrap after each pull to refresh them.

## Updating Hippo

When a new version is out, the "Hippo loaded" line says so. Run `/hippo-update` to install it. It updates Hippo's own files, commits and pushes the change, and then shows you the release notes. It doesn't stop to ask you anything, unless commit rules in your own `CLAUDE.md` call for it. If the install fails, it puts the old version back.

An update never touches your nodes, inbox or archive, or the settings files in `config/my-settings/`. It does replace changes you made to Hippo's other files, including the rest of `config/`, whenever the new version changes the same file. The report names each one, and git history keeps your version. The one exception is a `.gitignore` you edited: it keeps your lines, so files you keep out of git are never committed, and the update adds back any line of Hippo's that is missing, above yours. A `.gitignore` you deleted comes back too.

The update stops before it changes anything if git doesn't track a Hippo file it would replace or remove, such as one you ignore, or if that file is a link to another file. This applies even if you never edited the file, since git has no copy to go back to. The update names the file and says what to do.

Update on one machine, then pull the vault and re-run bootstrap on the others.

Each time Claude Code launches or resumes a session, Hippo checks GitHub for a new version, waiting at most 3 seconds. When a check fails, such as when you're offline, the version the last successful check found is used. Once a new version is found, each launch or resume mentions it until you update. To stop the check, set `update_check` to `false` in `config/my-settings/update-check.json`. `/hippo-update` still works.

## Removing Hippo

`python3 bootstrap.py --uninstall` removes everything bootstrap added and restores what it replaced. Add `--harness claude` to disconnect one harness only. Your vault is never touched. The `hippo` command is removed with the last harness.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| No "Hippo loaded" line, or a "Hippo not loaded" line | Re-run `python3 bootstrap.py` and read its check. "Hippo not loaded" also names the cause. |
| A hook says `hippo` or `hippo-run` is not found | Run `python3 bootstrap.py` in the vault. This happens on a machine with copied settings but no `hippo` command yet, or with settings from an older version. |
| Hooks or `hippo` fail after a Python upgrade | Run `python3 bootstrap.py` in the vault. |
| `hippo` is not found in a terminal | Run bootstrap, then open a new terminal. If its check says `hippo` is NOT on `PATH`, add `~/.local/bin` to `PATH` in your shell profile. |
| "Hippo loaded" warns that some of Hippo's core files aren't loading | Run `hippo context` to see which. For core rules, re-run `python3 bootstrap.py`; it repoints the import in `CLAUDE.md`, usually needed after a pull that moved vault folders. |
| `hippo context` says one of your own core files isn't loading, such as the coding standards | Check that `hippo/core/index.md` still has the line it names, such as `@coding-standards.md`, that the file exists and is UTF-8 text, and that `CLAUDE.md` reaches the core index within four imports. If you have nothing to put in the file, leave it blank rather than deleting it. |
| `hippo sync` reports a conflict with remote commits | The vault is left as it was. Run `git pull --rebase`, fix the listed files, `git add` them, `git rebase --continue`, then `hippo sync`. |
| `hippo sync` reports a conflict with your uncommitted edits | Fix the conflicts marked in the listed files, then `hippo sync`. Your edits are also kept in `git stash list`. |
| `hippo sync` was skipped, or a capture was committed but not pushed | The vault is on a branch other than `main`. Merge it into `main`, check out `main`, and run `hippo sync`. |
| `hippo status` shows unpushed commits | A push failed or you were offline. Run `hippo sync`. |
| A session still uses an old answer | The correction is waiting in the inbox. Run `/hippo-ingest`. |
| Lint warns about an orphan node | Only a warning. `/hippo-link` can suggest links for it. |
| Lint reports two nodes with one title | Merge them at the next ingest. |

## Reporting a problem

If something in Hippo breaks, or you have an idea, open an issue at <https://github.com/jhigginsGH/hippo/issues/new/choose> and pick **Bug report** or **Idea or request**. Check the [troubleshooting](#troubleshooting) table first, since it may already have a fix.

A bug report asks for:

- What happened, what you expected, and the steps that led there.
- Any error message or traceback, copied as text.
- The output of `hippo status`, which includes your Hippo version.
- Your operating system, Python version and agent harness with its version.

Leave out anything private. Don't paste the contents of your nodes, captures or research, and trim any research topic names from the `hippo status` output. If you'd rather not share your user name, replace it in file paths with `<user>`.

## Rules of thumb

- Ingest weekly, and soon after changing your mind on something important.
- Say what you want in your own words; your quoted words are the strongest evidence.
- Keep secrets and anything belonging to an employer or client out of the vault. Keep its repo private, and treat it as if it could leak.
- Keep repo-specific docs in the repo. Hippo holds what is personal or shared across projects.
