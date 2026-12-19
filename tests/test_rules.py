"""Tests for the pure rules: frontmatter, slugs, guardrails and research expiry."""

from __future__ import annotations

import datetime
import unittest

from tests.support import hippo


def research_meta(confidence: int, sources: list[dict[str, str]]) -> dict[str, hippo.JsonValue]:
    """Build research frontmatter with the given score and sources.

    Args:
        confidence: The confidence score to record.
        sources: The source entries to record.

    Returns:
        Frontmatter for a research report.
    """
    source_values: list[hippo.JsonValue] = []
    for source in sources:
        source_values.append(dict(source))
    return {
        "type": "research",
        "basis": "researched",
        "confidence": confidence,
        "confidence_reason": "official docs read directly",
        "sources": source_values,
    }


OFFICIAL_SOURCE = {
    "class": "primary-official",
    "url": "https://react.dev/learn",
    "accessed": "2026-12-08",
}
COMMUNITY_SOURCE = {
    "class": "community",
    "url": "https://forum.example/thread",
    "accessed": "2026-12-08",
}


class FrontmatterTests(unittest.TestCase):
    """Nodes survive a round trip through the frontmatter format."""

    def test_round_trip_keeps_every_value(self) -> None:
        """Formatting then parsing returns the same metadata and body."""
        meta: dict[str, hippo.JsonValue] = {
            "title": "Use pnpm: not npm",
            "type": "preference",
            "tags": ["javascript", "tooling"],
            "confidence": 9,
            "confidence_pinned": True,
            "sources": [{"class": "community", "url": "https://forum.example/thread"}],
        }
        node_text = hippo.format_node(meta, "Body line.\n")
        parsed_meta, parsed_body = hippo.parse_node_text(node_text)
        self.assertEqual(parsed_meta, meta)
        self.assertEqual(parsed_body, "Body line.\n")

    def test_hand_written_yaml_lists_are_read(self) -> None:
        """Unquoted flow lists and block lists written by hand both parse."""
        node_text = "---\ntags: [a, b]\nauthor_model: human\nquotes:\n  - first\n  - second\n---\nBody\n"
        parsed_meta, parsed_body = hippo.parse_node_text(node_text)
        self.assertEqual(parsed_meta["tags"], ["a", "b"])
        self.assertEqual(parsed_meta["quotes"], ["first", "second"])
        self.assertEqual(parsed_meta["author_model"], "human")
        self.assertEqual(parsed_body, "Body\n")

    def test_hand_written_block_mappings_and_comments_are_read(self) -> None:
        """Block-style source entries and trailing comments parse as YAML would."""
        node_text = (
            "---\n"
            "status: active   # still true\n"
            "title: \"Yaml topic\" # the title\n"
            "scope: 'global' # everywhere\n"
            "confidence: 7 # one observation\n"
            "sources:\n"
            "  - class: primary-official\n"
            "    url: https://react.dev/learn\n"
            "    accessed: 2026-12-08\n"
            "  - class: community\n"
            "    url: https://forum.example/thread\n"
            "---\n"
            "Body\n"
        )
        parsed_meta, _parsed_body = hippo.parse_node_text(node_text)
        self.assertEqual(parsed_meta["status"], "active")
        self.assertEqual(parsed_meta["title"], "Yaml topic")
        self.assertEqual(parsed_meta["scope"], "global")
        self.assertEqual(parsed_meta["confidence"], 7)
        expected_sources = [
            {"class": "primary-official", "url": "https://react.dev/learn", "accessed": "2026-12-08"},
            {"class": "community", "url": "https://forum.example/thread"},
        ]
        self.assertEqual(parsed_meta["sources"], expected_sources)

    def test_text_without_frontmatter_is_all_body(self) -> None:
        """A file with no frontmatter block has empty metadata."""
        parsed_meta, parsed_body = hippo.parse_node_text("Just text\n")
        self.assertEqual(parsed_meta, {})
        self.assertEqual(parsed_body, "Just text\n")


class SlugTests(unittest.TestCase):
    """Slugs are stable and valid on Windows."""

    def test_slug_is_lowercase_kebab(self) -> None:
        """Punctuation and case collapse to a kebab-case slug."""
        self.assertEqual(hippo.slugify("Use pnpm, not npm: always!"), "use-pnpm-not-npm-always")

    def test_reserved_windows_name_is_avoided(self) -> None:
        """A slug never equals a reserved Windows device name."""
        self.assertEqual(hippo.slugify("CON"), "node-con")

    def test_filename_problems_are_reported(self) -> None:
        """Colons, trailing dots and reserved names are flagged."""
        self.assertEqual(hippo.filename_problems("use-pnpm.md"), [])
        self.assertTrue(hippo.filename_problems("12:30-node.md"))
        self.assertTrue(hippo.filename_problems("node."))
        self.assertTrue(hippo.filename_problems("aux.md"))


