"""Structured and safely printable current-review comparison reports."""

import json
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from whatelse.analysis import Suggestion
from whatelse.policy import Policy
from whatelse.review import Review
from whatelse.review_comparison import (
    CandidateReview,
    RankChange,
    ReviewComparison,
    TriggerChange,
)
from whatelse.review_comparison_output import (
    render_review_comparison_json,
    render_review_comparison_markdown,
    render_review_comparison_text,
)
from whatelse.review_markdown import MarkdownError, code


def _comparison() -> ReviewComparison:
    first = Suggestion(
        "tests/alpha.py", "src/main.py", 4, 5, 4, 10, 0.8, 2, ("a" * 40,)
    )
    second = replace(first, path="tests/beta.py", together=3, confidence=0.6)
    added = replace(first, path="tests/검사\n</code>[x].py")
    baseline = Review("staged", "b" * 40, 10, False, ["src/main.py"], [first, second])
    candidate = CandidateReview(
        Path("policies/relaxed.json"),
        Policy(top=4, min_support=2),
        replace(baseline, suggestions=[second, added]),
        (added.path,),
        (first.path,),
        (RankChange(second.path, 2, 1),),
    )
    return ReviewComparison(Policy(), baseline, (candidate,))


class ReviewComparisonOutputTests(unittest.TestCase):
    def test_json_preserves_ranked_paths_settings_deltas_and_optional_context(
        self,
    ) -> None:
        comparison = _comparison()
        previous = {"src/main.py": ["src/old\nname.py"]}
        baseline = replace(
            comparison.baseline,
            previous_paths=previous,
            focus_patterns=("src/**",),
            focus_paths=["src/main.py"],
        )
        candidate = replace(
            comparison.candidates[0],
            review=replace(comparison.candidates[0].review, previous_paths={}),
        )
        comparison = replace(
            comparison, baseline=baseline, candidates=(candidate, candidate)
        )

        rendered = render_review_comparison_json(
            comparison, policy_source="base:.whatelse.json"
        )

        report = json.loads(rendered)
        self.assertEqual(report["scope"], "staged")
        self.assertEqual(report["history_tip"], "b" * 40)
        self.assertEqual(report["eligible_commits"], 10)
        self.assertFalse(report["shallow"])
        self.assertEqual(report["changed"], baseline.changed)
        self.assertEqual(report["focus_patterns"], ["src/**"])
        self.assertEqual(report["focus_paths"], ["src/main.py"])
        self.assertEqual(report["policy_source"], "base:.whatelse.json")
        self.assertEqual(report["baseline"]["previous_paths"], previous)
        self.assertEqual(
            report["baseline"]["settings"],
            json.loads(json.dumps(asdict(comparison.baseline_policy.settings()))),
        )
        self.assertEqual(len(report["candidates"]), 2)
        self.assertEqual(report["candidates"][0], report["candidates"][1])
        actual = report["candidates"][0]
        self.assertEqual(actual["comparison_policy"], str(candidate.comparison_policy))
        self.assertEqual(
            actual["settings"],
            json.loads(json.dumps(asdict(candidate.policy.settings()))),
        )
        self.assertEqual(
            [item["path"] for item in actual["suggestions"]],
            [item.path for item in candidate.review.suggestions],
        )
        self.assertEqual(actual["added"], list(candidate.added))
        self.assertEqual(actual["removed"], list(candidate.removed))
        self.assertEqual(
            actual["rank_changes"], [{"path": "tests/beta.py", "before": 2, "after": 1}]
        )
        self.assertEqual(actual["previous_paths"], {})
        self.assertTrue(rendered.endswith("\n"))
        self.assertFalse(rendered.endswith("\n\n"))

    def test_json_omits_inactive_optional_context(self) -> None:
        report = json.loads(render_review_comparison_json(_comparison()))
        self.assertFalse(
            {"policy_source", "focus_patterns", "focus_paths"} & report.keys()
        )
        self.assertNotIn("previous_paths", report["baseline"])
        self.assertNotIn("previous_paths", report["candidates"][0])
        self.assertNotIn("trigger_changes", report["candidates"][0])

    def test_markdown_escapes_paths_and_links_ordered_evidence(self) -> None:
        comparison = _comparison()
        candidate = replace(
            comparison.candidates[0], comparison_policy=Path("policy\n<script>.json")
        )
        comparison = replace(comparison, candidates=(candidate,))

        markdown = render_review_comparison_markdown(
            comparison, "https://github.com/owner/repo/", policy_source="base:\x1b[31m"
        )

        self.assertIn(f"#### Policy {code(str(candidate.comparison_policy))}", markdown)
        self.assertIn(f"1. {code('tests/beta.py')}", markdown)
        self.assertIn(f"2. {code(candidate.added[0])}", markdown)
        self.assertIn(f"Added {code(candidate.added[0])}", markdown)
        self.assertIn(f"Removed {code(candidate.removed[0])}", markdown)
        self.assertIn(f"Rank changes {code('tests/beta.py')} 2 -> 1", markdown)
        self.assertIn("https://github.com/owner/repo/commit/" + "a" * 40, markdown)
        self.assertNotIn("<script>", markdown)
        self.assertNotIn("\x1b", markdown)
        self.assertNotIn(candidate.added[0], markdown)
        self.assertTrue(markdown.endswith("\n"))
        self.assertFalse(markdown.endswith("\n\n"))

    def test_markdown_rejects_invalid_urls_and_evidence_ids(self) -> None:
        comparison = _comparison()
        with self.assertRaises(MarkdownError):
            render_review_comparison_markdown(
                comparison, "https://github.com/owner/repo)bad"
            )
        candidate = comparison.candidates[0]
        invalid = replace(candidate.review.suggestions[0], evidence=("not-a-hash",))
        comparison = replace(
            comparison,
            candidates=(
                replace(
                    candidate, review=replace(candidate.review, suggestions=[invalid])
                ),
            ),
        )
        with self.assertRaises(MarkdownError):
            render_review_comparison_markdown(comparison)

    def test_text_quotes_controls_and_lists_ranked_changes(self) -> None:
        comparison = _comparison()
        text = render_review_comparison_text(comparison, policy_source="\x1b[31m")
        self.assertIn("1. 'tests/beta.py'", text)
        self.assertIn(ascii(comparison.candidates[0].added[0]), text)
        self.assertIn("Rank changes 'tests/beta.py' 2 -> 1", text)
        self.assertNotIn("\x1b", text)
        self.assertTrue(text.endswith("\n"))
        self.assertFalse(text.endswith("\n\n"))

    def test_unchanged_candidate_is_explicit_without_repeating_evidence(self) -> None:
        comparison = _comparison()
        same = CandidateReview(
            Path("same.json"),
            comparison.baseline_policy,
            comparison.baseline,
            (),
            (),
            (),
        )
        comparison = replace(comparison, candidates=(same,))
        for render in (
            render_review_comparison_text,
            render_review_comparison_markdown,
        ):
            with self.subTest(renderer=render.__name__):
                result = render(comparison)
                self.assertIn("No path or rank changes.", result)
        markdown = render_review_comparison_markdown(
            comparison, "https://github.com/owner/repo"
        )
        self.assertEqual(
            markdown.count(f"/commit/{comparison.baseline.history_tip}"), 1
        )
        self.assertEqual(
            sum(
                line.count("/commit/")
                for line in markdown.splitlines()
                if line.startswith("  Evidence ")
            ),
            len(comparison.baseline.suggestions),
        )

    def test_same_paths_with_changed_evidence_retain_details_and_precise_thresholds(
        self,
    ) -> None:
        comparison = _comparison()
        suggestions = comparison.baseline.suggestions
        original = suggestions[0]
        altered = replace(original, trigger="src/alt\n</code>.py", evidence=("c" * 40,))
        candidate = CandidateReview(
            Path("precise.json"),
            Policy(min_confidence=0.6001, min_lift=1.23456789),
            replace(comparison.baseline, suggestions=[altered, suggestions[1]]),
            (),
            (),
            (),
            (TriggerChange(altered.path, original.trigger, altered.trigger),),
        )
        comparison = replace(comparison, candidates=(candidate,))

        text = render_review_comparison_text(comparison)
        markdown = render_review_comparison_markdown(
            comparison, "https://github.com/owner/repo"
        )

        for rendered in (text, markdown):
            self.assertIn("0.6001", rendered)
            self.assertIn("1.23456789", rendered)
            self.assertNotIn("No path or rank changes.", rendered)
            self.assertNotIn(altered.trigger, rendered)
        for quote, rendered in ((ascii, text), (code, markdown)):
            self.assertIn(
                f"Trigger changes {quote(altered.path)} "
                f"{quote(original.trigger)} -> {quote(altered.trigger)}",
                rendered,
            )
        report = json.loads(render_review_comparison_json(comparison))
        self.assertEqual(
            report["candidates"][0]["trigger_changes"],
            [
                {
                    "path": altered.path,
                    "before": original.trigger,
                    "after": altered.trigger,
                }
            ],
        )
        self.assertIn("/commit/" + "c" * 40, markdown)
        self.assertEqual(
            sum(
                line.count("/commit/")
                for line in markdown.splitlines()
                if line.startswith("  Evidence ")
            ),
            4,
        )


if __name__ == "__main__":
    unittest.main()
