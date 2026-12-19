# Hippo 0.1.0

The first release of Hippo, for early testers.

## Before you start

Install it with the steps in `README.md`: make your own private copy of this template, clone it, and run `python3 bootstrap.py`. Then paste Prompt 2 into Claude Code, and Prompt 1 first if you want Hippo fitted to your skills.

## What Hippo does

Hippo is a knowledge vault for Claude Code: markdown notes about you, your projects and your preferences, kept in your own private git repository and synced between your machines. Claude reads it, so you don't repeat yourself, and writes to it when you correct it or state something lasting.

- **Every session knows you.** Your rules, your coding standards and Hippo's own rules load into every session, and a "Hippo loaded" line shows the vault, the current project's hub and how many captures are waiting.
- **Corrections are kept.** When you correct Claude or state a preference, it captures it to your inbox in one line and pushes it to your vault.
- **You decide what sticks.** `/hippo-ingest` proposes how to file each capture, and nothing changes until you approve. `/hippo-link` suggests links between related notes.
- **Research is saved.** `/hippo-research` investigates a question against primary sources and saves the report to your vault. After 30 days, Claude re-checks a topic's sources before relying on it.
- **Updates come to you.** Hippo checks for a new version at each session start, and `/hippo-update` shows what changed before installing it.
- **Works on Windows, macOS and Linux**, with Python 3.9 or newer.

`MANUAL.md` covers day-to-day use. To report a bug or suggest an idea, open an issue with one of the forms; see "Reporting a problem" in the manual.
