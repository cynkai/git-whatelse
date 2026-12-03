"""Regression tests for comparison on exactly matched replay samples."""

import unittest
from dataclasses import replace

from whatelse.analysis import Replay, ReplayTrial
from whatelse.replay_comparison import (
    ReplayComparison,
    ReplayComparisonError,
    ReplayMetrics,
    compare_replays,
)


def _report(rows: tuple[ReplayTrial, ...]) -> Replay:
    return Replay(
        trials=len(rows),
        covered=sum(bool(row.suggestions) for row in rows),
        hits=sum(row.hidden in row.suggestions for row in rows),
        frequency_hits=sum(row.hidden in row.frequency for row in rows),
        frequency_covered=sum(bool(row.frequency) for row in rows),
        details=rows,
        excluded_hidden=sum(row.hidden_excluded for row in rows),
        untracked_hidden=sum(row.hidden_tracked is False for row in rows),
        outside_inclusions_hidden=sum(row.hidden_outside_inclusions for row in rows),
    )


def _paired_rows() -> tuple[tuple[ReplayTrial, ...], tuple[ReplayTrial, ...]]:
    baseline = (
        ReplayTrial(
            "1",
            "a",
            ("trigger",),
            ("a", "extra"),
            ("noise",),
            True,
            training_commits=10,
            eligible_training_commits=8,
        ),
        ReplayTrial("2", "b", ("trigger",), (), ("b",), True),
        ReplayTrial("3", "c", ("trigger",), ("c",), (), True),
        ReplayTrial("4", "d", ("trigger",), ("miss",), ("miss",), False),
    )
    variant = (
        replace(
            baseline[0],
            suggestions=("miss",),
            frequency=(),
            eligible_training_commits=7,
        ),
        replace(baseline[1], suggestions=("extra", "b"), frequency=("extra",)),
        replace(baseline[2], suggestions=("c", "extra"), frequency=("c",)),
        replace(baseline[3], suggestions=(), frequency=("d", "extra")),
    )
    return baseline, variant


class ReplayComparisonTests(unittest.TestCase):
    def test_pairs_losses_gains_and_display_counts_in_trial_order(self) -> None:
        baseline, variant = _paired_rows()

        result = compare_replays(_report(baseline), _report(variant), details=True)

        self.assertEqual(result.trials, 4)
        self.assertEqual(
            (result.gained, result.lost, result.both_hit, result.neither), (1, 1, 1, 1)
        )
        self.assertEqual(result.baseline, ReplayMetrics(2, 3, 4, 1, 3, 3))
        self.assertEqual(result.variant, ReplayMetrics(2, 3, 5, 2, 3, 4))
        rows = result.details
        assert rows is not None
        self.assertEqual(
            [(row.oid, row.hidden, row.outcome) for row in rows],
            [
                ("1", "a", "lost"),
                ("2", "b", "gained"),
                ("3", "c", "both_hit"),
                ("4", "d", "neither"),
            ],
        )
        first = rows[0]
        self.assertEqual(first.visible, ("trigger",))
        self.assertEqual(first.baseline_suggestions, ("a", "extra"))
        self.assertEqual(first.variant_suggestions, ("miss",))
        self.assertEqual(first.baseline_frequency, ("noise",))
        self.assertEqual(first.variant_frequency, ())
        self.assertEqual(
            (
                first.training_commits,
                first.baseline_eligible_training_commits,
                first.variant_eligible_training_commits,
            ),
            (10, 8, 7),
        )

    def test_summary_only_keeps_aggregate_results(self) -> None:
        baseline, variant = _paired_rows()
        left, right = _report(baseline), _report(variant)

        summary = compare_replays(left, right)

        self.assertEqual(
            summary, replace(compare_replays(left, right, details=True), details=None)
        )

    def test_matching_trial_counts_do_not_allow_different_samples(self) -> None:
        baseline, variant = _paired_rows()
        first = variant[0]
        mismatches = (
            replace(first, oid="another"),
            replace(first, hidden="another"),
            replace(first, visible=("another",)),
            replace(first, training_commits=11),
        )
        for mismatch in mismatches:
            with (
                self.subTest(mismatch=mismatch),
                self.assertRaisesRegex(ReplayComparisonError, "trial 1 differs"),
            ):
                compare_replays(_report(baseline), _report((mismatch, *variant[1:])))

        with self.assertRaisesRegex(ReplayComparisonError, "trial 1 differs"):
            compare_replays(_report(baseline), _report(tuple(reversed(variant))))

    def test_rejects_missing_details_or_inconsistent_totals(self) -> None:
        baseline, variant = _paired_rows()
        left, right = _report(baseline), _report(variant)
        with self.assertRaisesRegex(ReplayComparisonError, "trial details"):
            compare_replays(replace(left, details=None), right)
        with self.assertRaisesRegex(ReplayComparisonError, "different numbers"):
            compare_replays(left, _report(variant[:1]))
        with self.assertRaisesRegex(ReplayComparisonError, "baseline replay totals"):
            compare_replays(replace(left, trials=3), right)
        with self.assertRaisesRegex(ReplayComparisonError, "variant replay totals"):
            compare_replays(left, replace(right, frequency_hits=0))
        with self.assertRaisesRegex(ReplayComparisonError, "variant replay totals"):
            compare_replays(left, replace(right, outside_inclusions_hidden=1))

    def test_zero_trials_with_details_remain_comparable(self) -> None:
        empty = _report(())
        metrics = ReplayMetrics(0, 0, 0, 0, 0, 0)

        result = compare_replays(empty, empty, details=True)

        self.assertEqual(result, ReplayComparison(0, metrics, metrics, 0, 0, 0, 0, ()))
