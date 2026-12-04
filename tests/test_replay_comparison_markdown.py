"""Paired Markdown report metrics, policy order and safe path handling."""

import re
import unittest
from dataclasses import replace
from pathlib import Path

from whatelse.analysis import (
    REPLAY_STATUSES,
    ReplayEvidence,
    ReplayTopPoint,
    Suggestion,
)
from whatelse.policy import Policy
from whatelse.replay_comparison import (
    PairedTrial,
    ReplayComparison,
    ReplayMetrics,
    ReplayTrialGroup,
)
from whatelse.replay_comparison_markdown import render_replay_comparison_markdown
from whatelse.replay_policies import PolicyComparisons, ReplayOptions
from whatelse.replay_run import ReplayProfile
from whatelse.review_markdown import MarkdownError, code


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


def _detailed_result() -> PolicyComparisons:
    hidden = "tests/a|b\n<script>.py"
    suggestion = Suggestion(hidden, "src/one|.py", 2, 4, 2, 10, 0.5, 2.5, ("e" * 40,))
    rows = (
        PairedTrial(
            "1" * 40,
            hidden,
            ("src/one|.py", "src/\x1b[31m.py"),
            "gained",
            (),
            (hidden,),
            (hidden,),
            (),
            10,
            8,
            7,
            "below_threshold",
            "recommended",
            ReplayEvidence(suggestion, None, ("min_support",)),
            ReplayEvidence(suggestion, 1, ()),
        ),
        PairedTrial(
            "2" * 40,
            "two.py",
            ("trigger.py",),
            "lost",
            ("two.py",),
            (),
            (),
            ("two.py",),
            11,
            9,
            8,
        ),
        PairedTrial(
            "3" * 40,
            "three.py",
            ("trigger.py",),
            "both_hit",
            ("three.py", "extra.py"),
            ("three.py", "extra.py"),
            (),
            (),
            12,
            10,
            9,
        ),
        PairedTrial(
            "4" * 40,
            "four.py",
            ("trigger.py",),
            "neither",
            ("miss.py",),
            ("miss.py",),
            (),
            (),
            13,
            11,
            10,
        ),
    )
    metrics = ReplayMetrics(2, 3, 4, 1, 1, 1)
    comparison = ReplayComparison(4, metrics, metrics, 1, 1, 1, 1, rows)
    return replace(_result(), comparisons=(comparison,))


