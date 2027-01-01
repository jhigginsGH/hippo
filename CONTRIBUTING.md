# Contributing to Hippo

Contributions come in as pull requests from your own fork into the `development` branch. `main` holds only releases, so never target it: a check fails every pull request into `main` except one from this repository's own `development` branch.

## Make your fork

1. On [the repository's page](https://github.com/jhigginsGH/hippo), choose **Fork**.
2. Clone your fork and add this repository as `upstream`, so you can pull its changes:

   ```
   git clone https://github.com/<your-account>/hippo.git
   cd hippo
   git remote add upstream https://github.com/jhigginsGH/hippo.git
   ```

3. Turn on the pre-commit hook, which git leaves off in a new clone:

   ```
   git config core.hooksPath .githooks
   ```

   It refuses a commit whose files hold an email address, a home-folder path or an access token, before they reach your public fork. The checks on your pull request run the same scan. It reads only what is in your text files: check file names, images, commit messages and the email address you commit with yourself.

   Use placeholders in examples, such as `someone@example.com` and `/home/me`. If the scan stops an address or a user name that is meant to be public, add it to the allow-lists at the top of `scripts/scan_privacy.py`. If a test needs a made-up token, split it in two, such as `"ghp_" + "a1B2..."`.

## Claim an issue

Before you start on an issue, comment `/claim` on it, so others know you're working on it. You're assigned to it at once, unless someone else already has it. You can hold one claimed issue at a time, so comment `/unclaim` on it to give it back before you claim another. If a claimed issue has no activity from you for 10 days, such as a comment or a pull request that links to it, it's released for someone else. Mention the issue as `#<number>` in your pull request's description, so the pull request shows on the issue. Issues labeled `good first issue` or `help wanted` are good places to start.

## Start a feature

Start each feature on its own branch, made from the latest `development` of this repository, and push it to your fork once, so a plain `git push` works from then on:

```
git fetch upstream
git switch -c feat/<short-name> upstream/development
git push -u origin feat/<short-name>
```

Read [the code conventions](docs/conventions.md) before you make a change. They say how the code, tests and docs are written, why, and which rules the checks enforce.

## Keep your branch up to date

Other pull requests land in `development` while you work. Bring them into your branch before you open a pull request, and whenever `development` moves on, so your change is tested against the current code:

```
git fetch upstream
git merge --no-edit upstream/development
git push
```

If git reports a conflict, fix the files it lists, `git add` them, and run `git commit --no-edit`, then `git push`.

The merge commits this adds never reach `development`, since each pull request is squash-merged into one commit.

## Test your change

A regular user has one copy of Hippo, their vault. As a contributor you have two: your own vault, made from the template, which you use every day, and the clone of your fork, where you develop. Keep them apart:

- Develop only in the clone. Your vault is private and holds your own knowledge. A repository made from the template shares no history with this one, so it cannot open a pull request, and your captures and updates would mix with your change.
- Never run `bootstrap.py` in the clone. Bootstrap points the `hippo` command and every harness you connect at the folder it runs in, so your sessions would stop using your vault.

Before you open a pull request, run the tests, the release script tests, the file-list check, the privacy scan and the lint in the clone. On Windows, use Git Bash, with `py -3` in place of `python3`.

```
python3 -m unittest discover -s tests -t .
python3 -m unittest discover -s scripts
python3 scripts/build_file_list.py --names
python3 scripts/scan_privacy.py
python3 bin/hippo.py lint
```

The file-list check and the privacy scan see only what git has staged or committed, so `git add` your changes before you run them.

The tests work in temporary folders and never touch your vault or your Claude Code setup.

To try your change on your own knowledge, run the clone's CLI with `HIPPO_HOME` naming your vault:

```
HIPPO_HOME=~/path/to/your-vault python3 bin/hippo.py search "<terms>"
```

Stick to commands that only read, such as `search`, `tree`, `neighbors` and `lint`. A command that writes, such as `capture`, would commit your test into your vault.

The checks on your pull request then run the same commands, plus a type check. All but the privacy scan run on Linux, macOS and Windows.

## Open the pull request

Push your latest work with `git push`, then open a pull request into `jhigginsGH/hippo`'s `development` branch. Title it as a Conventional Commit, such as `fix(search): match plural words`, since the title becomes the commit the release notes are built from. A pull request with a single commit is squashed under that commit's message instead, so write it the same way. Leave `VERSION`, `RELEASE_NOTES.md` and `config/hippo-files.json` alone: only a release changes them. If you add a file outside the folders `scripts/build_file_list.py` already names in `SHIPPED_PATHS` or `KEPT_PATHS`, add it to one of them, so a release knows whether it reaches users' vaults; the checks fail until you do. The file-list check in [Test your change](#test-your-change) catches a file you missed.

## License

Hippo is under the [MIT license](LICENSE). By opening a pull request, you agree to license your contribution under the same terms. There is no separate agreement to sign.
