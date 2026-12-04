"""Regression tests for comparison on exactly matched replay samples."""

import unittest
from dataclasses import replace

from whatelse.analysis import (
    REPLAY_STATUSES,
    Replay,
    ReplayEvidence,
    ReplayTopPoint,
    ReplayTrial,
    Suggestion,
)
from whatelse.replay_comparison import (
    ReplayComparison,
    ReplayComparisonError,
    ReplayMetrics,
    ReplayTrialGroup,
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


def _diagnosed(rows: tuple[ReplayTrial, ...]) -> Replay:
    diagnosed = tuple(
        replace(
            row,
            hidden_status="recommended"
            if row.hidden in row.suggestions
            else "outside_top",
        )
        for row in rows
    )
    counts = {
        status: sum(row.hidden_status == status for row in diagnosed)
        for status in REPLAY_STATUSES
    }
    return replace(_report(diagnosed), diagnostics=counts)


class ReplayComparisonTests(unittest.TestCase):
    def test_trial_groups_keep_selected_order_offset_and_partial_final_batch(
        self,
    ) -> None:
        baseline, variant = _paired_rows()
        left, right = _diagnosed(baseline), _diagnosed(variant)
        for details in (False, True):
            with self.subTest(details=details):
                result = compare_replays(
                    left, right, details=details, group_trials=3, skip_trials=5
                )
                self.assertEqual(
                    result.trial_groups,
                    (
                        ReplayTrialGroup(6, 8, 2, 2, 1, 1, 3, 5),
                        ReplayTrialGroup(9, 9, 0, 0, 0, 0, 1, 0),
                    ),
                )
                self.assertEqual(
                    replace(result, trial_groups=None),
                    compare_replays(left, right, details=details),
                )
                assert result.trial_groups is not None
                self.assertEqual(
                    sum(group.baseline_hits for group in result.trial_groups),
                    result.baseline.hits,
                )
                self.assertEqual(
                    sum(group.variant_hits for group in result.trial_groups),
                    result.variant.hits,
                )
                self.assertEqual(
                    sum(group.gained for group in result.trial_groups), result.gained
                )
                self.assertEqual(
                    sum(group.lost for group in result.trial_groups), result.lost
                )
                self.assertEqual(
                    sum(group.baseline_suggestions for group in result.trial_groups),
                    result.baseline.suggestions,
                )
                self.assertEqual(
                    sum(group.variant_suggestions for group in result.trial_groups),
                    result.variant.suggestions,
                )

    def test_trial_groups_support_single_trials_and_whole_sample(self) -> None:
        baseline, variant = _paired_rows()
        left, right = _report(baseline), _report(variant)
        individual = compare_replays(left, right, group_trials=1)
        self.assertEqual(
            individual.trial_groups,
            (
                ReplayTrialGroup(1, 1, 1, 0, 0, 1, 2, 1),
                ReplayTrialGroup(2, 2, 0, 1, 1, 0, 0, 2),
                ReplayTrialGroup(3, 3, 1, 1, 0, 0, 1, 2),
                ReplayTrialGroup(4, 4, 0, 0, 0, 0, 1, 0),
            ),
        )
        for size in (4, 10):
            with self.subTest(size=size):
                self.assertEqual(
                    compare_replays(left, right, group_trials=size).trial_groups,
                    (ReplayTrialGroup(1, 4, 2, 2, 1, 1, 4, 5),),
                )

    def test_trial_groups_distinguish_unrequested_empty_and_no_hit_samples(
        self,
    ) -> None:
        empty = _report(())
        self.assertIsNone(compare_replays(empty, empty).trial_groups)
        self.assertEqual(
            compare_replays(empty, empty, group_trials=3, skip_trials=7).trial_groups,
            (),
        )
        baseline, variant = _paired_rows()
        no_hits = compare_replays(
            _report(baseline[3:]), _report(variant[3:]), group_trials=4, skip_trials=2
        )
        self.assertEqual(
            no_hits.trial_groups, (ReplayTrialGroup(3, 3, 0, 0, 0, 0, 1, 0),)
        )
        self.assertIsNone(
            compare_replays(
                _report(baseline), _report(variant), skip_trials=2
            ).trial_groups
        )

    def test_trial_groups_reject_invalid_ranges_and_preserve_sample_validation(
        self,
    ) -> None:
        baseline, variant = _paired_rows()
        left, right = _report(baseline), _report(variant)
        for size in (0, -1):
            with (
                self.subTest(size=size),
                self.assertRaisesRegex(ReplayComparisonError, "positive"),
            ):
                compare_replays(left, right, group_trials=size)
        for size in (None, 2):
            with (
                self.subTest(size=size),
                self.assertRaisesRegex(ReplayComparisonError, "nonnegative"),
            ):
                compare_replays(left, right, group_trials=size, skip_trials=-1)
        with self.assertRaisesRegex(ReplayComparisonError, "trial 1 differs"):
            compare_replays(left, _report(tuple(reversed(variant))), group_trials=2)
        with self.assertRaisesRegex(ReplayComparisonError, "variant replay totals"):
            compare_replays(left, replace(right, hits=0), group_trials=2)

    def test_top_curves_preserve_each_side_without_changing_configured_top_results(
        self,
    ) -> None:
        baseline, variant = _paired_rows()
        left, right = _report(baseline), _report(variant)
        left_curve = (
            ReplayTopPoint(1, 2, 3, 3, 1, 3, 3),
            ReplayTopPoint(5, 2, 3, 4, 1, 3, 3),
        )
        right_curve = (
            ReplayTopPoint(1, 1, 3, 3, 1, 3, 3),
            ReplayTopPoint(5, 2, 3, 5, 2, 3, 4),
        )
        for details in (False, True):
            with self.subTest(details=details):
                result = compare_replays(
                    replace(left, top_curve=left_curve),
                    replace(right, top_curve=right_curve),
                    details=details,
                )
                self.assertEqual(result.baseline_top_curve, left_curve)
                self.assertEqual(result.variant_top_curve, right_curve)
                self.assertEqual(
                    replace(result, baseline_top_curve=(), variant_top_curve=()),
                    compare_replays(left, right, details=details),
                )

    def test_paired_evidence_preserves_each_side_only_when_details_requested(
        self,
    ) -> None:
        baseline, variant = _paired_rows()
        left, right = _diagnosed(baseline), _diagnosed(variant)
        assert left.details is not None
        assert right.details is not None
        suggestion = Suggestion("a", "trigger", 3, 4, 3, 10, 0.75, 2.5, ("commit",))
        before = ReplayEvidence(suggestion, 1, ())
        after = ReplayEvidence(suggestion, 4, ())
        left = replace(
            left,
            details=(
                replace(left.details[0], hidden_evidence=before),
                *left.details[1:],
            ),
        )
        right = replace(
            right,
            details=(
                replace(right.details[0], hidden_evidence=after),
                *right.details[1:],
            ),
        )

        detailed = compare_replays(left, right, details=True)

        assert detailed.details is not None
        self.assertEqual(detailed.details[0].baseline_hidden_evidence, before)
        self.assertEqual(detailed.details[0].variant_hidden_evidence, after)
        self.assertIsNone(detailed.details[1].baseline_hidden_evidence)
        self.assertIsNone(detailed.details[1].variant_hidden_evidence)
        self.assertEqual(compare_replays(left, right), replace(detailed, details=None))

    def test_diagnostics_survive_summary_and_detailed_comparisons(self) -> None:
        baseline, variant = _paired_rows()
        left, right = _diagnosed(baseline), _diagnosed(variant)
        for details in (False, True):
            with self.subTest(details=details):
                result = compare_replays(left, right, details=details)
                self.assertEqual(result.baseline_diagnostics, left.diagnostics)
                self.assertEqual(result.variant_diagnostics, right.diagnostics)
                if details:
                    assert result.details is not None
                    self.assertEqual(
                        [
                            (row.baseline_hidden_status, row.variant_hidden_status)
                            for row in result.details
                        ],
                        [
                            ("recommended", "outside_top"),
                            ("outside_top", "recommended"),
                            ("recommended", "recommended"),
                            ("outside_top", "outside_top"),
                        ],
                    )
                else:
                    self.assertIsNone(result.details)

    def test_diagnostics_can_be_present_on_only_one_side(self) -> None:
        baseline, variant = _paired_rows()
        for left, right in (
            (_diagnosed(baseline), _report(variant)),
            (_report(baseline), _diagnosed(variant)),
        ):
            with self.subTest(baseline_diagnosed=left.diagnostics is not None):
                result = compare_replays(left, right, details=True)
                self.assertEqual(result.baseline_diagnostics, left.diagnostics)
                self.assertEqual(result.variant_diagnostics, right.diagnostics)
                assert result.details is not None
                assert left.details is not None
                assert right.details is not None
                for paired, before, after in zip(
                    result.details, left.details, right.details, strict=True
                ):
                    self.assertEqual(
                        paired.baseline_hidden_status, before.hidden_status
                    )
                    self.assertEqual(paired.variant_hidden_status, after.hidden_status)

    def test_inconsistent_diagnostics_or_hit_statuses_are_rejected(self) -> None:
        baseline, variant = _paired_rows()
        left, right = _diagnosed(baseline), _diagnosed(variant)
        assert left.details is not None
        assert left.diagnostics is not None
        mismatches = (
            replace(left, diagnostics=None),
            replace(left, diagnostics={**left.diagnostics, "recommended": 3}),
            replace(
                left,
                details=(
                    replace(left.details[0], hidden_status=None),
                    *left.details[1:],
                ),
            ),
            replace(
                left,
                details=(
                    replace(left.details[0], hidden_status="outside_top"),
                    *left.details[1:],
                ),
            ),
            replace(
                left,
                details=(
                    left.details[0],
                    replace(left.details[1], hidden_status="recommended"),
                    *left.details[2:],
                ),
            ),
        )
        for index, invalid in enumerate(mismatches):
            with self.subTest(case=index), self.assertRaises(ReplayComparisonError):
                compare_replays(invalid, right)
            with (
                self.subTest(variant_case=index),
                self.assertRaises(ReplayComparisonError),
            ):
                compare_replays(right, invalid)

    def test_zero_trial_diagnostics_are_preserved(self) -> None:
        empty = _diagnosed(())
        result = compare_replays(empty, empty)
        self.assertEqual(result.baseline_diagnostics, dict.fromkeys(REPLAY_STATUSES, 0))
        self.assertEqual(result.variant_diagnostics, result.baseline_diagnostics)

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
