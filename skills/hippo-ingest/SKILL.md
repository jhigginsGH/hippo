---
name: hippo-ingest
description: Consolidate my Hippo vault. Files inbox captures into nodes and hubs, harvests this machine's auto memory, files new research under hubs and links it, proposes new hubs, and changes nodes only once I approve the proposal.
argument-hint: "[--scan-transcripts]"
disable-model-invocation: true
---

Consolidate my Hippo vault. `hippo` is the command the session-start block names, and every path below is relative to the vault folder named beside it. Run the steps in order, in this session. Steps 4 to 7 only plan: I approve the plan at step 8, and step 9 makes the changes. Before that, the vault changes only through the captures in steps 2 and 3, which `hippo capture` commits by itself, and the lines I reject in step 3.

"Already known" below means `hippo search` finds it, an `inbox/` file states it, or `archive/discarded.txt` lists it. Every discard gets one line in that file: `YYYY-MM-DD | <title> | <source file> | <reason>`.

1. **Sync.** Check out `main`, then run `hippo sync`; it syncs only from `main`. Steps 2 and 3 capture on `main`; create the branch for this ingest's commit at step 11, just before committing. If `hippo sync` exits with anything but 0, stop and show me its output. An inbox file that is gone after the sync was handled on another machine: leave it gone.

2. **Harvest auto memory.** Run `hippo auto-memory` and read each file it lists, `MEMORY.md` included. For each durable fact not already known, run `hippo capture` as the core rules describe, with `--basis observed`, a confidence from the Score rules and `--reason "harvested from auto memory: <file name>"`. Use `--basis stated` only for my own words quoted in the file, passed as `--quote`. Auto memory is read-only: never edit or delete it.

3. **Scan transcripts, only when `$ARGUMENTS` contains `--scan-transcripts`.** Run `hippo transcript-scan`. It prints lines I typed that read like corrections. Leave out lines already known and one-off task instructions, show me the rest as a numbered list, and ask which to capture. Capture the ones I pick with `--basis stated` and my line as `--quote`. Add the ones I reject to `archive/discarded.txt` (with `transcript <project> session <label>` as the source). Keep the `--mark-scanned` command the scan printed for step 11. If the scan says newer lines are not shown, mention that in step 11: they come up at the next scan.

4. **Review research.** Each file in `inbox/research/` is a research notice: a research topic saved, or changed at re-verification, since it was last reviewed. `hippo pending` lists them after the captures. A notice is not a capture: step 5 leaves it alone. For each, read the topic it names and plan, with a reason each:
   - its **parents**: the hubs whose topic it belongs to, as for a new node in step 5, leaving out any it already names;
   - **links** to the nodes and hubs it bears on;
   - for a notice line that says `re-verified, changed`, the nodes and hubs that relied on the old conclusion, and what would change in each.

   A topic may need nothing. Step 7 counts it like a node. Age alone is no reason to re-verify research here.

