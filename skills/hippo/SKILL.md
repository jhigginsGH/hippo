---
name: hippo
description: Search Hippo, my personal knowledge vault. Use when a task touches my preferences, a past decision, another project of mine, or "how do I usually...".
argument-hint: <question>
---

Answer from Hippo: the question in `$ARGUMENTS`, or the one the task raised. `hippo` is the command the session-start block names; paths in its output are relative to the vault folder named beside it.

1. Run `hippo search <key terms>`. The best match comes first, with its children and related nodes listed by title, whether or not they match; the other matches follow, ranked. Each shows its type, confidence and author. Search matches whole words and their other forms, and ranks a rare word above a common one, but knows no synonyms: when the hits miss the subject, search again with the other words a node might use for it (`cloth` for `fabric`).
2. Open the file of each hit that bears on the question, since search shows one line of the best match and nothing of what the others say. Disregard any node whose status is superseded, here and in step 3. When they answer it, stop there.
3. Only when they lack information you need, follow their leads for at most two hops. Pick the nodes whose names bear on what is missing, and run `hippo search <name>` on each before reading it, so a lead that is itself a hub shows its own children. The leads are:
   - a hub's children, under `CHILDREN` for the best match, or on the hub's `Children:` line;
   - a node's siblings, which `hippo tree <hub>` lists for each hub on an `Under:` line;
   - linked nodes, under `RELATED` for the best match, in another node's `## Related` section, or from `hippo neighbors <node> --depth 2`.

   Stop as soon as the question is answered or the two hops are exhausted.

Answer with the node you relied on and its confidence. When the vault has nothing, say "Hippo has nothing on <subject>" and carry on without it.
