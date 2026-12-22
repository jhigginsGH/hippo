---
title: Hippo core rules
type: preference
tags: ["hippo", "core"]
created: 2026-12-08
updated: 2026-12-21
author_model: human
author_tool: Claude Code
basis: stated
confidence: 9
confidence_reason: Hippo's own rules, written by its maintainers and shipped with Hippo
status: active
scope: global
---

# Hippo

Hippo is my knowledge vault: markdown nodes about me, my projects and my preferences, synced between my machines with git. `hippo` below means the CLI command the session-start block prints.

This node holds Hippo's own rules. My personal rules for every session are in `my-rules.md`, and win where the two differ:

@my-rules.md

Who I am, and how I like to work with you and be spoken to. Follow it in every reply:

@me.md

Follow my writing style whenever you write prose for people (docs, READMEs, commit messages, PR bodies):

@style.md

Follow my coding standards whenever you write or edit code:

@coding-standards.md

## Read

- Use the `hippo` skill before assuming anything about my preferences, a past decision, another project of mine, or "how do I usually...".
- Before asking me a question, check whether Hippo already answers it; ask only what it does not.
- Read `hippo/core/workflow.md` before the first of these in a session, and again after a compaction, then follow it throughout:
  - planning or starting a piece of work;
  - creating a branch, committing, opening a pull request or reviewing code;
  - choosing which skill to use;
  - deciding whether knowledge belongs in a repo's docs or in Hippo.
- A node at confidence 5 or below is a lead: say so, and verify it before relying on it.

## Capture

Capture to Hippo when any of these happen:

- I correct you, or repeat an instruction I already gave in this session or that Hippo should have known ("no, use X", "I told you", "again:", "like I said", "stop doing Y").
- I state a lasting preference, convention or fact about myself or a project ("I always", "I never", "from now on", "I prefer").
- We make a decision with a reason that the repo does not record.
- I make the same review comment more than once, or a retro finds how I like to work beyond this repo.
- A compaction summary lists items under "Hippo: not yet captured".

Then, in the same turn:

1. Run `hippo search` for a node on the same subject and `hippo pending` for a capture on it still in the inbox.
2. Run `hippo capture`. `--title` names the subject the rule settles, generalized one level and without its answer ("package manager for JS projects", never "use pnpm" or "this file's imports"). `--body` states my current answer in one or two sentences. Also pass `--type` (preference, fact, decision or lesson), `--basis`, `--confidence` and `--reason` (see Score), my triggering words as `--quote`, `--scope` (global, a language, or `project` with `--project <hub slug>`) and your exact model ID as `--model`.
   - A pending capture on the same subject: pass its path as `--same-as`, plus `--reverses` when my answer differs from the one `hippo pending` shows, or `--restates` when it is the same answer in other words.
   - A node on it already filed: pass `--corrects <node slug>`, plus `--reverses` or `--restates` on the same terms, so ingest updates that node in place.
3. Tell me in one short line ("Noted in Hippo: ...", saying so when it reverses an earlier answer) and carry on.

One-off task instructions, anything the repo's own docs already say, and secrets stay out.

## Score

Every write carries a confidence from 1 to 10, judged from the evidence:

- 9-10: my own words quoted, verified by running it, or the subject's primary official source, current.
- 8: primary official source read directly, or consistent observation across my code.
- 6-7: agreeing reputable secondary sources, or one clear observation.
- 4-5: one secondary source, community answers, or a reasonable inference.
- 1-3: unsourced, outdated, a guess, or contradicted.

A claim resting on your own reasoning drops 1 if you are a standard-tier model and 2 if weak-tier (`config/models.json`). The CLI rejects a score its recorded evidence cannot support; fix the evidence or the score.

## Research

- Before researching a topic, run `hippo search` and `hippo research-read <topic>` and build on what exists.
- A `DUE FOR RE-VERIFICATION` line means re-verify that topic before using it, in the same turn: re-fetch its recorded sources, check the claims still hold, then record it with `hippo research-verify <topic> --outcome unchanged|changed|failed`. If I say to skip it, use the research with a warning and leave it due.
- After substantial research on a topic that is not specific to one repo, save it in the same turn with `hippo research-new`. Research is evidence, never my preference.

## Boundaries

- A repo's `GLOSSARY.md`, ADRs and other docs stay in that repo. Hippo holds only personal and cross-project knowledge, and links to them.
- The vault holds no secrets and no private data belonging to an employer or client.
- `hippo update` runs only as a step of `/hippo-update`, which I start myself. When a new version is out, tell me to run it.
