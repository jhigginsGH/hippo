# Hippo

Hippo is your personal knowledge vault: what you prefer, what you have decided and what you have learned, shared between your machines so every agent session starts from what you already said.

## The vault

**Vault**:
The whole collection of your **Nodes**, **Captures** and **Archive**, synced between your machines.
_Avoid_: brain, memory, knowledge base

**Node**:
A durable piece of knowledge about you or your work, kept as one markdown file in the **Vault** and drawn as one point in its graph, joined to other nodes by **Links** and **Parents**. A **Research** report is a node too, holding evidence rather than your own knowledge. A node is either written at **Ingest** from **Captures**, or written by hand, as **Core nodes** and **Hubs** usually are.
_Avoid_: note, filed note, entry, memory

**Core node**:
A **Node** of rules that apply everywhere, read at the start of every session or, for the less used ones, when needed. One core node can hold many rules.
_Avoid_: global note, always-on note

**Hub**:
The **Node** for one topic, gathering the **Nodes** and **Sub-hubs** that name it as their **Parent**. Like a **Core node**, it can hold many rules that apply across its topic.
_Avoid_: index, category, folder

**Project hub**:
A **Hub** for one of your projects, matched to its repo so that a session there starts with it.
_Avoid_: project note, project page

**Sub-hub**:
A **Hub** that sits under another hub, so a topic can branch into a tree, such as layout under frontend design.
_Avoid_: child hub, sub-category

**Parent**:
A **Hub** that a **Node** or **Sub-hub** names as the topic it belongs to. A node can have several parents, each the most specific hub that fits: under a **Sub-hub**, it names the sub-hub and not the hubs above it.
_Avoid_: folder, owner

**Subject**:
The question a **Node** or **Capture** settles, named without its **Answer**, such as "package manager for JS projects". One subject has one node, except that your own rule can override one of Hippo's rules from a separate **Core node**.
_Avoid_: rule name, heading

**Answer**:
What you currently hold on a **Subject**, such as "use npm". It can change while the subject stays the same, and the new answer replaces the old.
_Avoid_: value, setting

**Type**:
The kind of knowledge a **Node** records: a preference, a fact, a decision or a lesson. A **Hub** and a **Research** report each have a type of their own.
_Avoid_: category, class

**Scope**:
Where a **Node** applies: everywhere, in one language, or in one project.
_Avoid_: context, level

**Archive**:
The part of the **Vault** that keeps retired **Nodes**, and a record of each **Discarded** capture, turned-down **Link suggestion** and turned-down **Hub proposal** so they are not proposed again.
_Avoid_: trash, bin

## Capturing

**Capture**:
A raw record of something you said or that was observed, written the moment it happens and waiting in the **Inbox** for **Ingest**.
_Avoid_: pending note, draft, memory

**Inbox**:
The place where **Captures** and **Research notices** wait for **Ingest**. Nothing in it is a **Node** yet.
_Avoid_: queue, staging

**Repeat**:
A **Capture** on the same **Subject** as a **Capture** already in the **Inbox**, folded into that one rather than kept beside it.
_Avoid_: duplicate

**Correction**:
A **Capture** on the **Subject** of an existing **Node**, to be applied to that node at **Ingest**.
_Avoid_: fix, amendment

**Restatement**:
A **Repeat** or **Correction** that gives the same **Answer** in other words.
_Avoid_: confirmation

**Reversal**:
A **Repeat** or **Correction** that gives a different **Answer**, because you changed your mind.
_Avoid_: contradiction, override

**Capture resolution**:
Deciding, as a **Capture** is written, which capture in the **Inbox** it is a **Repeat** of, which **Node** it is a **Correction** of, and whether its **Answer** is a **Restatement** or a **Reversal**.
_Avoid_: matching, deduplication

## Ingesting

**Ingest**:
The review, started only by you, in which each **Capture** in the **Inbox** is merged into a **Node**, made a new node, **Promoted**, attached to a **Hub**, or **Discarded**, with your approval. A new node that fits a hub is given it as a **Parent**. A capture that has been through it is ingested.
_Avoid_: import, sync

**Promote**:
To move knowledge into a **Core node** at **Ingest**, because it applies everywhere and is well established.
_Avoid_: elevate

**Hub proposal**:
A suggestion, at **Ingest** or when looking for **Link suggestions**, to start a **Hub** for a topic that enough **Nodes** share, or to turn an existing node into one. Made only once you approve it.
_Avoid_: auto-hub

**Discard**:
To drop a **Capture** at **Ingest** as a one-off, something already known, a secret, or something a repo's own docs already say. The **Archive** keeps a record of each discard.
_Avoid_: delete, reject

**Superseded**:
The state of a **Node** whose whole **Subject** is retired. A superseded node no longer gives a current **Answer**, and may be moved to the **Archive**.
_Avoid_: obsolete, outdated

**Link**:
A stated connection from one **Node** to another, with a reason.
_Avoid_: reference, edge

**Link suggestion**:
A **Link** proposed between two **Nodes** that are connected but not yet linked, added only once you approve it.
_Avoid_: auto-link, related note

## Trust

**Evidence**:
What supports a **Node**: your own quoted words, something verified by running it, or a cited source.
_Avoid_: proof, backing

**Basis**:
How a **Node** came to be known: stated by you, observed, inferred, or researched.
_Avoid_: source type, origin

**Confidence**:
A score from 1 to 10 for how far a **Node** can be relied on, judged from its **Evidence**. A low score makes the node a lead to verify, not a fact.
_Avoid_: certainty, trust score

## Research

**Research topic**:
A question you have had researched, kept as one **Node** that holds its **Research** report. A new report replaces the one before, in the same node.
_Avoid_: subject (for research), area

**Research**:
A sourced report on a **Research topic**: a **Node** kept as **Evidence** for other nodes, never as your preference.
_Avoid_: findings

**Research notice**:
A note in the **Inbox** that a **Research topic** was saved, or changed at **Re-verification**, so that **Ingest** gives it its **Parents** and **Links**. One topic has one notice. It is not a **Capture**: it states no **Answer**, and ingest deletes it once reviewed.
_Avoid_: research capture, pending research

**Re-verification**:
Checking that a **Research** report's sources still say what it claims, once enough time has passed since it was last checked.
_Avoid_: refresh, update

## Outside the vault

**Harness**:
An agent program that runs your sessions, such as Claude Code, wired to the **Vault** by bootstrap through its own hooks, skills and instructions file. Every harness runs the same `hippo` command.
_Avoid_: agent, client, IDE

**Auto memory**:
What Claude Code remembers about a project on one machine, outside the **Vault**, and a source of **Captures** at **Ingest**.
_Avoid_: memory (alone), local notes

**Transcript scan**:
An optional pass at **Ingest** over what you typed in recent sessions, for things you said that the live **Capture** missed, such as "no, use X". Only the lines you pick become **Captures**.
_Avoid_: log scan
