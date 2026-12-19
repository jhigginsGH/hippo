# Hippo

A personal knowledge vault for [Claude Code](https://code.claude.com). Hippo remembers your preferences, your decisions and what you have learned, so every session, in every project and on every machine, starts from what you already said.

- **It captures as you work.** Correct Claude, or say "from now on…", and it saves that.
- **You stay in charge.** What it captures waits in an inbox until you approve what becomes lasting knowledge.
- **It is yours.** The vault is plain markdown in your own private git repository. Hippo sends nothing anywhere else.

This repository is a template: you make your own private copy, which becomes your vault.

## Requirements

- Claude Code, on Linux, macOS or Windows
- Git, with your name and email set
- Python 3.9 or newer
- A GitHub account

## Install

1. **Make your vault.** On this page, choose **Use this template → Create a new repository**. Name it, choose **Private**, and create it. It must be private, since it will hold personal knowledge.

2. **Clone it** to wherever you want to keep it:

   ```
   git clone <your new repository's URL> hippo
   cd hippo
   ```

   On Windows, keep it out of OneDrive, which corrupts git repositories.

3. **Run bootstrap** in that folder:

   ```
   python3 bootstrap.py
   ```

   On Windows, run `py -3 bootstrap.py`. It asks which agent harnesses to connect to your vault, with the ones it finds already ticked: check that Claude Code shows `[x]` (typing its number ticks or unticks it), then press Enter. It ends with a check; fix any line that says NOT, or let Prompt 1 help. [What gets installed](#what-gets-installed) lists what it changes.

4. **Optionally, fit Hippo to your skills.** Start Claude Code in the same folder and paste [Prompt 1](#prompt-1-set-up-hippo). It checks your setup and adds Hippo steps to the skills you use.

5. **Start a new session** in the same folder and paste [Prompt 2](#prompt-2-fill-in-your-core). It interviews you, so Hippo knows you from the start.

Both prompts show you each change and wait for your approval. Copy one with the button at the top right of its box.

After that, work as usual. [MANUAL.md](MANUAL.md) explains day-to-day use. The one habit to form is running `/hippo-ingest` about once a week.

## Prompt 1: Set up Hippo

````text
Check Hippo, my personal knowledge vault, on this machine, and fit it to the way I work. This folder is the vault. I may already have run bootstrap.py, which installs it.

Rules for the whole task:

- Go through the steps in order. Finish one before starting the next.
- Show me every change outside this folder before you make it, and wait for my approval.
- Never overwrite or delete anything of mine without a backup.
- Explain things plainly. I may not know how Claude Code's skills and hooks work.
- If something fails and these steps do not cover it, stop and show me.

STEP 1: UNDERSTAND HIPPO

Read README.md, MANUAL.md, GLOSSARY.md and hippo/core/index.md in full. Tell me in a few sentences what Hippo will do in my sessions.

STEP 2: CHECK THE VAULT

Check each of these, and help me fix any that fails before going on:

1. This folder is a git repository, with a branch named `main` checked out and no uncommitted changes.
2. Its `origin` remote is my own repository, not jhigginsGH/hippo.
3. That repository is private. Use `gh repo view --json visibility` if `gh` is installed; otherwise ask me to look at its page on GitHub. If it is public, stop until I have made it private: the vault will hold personal knowledge.
4. `git config user.name` and `git config user.email` are set.
5. `git push --dry-run` works without asking for a password, since Hippo pushes by itself.
6. Python 3.9 or newer runs, as `python3` on Linux and macOS or `py -3` on Windows.

STEP 3: INSTALL

Find my Claude Code config folder: the CLAUDE_CONFIG_DIR environment variable if it is set, otherwise ~/.claude. If its CLAUDE.md already holds a block marked hippo:begin, bootstrap.py has run: say so, then check that `hippo status` runs and its Vault line names this folder, that the block imports this folder's hippo/core/index.md (the import may start with ~ for my home folder, and either line may use other slashes, drive-letter case or a symlink's real path; compare the folders they name), that settings.json in the config folder has session-start and pre-compaction hooks running hippo, and that the config folder's skills/ has every skill in the vault's skills/ folder, each as a link to it or as a copy holding a .hippo-bootstrap-copy file. If all four hold, tell me the two things below that happen without asking me, then go on to step 4. If any fails, tell me which, tell me the two things below that happen without asking me, then with my approval run bootstrap.py as the last paragraph of this step describes, to see its check and fix what it reports. Otherwise, tell me what bootstrap.py will change there:

- CLAUDE.md: a marked block that imports Hippo's core index, hippo/core/index.md, into every session. The index loads Hippo's rules, my own rules and my coding standards from the vault. If my CLAUDE.md also imports coding standards of my own, both load; Prompt 2 covers joining the two.
- settings.json: two hooks (at session start and before compaction) and permission rules, so that running Hippo's commands, and reading the vault and Claude Code's auto memory, need no prompt, except updating Hippo, which always asks.
- skills/: links to Hippo's skills.

It also adds a `hippo` command to ~/.local/bin, which holds this machine's paths and which the hooks run, and on Windows adds that folder to my PATH. It lists the harnesses it connected in .git/hippo-harnesses.json, which never leaves this machine, and records what it added in hippo-bootstrap.json in the config folder. It backs up each config file before changing it, and `bootstrap.py --uninstall` undoes everything.

Two things happen without asking me, so say so clearly: Hippo commits and pushes what it captures to my private vault, and it looks on GitHub for a new version at every session start. The second can be turned off with `update_check` in config/settings.json.

When I approve, run `python3 bootstrap.py --harness claude`, or `py -3 bootstrap.py --harness claude` on Windows: the flag answers the question it would ask me in a terminal. It ends with a check. If a line says NOT, fix the cause, with my approval, and run it again until none does. One exception: once you have added ~/.local/bin to PATH in my shell profile, the `command` line keeps saying NOT until I restart Claude Code from a new terminal, so go on without it.

STEP 4: FIND MY SKILLS

A skill is a folder holding a SKILL.md file; a command is a single markdown file. Look for mine in:

- the config folder's skills/ and commands/ folders
- .claude/skills/ and .claude/commands/ in any project I tell you about; ask me which
- installed plugins, to read only: the ones plugins/installed_plugins.json in the config folder lists, at the paths it gives. The rest of plugins/ is a catalog of ones I have not installed.

Leave out Hippo's own: `hippo` and everything starting with `hippo-`. Read each one in full, including files it points to, and work out which of these it is:

- MINE: I wrote it or copied it in, so I can edit it.
- UPSTREAM: something else maintains it and would overwrite my edits, such as a plugin, a package, a link into someone else's repository, or an installer that keeps a lock file. If you cannot tell, ask me.

If I have no skills, say so and skip to step 7.

STEP 5: PROPOSE A HIPPO STEP FOR EACH

A Hippo step is a line or two, added to a skill, that makes it use my vault at the right moment. Decide what each skill is for, and whether it would work better knowing my preferences or past decisions, or whether it tends to bring out things worth remembering. Useful patterns:

- PLANNING, INTERVIEWING, BRAINSTORMING. Before asking me questions: "Run `hippo search` on each question first. When a node answers it, offer that as the recommended answer, naming the node." When I answer: "Capture an answer that reveals a lasting preference, or a decision that reaches beyond this plan."
- SPECS, TICKETS, DESIGN DOCS. Before writing: "Search Hippo for my conventions and past decisions on this subject, and treat them as constraints."
- WRITING CODE, TESTS, REFACTORING. Before starting: "Search Hippo for my preferences on the language, libraries and patterns involved." My coding standards load by themselves, so do not repeat them.
- CODE REVIEW. Alongside its other checks: "Check the change against my coding standards and any Hippo node on its subject." After: "When I make a review comment I have made before, capture it."
- RESEARCH. Before: "Run `hippo search` and `hippo research-read <topic>`, and build on what exists." After: "Save research that holds beyond this project with `hippo research-new`."
- DEBUGGING. Before: "Search Hippo for lessons about this tool or error." After: "Capture a root cause likely to come up in other projects, as a lesson."
- RETROSPECTIVES. "Capture what holds beyond this project."
- WRITING FOR PEOPLE (docs, PR descriptions, emails). Before: "Follow hippo/core/style.md in my vault."
- COMMITS AND RELEASES. Usually nothing: Hippo commits its own captures.

Write each step in the skill's own style and at the point in its steps where it applies. Adapt the wording above, and keep it short. Hippo's rules already load into every session, so add a step only where the skill needs the reminder at a particular moment. Suggest nothing for a skill that would not benefit.

Show me one table, with a row for every skill you read: its name, what it does, whether it is MINE or UPSTREAM, the exact text to add and where, or "nothing" and why. Number the rows and ask which to apply.

STEP 6: APPLY WHAT I APPROVED

For skills that are MINE:

1. Copy each file you will edit into a new folder named hippo-setup-<date> in the config folder's backups/ folder. Keep backups out of the skills folder, where they would load as skills.
2. If the skill is a link, edit the file it leads to.
3. Make only the approved edits, then show me the diff.
4. If the file is in a git repository, tell me it has uncommitted changes. Do not commit there unless I ask.

For skills that are UPSTREAM, leave the files alone. Write the step as a rule in hippo/core/my-rules.md instead, such as "When using the <name> skill, search Hippo before asking me a question." That file loads into every session, so keep it to the few rules that matter. Replace its "Nothing here yet" paragraph when you add the first. In its frontmatter, set `updated` to today. If the file was blank, also set `author_model` to your exact model ID, `basis: observed`, `confidence: 6`, and `confidence_reason` to "drawn from reading my installed skills"; if it already held rules of mine, keep its other values. Show me the file before you save it.

STEP 7: FIT HIPPO TO MY OTHER INSTRUCTIONS

Read the config folder's CLAUDE.md, and everything it imports, outside the block marked hippo:begin. Show me anything there that Hippo would clash with, numbered, with the wording you suggest, and ask which to apply. Back up and edit only what I approve. If nothing clashes, say so. Look for:

- Rules about commits, such as "never commit without asking". Hippo commits and pushes its own captures to the vault, so suggest an exception for the commits the `hippo` command makes by itself.
- Another place I keep memories or notes. Suggest which of the two is used for what.
- Preferences or coding standards written there. Leave them: Prompt 2 covers moving them.

STEP 8: CHECK AND SAVE

1. Run `hippo lint` and `hippo confidence --all`, using the command bootstrap set up, and fix every error.
2. Run `hippo search workflow` and confirm it finds hippo/core/workflow.md.
3. If nothing in the vault changed, say so and go on. Otherwise show me `git status` and the diff. When I approve, commit it with the message "chore: set up Hippo", following any commit rules in my CLAUDE.md, merge it into `main` if those rules put it on a branch, and run `hippo sync`.

STEP 9: FINISH

Tell me, briefly:

- what was installed, and which skills were changed
- where the backups are, and that `python3 bootstrap.py --uninstall` (`py -3 bootstrap.py --uninstall` on Windows) removes Hippo but not the steps added to my skills
- that the next session should start with a line saying "Hippo loaded"; if it does not, the Troubleshooting section of MANUAL.md helps.
- that the next thing to do is start a new session in this folder and paste Prompt 2 from README.md
````

## Prompt 2: Fill in your core

````text
Interview me to fill in the core of Hippo, my personal knowledge vault, which is this folder. The core is a few files in hippo/core/ that tell you who I am and how I like to work. I can paste this prompt again any time to update them.

Rules for the whole interview:

- Ask three to five short questions at a time, numbered, then wait. Use what I say to choose the next ones.
- Make questions easy to answer: give examples or options, and say I can skip any.
- Write down only what I tell you or clearly confirm. Never guess or fill gaps with common practice. A short file that is true beats a long one.
- Keep my own words for anything I feel strongly about.
- Keep out passwords, keys, and anything confidential to an employer or client. If I mention something like that, leave it out and say so.
- Do not run `hippo capture` for my answers, though Hippo's rules say to capture preferences: they go straight into these files.
- Ask about one file at a time. Show me the finished file, wait for my approval or changes, and save it before moving on.
- If I say "stop", save what I have approved and go to the last step.

BEFORE YOU START

1. Check that Hippo is running: your context should hold a line starting "Hippo CLI", which its session-start hook adds. If it does not, tell me to run Prompt 1 from README.md and start a new session, and stop.
2. If `git status` shows uncommitted changes, show me and ask what to do. Then check out `main` and run `hippo sync`.
3. Read hippo/core/index.md and the five files you may change: me.md, style.md, coding-standards.md, my-rules.md and workflow.md. A file or section that says only "Nothing here yet" is blank. For the rest, ask only about gaps and what may have changed, and keep what still holds.
4. Read the CLAUDE.md in my Claude Code config folder (the CLAUDE_CONFIG_DIR environment variable if it is set, otherwise ~/.claude) and everything it imports. List the preferences you find there, and treat them as answers to confirm rather than ask again.
5. Tell me what the files are for, that this takes about twenty minutes, and that I can stop whenever I like.

FILE 1: hippo/core/me.md, ABOUT ME

You find this by search when a task needs it. Cover:

- What I do: my role, my experience, and what I know well or am learning.
- What I work on now: main projects, what each is for, and whether it is for work, study or myself.
- My setup: operating system, editor, terminal and other tools I rely on.
- How I like to work with you: how much you should decide alone, when to ask me, and whether I want to understand each step or just see the result.
- How I like to be spoken to: short or thorough, formal or casual, how much explanation, and anything that annoys me.

FILE 2: hippo/core/style.md, WRITING STYLE

You read this before writing anything for people: docs, READMEs, commit messages, pull requests. Cover:

- Spelling (American, British or other) and tone.
- Length and structure: headings, bullets or paragraphs, and how much detail.
- How I like commit messages and pull requests written.
- Words, phrases or habits to avoid.

Offer to look at something I wrote and like. Describe what you see in it, and let me confirm before it goes in.

FILE 3: hippo/core/coding-standards.md, CODING STANDARDS

This loads into every session, so keep it under about 80 lines. If I do not write code, skip it.

hippo/core/index.md imports this file, so it loads wherever Hippo's rules do. First check whether my CLAUDE.md, or a file it imports through a line starting with @, also loads coding standards of my own. If it does, both sets load into every session. Explain that, and recommend moving my standards into Hippo's file and deleting the line that imports mine, so there is one copy and it loads in every harness Hippo connects. If I agree, do it after I approve the new file: back up the file that holds the import line and my standards file, then delete the import line. If I would rather not, leave both files as they are, tell me both sets will keep loading, and go on to the next file.

Cover:

- The languages and frameworks I use most.
- What matters most to me in code, such as readability, speed, brevity or safety.
- Naming, comments and docstrings, function size, error handling and types.
- Testing: when I want tests, and what kind.
- Libraries and tools I always or never use.
- Patterns I like or dislike. Two versions of a short piece of code, side by side, make this easy to answer.

Offer to read one or two projects of mine. Show me the habits you see and let me pick which are standards: what I do is not always what I want. Write each standard as a clear instruction, with a short example where it helps.

FILE 4: hippo/core/my-rules.md, MY RULES

This also loads into every session, and wins over Hippo's own rules. Together with hippo/core/index.md it must stay under 150 lines, so aim for ten rules or fewer. Cover:

- Things you must always or never do, in any project.
- Things I have to tell you, or other assistants, again and again.
- Anything in Hippo's own rules that I want done differently. Summarize those for me first.

Anything that applies only sometimes belongs in another file. Keep any rules Prompt 1 put here.

FILE 5: hippo/core/workflow.md, WORKFLOW

You read this when a task depends on how I work. Keep it under about 40 lines. Before asking, read my skills and commands, other than Hippo's own, so you can ask about the ones I have. They are in the skills/ and commands/ folders of my Claude Code config folder, in installed plugins (listed in its plugins/installed_plugins.json), and in .claude/ in projects I tell you about.

It has three sections:

- "Where knowledge goes": keep it as it is, unless I want it changed.
- "My skills and Hippo": ask which skills I use for which kind of work. Add when each uses Hippo, from the Hippo steps in the skills themselves and the rules about skills in my-rules.md. If I have no skills, ask what kinds of work I do, and say when Hippo would help in each.
- "How I work": ask how I usually take a piece of work from idea to finished, and what rules I have for branches, commits and reviews. Leave this section out if I have nothing to add.

OFFER: MY PROJECTS

Ask whether I want a project hub for any project I named. A project hub is a file in hippo/hubs/ that prints when a session starts in that project. For each one I choose, make it from templates/project.md, holding what its own docs do not say: what I want from it, and my preferences for it. Its `repo:` list holds the address in `git remote get-url origin`, without https:// or .git, and the project's folder name.

HOW TO WRITE EACH FILE

- Keep the frontmatter, and set: `updated` to today; `author_model` to your exact model ID; `basis: stated`; `confidence: 9`; `confidence_reason` to "my own words in the setup interview, quoted"; and `quotes` to a JSON list of the sentences of mine it rests on. Keep earlier quotes that something still in the file rests on. If nothing in the file rests on my words, such as a workflow.md drawn only from reading my skills, set `basis: observed`, `confidence: 6` and a `confidence_reason` that says so, with no `quotes`.
- Replace the "Nothing here yet" paragraph.
- Write in the first person, as me: "I prefer…" in prose, plain instructions for rules.
- One fact or rule per line, under short headings.
- Leave hippo/core/index.md alone: it belongs to Hippo and updates replace it.

LAST STEP: CHECK AND SAVE

1. Run `hippo lint` and `hippo confidence --all`, and fix every error in the files you changed.
2. Show me `git status` and a summary of what each file now holds. When I approve, commit it with the message "chore: fill in my core", following any commit rules in my CLAUDE.md, merge it into `main` if those rules put it on a branch, and run `hippo sync`.
3. If my CLAUDE.md has preferences that are now in Hippo, offer to remove them there so each is kept once. Show me the change, back the file up, and edit it only if I agree.
4. Tell me to start a new session to use it, that you will capture more as we work, and that running `/hippo-ingest` about once a week turns captures into lasting knowledge.
````

## What gets installed

`bootstrap.py` connects your vault to each agent harness you choose; Claude Code is the one Hippo supports today. It is safe to run again at any time, and it backs up each config file before changing it. When it runs without a terminal, as `/hippo-update` runs it, it reconnects the harnesses it connected before.

| What | Where | Why |
| --- | --- | --- |
| A marked block | `~/.claude/CLAUDE.md` | Imports `hippo/core/index.md`, which loads Hippo's rules, your rules and your coding standards into every session |
| Two hooks and permission rules | `~/.claude/settings.json` | Run `hippo` at session start and before compaction, and skip prompts for `hippo` and for reading the vault and auto memory, except `hippo update` |
| Skill links | `~/.claude/skills/` | Give you `/hippo`, `/hippo-capture`, `/hippo-ingest`, `/hippo-link`, `/hippo-research` and `/hippo-update`; copied instead where links are not allowed |
| A record of what it added | `~/.claude/hippo-bootstrap.json` | Lets a later run or `--uninstall` undo exactly what it added |
| `hippo` command | `~/.local/bin/` | Runs Hippo from any terminal and for every harness's hooks, with this machine's paths |
| The list of connected harnesses | `.git/hippo-harnesses.json` in the vault | Lets a later run reconnect them; never synced |

If `CLAUDE_CONFIG_DIR` is set, the Claude Code files go in that folder instead of `~/.claude`.

On Windows, the command is also installed as `hippo.cmd`, and `~/.local/bin` is added to your `PATH`.

To remove all of it, run `python3 bootstrap.py --uninstall` (`py -3 bootstrap.py --uninstall` on Windows). To disconnect one harness and keep the rest, name it: `python3 bootstrap.py --uninstall --harness claude`. Your vault is not touched.

## What is in the vault

| Path | Holds |
| --- | --- |
| `hippo/core/` | What applies everywhere: Hippo's rules (`index.md`) and yours |
| `hippo/nodes/` | One file for each thing Hippo knows |
| `hippo/hubs/` | Hubs: topics and projects, which group the nodes |
| `hippo/research/` | Saved research, with its sources |
| `inbox/` | Captures waiting for `/hippo-ingest` |
| `archive/` | Retired nodes, and what you turned down |
| `bin/`, `harnesses/`, `skills/`, `config/`, `templates/`, `tests/`, `bootstrap.py`, `MANUAL.md`, `GLOSSARY.md`, `VERSION` | Hippo itself |

## Privacy

Your vault goes only to your own repository, so keep it private. What Claude reads from the vault during a session goes to Anthropic, as everything in a session does. Hippo asks GitHub for a new version at every session start, which sends nothing about you; set `update_check` to `false` in `config/settings.json` to stop that. Hippo refuses to save text that looks like a password or key, but keep secrets out yourself too.

## Updates

When a new version is out, the line that starts each session says so. Run `/hippo-update` to see what changed and install it. It replaces Hippo's own files and leaves your nodes alone. Run it on one machine only. On your other machines, pull the vault and run `bootstrap.py` again. [The releases page](https://github.com/jhigginsGH/hippo/releases) lists every version.

## Using it on another machine

Clone your vault there and run `bootstrap.py`. [MANUAL.md](MANUAL.md#setting-up-another-machine) has the details.

## Contributing

Contributions come in as pull requests from your own fork into the `development` branch. `main` holds only releases, so never target it.

### Make your fork

1. On [the repository's page](https://github.com/jhigginsGH/hippo), choose **Fork**.
2. Clone your fork and add this repository as `upstream`, so you can pull its changes:

   ```
   git clone https://github.com/<your-account>/hippo.git
   cd hippo
   git remote add upstream https://github.com/jhigginsGH/hippo.git
   ```

### Claim an issue

Before you start on an issue, comment `/claim` on it, so others know you're working on it. You're assigned to it at once, unless someone else already has it. You can hold one claimed issue at a time, so comment `/unclaim` on it to give it back before you claim another. If a claimed issue has no activity from you for 10 days, such as a comment or a pull request that links to it, it's released for someone else. Mention the issue as `#<number>` in your pull request's description, so the pull request shows on the issue. Issues labeled `good first issue` or `help wanted` are good places to start.

### Start a feature

Start each feature on its own branch, made from the latest `development` of this repository, and push it to your fork once, so a plain `git push` works from then on:

```
git fetch upstream
git switch -c feat/<short-name> upstream/development
git push -u origin feat/<short-name>
```

### Keep your branch up to date

Other pull requests land in `development` while you work. Bring them into your branch before you open a pull request, and whenever `development` moves on, so your change is tested against the current code:

```
git fetch upstream
git merge --no-edit upstream/development
git push
```

If git reports a conflict, fix the files it lists, `git add` them, and run `git commit --no-edit`, then `git push`.

The merge commits this adds never reach `development`, since each pull request is squash-merged into one commit.

### Test your change

A regular user has one copy of Hippo, their vault. As a contributor you have two: your own vault, made from the template, which you use every day, and the clone of your fork, where you develop. Keep them apart:

- Develop only in the clone. Your vault is private and holds your own knowledge. A repository made from the template shares no history with this one, so it cannot open a pull request, and your captures and updates would mix with your change.
- Never run `bootstrap.py` in the clone. Bootstrap points the `hippo` command and every harness you connect at the folder it runs in, so your sessions would stop using your vault.

Before you open a pull request, run the tests and the lint in the clone. On Windows, use Git Bash, with `py -3` in place of `python3`.

```
python3 -m unittest discover -s tests -t .
python3 bin/hippo.py lint
```

The tests work in temporary folders and never touch your vault or your Claude Code setup.

To try your change on your own knowledge, run the clone's CLI with `HIPPO_HOME` naming your vault:

```
HIPPO_HOME=~/path/to/your-vault python3 bin/hippo.py search "<terms>"
```

Stick to commands that only read, such as `search`, `tree`, `neighbors` and `lint`. A command that writes, such as `capture`, would commit your test into your vault.

The checks on your pull request then run the same tests, a type check and the lint on Linux, macOS and Windows.

### Open the pull request

Push your latest work with `git push`, then open a pull request into `jhigginsGH/hippo`'s `development` branch. Title it as a Conventional Commit, such as `fix(search): match plural words`, since the title becomes the commit the release notes are built from. A pull request with a single commit is squashed under that commit's message instead, so write it the same way. Leave `VERSION`, `RELEASE_NOTES.md` and `config/hippo-files.json` alone: only a release changes them. If you add a file outside the folders `scripts/build_file_list.py` already names in `SHIPPED_PATHS` or `KEPT_PATHS`, add it to one of them, so a release knows whether it reaches users' vaults; the checks fail until you do. Run `python3 scripts/build_file_list.py --names` to check before you push.

## License

[MIT](LICENSE)
