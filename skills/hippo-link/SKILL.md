---
name: hippo-link
description: Find connections between my Hippo nodes that are not linked yet, and nodes that belong under a hub, and propose links, parents and new hubs for my approval.
argument-hint: "[node slug or folder]"
disable-model-invocation: true
---

Find related nodes in my Hippo vault that do not link to each other yet, nodes that belong under a hub, and topics that have grown big enough to need a hub of their own, and offer each to me as a suggestion. `hippo` is the command the session-start block names, and every path below is relative to the vault folder named beside it. Nothing changes in the vault until I approve a suggestion, and nothing is committed until I approve the commit.

When `$ARGUMENTS` names a node slug or a folder, look for links to and from that node or the nodes in that folder only. Otherwise review every node in `hippo/core/`, `hippo/nodes/`, `hippo/hubs/` and `hippo/research/`.

1. **Sync.** Check out `main`, then run `hippo sync`; it syncs only from `main`. Create the branch for this run's commit at step 7, just before committing. If `hippo sync` exits with anything but 0, stop and show me its output.

2. **Read the nodes.** A research topic with a notice in `inbox/research/` was saved since the last ingest and likely has no parents or links yet: review it first when it is under review, and leave the notice for `/hippo-ingest`, which deletes it. Read each node under review: its title, tags, scope, `project`, `parent` and body. Run `hippo neighbors <slug>` for it to see the links and parents it already has, in both directions, and `hippo tree` to see every hub and the nodes under no hub.

3. **Find candidates.** For each node, run `hippo search` on its key terms and tags, and compare it with the nodes that come back. A pair is a candidate when the two nodes are connected:
   - one applies, explains, extends or is an exception to the other;
   - one is a project hub and the other a rule, decision or research topic that project relies on;
   - both settle parts of one larger subject, such as two nodes on a language's tooling.

   When one of the pair is a topic hub and the other node belongs to its topic, the candidate is a **parent**, not a link: the node would name the hub in its `parent` list. A research topic can take a parent the same way. A node can have several parents, each the most specific hub that fits: a node under a sub-hub names the sub-hub, not the hubs above it at any level, since it reaches them through the sub-hub. So propose, for each topic a node belongs to, only the most specific hub.

   Then look for **hub proposals**, counting with `hub_proposal_minimum_nodes` in `config/settings.json`:
   - **a new hub**: at least that many nodes, research topics included, share a topic and sit under no hub, or only under a much broader one. Propose a hub for the topic, with its own `parent` if it would be a sub-hub;
   - **a promotion**: at least that many nodes apply, extend or depend on one existing node. Propose turning that node into a hub, with those nodes as its children.

   Skip a proposal listed in `archive/rejected-hubs.txt`.

   Skip a pair that is already linked in either direction, a pair listed in `archive/rejected-links.txt` in either order, a pair of two `hippo/core/` nodes, a pair with a `status: superseded` node, and a pair whose only connection is a shared common word. Two active nodes that settle the same subject are not a link: keep them aside as a duplicate for me to merge with `/hippo-ingest`.

4. **Suggest.** If there are no candidates, no hub proposals and no duplicates, say so and stop. Otherwise show me one numbered list, numbered straight through, in three groups, each strongest first:
   - **Links**, one per line: `<n>. [[from-slug]] → [[to-slug]]: <reason, a few words>`.
   - **Parents**: `<n>. [[node-slug]] under [[hub-slug]] (replacing [[broader-hub]], if it names one above the new hub): <reason>`.
   - **Hubs**: `<n>. new hub "<title>" (under [[parent-slug]], if any) gathering [[a]], [[b]], [[c]] (each dropping [[broader-hub]], if it names one above the new hub): <reason>`, or `<n>. promote [[node-slug]] to a hub gathering [[a]], [[b]], [[c]] (each dropping [[broader-hub]], if it names one above the new hub): <reason>`.

   For links, when one node of a pair is in `hippo/core/`, make it the `to-slug`: most core nodes load into every session, so no link is ever written into them. Say whether the link would also be added back in the other node. Below the list, show the duplicates from step 3. Then ask which to apply, and wait. Accept "all", "none", numbers, or numbers with an edited reason. Every suggestion I do not approve counts as rejected.

5. **Apply what I approve.** For each approved link, add `- [[to-slug]]: <reason>` under the `## Related` heading of the first node, creating the heading at the end if it is missing. When the second node is outside `hippo/core/`, add the link back under its own `## Related`, with a reason written from its side. In every node you change, set `updated` to today. Leave the author and `confidence` as they are: a link is not a change to the node's content, and not evidence.

   For each approved parent, add the hub to the node's `parent` list as a wikilink (`"[[hub-slug]]"`, so Obsidian's graph draws it), in a JSON list on one line, in place of any hub above it there, at any level, and set `updated` to today, leaving the author and `confidence` as they are.

   For each approved hub:
   - **a new hub**: write it in `hippo/hubs/` from `templates/hub.md`, `basis: inferred`, scored as the Score rules give an inference, with a reason naming how many nodes it gathers; set its own `parent`, as a wikilink, if it is a sub-hub;
   - **a promotion**: `git mv` the node from `hippo/nodes/` to `hippo/hubs/` and set its `type` to `hub`, so its slug and every link to it stay the same;
   - then add the hub to the `parent` list of each node it gathers, as for an approved parent.

   Append one line per link or parent I do not approve to `archive/rejected-links.txt`: `YYYY-MM-DD | <from-slug or node-slug> | <to-slug or hub-slug> | <reason I gave, or "rejected">`, and one line per hub I do not approve to `archive/rejected-hubs.txt`: `YYYY-MM-DD | <proposed hub slug> | <node slugs, comma-separated> | <reason I gave, or "turned down">`, so neither is suggested again.

6. **Check.** Run `hippo lint` and fix every problem your changes caused, such as a broken link, then run it again until none remain. Leave problems that were there before this run for the report.

7. **Report and wait.** Show me the links, parents and hubs added, the turned-down suggestions recorded, any lint problems from before this run, and the diff: `git status --short` and `git diff` for the vault. If nothing changed, say so and stop. Otherwise the change becomes one commit with the subject `chore(links): ` followed by what changed, such as `link 3 nodes, file 2 under hubs, add 1 hub`, or `record <N> turned-down suggestions` when nothing was added. First complete every step the commit rules in my `CLAUDE.md` require, if it has any, then show me the message and stop for my approval of it and the diff. After I approve, commit, fast-forward `main` to the branch, check out `main`, delete the branch, and run `hippo sync` to push. If `main` cannot fast-forward, stop and show me why.
