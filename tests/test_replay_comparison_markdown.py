"""Paired Markdown report metrics, policy order and safe path handling."""

import unittest
from dataclasses import replace
from pathlib import Path

from whatelse.analysis import REPLAY_STATUSES, ReplayTopPoint
from whatelse.policy import Policy
from whatelse.replay_comparison import ReplayComparison, ReplayMetrics
from whatelse.replay_comparison_markdown import render_replay_comparison_markdown
from whatelse.replay_policies import PolicyComparisons, ReplayOptions
from whatelse.replay_run import ReplayProfile
from whatelse.review_markdown import code


def _options() -> ReplayOptions:
    return ReplayOptions(
        revision=None,
        trials=6,
        lookback=None,
        skip_trials=0,
        focus_patterns=(),
        hidden_path_patterns=(),
        tracked_only=False,
        follow_renames=False,
        compare="broader",
        compare_policies=(),
        details=False,
        diagnose=False,
        top_curve=(),
        as_json=False,
    )


def _result() -> PolicyComparisons:
    baseline = ReplayMetrics(1, 2, 3, 2, 3, 5)
    variant = ReplayMetrics(2, 3, 6, 1, 2, 4)
    return PolicyComparisons(
        comparisons=(ReplayComparison(4, baseline, variant, 1, 0, 1, 2),),
        policies=(Policy(top=2, min_confidence=0.6001),) * 2,
        profiles=(ReplayProfile(False, True, False), ReplayProfile(True, True, False)),
        history_tip="a" * 40,
        history_commits=20,
        shallow=False,
        policy_source=None,
    )


def _table_rows(markdown: str) -> list[list[str]]:
    return [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in markdown.splitlines()
        if line.startswith("|")
    ]


