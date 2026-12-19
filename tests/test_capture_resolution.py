"""Tests for capture resolution: how a new capture fits the inbox and the filed nodes.

These call the resolver with in-memory nodes. The capture command's own
tests in test_nodes.py cover writing and committing the result.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import List, Optional

from tests.support import hippo

VAULT = Path("/vault")


def make_node(relative_path: str, title: str, body: str, extra_meta: Optional[hippo.Meta] = None) -> hippo.Node:
    """Build a node in memory, as if read from the vault.

    Args:
        relative_path: The node's path inside the vault.
        title: The node's title.
        body: The node's body.
        extra_meta: More frontmatter, such as status or corrects.

    Returns:
        The node.
    """
    meta: hippo.Meta = {"title": title, "status": "active"}
    if extra_meta is not None:
        meta.update(extra_meta)
    return hippo.Node(path=VAULT / relative_path, relative_path=relative_path, meta=meta, body=body, full_text=body)


def make_request(
    body: str,
    title: str = "Package manager for JS projects",
    same_as: str = "",
    corrects: str = "",
    label: hippo.AnswerChange = "",
) -> hippo.CaptureRequest:
    """Build a capture request with the subject most tests share.

    Args:
        body: The capture's answer.
        title: The capture's subject.
        same_as: The pending capture named with --same-as.
        corrects: The node named with --corrects.
        label: The --reverses or --restates label.

    Returns:
        The request.
    """
    return hippo.CaptureRequest(title=title, body=body, same_as=same_as, corrects=corrects, label=label)


PENDING_PNPM = make_node("inbox/20261201T100000Z-aaaaaa-package-manager.md", "Package manager for JS projects", "Use pnpm.\n")
FILED_NPM = make_node("hippo/nodes/package-manager-for-js-projects.md", "Package manager for JS projects", "Use npm.\n")
CORE_RULES = make_node("hippo/core/coding-standards.md", "Coding standards", "Many rules.\n")


class CaptureResolutionTests(unittest.TestCase):
    """resolve_capture finds what a capture repeats or corrects, and how its answer changes."""

    def test_first_capture_on_a_new_subject_stands_alone(self) -> None:
        """Nothing pending or filed shares the subject, so there is no repeat and no correction."""
        resolution = hippo.resolve_capture(make_request("Use pnpm."), [], [])
        self.assertIsNone(resolution.repeat_target)
        self.assertIsNone(resolution.corrected_node)
        self.assertEqual(resolution.answer_change_for_ingest, "")

    def test_same_title_in_the_inbox_is_a_repeat(self) -> None:
        """A pending capture with the subject's title is the one this repeats."""
        resolution = hippo.resolve_capture(make_request("Use pnpm."), [PENDING_PNPM], [])
        self.assertIs(resolution.repeat_target, PENDING_PNPM)
        self.assertEqual(resolution.earlier_meta, PENDING_PNPM.meta)

    def test_different_answer_without_a_label_is_refused(self) -> None:
        """A reversal can never pass for agreement."""
        with self.assertRaisesRegex(hippo.HippoError, "already answers this as: Use pnpm."):
            hippo.resolve_capture(make_request("Use yarn."), [PENDING_PNPM], [])

    def test_reversal_with_the_same_answer_is_refused(self) -> None:
        """There is nothing to reverse when the answer is unchanged."""
        with self.assertRaisesRegex(hippo.HippoError, "nothing to reverse"):
            hippo.resolve_capture(make_request("use pnpm", label="reverses"), [PENDING_PNPM], [])

    def test_label_with_nothing_earlier_is_refused(self) -> None:
        """A reversal or restatement needs an earlier answer."""
        labels: List[hippo.AnswerChange] = ["reverses", "restates"]
        for label in labels:
            with self.subTest(label):
                with self.assertRaisesRegex(hippo.HippoError, "has nothing to"):
                    hippo.resolve_capture(make_request("Use pnpm.", label=label), [], [])

    def test_same_as_naming_no_pending_capture_is_refused(self) -> None:
        """--same-as must name a capture in the inbox."""
        request = make_request("Use pnpm.", same_as="inbox/missing.md")
        with self.assertRaisesRegex(hippo.HippoError, "no pending capture has that name"):
            hippo.resolve_capture(request, [PENDING_PNPM], [])

    def test_correcting_a_filed_node_with_a_new_answer_reverses_it(self) -> None:
        """Against a filed node's answer, a labeled reversal is recorded for ingest."""
        request = make_request("Use pnpm.", label="reverses")
        resolution = hippo.resolve_capture(request, [], [FILED_NPM])
        self.assertIs(resolution.corrected_node, FILED_NPM)
        self.assertEqual(resolution.answer_change_for_ingest, "reverses")

    def test_same_answer_as_the_filed_node_restates_it(self) -> None:
        """Ingest learns the node's answer stays when the capture gives it again."""
        resolution = hippo.resolve_capture(make_request("use npm"), [], [FILED_NPM])
        self.assertEqual(resolution.answer_change_for_ingest, "restates")

    def test_superseded_node_is_never_corrected(self) -> None:
        """Only an active node gives a current answer."""
        superseded_node = make_node(FILED_NPM.relative_path, FILED_NPM.title, "Use npm.\n", {"status": "superseded"})
        resolution = hippo.resolve_capture(make_request("Use pnpm."), [], [superseded_node])
        self.assertIsNone(resolution.corrected_node)

    def test_rule_in_a_core_node_keeps_the_given_label_for_ingest(self) -> None:
        """One rule among many can't be compared here, so its label is kept."""
        request = make_request("Name every variable in full.", corrects="coding-standards", label="reverses")
        resolution = hippo.resolve_capture(request, [], [CORE_RULES])
        self.assertIs(resolution.corrected_node, CORE_RULES)
        self.assertEqual(resolution.answer_change_for_ingest, "reverses")

    def test_repeat_carries_the_node_its_capture_corrects(self) -> None:
        """A repeat of a capture that corrects a node corrects that node too."""
        pending_correction = make_node(
            PENDING_PNPM.relative_path,
            PENDING_PNPM.title,
            "Use pnpm.\n",
            {"corrects": FILED_NPM.stem, "answer_change": "reverses"},
        )
        resolution = hippo.resolve_capture(make_request("Use pnpm."), [pending_correction], [FILED_NPM])
        self.assertIs(resolution.corrected_node, FILED_NPM)
        self.assertEqual(resolution.answer_change_for_ingest, "reverses")

    def test_repeat_of_a_rule_correction_passes_on_a_change_already_compared(self) -> None:
        """A repeat speaks for a core rule only through a capture already compared with it."""
        pending_rule_correction = make_node(
            "inbox/20261201T100000Z-bbbbbb-variable-names.md",
            "Variable names",
            "Name every variable in full.\n",
            {"corrects": CORE_RULES.stem, "answer_change": "restates"},
        )
        request = make_request("Spell every variable name out.", title="Variable names", label="restates")
        resolution = hippo.resolve_capture(request, [pending_rule_correction], [CORE_RULES])
        self.assertIs(resolution.corrected_node, CORE_RULES)
        self.assertEqual(resolution.answer_change_for_ingest, "restates")

    def test_repeat_of_an_uncompared_rule_correction_records_no_change(self) -> None:
        """Without a change recorded against the rule, the repeat's label speaks only for the capture."""
        pending_rule_correction = make_node(
            "inbox/20261201T100000Z-bbbbbb-variable-names.md",
            "Variable names",
            "Name every variable in full.\n",
            {"corrects": CORE_RULES.stem},
        )
        request = make_request("Spell every variable name out.", title="Variable names", label="restates")
        resolution = hippo.resolve_capture(request, [pending_rule_correction], [CORE_RULES])
        self.assertIs(resolution.corrected_node, CORE_RULES)
        self.assertEqual(resolution.answer_change_for_ingest, "")

    def test_recorded_reversal_of_a_rule_stays_one(self) -> None:
        """A restatement of a capture that reverses a core rule still reverses it."""
        pending_rule_reversal = make_node(
            "inbox/20261201T100000Z-bbbbbb-variable-names.md",
            "Variable names",
            "Name every variable in full.\n",
            {"corrects": CORE_RULES.stem, "answer_change": "reverses"},
        )
        request = make_request("Spell every variable name out.", title="Variable names", label="restates")
        resolution = hippo.resolve_capture(request, [pending_rule_reversal], [CORE_RULES])
        self.assertEqual(resolution.answer_change_for_ingest, "reverses")


if __name__ == "__main__":
    unittest.main()