5. **Decide what to do with every inbox item.** Read every capture in `inbox/` first, leaving out the research notices in `inbox/research/`, and group items that state the same rule. For each item or group, run `hippo search`, then choose one to propose. The rules in this step say what the change will be; step 9 makes it.
   - **merge** into the existing node that states the same idea;
   - **create** a new node in `hippo/nodes/` from `templates/node.md`, one idea per node, titled by the subject it settles, not its answer. When it belongs to an existing hub's topic (`hippo tree` lists the hubs), set its `parent` to that hub as a wikilink (`"[[hub-slug]]"`), or to several when it belongs to more than one; the proposal in step 8 shows each parent. Name the most specific hub that fits: a node under a sub-hub names the sub-hub, not the hubs above it at any level, since it reaches them through the sub-hub;
   - **promote** into a `hippo/core/` node: only when it is global, scores 8 or more, and either came up more than once (`seen_count`, or several items) or I stated it as a firm rule. It goes in the core node on its topic: `me.md`, `style.md`, `coding-standards.md` or `workflow.md`. A rule on none of those topics goes in `my-rules.md`, when every session needs it. None goes in `index.md`;
   - **attach** to its project hub under `hippo/hubs/`, when its scope is that project. When the project has no hub yet, propose one in step 7, with the item waiting on it;
   - **discard**: a one-off, a duplicate that adds nothing, something the repo's own docs say, or a secret.

   `hippo/core/index.md` holds only Hippo's own rules, and this skill leaves it unchanged. My answer on a subject it covers goes in `my-rules.md`, which wins over it. For an item on such a subject:
   - **`my-rules.md` already has a rule on it**: that rule is my current answer, so compare the item with it, by the rules below.
   - **It has none, and the item agrees with `index.md`**: discard the item as already known.
   - **It has none, and the item differs from `index.md`**: promote the item into `my-rules.md` when it passes the promote test above; otherwise list the pair for my decision.

   Apart from that, one subject has one node, always: an item on a subject that already has a node is merged into that node. Before deciding, take each item's and each affected node's last change time: the largest of the numbers `git log --format=%at -- <path>` lists. Author times survive a rebase during sync, and a rebase can put an older one on top. A path with no commit, or with changes `git status --short` shows, counts as changed now. When several items concern one node (the same subject, or the same `corrects`), apply them oldest first by that time, so my latest answer wins; settle a tie by inbox file name, which starts with the capture time. An item whose time is earlier than the node's, as taken before this run, was made before the node last changed: if its answer differs, list the pair for my decision instead of applying it. First compare the item's answer with the node's current one: a `hippo/nodes/` node's first paragraph, or, in a `hippo/core/` node or hub, the one rule the item concerns. The item's `answer_change` says what I meant when I captured it, but the node may have changed since, so the comparison decides:
   - **The same answer, in any words**: keep the node's answer, add the item's quotes, and re-score.
   - **A different answer, from an item marked `answer_change: reverses`**: I changed my answer. Replace the node's answer.
   - **A different answer otherwise**: update the node in place to the item's answer only when the item is clearly a newer, explicit statement from me. Otherwise leave the node and the item unfiled, and list the pair, with both scores, for my decision.

   Replacing an answer, here or after I decide a pair, rewrites it in place, stating only the new one: a `hippo/nodes/` node's first paragraph, or only the rule concerned in a core node or hub. The old answer's evidence goes with it. A `hippo/nodes/` node takes the item's `quotes`, `verified`, `evidence` and `sources` in place of its own, and is scored on those alone, an exception to step 9's combined evidence. A core node or hub drops the evidence that supports only the old rule.

   Mark a node `status: superseded` only when its whole subject is retired, never to make room for a second node on it.

6. **Re-check weak nodes.** Search the `confidence:` lines of the files in `hippo/nodes/` and `hippo/hubs/` for nodes at 4 or below. For each, plan to raise it with better evidence, leave it, or discard it.

7. **Look for hubs.** Run `hippo tree`. Look for a topic that at least `hub_proposal_minimum_nodes` nodes (in `config/settings.json`), research topics included, share, where those nodes sit under no hub or only under a much broader one, and that is not listed in `archive/rejected-hubs.txt`. For each, propose one hub, either a new one or an existing node that the others elaborate, promoted to a hub. Name its title, its own `parent` (a wikilink) if it is a sub-hub, and the nodes it would gather, with any hub above it that each would drop from its `parent` list.
   Also include each project hub that step 5 found missing, whatever the node count.

8. **Propose and wait.** Show me everything you plan as one numbered list, numbered straight through, before changing any of it:
   - each inbox item or group from step 5: what you would do with it and why. For a new node, give its title, answer, score, parents and links. For a discard, give the reason;
   - the research changes from step 4, the weak nodes from step 6, and the hubs from step 7;
   - each pair step 5 leaves for my decision, with both answers and scores.

   For every existing node, hub or core node the plan changes, whichever step planned it, give a before and after table, why it changes and how its score would move.

   Ask which to apply, and wait. Accept "all", "none", numbers, or numbers with edits. "All" leaves a pair undecided until I choose a side. When my answer asks a question or leaves the result of an edit unclear, settle that first. If there is nothing to propose, say so and go on to step 10.

