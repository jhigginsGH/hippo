---
name: hippo-research
description: Investigate a question against high-trust primary sources and save the full report to Hippo. Use when the user wants a topic researched, docs or API facts gathered, or reading legwork delegated to a background agent.
argument-hint: <question>
---

Research the question in `$ARGUMENTS`, or the one the task raised.

Before starting, run `hippo search <key terms>` and `hippo research-read <topic>`. Give the agent what they return, so it builds on what is already known, and have it re-verify any topic marked `DUE FOR RE-VERIFICATION`.

Spin up a **background agent** to do the research, so you keep working while it reads. Start it with a fresh context window.

Its job:

1. Investigate the question against **primary sources** (official docs, source code, specs, first-party APIs), not a secondary write-up of them. Follow every claim back to the source that owns it.
2. Write the full report as a single Markdown draft, citing each claim's source, in a temporary folder outside every repo. When the topic already has a report, the draft replaces it, so carry over what still holds.

When the agent reports, save its findings to Hippo, the only place research is kept, including research about a single repo:

1. Read the draft and fix what is wrong in it. Take out secrets and any employer's or client's private data, which the vault can't hold, and give me the private findings in your reply instead.
2. Save the whole draft with `--body-file`, the sources the agent cited, and a confidence scored by the Hippo core rules:
   - **The topic was due:** `hippo research-verify <topic> --outcome changed`. When the check turned up nothing new, use `unchanged` or `failed` instead; those two store no draft.
   - **Otherwise:** `hippo research-new`. For a topic Hippo already has, reuse its exact title, so the report replaces the old one.
3. Once the save has succeeded, delete the draft and tell me the report's path in the vault.

## Credit

Originally created by Matt Pocock in `mattpocock/skills`, under the MIT license in `LICENSE` beside this file, and modified for Hippo.
