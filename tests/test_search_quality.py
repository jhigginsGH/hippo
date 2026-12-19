"""A labeled set of realistic searches, each with the node it should find first.

The vault below is made up, but shaped like a real one: short notes, hubs,
long research reports, words most nodes share, and traps where a search word
sits inside a longer word ("search" in "research", "string" in "docstring").
"""

from __future__ import annotations

from typing import Dict, List, Tuple

from tests.support import VaultTestCase, hippo

NodeSeed = Tuple[str, Dict[str, hippo.JsonValue], str]

RESEARCH_META: dict[str, hippo.JsonValue] = {
    "type": "research",
    "basis": "researched",
    "last_verified": "2026-12-01",
    "reverify_after_days": 30,
    "sources": [],
    "method": "read the primary sources",
    "confidence": 7,
}


def research_meta(title: str, question: str) -> dict[str, hippo.JsonValue]:
    """Build the frontmatter of a research report.

    Args:
        title: The report's title.
        question: The question it answers.

    Returns:
        The frontmatter, with the shared research fields filled in.
    """
    meta = dict(RESEARCH_META)
    meta["title"] = title
    meta["question"] = question
    return meta


QUALITY_NODES: List[NodeSeed] = [
    (
        "hippo/core/workflow.md",
        {"title": "My development workflow", "type": "preference", "confidence": 7, "tags": ["workflow", "git"]},
        "Sketch a design first, then build it in small steps behind tests.\n"
        "Every change gets a review before it merges. Notes are kept in Hippo.\n"
        "Pair on anything that touches billing.\n"
        "Check the notes before asking a question they already answer.\n",
    ),
    (
        "hippo/core/coding-standards.md",
        {"title": "Coding standards", "type": "preference", "confidence": 10, "tags": ["go", "sql"]},
        "Keep functions short and name each one for what it returns.\n"
        "Prefer early returns to nested conditions.\n"
        "Every public function gets a docstring documenting each parameter and the return value.\n"
        "Run the type checker in strict mode.\n",
    ),
    (
        "hippo/core/me.md",
        {"title": "About me", "type": "fact", "confidence": 9},
        "I am a data analyst. I mostly write Go and SQL.\n"
        "My projects include a garden planner, a budgeting tool and this vault.\n",
    ),
    (
        "hippo/hubs/hippo.md",
        {"title": "Hippo", "type": "hub", "confidence": 9, "tags": ["project"]},
        "My knowledge vault: markdown nodes synced between machines with git.\n"
        "The CLI is one Python file with no dependencies beyond the standard library.\n",
    ),
    (
        "hippo/hubs/tide-research-app.md",
        {"title": "Tide research app", "type": "hub", "confidence": 9, "tags": ["project", "research"]},
        "An app that charts the tides along a stretch of coast in 3D, built with WebGL.\n"
        "Pick a harbor, scrub through the week, and compare high and low water.\n",
    ),
    (
        "hippo/hubs/garden-planner.md",
        {"title": "Garden planner", "type": "hub", "confidence": 8, "tags": ["project"]},
        "A garden planning app that tracks what I planted and explains when to water each bed.\n",
    ),
    (
        "hippo/nodes/package-manager-for-js-projects.md",
        {"title": "Package manager for JS projects", "type": "preference", "confidence": 9, "tags": ["javascript"]},
        "Use pnpm, not npm or yarn, in every JavaScript and TypeScript project. Commit the lockfile.\n",
    ),
    (
        "hippo/nodes/branch-naming.md",
        {"title": "Branch naming", "type": "preference", "confidence": 9, "tags": ["git"]},
        "Start a branch name with your initials and a short slug, as in jd/dark-mode.\n"
        "Keep it under thirty characters.\n",
    ),
    (
        "hippo/nodes/commit-subject-length.md",
        {"title": "Commit subject length", "type": "decision", "confidence": 8, "tags": ["git"]},
        "Keep a commit subject under sixty characters and explain the reason in the body.\n",
    ),
    (
        "hippo/nodes/merge-method-for-pull-requests.md",
        {"title": "Merge method for pull requests", "type": "preference", "confidence": 8, "tags": ["git"]},
        "Squash-merge every pull request so each change lands as a single commit.\n",
    ),
    (
        "hippo/nodes/editor-color-theme.md",
        {"title": "Editor color theme", "type": "preference", "confidence": 9, "tags": ["desktop"]},
        "Use a light, high-contrast color theme in every code editor.\n",
    ),
    (
        "hippo/nodes/where-meeting-notes-are-exported.md",
        {"title": "Where meeting notes are exported", "type": "fact", "confidence": 9},
        "Meeting notes are exported as markdown into the shared drive's notes folder, one file per meeting.\n",
    ),
    (
        "hippo/nodes/tests-before-a-pull-request.md",
        {"title": "Tests before a pull request", "type": "preference", "confidence": 9, "tags": ["ci"]},
        "Run the full test suite locally before opening a pull request.\n",
    ),
    (
        "hippo/nodes/machine-names.md",
        {"title": "Names of my computers", "type": "fact", "confidence": 8},
        "My desktop is called forge and my laptop is called sparrow.\n",
    ),
    (
        "hippo/nodes/model-for-chat-assistants.md",
        {"title": "Model for chat assistants", "type": "preference", "confidence": 7},
        "Use the fastest model for quick questions and the strongest one for long reports.\n",
    ),
    (
        "hippo/nodes/size-of-pull-requests.md",
        {"title": "Size of pull requests", "type": "preference", "confidence": 8, "tags": ["git"]},
        "Keep each pull request under four hundred changed lines; split larger work into a series.\n",
    ),
    (
        "hippo/nodes/commented-out-code.md",
        {"title": "Commented-out code", "type": "lesson", "confidence": 7},
        "Delete commented-out code instead of keeping it; version control holds the old version.\n",
    ),
    (
        "hippo/nodes/performance-budget.md",
        {"title": "Performance budget for websites", "type": "preference", "confidence": 7, "tags": ["web"]},
        "Pages load in under two seconds on a mid-range phone. Measure with Lighthouse before each release.\n",
    ),
    (
        "hippo/nodes/form-validation.md",
        {"title": "Form validation", "type": "preference", "confidence": 7, "tags": ["web"]},
        "Validate each form field on blur and again on submit, and show the error beside the field.\n",
    ),
    (
        "hippo/research/sourdough-starter/2026-12-01-sourdough-starter.md",
        research_meta("Keeping a sourdough starter", "How often should a sourdough starter be fed?"),
        "A starter kept at room temperature is usually fed once or twice a day.\n"
        "A levain is a portion of starter built up the night before baking.\n"
        "A starter kept in the fridge needs feeding only about once a week.\n"
        "Hooch, a grey liquid on top, means the starter is hungry, not spoiled.\n"
        "Studies of starter microbes find mostly lactic acid bacteria and wild yeast.\n",
    ),
    (
        "hippo/research/canvas-game-performance/2026-12-01-canvas-game-performance.md",
        research_meta("Rendering performance in canvas games", "How do I keep a canvas game at 60 frames per second?"),
        "Batching sprites cuts draw calls when many objects share a texture.\n"
        "Release images and audio you no longer use, or memory grows.\n"
        "Profile with the browser's performance panel before optimizing.\n",
    ),
    (
        "hippo/research/sqlite-full-text/2026-12-01-sqlite-full-text.md",
        research_meta("Full-text search in SQLite", "How does SQLite's FTS5 extension rank matches?"),
        "FTS5 ranks matches with bm25(), which takes a weight for each column.\n"
        "The porter tokenizer stems English words; the trigram tokenizer matches substrings.\n",
    ),
]