class GuardrailTests(unittest.TestCase):
    """The CLI accepts or rejects a score by the documented guardrails."""

    def test_guardrail_table(self) -> None:
        """Each case yields the expected accept or reject."""
        quoted: dict[str, hippo.JsonValue] = {
            "type": "preference",
            "basis": "stated",
            "confidence": 10,
            "confidence_reason": "user said it verbatim",
            "quotes": ["I always use pnpm"],
        }
        high_without_evidence: dict[str, hippo.JsonValue] = {
            "type": "fact",
            "basis": "observed",
            "confidence": 8,
            "confidence_reason": "seen in the code",
        }
        verified: dict[str, hippo.JsonValue] = {
            "type": "fact",
            "basis": "observed",
            "confidence": 9,
            "confidence_reason": "ran the test suite",
            "verified": ["ran npm test, 40 passed"],
        }
        bare_inference_high: dict[str, hippo.JsonValue] = {
            "type": "lesson",
            "basis": "inferred",
            "confidence": 7,
            "confidence_reason": "seems likely from context",
        }
        bare_inference_capped: dict[str, hippo.JsonValue] = {
            "type": "lesson",
            "basis": "inferred",
            "confidence": 6,
            "confidence_reason": "seems likely from context",
        }
        missing_reason: dict[str, hippo.JsonValue] = {
            "type": "fact",
            "basis": "observed",
            "confidence": 5,
            "confidence_reason": "",
        }
        out_of_range: dict[str, hippo.JsonValue] = {
            "type": "fact",
            "basis": "observed",
            "confidence": 11,
            "confidence_reason": "one clear observation",
        }
        pinned: dict[str, hippo.JsonValue] = {
            "type": "preference",
            "basis": "inferred",
            "confidence": 10,
            "confidence_reason": "pinned by hand",
            "confidence_pinned": True,
        }
        human_written: dict[str, hippo.JsonValue] = {
            "type": "preference",
            "basis": "stated",
            "author_model": "human",
            "confidence": 10,
            "confidence_reason": "written by me",
        }
        floor_claimed = research_meta(6, [OFFICIAL_SOURCE])
        floor_claimed["primary_floor"] = True
        floor_met = research_meta(8, [OFFICIAL_SOURCE])
        floor_met["primary_floor"] = True
        floor_without_official = research_meta(8, [COMMUNITY_SOURCE])
        floor_without_official["primary_floor"] = True
        unlocatable_source = research_meta(5, [{"class": "community", "accessed": "2026-12-08"}])
        cases: list[tuple[str, dict[str, hippo.JsonValue], bool]] = [
            ("quote supports a 10", quoted, True),
            ("8 without primary evidence", high_without_evidence, False),
            ("verification step supports a 9", verified, True),
            ("bare inference above 6", bare_inference_high, False),
            ("bare inference at 6", bare_inference_capped, True),
            ("missing reason", missing_reason, False),
            ("score above 10", out_of_range, False),
            ("pinned score is left alone", pinned, True),
            ("hand-written node supports a 10", human_written, True),
            ("research with no sources at 4", research_meta(4, []), False),
            ("research with no sources at 3", research_meta(3, []), True),
            ("community research at 5", research_meta(5, [COMMUNITY_SOURCE]), True),
            ("community research at 8", research_meta(8, [COMMUNITY_SOURCE]), False),
            ("official docs floor: scored 6", floor_claimed, False),
            ("official docs floor: scored 8", floor_met, True),
            ("floor claimed without official source", floor_without_official, False),
            ("official source, floor not claimed, 6", research_meta(6, [OFFICIAL_SOURCE]), True),
            ("source with no url or path", unlocatable_source, False),
        ]
        confidence_config = hippo.default_confidence_config()
        for label, meta, is_accepted in cases:
            with self.subTest(label):
                problems = hippo.check_guardrails(meta, confidence_config)
                self.assertEqual(problems == [], is_accepted, problems)


class DueTests(unittest.TestCase):
    """Research is due only once its re-verification window has passed."""

    def test_not_due_at_exactly_the_window(self) -> None:
        """A report verified exactly 30 days ago is still inside a 30-day window."""
        last_verified = datetime.date(2026, 11, 8)
        today = datetime.date(2026, 12, 8)
        self.assertFalse(hippo.is_due(last_verified, 30, today))

    def test_due_one_day_past_the_window(self) -> None:
        """A report verified 31 days ago is past a 30-day window."""
        last_verified = datetime.date(2026, 11, 7)
        today = datetime.date(2026, 12, 8)
        self.assertTrue(hippo.is_due(last_verified, 30, today))

    def test_per_topic_override_changes_the_window(self) -> None:
        """A topic's own window overrides the configured default."""
        confidence_config = hippo.default_confidence_config()
        today = datetime.date(2026, 12, 8)
        fast_moving: dict[str, hippo.JsonValue] = {
            "type": "research",
            "status": "active",
            "last_verified": "2026-11-28",
            "reverify_after_days": 7,
        }
        default_window: dict[str, hippo.JsonValue] = {
            "type": "research",
            "status": "active",
            "last_verified": "2026-11-28",
        }
        self.assertEqual(hippo.research_days_overdue(fast_moving, confidence_config, today), 3)
        self.assertEqual(hippo.research_days_overdue(default_window, confidence_config, today), 0)

    def test_scaffold_is_never_due(self) -> None:
        """A scaffold has no findings, so there is nothing to re-verify."""
        confidence_config = hippo.default_confidence_config()
        today = datetime.date(2026, 12, 8)
        scaffold: dict[str, hippo.JsonValue] = {
            "type": "research",
            "status": "active",
            "last_verified": "2025-01-01",
            "scaffold": True,
        }
        self.assertEqual(hippo.research_days_overdue(scaffold, confidence_config, today), 0)

    def test_superseded_report_is_never_due(self) -> None:
        """A superseded report is history and is not re-verified."""
        confidence_config = hippo.default_confidence_config()
        today = datetime.date(2026, 12, 8)
        superseded: dict[str, hippo.JsonValue] = {
            "type": "research",
            "status": "superseded",
            "last_verified": "2025-01-01",
        }
        self.assertEqual(hippo.research_days_overdue(superseded, confidence_config, today), 0)


if __name__ == "__main__":
    unittest.main()