9. **Apply what I approve.** Make only the changes I approved, as I edited them. Discard every inbox item I turn down or leave out of my answer, including one waiting on a hub I turn down, with the reason I gave or "turned down". Two kinds stay as they are: an item whose proposed discard I refuse by name or number, and a pair I leave undecided. If an inbox item or node changed while I was deciding, or a change has to differ from what I approved, propose that one again first; step 10's mechanical fixes need no new proposal.

   In every node you write or change:
   - keep `created` as it was, or take it from the capture for a new node;
   - set `updated` to today, `author_model` to your exact model ID and `author_tool` to your harness;
   - carry over `quotes`, then re-score `confidence` and `confidence_reason` against the combined evidence with the Score rules;
   - state only what holds now: git keeps the earlier answers, scores, authors and edits;
   - end with `## Related` links, a reason each. When you link to a node outside `hippo/core/`, add the link back in that node too, changing only its `updated` date besides.

   For each hub I decide on:
   - **A new project hub**: write it in `hippo/hubs/` from `templates/project.md`, with the project's remote and folder name in `repo:`, then file the approved items waiting for it.
   - **A new hub**: write it in `hippo/hubs/` from `templates/hub.md`, `basis: inferred`, scored as the Score rules give an inference, with a reason naming how many nodes it gathers.
   - **A promoted node**: `git mv` it from `hippo/nodes/` to `hippo/hubs/` and set its `type` to `hub`; its slug, and so every link to it, stays the same, and its answer stays as a rule across the topic.
   - Then add the hub to the `parent` list of each node it gathers, as a wikilink: `parent: ["[[hub-slug]]"]`, so Obsidian's graph draws it. When the hub is a sub-hub, remove from that list any hub above it, at any level, since a node names only the most specific hub that fits (step 5). A parent is not a change to a node's content: set `updated` to today and leave its author and `confidence` as they are.
   - Append one line per hub proposal I turn down to `archive/rejected-hubs.txt`: `YYYY-MM-DD | <proposed hub slug> | <node slugs, comma-separated> | <reason I gave, or "turned down">`, so it is not proposed again.

   Give a research topic each parent I approve from step 4 the same way, in its own frontmatter and in place of any hub above it: a new report keeps them.

   Then delete the inbox files you filed or discarded, and each research notice step 4 reviewed, whether I approved its plan or not. The step is done when every number I approved is applied and the only items left in `inbox/` are refused discards, undecided pairs, and captures and notices that arrived after the proposal.

10. **Check.** Run `hippo lint` and `hippo confidence --all`, fix what is mechanical (a broken link, a missing field, a score its evidence cannot support) anywhere but `hippo/core/index.md`, and run them again until only items you will list for me remain. If lint reports core over its line budget, propose which rarely used rules to move from `my-rules.md`, `me.md` or `style.md` in `hippo/core/` into `hippo/nodes/`, and move them only when I agree.

11. **Report and commit.** Show me:
   - what was applied, one line each, and what stayed in the inbox;
   - anything the check in step 10 changed or left for me, with a before and after table for each node that ended up different from the proposal;
   - the diff: `git status --short` and `git diff` for the vault, naming the deleted inbox files without printing them.

   If nothing changed, say so, run the `--mark-scanned` command kept from step 3, if there is one, and stop. Otherwise the change becomes one commit with the subject `chore(ingest): consolidate <N> captures`. First complete every step the commit rules in my `CLAUDE.md` require, if it has any, then show me the message and stop for my approval of it and the diff. After I approve, commit, fast-forward `main` to the branch, check out `main`, delete the branch, and run `hippo sync` to push. If `main` cannot fast-forward, stop and show me why. After the push, run the `--mark-scanned` command kept from step 3, if there is one. `hippo status` finds the last consolidation by the `chore(ingest):` prefix, so keep it.