# Each search, phrased as an agent or I would type it, and the node it should find first.
LABELED_SEARCHES: List[Tuple[str, str]] = [
    ("package manager for JS projects", "hippo/nodes/package-manager-for-js-projects.md"),
    ("should I use npm or pnpm", "hippo/nodes/package-manager-for-js-projects.md"),
    ("how do I name branches", "hippo/nodes/branch-naming.md"),
    ("which color theme do I use in the editor", "hippo/nodes/editor-color-theme.md"),
    ("where do exported meeting notes go", "hippo/nodes/where-meeting-notes-are-exported.md"),
    ("how long should a commit subject be", "hippo/nodes/commit-subject-length.md"),
    ("squash or merge pull requests", "hippo/nodes/merge-method-for-pull-requests.md"),
    ("running the tests before opening a pull request", "hippo/nodes/tests-before-a-pull-request.md"),
    ("ci", "hippo/nodes/tests-before-a-pull-request.md"),
    ("what is my laptop called", "hippo/nodes/machine-names.md"),
    ("which model for long reports", "hippo/nodes/model-for-chat-assistants.md"),
    ("size limit in changed lines", "hippo/nodes/size-of-pull-requests.md"),
    ("keeping commented out code", "hippo/nodes/commented-out-code.md"),
    ("docstrings for parameters and return values", "hippo/core/coding-standards.md"),
    ("form fields", "hippo/nodes/form-validation.md"),
    ("website performance budget", "hippo/nodes/performance-budget.md"),
    ("levain", "hippo/research/sourdough-starter/2026-12-01-sourdough-starter.md"),
    ("how often to feed a sourdough starter", "hippo/research/sourdough-starter/2026-12-01-sourdough-starter.md"),
    ("canvas draw calls and sprite batching", "hippo/research/canvas-game-performance/2026-12-01-canvas-game-performance.md"),
    ("sqlite full text search ranking", "hippo/research/sqlite-full-text/2026-12-01-sqlite-full-text.md"),
    ("string search ranking with bm25", "hippo/research/sqlite-full-text/2026-12-01-sqlite-full-text.md"),
    ("tide charts", "hippo/hubs/tide-research-app.md"),
    ("garden planning app", "hippo/hubs/garden-planner.md"),
    ("what languages do I write", "hippo/core/me.md"),
    ("design small steps review workflow", "hippo/core/workflow.md"),
]

class SearchQualityTests(VaultTestCase):
    """Each realistic search finds the node it is about first."""

    def setUp(self) -> None:
        """Write the labeled vault."""
        super().setUp()
        for relative_path, meta, body in QUALITY_NODES:
            self.write_node(relative_path, meta, body)

    def test_each_search_finds_its_node_first(self) -> None:
        """The node a search is about is ranked first."""
        nodes = hippo.load_nodes(self.vault, hippo.KNOWLEDGE_FOLDERS)
        for query, expected_path in LABELED_SEARCHES:
            with self.subTest(query):
                words = hippo.search_query_words([query])
                ranking = hippo.rank_search(nodes, words)
                ranked_paths: List[str] = []
                for node in ranking.matching_nodes:
                    ranked_paths.append(node.relative_path)
                self.assertTrue(ranked_paths, f"nothing matched {query!r}")
                self.assertEqual(ranked_paths[0], expected_path, ranked_paths[:5])

    def test_search_prints_the_best_ranked_node_as_its_main_result(self) -> None:
        """The command shows the ranking's first node first."""
        result = self.run_cli("search", "tide charts")
        self.assertEqual(result.exit_code, 0, result.errors)
        output_lines = result.output.split("\n")
        first_output_line = output_lines[0]
        self.assertIn("TIDE RESEARCH APP", first_output_line)