class ReplayComparisonMarkdownTests(unittest.TestCase):
    def test_paired_report_preserves_both_predictors_and_outcome_counts(self) -> None:
        markdown = render_replay_comparison_markdown(_result(), _options())

        self.assertTrue(markdown.startswith("### Git Whatelse replay comparison\n"))
        self.assertEqual(markdown.count("\n#### Baseline\n"), 1)
        self.assertIn("#### Variant with broader suggestions", markdown)
        rows = _table_rows(markdown)
        self.assertIn(["Hidden-file recovery", "1/4 (25%)", "2/4 (50%)"], rows)
        self.assertIn(["Hidden-file recovery", "2/4 (50%)", "1/4 (25%)"], rows)
        self.assertIn(["Trials with suggestions", "2/4 (50%)", "3/4 (75%)"], rows)
        self.assertIn(["Trials with suggestions", "3/4 (75%)", "2/4 (50%)"], rows)
        self.assertIn(["Suggestions displayed", "3", "5"], rows)
        self.assertIn(["Suggestions displayed", "6", "4"], rows)
        self.assertIn(["1", "0", "1", "2"], rows)
        self.assertIn("0.6001", markdown)
        self.assertIn("Broader suggestions off", markdown)
        self.assertIn("Broader suggestions on", markdown)
        self.assertIn("tracked paths only on", markdown)
        self.assertTrue(markdown.endswith("\n"))
        self.assertFalse(markdown.endswith("\n\n"))

    def test_batch_keeps_candidate_order_and_prints_baseline_metrics_once(self) -> None:
        result = _result()
        first = result.comparisons[0]
        second = replace(
            first,
            variant=ReplayMetrics(0, 0, 0, 1, 2, 3),
            gained=0,
            lost=1,
            both_hit=0,
            neither=3,
        )
        paths = (Path("z-policy.json"), Path("a-policy.json"))
        result = replace(
            result,
            comparisons=(first, second),
            policies=(*result.policies, Policy(top=8)),
            profiles=(*result.profiles, ReplayProfile(False, False, False)),
        )
        options = replace(_options(), compare=None, compare_policies=paths)

        markdown = render_replay_comparison_markdown(result, options)

        self.assertLess(
            markdown.index(f"#### Policy {code(str(paths[0]))}"),
            markdown.index(f"#### Policy {code(str(paths[1]))}"),
        )
        rows = _table_rows(markdown)
        self.assertEqual(
            rows.count(["Hidden-file recovery", "1/4 (25%)", "2/4 (50%)"]), 1
        )
        self.assertIn(["Hidden-file recovery", "0/4 (0%)", "1/4 (25%)"], rows)
        self.assertIn(["0", "1", "0", "3"], rows)
        self.assertIn("Top 8", markdown)

    def test_zero_trials_with_diagnostics_and_curves_are_defined(self) -> None:
        counts = dict.fromkeys(REPLAY_STATUSES, 0)
        curve = (ReplayTopPoint(1, 0, 0, 0, 0, 0, 0),)
        metrics = ReplayMetrics(0, 0, 0, 0, 0, 0)
        comparison = ReplayComparison(
            0,
            metrics,
            metrics,
            0,
            0,
            0,
            0,
            baseline_diagnostics=counts,
            variant_diagnostics=counts,
            baseline_top_curve=curve,
            variant_top_curve=curve,
        )
        result = replace(
            _result(), comparisons=(comparison,), history_tip=None, history_commits=0
        )

        markdown = render_replay_comparison_markdown(
            result, replace(_options(), diagnose=True, top_curve=(1,))
        )

        self.assertIn(
            ["Hidden-file recovery", "0/0 (n/a)", "0/0 (n/a)"], _table_rows(markdown)
        )
        self.assertIn("Baseline hidden-file outcomes", markdown)
        self.assertIn("Variant with broader suggestions hidden-file outcomes", markdown)
        self.assertIn("Baseline recovery by recommendation limit", markdown)
        self.assertIn(
            "Variant with broader suggestions recovery by recommendation limit",
            markdown,
        )

    def test_policy_paths_patterns_and_source_cannot_escape_markdown(self) -> None:
        path = Path("policy|name\n<script>.json")
        pattern = "src/<tag>|*"
        policy = replace(
            _result().policies[0],
            include_suggestions=(pattern,),
            exclude_suggestions=("tests/\x1b[31m*",),
        )
        result = replace(
            _result(),
            policies=(policy, policy),
            policy_source="base:</code>\x1b[31m",
            shallow=True,
        )
        options = replace(
            _options(),
            compare=None,
            compare_policies=(path,),
            focus_patterns=(pattern,),
            hidden_path_patterns=("tests/|*",),
            skip_trials=1,
            lookback=3,
        )

        markdown = render_replay_comparison_markdown(result, options)

        self.assertIn(f"#### Policy {code(str(path))}", markdown)
        self.assertIn(code(pattern), markdown)
        self.assertNotIn("<script>", markdown)
        self.assertNotIn("\x1b", markdown)
        self.assertNotIn(str(path), markdown)
        self.assertIn("Shallow", markdown)

    def test_optional_tables_use_each_side_actual_counts_and_curve(self) -> None:
        result = _result()
        baseline_counts = {
            **dict.fromkeys(REPLAY_STATUSES, 0),
            "recommended": 1,
            "below_threshold": 3,
        }
        variant_counts = {
            **dict.fromkeys(REPLAY_STATUSES, 0),
            "recommended": 2,
            "outside_top": 2,
        }
        baseline_curve = (ReplayTopPoint(1, 1, 2, 2, 2, 3, 3),)
        variant_curve = (ReplayTopPoint(3, 2, 3, 6, 1, 2, 4),)
        compared = replace(
            result.comparisons[0],
            baseline_diagnostics=baseline_counts,
            variant_diagnostics=variant_counts,
            baseline_top_curve=baseline_curve,
            variant_top_curve=variant_curve,
        )

        markdown = render_replay_comparison_markdown(
            replace(result, comparisons=(compared,)), _options()
        )

        baseline, variant = markdown.split("#### Variant with broader suggestions\n", 1)
        self.assertIn(
            ["Recovered in the shortlist", "1/4 (25%)"], _table_rows(baseline)
        )
        self.assertIn(["Recovered in the shortlist", "2/4 (50%)"], _table_rows(variant))
        self.assertIn(
            ["1", "1/4 (25%)", "2/4 (50%)", "2", "2/4 (50%)", "3/4 (75%)", "3"],
            _table_rows(baseline),
        )
        self.assertIn(
            ["3", "2/4 (50%)", "3/4 (75%)", "6", "1/4 (25%)", "2/4 (50%)", "4"],
            _table_rows(variant),
        )

    def test_builtin_profile_labels_describe_the_actual_variant(self) -> None:
        for axis, label, profile in (
            (
                "tracked-only",
                "Variant using tracked paths only",
                ReplayProfile(False, True, False),
            ),
            (
                "follow-renames",
                "Variant following exact renames",
                ReplayProfile(False, True, True),
            ),
        ):
            with self.subTest(axis=axis):
                result = replace(
                    _result(), profiles=(ReplayProfile(False, False, False), profile)
                )
                markdown = render_replay_comparison_markdown(
                    result, replace(_options(), compare=axis)
                )
                self.assertIn(f"#### {label}", markdown)
                self.assertIn(
                    f"rename following {'on' if profile.follow_renames else 'off'}",
                    markdown,
                )


if __name__ == "__main__":
    unittest.main()