class ReplayComparisonMarkdownTests(unittest.TestCase):
    def test_trial_groups_use_local_denominators_and_ignore_detail_filters(
        self,
    ) -> None:
        result = _detailed_result()
        comparison = replace(
            result.comparisons[0],
            trial_groups=(
                ReplayTrialGroup(3, 5, 2, 2, 1, 1, 3, 3),
                ReplayTrialGroup(6, 6, 0, 0, 0, 0, 1, 1),
            ),
            variant_diagnostics={
                **dict.fromkeys(REPLAY_STATUSES, 0),
                "recommended": 2,
                "outside_top": 2,
            },
            variant_top_curve=(ReplayTopPoint(2, 2, 3, 4, 1, 1, 1),),
        )
        result = replace(result, comparisons=(comparison,))
        for outcome in (None, "changed", "gained", "lost", "reranked"):
            with self.subTest(outcome=outcome):
                options = replace(
                    _options(),
                    group_trials=3,
                    skip_trials=2,
                    details=True,
                    detail_outcome=outcome,
                )
                markdown = render_replay_comparison_markdown(result, options)
                before, grouped = markdown.split(
                    "Trial groups (up to 3 trials each, newest first)\n", 1
                )
                section, after = grouped.split("#### Variant", 1)
                self.assertEqual(
                    _table_rows(section),
                    [
                        [
                            "Trial range",
                            "Baseline hits",
                            "Candidate hits",
                            "Gained",
                            "Lost",
                            "Baseline suggestions",
                            "Candidate suggestions",
                        ],
                        ["---"] * 7,
                        ["3–5", "2/3 (67%)", "2/3 (67%)", "1", "1", "3", "3"],
                        ["6–6", "0/1 (0%)", "0/1 (0%)", "0", "0", "1", "1"],
                    ],
                )
                self.assertIn("Recovery changes from baseline", before)
                self.assertIn("hidden-file outcomes", after)
                self.assertIn("recovery by recommendation limit", after)
                self.assertIn("<summary>Trial details (", after)
                self.assertEqual(
                    markdown.replace(
                        "\nTrial groups (up to 3 trials each, newest first)\n"
                        + section,
                        "\n",
                    ),
                    render_replay_comparison_markdown(
                        result, replace(options, group_trials=None)
                    ),
                )

    def test_trial_groups_follow_candidate_order_and_each_candidates_data(self) -> None:
        result = _result()
        first = replace(
            result.comparisons[0],
            trial_groups=(ReplayTrialGroup(1, 4, 1, 2, 1, 0, 3, 6),),
        )
        second = replace(
            first,
            variant=ReplayMetrics(0, 1, 2, 0, 0, 0),
            gained=0,
            lost=1,
            both_hit=0,
            neither=3,
            trial_groups=(ReplayTrialGroup(1, 4, 1, 0, 0, 1, 3, 2),),
        )
        result = replace(
            result,
            comparisons=(first, second),
            policies=(*result.policies, result.policies[1]),
            profiles=(*result.profiles, result.profiles[1]),
        )
        paths = (Path("z|policy.json"), Path("a-policy.json"))
        options = replace(
            _options(), compare=None, compare_policies=paths, group_trials=5
        )
        markdown = render_replay_comparison_markdown(result, options)
        overview, first_section = markdown.split(
            f"#### Policy {code(str(paths[0]))}\n", 1
        )
        first_section, second_section = first_section.split(
            f"#### Policy {code(str(paths[1]))}\n", 1
        )
        self.assertNotIn("Trial groups", overview)
        self.assertEqual(
            markdown.count("Trial groups (up to 5 trials each, newest first)"), 2
        )
        self.assertEqual(
            _table_rows(first_section)[-1],
            ["1–4", "1/4 (25%)", "2/4 (50%)", "1", "0", "3", "6"],
        )
        self.assertEqual(
            _table_rows(second_section)[-1],
            ["1–4", "1/4 (25%)", "0/4 (0%)", "0", "1", "3", "2"],
        )

    def test_trial_groups_require_request_and_data_and_show_empty_sample(self) -> None:
        result = _result()
        plain = render_replay_comparison_markdown(result, _options())
        self.assertEqual(
            render_replay_comparison_markdown(
                result, replace(_options(), group_trials=2)
            ),
            plain,
        )
        groups = (ReplayTrialGroup(1, 4, 1, 2, 1, 0, 3, 6),)
        grouped = replace(
            result, comparisons=(replace(result.comparisons[0], trial_groups=groups),)
        )
        self.assertEqual(render_replay_comparison_markdown(grouped, _options()), plain)
        empty = ReplayMetrics(0, 0, 0, 0, 0, 0)
        result = replace(
            result,
            comparisons=(
                ReplayComparison(0, empty, empty, 0, 0, 0, 0, (), trial_groups=()),
            ),
        )
        markdown = render_replay_comparison_markdown(
            result,
            replace(_options(), group_trials=2, details=True, detail_outcome="gained"),
        )
        section = markdown.split(
            "Trial groups (up to 2 trials each, newest first)\n", 1
        )[1].split("<details>", 1)[0]
        self.assertEqual(section.strip(), "No trials in the selected sample.")
        self.assertIn("Trial details (0 of 0, gained)", markdown)

    def test_policy_overview_uses_exact_metrics_signed_deltas_and_input_order(
        self,
    ) -> None:
        result = _result()
        plus = result.comparisons[0]
        minus = replace(
            plus,
            variant=ReplayMetrics(0, 0, 0, 2, 2, 4),
            gained=0,
            lost=1,
            both_hit=0,
            neither=3,
        )
        neutral = replace(
            plus,
            variant=ReplayMetrics(1, 2, 4, 0, 2, 3),
            gained=1,
            lost=1,
            both_hit=0,
            neither=2,
        )
        paths = (
            Path("z|policy\n<script>.json"),
            Path("a-less.json"),
            Path("middle same.json"),
        )
        result = replace(
            result,
            comparisons=(plus, minus, neutral),
            policies=(result.policies[0],) * 4,
            profiles=(result.profiles[0],) * 4,
        )

        markdown = render_replay_comparison_markdown(
            result, replace(_options(), compare=None, compare_policies=paths)
        )

        self.assertLess(
            markdown.index("All policies use the same trial sample."),
            markdown.index("#### Policy overview"),
        )
        overview = markdown.split("#### Policy overview\n", 1)[1].split(
            "#### Baseline\n", 1
        )[0]
        rows = _table_rows(overview)
        self.assertEqual(
            rows[0],
            [
                "Policy",
                "Co-change recovery",
                "Net hits",
                "Gained",
                "Lost",
                "Co-change suggestions",
                "Frequency-only recovery",
                "Co-change trade-off",
            ],
        )
        self.assertEqual(
            rows[2:],
            [
                [
                    "Baseline",
                    "1/4 (25%)",
                    "—",
                    "—",
                    "—",
                    "3",
                    "2/4 (50%)",
                    "On frontier",
                ],
                [
                    code(str(paths[0])),
                    "2/4 (50%)",
                    "+1",
                    "1",
                    "0",
                    "6",
                    "1/4 (25%)",
                    "On frontier",
                ],
                [
                    code(str(paths[1])),
                    "0/4 (0%)",
                    "-1",
                    "0",
                    "1",
                    "0",
                    "2/4 (50%)",
                    "On frontier",
                ],
                [
                    code(str(paths[2])),
                    "1/4 (25%)",
                    "0",
                    "1",
                    "1",
                    "4",
                    "0/4 (0%)",
                    "Dominated",
                ],
            ],
        )
        self.assertTrue(all(len(row) == 8 for row in rows))
        self.assertNotIn("<script>", overview)
        self.assertNotIn(str(paths[0]), overview)
        self.assertEqual(markdown.count("\n#### Baseline\n"), 1)
        self.assertIn(
            "\n\nA dominated policy has an alternative with at least as many co-change hits and at most as many suggestions, with an improvement on either measure.\n\n#### Baseline",
            markdown,
        )

    def test_policy_overview_is_absent_for_builtin_and_single_policy_comparisons(
        self,
    ) -> None:
        for options in (
            _options(),
            replace(_options(), compare=None, compare_policies=(Path("single.json"),)),
        ):
            with self.subTest(compare=options.compare):
                markdown = render_replay_comparison_markdown(_result(), options)
                self.assertNotIn("#### Policy overview", markdown)

    def test_tradeoff_labels_handle_duplicates_shared_hits_shared_volume_and_tradeoffs(
        self,
    ) -> None:
        cases = (
            ("identical", ((2, 4), (2, 4), (2, 4)), ("On frontier",) * 3),
            (
                "shared hits",
                ((2, 4), (2, 3), (2, 3)),
                ("Dominated", "On frontier", "On frontier"),
            ),
            (
                "shared volume",
                ((2, 4), (3, 4), (1, 4)),
                ("Dominated", "On frontier", "Dominated"),
            ),
            ("tradeoffs", ((2, 4), (1, 2), (3, 6), (2, 4)), ("On frontier",) * 4),
            (
                "dominated duplicates",
                ((2, 4), (2, 4), (3, 3)),
                ("Dominated", "Dominated", "On frontier"),
            ),
        )
        for name, points, expected in cases:
            with self.subTest(case=name):
                baseline_hits, baseline_suggestions = points[0]
                baseline = ReplayMetrics(
                    baseline_hits, baseline_hits, baseline_suggestions, 4, 4, 8
                )
                comparisons = tuple(
                    ReplayComparison(
                        4,
                        baseline,
                        ReplayMetrics(hits, hits, suggestions, 0, 0, 0),
                        max(0, hits - baseline_hits),
                        max(0, baseline_hits - hits),
                        min(hits, baseline_hits),
                        4 - max(hits, baseline_hits),
                    )
                    for hits, suggestions in points[1:]
                )
                paths = tuple(
                    Path(f"candidate-{index}.json") for index in range(len(comparisons))
                )
                result = replace(
                    _result(),
                    comparisons=comparisons,
                    policies=(Policy(),) * len(points),
                    profiles=(ReplayProfile(False, False, False),) * len(points),
                )

                markdown = render_replay_comparison_markdown(
                    result, replace(_options(), compare=None, compare_policies=paths)
                )

                overview = markdown.split("#### Policy overview\n", 1)[1].split(
                    "#### Baseline\n", 1
                )[0]
                rows = _table_rows(overview)[2:]
                self.assertEqual(tuple(row[-1] for row in rows), expected)
                self.assertEqual(
                    [row[0] for row in rows],
                    ["Baseline", *(code(str(path)) for path in paths)],
                )
                self.assertEqual(
                    [row[5] for row in rows],
                    [str(suggestions) for _, suggestions in points],
                )

    def test_zero_trial_policy_overview_remains_independent_of_detail_filters(
        self,
    ) -> None:
        zero = ReplayMetrics(0, 0, 0, 0, 0, 0)
        comparison = ReplayComparison(0, zero, zero, 0, 0, 0, 0, ())
        result = replace(
            _result(),
            comparisons=(comparison, comparison),
            policies=(Policy(),) * 3,
            profiles=(ReplayProfile(False, False, False),) * 3,
            history_tip=None,
            history_commits=0,
        )
        paths = (Path("first.json"), Path("second.json"))
        expected = [
            ["Baseline", "0/0 (n/a)", "—", "—", "—", "0", "0/0 (n/a)", "—"],
            [code(str(paths[0])), "0/0 (n/a)", "0", "0", "0", "0", "0/0 (n/a)", "—"],
            [code(str(paths[1])), "0/0 (n/a)", "0", "0", "0", "0", "0/0 (n/a)", "—"],
        ]
        for details, outcome in (
            (False, None),
            (True, None),
            (True, "changed"),
            (True, "gained"),
            (True, "lost"),
            (True, "reranked"),
        ):
            with self.subTest(details=details, outcome=outcome):
                markdown = render_replay_comparison_markdown(
                    result,
                    replace(
                        _options(),
                        compare=None,
                        compare_policies=paths,
                        details=details,
                        detail_outcome=outcome,
                    ),
                )
                overview = markdown.split("#### Policy overview\n", 1)[1].split(
                    "#### Baseline\n", 1
                )[0]
                self.assertEqual(_table_rows(overview)[2:], expected)

    def test_reranked_uses_displayed_positions_without_changing_the_sample(
        self,
    ) -> None:
        result = _detailed_result()
        original = result.comparisons[0]
        assert original.details is not None
        suggestion = Suggestion(
            "up.py", "trigger.py", 3, 4, 3, 10, 0.75, 2.5, ("e" * 40,)
        )
        improved = PairedTrial(
            "5" * 40,
            "up.py",
            ("trigger.py",),
            "both_hit",
            ("one.py", "two.py", "up.py"),
            ("up.py", "one.py", "two.py"),
            (),
            (),
            14,
            12,
            11,
            "recommended",
            "recommended",
            ReplayEvidence(suggestion, 1, ()),
            ReplayEvidence(suggestion, 4, ()),
        )
        worsened = replace(
            improved,
            oid="6" * 40,
            hidden="down.py",
            baseline_suggestions=("down.py", "one.py", "two.py"),
            variant_suggestions=("one.py", "two.py", "down.py"),
            baseline_hidden_evidence=ReplayEvidence(
                replace(suggestion, path="down.py"), 4, ()
            ),
            variant_hidden_evidence=ReplayEvidence(
                replace(suggestion, path="down.py"), 1, ()
            ),
        )
        tied = replace(
            improved,
            oid="7" * 40,
            hidden="tied.py",
            baseline_suggestions=("one.py", "tied.py", "two.py"),
            variant_suggestions=("two.py", "tied.py", "one.py"),
            baseline_hidden_evidence=ReplayEvidence(
                replace(suggestion, path="tied.py"), 1, ()
            ),
            variant_hidden_evidence=ReplayEvidence(
                replace(suggestion, path="tied.py"), 4, ()
            ),
        )
        compared = replace(
            original,
            trials=7,
            baseline=replace(original.baseline, hits=5, covered=6, suggestions=13),
            variant=replace(original.variant, hits=5, covered=6, suggestions=13),
            both_hit=4,
            details=(*original.details, improved, worsened, tied),
        )
        result = replace(result, comparisons=(compared,))
        for diagnose in (False, True):
            with self.subTest(diagnose=diagnose):
                options = replace(_options(), details=True, diagnose=diagnose)
                full = render_replay_comparison_markdown(result, options)

                filtered = render_replay_comparison_markdown(
                    result, replace(options, detail_outcome="reranked")
                )

                summary = "<summary>Trial details (2 of 7, reranked)</summary>"
                self.assertIn(summary, filtered)
                table_rows = _table_rows(filtered.split(summary, 1)[1])
                self.assertEqual(
                    table_rows[0][3:6],
                    [
                        "Co-change outcome",
                        "Hidden path position",
                        "Baseline predictions",
                    ],
                )
                rows = table_rows[2:]
                self.assertEqual(
                    [row[0] for row in rows], [code("5" * 40), code("6" * 40)]
                )
                self.assertEqual([row[3] for row in rows], ["Both hit", "Both hit"])
                self.assertEqual([row[4] for row in rows], ["3 → 1", "1 → 3"])
                self.assertNotIn("Hidden path position", full)
                self.assertEqual(
                    re.sub(r"<details>.*?</details>", "", filtered, flags=re.DOTALL),
                    re.sub(r"<details>.*?</details>", "", full, flags=re.DOTALL),
                )
                self.assertEqual(result.comparisons[0], compared)

    def test_reranked_has_explicit_empty_results_for_ties_and_empty_samples(
        self,
    ) -> None:
        result = _detailed_result()
        zero = ReplayMetrics(0, 0, 0, 0, 0, 0)
        empty = ReplayComparison(0, zero, zero, 0, 0, 0, 0, ())
        for comparison in (result.comparisons[0], empty):
            with self.subTest(trials=comparison.trials):
                filtered = render_replay_comparison_markdown(
                    replace(result, comparisons=(comparison,)),
                    replace(_options(), details=True, detail_outcome="reranked"),
                )
                summary = f"<summary>Trial details (0 of {comparison.trials}, reranked)</summary>"
                self.assertIn(summary, filtered)
                body = filtered.split(summary, 1)[1].split("</details>", 1)[0]
                self.assertIn("No trials match this outcome filter.", body)
                self.assertEqual(_table_rows(body), [])

    def test_outcome_filters_keep_matching_rows_in_order_and_preserve_summaries(
        self,
    ) -> None:
        result = _detailed_result()
        comparison = replace(
            result.comparisons[0],
            baseline_diagnostics={
                **dict.fromkeys(REPLAY_STATUSES, 0),
                "recommended": 2,
                "below_threshold": 2,
            },
            variant_diagnostics={
                **dict.fromkeys(REPLAY_STATUSES, 0),
                "recommended": 2,
                "outside_top": 2,
            },
            baseline_top_curve=(ReplayTopPoint(1, 1, 3, 3, 1, 1, 1),),
            variant_top_curve=(ReplayTopPoint(1, 2, 3, 3, 1, 1, 1),),
        )
        result = replace(result, comparisons=(comparison,))
        options = replace(_options(), details=True, diagnose=True)
        full = render_replay_comparison_markdown(result, options)
        original_rows = _table_rows(
            full.split("<summary>Trial details (4)</summary>", 1)[1]
        )[2:]
        for outcome, indices, label in (
            ("changed", (0, 1), "gained or lost"),
            ("gained", (0,), "gained"),
            ("lost", (1,), "lost"),
        ):
            with self.subTest(outcome=outcome):
                filtered = render_replay_comparison_markdown(
                    result, replace(options, detail_outcome=outcome)
                )
                summary = (
                    f"<summary>Trial details ({len(indices)} of 4, {label})</summary>"
                )
                self.assertIn(summary, filtered)
                rows = _table_rows(filtered.split(summary, 1)[1])[2:]
                self.assertEqual(rows, [original_rows[index] for index in indices])
                self.assertEqual(
                    re.sub(r"<details>.*?</details>", "", filtered, flags=re.DOTALL),
                    re.sub(r"<details>.*?</details>", "", full, flags=re.DOTALL),
                )
                self.assertEqual(result.comparisons[0], comparison)

    def test_filtered_batch_uses_each_candidate_outcomes_and_preserves_order(
        self,
    ) -> None:
        result = _detailed_result()
        first = result.comparisons[0]
        assert first.details is not None
        rows = first.details
        second = replace(
            first,
            variant=replace(first.variant, covered=2, suggestions=3),
            details=(
                replace(
                    rows[0],
                    outcome="neither",
                    variant_suggestions=(),
                    variant_hidden_status=None,
                    variant_hidden_evidence=None,
                ),
                rows[1],
                rows[2],
                replace(
                    rows[3], outcome="gained", variant_suggestions=(rows[3].hidden,)
                ),
            ),
        )
        paths = (Path("first.json"), Path("second.json"))
        result = replace(
            result,
            comparisons=(first, second),
            policies=(*result.policies, Policy()),
            profiles=(*result.profiles, result.profiles[1]),
        )
        options = replace(
            _options(), details=True, compare=None, compare_policies=paths
        )
        full = render_replay_comparison_markdown(result, options)

        filtered = render_replay_comparison_markdown(
            result, replace(options, detail_outcome="changed")
        )

        blocks = filtered.split(
            "<summary>Trial details (2 of 4, gained or lost)</summary>"
        )[1:]
        self.assertEqual(len(blocks), 2)
        actual = [_table_rows(block.split("</details>", 1)[0])[2:] for block in blocks]
        self.assertEqual(
            [row[0] for row in actual[0]], [code("1" * 40), code("2" * 40)]
        )
        self.assertEqual(
            [row[0] for row in actual[1]], [code("2" * 40), code("4" * 40)]
        )
        self.assertLess(
            filtered.index(f"#### Policy {code(str(paths[0]))}"),
            filtered.index(f"#### Policy {code(str(paths[1]))}"),
        )
        self.assertEqual(
            re.sub(r"<details>.*?</details>", "", filtered, flags=re.DOTALL),
            re.sub(r"<details>.*?</details>", "", full, flags=re.DOTALL),
        )

    def test_outcome_filters_report_empty_matches_even_when_no_trials_evaluated(
        self,
    ) -> None:
        result = _detailed_result()
        original = result.comparisons[0]
        assert original.details is not None
        metrics = ReplayMetrics(1, 2, 3, 0, 0, 0)
        unchanged = ReplayComparison(
            2, metrics, metrics, 0, 0, 1, 1, original.details[2:]
        )
        zero = ReplayMetrics(0, 0, 0, 0, 0, 0)
        empty = ReplayComparison(0, zero, zero, 0, 0, 0, 0, ())
        for comparison in (unchanged, empty):
            for outcome, label in (
                ("changed", "gained or lost"),
                ("gained", "gained"),
                ("lost", "lost"),
            ):
                with self.subTest(trials=comparison.trials, outcome=outcome):
                    filtered = render_replay_comparison_markdown(
                        replace(result, comparisons=(comparison,)),
                        replace(_options(), details=True, detail_outcome=outcome),
                    )
                    summary = f"<summary>Trial details (0 of {comparison.trials}, {label})</summary>"
                    self.assertIn(summary, filtered)
                    body = filtered.split(summary, 1)[1].split("</details>", 1)[0]
                    self.assertIn("No trials match this outcome filter.", body)
                    self.assertNotIn("No trials to show.", body)
                    self.assertEqual(_table_rows(body), [])

    def test_detail_rows_preserve_order_outcomes_predictions_and_training(self) -> None:
        result = _detailed_result()
        options = replace(
            _options(), details=True, repository_url="https://github.com/owner/repo/"
        )

        markdown = render_replay_comparison_markdown(result, options)

        self.assertIn("<summary>Trial details (4)</summary>", markdown)
        body = markdown.split("<summary>Trial details (4)</summary>", 1)[1]
        rows = _table_rows(body)
        self.assertEqual(
            rows[0],
            [
                "Commit",
                "Hidden path",
                "Visible paths",
                "Co-change outcome",
                "Baseline predictions",
                "Variant predictions",
                "Training commits",
            ],
        )
        trials = rows[2:]
        self.assertEqual(len(trials), 4)
        self.assertEqual(
            [row[3] for row in trials], ["Gained", "Lost", "Both hit", "Neither hit"]
        )
        for position, row in enumerate(trials, 1):
            self.assertEqual(len(row), 7)
            self.assertIn(
                f"https://github.com/owner/repo/commit/{str(position) * 40}", row[0]
            )
        hidden = "tests/a|b\n<script>.py"
        self.assertEqual(trials[0][1], code(hidden))
        self.assertEqual(trials[0][4], f"Co-change —<br>Frequency {code(hidden)}")
        self.assertEqual(trials[0][5], f"Co-change {code(hidden)}<br>Frequency —")
        self.assertEqual(
            trials[0][6], "Raw 10<br>Baseline eligible 8<br>Variant eligible 7"
        )
        self.assertNotIn("<script>", markdown)
        self.assertNotIn("\x1b", markdown)
        self.assertNotIn("/commit/" + "e" * 40, body)

    def test_diagnosed_details_include_both_sides_status_and_evidence(self) -> None:
        markdown = render_replay_comparison_markdown(
            _detailed_result(),
            replace(
                _options(),
                details=True,
                diagnose=True,
                repository_url="https://github.com/owner/repo/",
            ),
        )

        body = markdown.split("<summary>Trial details (4)</summary>", 1)[1]
        first = _table_rows(body)[2]
        self.assertIn("Below ranking thresholds", first[4])
        self.assertIn("Recovered in the shortlist", first[5])
        self.assertIn(code("min_support"), first[4])
        self.assertIn("Rank 1", first[5])
        self.assertIn(code("src/one|.py"), first[4])
        self.assertIn("/commit/" + "e" * 40, first[4])
        self.assertIn("/commit/" + "e" * 40, first[5])

    def test_batch_has_separate_detail_tables_for_candidates_in_input_order(
        self,
    ) -> None:
        result = _detailed_result()
        comparison = result.comparisons[0]
        paths = (Path("z|first.json"), Path("a-second.json"))
        result = replace(
            result,
            comparisons=(comparison, comparison),
            policies=(*result.policies, Policy()),
            profiles=(*result.profiles, result.profiles[1]),
        )

        markdown = render_replay_comparison_markdown(
            result,
            replace(_options(), details=True, compare=None, compare_policies=paths),
        )

        self.assertEqual(markdown.count("<summary>Trial details (4)</summary>"), 2)
        first = markdown.index(f"#### Policy {code(str(paths[0]))}\n")
        second = markdown.index(f"#### Policy {code(str(paths[1]))}\n")
        self.assertLess(first, markdown.index("<summary>Trial details (4)</summary>"))
        self.assertLess(markdown.index("</details>"), second)
        self.assertIn("<summary>Trial details (4)</summary>", markdown[second:])

    def test_details_are_opt_in_and_empty_samples_are_explicit(self) -> None:
        result = _detailed_result()
        self.assertNotIn(
            "<details>", render_replay_comparison_markdown(result, _options())
        )
        self.assertNotIn(
            "<details>",
            render_replay_comparison_markdown(
                _result(), replace(_options(), details=True)
            ),
        )
        zero = ReplayMetrics(0, 0, 0, 0, 0, 0)
        empty = replace(
            result, comparisons=(ReplayComparison(0, zero, zero, 0, 0, 0, 0, ()),)
        )

        markdown = render_replay_comparison_markdown(
            empty, replace(_options(), details=True)
        )

        self.assertIn("<summary>Trial details (0)</summary>", markdown)
        self.assertIn("No trials to show.", markdown)

    def test_detail_commit_ids_and_repository_urls_are_validated(self) -> None:
        result = _detailed_result()
        comparison = result.comparisons[0]
        assert comparison.details is not None
        invalid = replace(
            comparison,
            details=(
                replace(comparison.details[0], oid="bad)link"),
                *comparison.details[1:],
            ),
        )
        with self.assertRaises(MarkdownError):
            render_replay_comparison_markdown(
                replace(result, comparisons=(invalid,)),
                replace(_options(), details=True),
            )
        with self.assertRaises(MarkdownError):
            render_replay_comparison_markdown(
                result,
                replace(_options(), details=True, repository_url="javascript:alert(1)"),
            )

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
