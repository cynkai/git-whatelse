"""Regression tests for co-change scoring and historical evaluation."""

import unittest
from dataclasses import replace
from itertools import product
from unittest.mock import patch

from whatelse import analysis
from whatelse.analysis import (
    BROADER_MIN_SIMILARITY,
    BROADER_RANKINGS,
    Commit,
    Explanation,
    Replay,
    ReplayRangeError,
    ReplayTopPoint,
    Settings,
    explain,
    rank,
    replay,
)


def similarity_score(
    history: list[Commit],
    settings: Settings,
    changed: set[str],
    path: str,
    triggers: set[str] | None = None,
) -> float | None:
    """Return the similar-commit score an explanation should report for path."""
    index = analysis._index_history(history, settings)
    scoring = changed if triggers is None else triggers
    return index.similarity(changed, scoring).get(path)


def history_of(*rows: str) -> list[Commit]:
    return [
        Commit(f"{index:040x}", frozenset(row.split()))
        for index, row in enumerate(rows, start=1)
    ]


class RankingTests(unittest.TestCase):
    def test_inclusions_backfill_top_without_changing_triggers_or_evidence(
        self,
    ) -> None:
        history = history_of(
            *("src/input generated/a tests/keep docs/guide",) * 3,
            "noise",
            "generated/other",
            "src/input generated/bulk-a generated/bulk-b tests/keep docs/guide",
        )
        settings = Settings(max_files=4)
        original = rank(history, {"src/input"}, None, settings)
        focused = rank(
            history,
            {"src/input"},
            None,
            replace(
                settings,
                top=1,
                include_suggestions=("tests/**", "docs/**"),
                exclude_suggestions=("docs/**",),
            ),
        )

        self.assertEqual(
            [row.path for row in original], ["docs/guide", "generated/a", "tests/keep"]
        )
        self.assertEqual(focused, original[2:])
        self.assertEqual(focused[0].eligible_commits, 5)
        self.assertEqual(focused[0].evidence, tuple(row.oid for row in history[:3]))
        allowed = rank(
            history,
            {"src/input"},
            None,
            replace(settings, include_suggestions=("tests/**", "docs/**")),
        )
        self.assertEqual([row.path for row in allowed], ["docs/guide", "tests/keep"])
        self.assertEqual(
            rank(
                history,
                {"src/input"},
                None,
                replace(settings, include_suggestions=("missing/**",)),
            ),
            [],
        )

    def test_inclusions_backfill_broader_slots(self) -> None:
        history = history_of(
            "src strong outside keep",
            "src strong outside keep",
            "src strong",
            "src",
            "outside",
            "noise",
            "noise",
            "noise",
        )
        settings = Settings(broader=True, top=2)
        original = rank(history, {"src"}, None, settings)
        allowed = rank(
            history,
            {"src"},
            None,
            replace(settings, include_suggestions=("strong", "keep")),
        )

        self.assertEqual([row.path for row in original], ["strong", "outside"])
        self.assertEqual(
            [(row.path, row.broader) for row in allowed],
            [("strong", False), ("keep", True)],
        )
        self.assertEqual(allowed[0], original[0])

    def test_focus_keeps_all_changed_paths_unavailable_and_history_intact(self) -> None:
        history = history_of("a b candidate", "a b candidate", "a b candidate", "noise")
        settings = Settings()
        original = rank(history, {"a", "b"}, None, settings)

        focused = rank(history, {"a", "b"}, None, settings, triggers={"a", "noise"})

        self.assertEqual(focused, original)
        self.assertEqual([item.path for item in focused], ["candidate"])
        self.assertEqual(focused[0].trigger, "a")
        self.assertEqual(focused[0].eligible_commits, 4)
        self.assertEqual(focused[0].evidence, tuple(row.oid for row in history[:3]))
        self.assertEqual(rank(history, {"a", "b"}, None, settings, triggers=set()), [])
        self.assertEqual(rank(history, {"a"}, None, settings, triggers={"noise"}), [])

    def test_focus_refills_top_before_selecting_the_shortlist(self) -> None:
        history = history_of(
            "b first",
            "b first",
            "b first",
            "b first",
            "a second",
            "a second",
            "a second",
        )
        settings = Settings(top=1)
        changed = {"a", "b"}

        self.assertEqual(
            [item.path for item in rank(history, changed, None, settings)], ["first"]
        )
        focused = rank(history, changed, None, settings, triggers={"a"})

        self.assertEqual(
            [(item.path, item.trigger) for item in focused], [("second", "a")]
        )
        self.assertEqual(rank(history, {"a"}, None, settings, triggers={"b"}), [])
        self.assertEqual(
            rank(history, {"a"}, None, settings, triggers={"a", "b"}), focused
        )

    def test_counts_exclude_bulk_and_empty_commits_and_evidence_is_recent(self) -> None:
        history = history_of("a b", "a c d e", "a b", "", "a b", "a b", "c", "c")
        found = rank(history, {"a"}, None, Settings(max_files=3))
        self.assertEqual([item.path for item in found], ["b"])
        item = found[0]
        self.assertEqual(
            (item.together, item.trigger_commits, item.candidate_commits), (4, 4, 4)
        )
        self.assertEqual(item.eligible_commits, 6)
        self.assertEqual((item.confidence, item.lift), (1.0, 1.5))
        self.assertEqual(item.evidence, tuple(history[i].oid for i in (0, 2, 4)))

    def test_baseline_frequency_screens_ubiquitous_companions(self) -> None:
        history = history_of("a b lock", "a b lock", "a b lock", "c lock", "d lock")
        found = rank(history, {"a"}, None, Settings())
        self.assertEqual([item.path for item in found], ["b"])

    def test_support_and_confidence_are_independent_inclusive_filters(self) -> None:
        history = history_of("a b x", "a b x", "a b", "a", "a", "x", "x", "x", "x", "x")
        settings = Settings(min_lift=0)
        self.assertEqual([s.path for s in rank(history, {"a"}, None, settings)], ["b"])
        self.assertEqual(
            rank(history, {"a"}, None, replace(settings, min_confidence=0.61)), []
        )
        self.assertEqual(
            rank(history, {"a"}, None, replace(settings, min_support=4)), []
        )

    def test_lexical_ties_choose_one_trigger_and_candidates_before_limit(self) -> None:
        history = history_of("z a d c b", "z a d c b", "z a d c b", "x", "y", "q")
        found = rank(history, {"z", "a"}, {"z", "a", "c", "d"}, Settings(top=1))
        self.assertEqual([(item.path, item.trigger) for item in found], [("c", "a")])

    def test_more_confident_trigger_wins_independent_of_extra_staged_paths(
        self,
    ) -> None:
        history = history_of("a b t", "a b t", "a b t", "a", "x", "x", "x")
        found = rank(history, {"a", "b", "unseen"}, None, Settings())
        self.assertEqual(
            [(item.path, item.trigger, item.confidence) for item in found],
            [
                ("t", "b", 1),
            ],
        )

    def test_changed_or_untracked_paths_cannot_be_suggested(self) -> None:
        history = history_of("a b c", "a b c", "a b c", "d", "e")
        self.assertEqual(rank(history, {"a", "b"}, {"a", "b", "d"}, Settings()), [])
        self.assertEqual(rank(history, set(), None, Settings()), [])

    def test_broader_preserves_the_primary_prefix_and_ranks_extra_slots(self) -> None:
        history = history_of(
            "a strong zeta once",
            "a strong zeta",
            "a strong",
            "a alpha",
            "a alpha",
            "zeta",
            "x",
            "x",
            "x",
            "x",
        )
        strict = rank(history, {"a"}, None, Settings())
        pair = Settings(broader=True, top=2, broader_ranking="pair-confidence")
        result = rank(history, {"a"}, None, pair)
        similar = rank(history, {"a"}, None, Settings(broader=True, top=2))

        self.assertEqual(result[:1], strict)
        self.assertEqual(similar[:1], strict)
        self.assertEqual(
            [(row.path, row.broader) for row in result],
            [
                ("strong", False),
                ("zeta", True),
            ],
        )
        self.assertEqual(result[1].evidence, (history[0].oid, history[1].oid))
        # Both pairs have 40% confidence. Alpha changed with a in smaller commits.
        self.assertEqual(
            [(row.path, row.broader) for row in similar],
            [("strong", False), ("alpha", True)],
        )
        self.assertEqual(similar[1].evidence, (history[3].oid, history[4].oid))

    def test_broader_excludes_untracked_and_deduplicates_across_triggers(self) -> None:
        history = history_of(
            "a strong x missing",
            "a strong x missing",
            "a strong",
            "b strong x",
            "b strong x",
            "c",
            "d",
            "e",
            "f",
        )
        result = rank(history, {"b", "a"}, {"strong", "x"}, Settings(broader=True))

        self.assertEqual(
            [(row.path, row.trigger, row.broader) for row in result],
            [
                ("strong", "a", False),
                ("x", "b", True),
            ],
        )

    def test_broader_still_requires_confidence_joint_count_and_lift(self) -> None:
        history = history_of(
            "a lock good low once",
            "a lock good low",
            "a lock good",
            *("a lock",) * 8,
            *("lock",) * 9,
        )
        pair = Settings(broader=True, broader_ranking="pair-confidence")
        result = rank(history, {"a"}, None, pair)
        similar = rank(history, {"a"}, None, Settings(broader=True))

        self.assertEqual([(row.path, row.together) for row in result], [("good", 3)])
        # Small commits lift low above the similar-commit floor at 18% confidence.
        # A single joint change never qualifies.
        self.assertEqual(
            [(row.path, row.together) for row in similar], [("good", 3), ("low", 2)]
        )
        for settings in (pair, Settings(broader=True)):
            with self.subTest(ranking=settings.broader_ranking):
                self.assertEqual(
                    rank(history, {"a"}, None, replace(settings, min_lift=2)), []
                )

    def test_similar_commit_scores_weight_overlap_and_commit_size(self) -> None:
        history = history_of("a b c", "a x", "b x y z", "c")
        index = analysis._index_history(history, Settings())

        scores = index.similarity({"a", "b"}, {"a", "b"})
        focused = index.similarity({"a", "b"}, {"a"})

        # Weights 2*2/3, 1/2 and 1/4 sum to 25/12. The prior adds one commit
        # at each candidate's overall rate: 2/4 for c and x, 1/4 for y and z.
        expected = {"c": 22 / 37, "x": 15 / 37, "y": 6 / 37, "z": 6 / 37}
        self.assertEqual(scores.keys(), expected.keys())
        for path, value in expected.items():
            self.assertAlmostEqual(scores[path], value)
        # Only commits touching a focused trigger count. Changed b stays out.
        self.assertEqual(focused.keys(), {"c", "x"})
        self.assertAlmostEqual(focused["c"], 5 / 11)
        self.assertAlmostEqual(focused["x"], 6 / 11)

    def test_similar_commit_ranking_replaces_only_the_broader_rule(self) -> None:
        history = history_of(
            "a b both",
            "a b both",
            *("c p",) * 3,
            *("a bulk g1 g2 g3 g4 g5 g6",) * 3,
            *("a",) * 10,
            *("b",) * 9,
            *("noise",) * 3,
        )
        changed = {"a", "b", "c"}
        similar = Settings(broader=True, broader_ranking="similar-commits")
        pair = replace(similar, broader_ranking="pair-confidence")

        self.assertEqual(similar, Settings(broader=True))
        pair_result = rank(history, changed, None, pair)
        similar_result = rank(history, changed, None, similar)

        self.assertEqual(
            [(row.path, row.broader) for row in pair_result],
            [("p", False), ("bulk", True), ("g1", True)],
        )
        self.assertEqual(similar_result[:1], pair_result[:1])
        self.assertEqual(
            [(row.path, row.trigger, row.together) for row in similar_result],
            [("p", "c", 3), ("both", "b", 2)],
        )
        # Two small commits touched a, b and both. Each pair stays below 20%.
        self.assertTrue(similar_result[1].broader)
        self.assertLess(similar_result[1].confidence, 0.20)
        self.assertEqual(
            rank(history, changed, None, replace(similar, broader=False)),
            rank(history, changed, None, Settings()),
        )

        candidates = {"both", "bulk", "p", "g1"}
        accepted = explain(history, changed, candidates, similar, "both")
        rejected = explain(history, changed, candidates, similar, "bulk")
        self.assertEqual((accepted.status, accepted.rank), ("recommended", 2))
        # Commit weights: 2 * 4/3 + 3 * 1/2 + 3 * 1/8 + 19 single-path commits.
        self.assertAlmostEqual(accepted.similarity, (8 / 3 + 2 / 30) / (565 / 24 + 1))
        self.assertEqual(rejected.status, "below_threshold")
        self.assertLess(rejected.similarity, BROADER_MIN_SIMILARITY)
        self.assertEqual(rejected.failed_thresholds, ("min-confidence",))
        self.assertEqual(rejected.failed_broader_thresholds, ("min-similarity",))
        pair_explanation = explain(history, changed, candidates, pair, "both")
        self.assertIsNone(pair_explanation.similarity)

    def test_similar_commit_ranking_orders_broader_candidates_by_score(self) -> None:
        history = history_of(
            "a pairwise",
            "a pairwise",
            "a b shared",
            "a b shared",
            *("b",) * 3,
            *("noise",) * 4,
        )
        changed = {"a", "b"}
        pair = Settings(broader=True, top=2, broader_ranking="pair-confidence")
        pair_order = rank(history, changed, None, pair)
        similar = Settings(broader=True, top=2, broader_ranking="similar-commits")
        similar_order = rank(history, changed, None, similar)

        self.assertEqual([row.path for row in pair_order], ["pairwise", "shared"])
        self.assertEqual([row.path for row in similar_order], ["shared", "pairwise"])
        self.assertTrue(all(row.broader for row in similar_order))
        index = analysis._index_history(history, similar)
        qualifying = index._qualifying(changed, None)
        self.assertEqual(
            [qualifying.position(row.path) for row in similar_order],
            [(row, position) for position, row in enumerate(similar_order, 1)],
        )

    def test_exclusion_leaves_triggers_scores_and_bulk_threshold_intact(self) -> None:
        history = history_of(
            *("vendor/input generated/output tests/keep",) * 3,
            "generated/only",
            "noise",
            "vendor/input generated/bulk-a generated/bulk-b tests/keep",
        )
        changed = {"vendor/input"}
        original = rank(history, changed, None, Settings(max_files=3))
        settings = Settings(
            top=1, max_files=3, exclude_suggestions=("generated/**", "vendor/**")
        )

        filtered = rank(history, changed, None, settings)

        self.assertEqual(
            [row.path for row in original], ["generated/output", "tests/keep"]
        )
        self.assertEqual(filtered, original[1:])
        self.assertEqual(filtered[0].trigger, "vendor/input")
        self.assertEqual(filtered[0].eligible_commits, 5)
        self.assertEqual(filtered[0].candidate_commits, 3)

    def test_exclusion_refills_a_broader_suggestion_slot(self) -> None:
        history = history_of(
            "a strong generated/zeta",
            "a strong generated/zeta",
            "a strong",
            "a alpha",
            "a alpha",
            "generated/zeta",
            "x",
            "x",
            "x",
            "x",
        )
        settings = Settings(broader=True, top=2, exclude_suggestions=("generated/**",))

        filtered = rank(history, {"a"}, None, settings)

        self.assertEqual(
            [(row.path, row.broader) for row in filtered],
            [
                ("strong", False),
                ("alpha", True),
            ],
        )


class ExplanationTests(unittest.TestCase):
    def test_outside_inclusions_is_preflight_after_exclusion(self) -> None:
        history = history_of("a candidate", "a candidate", "a candidate", "noise")
        settings = Settings(include_suggestions=("tests/**",))
        self.assertEqual(
            explain(
                history,
                {"a"},
                {"candidate"},
                settings,
                "candidate",
                include_triggers=True,
            ),
            Explanation("outside_inclusions"),
        )
        self.assertEqual(
            explain(
                history,
                {"a"},
                {"candidate"},
                replace(settings, exclude_suggestions=("candidate",)),
                "candidate",
                include_triggers=True,
            ),
            Explanation("excluded", matched_patterns=("candidate",)),
        )
        self.assertEqual(
            explain(history, {"a"}, set(), settings, "candidate"),
            Explanation("untracked"),
        )
        self.assertEqual(
            explain(history, {"a"}, {"a"}, settings, "a"),
            Explanation("already_changed"),
        )
        self.assertEqual(
            explain(
                history, {"a"}, {"candidate"}, settings, "candidate", triggers=set()
            ),
            Explanation("no_matching_changes"),
        )
        allowed = explain(
            history,
            {"a"},
            {"candidate"},
            replace(settings, include_suggestions=("candidate",)),
            "candidate",
            include_triggers=True,
        )
        self.assertEqual(allowed.status, "recommended")
        self.assertIsNotNone(allowed.trigger_details)

    def test_all_trigger_details_report_competing_outcomes_and_preserve_winner(
        self,
    ) -> None:
        history = history_of(
            "primary candidate",
            "primary candidate",
            "primary candidate",
            "broader candidate",
            "broader candidate",
            "broader",
            "broader",
            "failed candidate",
            "failed",
            "alone",
            "alone candidate bulk",
        )
        changed = {"primary", "broader", "failed", "alone", "unseen"}
        settings = Settings(broader=True, min_lift=0, max_files=2)
        original = explain(history, changed, {"candidate"}, settings, "candidate")
        detailed = explain(
            history,
            changed,
            {"candidate"},
            settings,
            "candidate",
            include_triggers=True,
        )

        self.assertEqual(replace(detailed, trigger_details=None), original)
        self.assertIsNone(original.trigger_details)
        assert detailed.trigger_details is not None
        self.assertEqual(
            [
                (row.trigger, row.status, row.trigger_commits, row.failed_thresholds)
                for row in detailed.trigger_details
            ],
            [
                ("alone", "no_cochanges", 1, ()),
                ("broader", "broader", 4, ("min-support", "min-confidence")),
                ("failed", "below_threshold", 2, ("min-support", "min-confidence")),
                ("primary", "primary", 3, ()),
                ("unseen", "no_cochanges", 0, ()),
            ],
        )
        self.assertIsNone(detailed.trigger_details[0].suggestion)
        self.assertIsNone(detailed.trigger_details[-1].suggestion)
        self.assertEqual(
            [row.failed_broader_thresholds for row in detailed.trigger_details],
            [(), (), ("min-support",), (), ()],
        )
        for row in detailed.trigger_details[1:4]:
            individual = explain(
                history,
                changed,
                {"candidate"},
                settings,
                "candidate",
                triggers={row.trigger},
            )
            self.assertEqual(row.suggestion, individual.suggestion)
        primary = detailed.trigger_details[3].suggestion
        assert primary is not None
        self.assertEqual(primary.evidence, tuple(commit.oid for commit in history[:3]))
        self.assertEqual(primary.eligible_commits, 10)
        strict = explain(
            history,
            changed,
            {"candidate"},
            replace(settings, broader=False),
            "candidate",
            include_triggers=True,
        )
        assert strict.trigger_details is not None
        self.assertEqual(strict.trigger_details[1].status, "below_threshold")
        self.assertEqual(
            strict.trigger_details[1].failed_thresholds,
            ("min-support", "min-confidence"),
        )
        self.assertTrue(
            all(not row.failed_broader_thresholds for row in strict.trigger_details)
        )
        # Turning broader suggestions off leaves the primary winner unchanged.
        # Only the broader similar-commit score disappears.
        self.assertEqual(
            original.similarity,
            similarity_score(history, settings, changed, "candidate"),
        )
        self.assertEqual(
            replace(strict, trigger_details=None), replace(original, similarity=None)
        )

    def test_trigger_details_respect_focus_without_changing_any_overall_outcome(
        self,
    ) -> None:
        history = history_of(
            "a candidate z",
            "a candidate z",
            "a candidate z",
            "b candidate",
            "c",
            "noise",
        )
        changed = {"a", "b", "c"}
        candidates = {"candidate", "z"}
        for path, triggers, expected in (
            ("candidate", {"a", "outside"}, "outside_top"),
            ("z", {"a"}, "recommended"),
            ("candidate", {"b"}, "below_threshold"),
            ("candidate", {"c"}, "no_cochanges"),
        ):
            with self.subTest(path=path, triggers=triggers):
                original = explain(
                    history,
                    changed,
                    candidates,
                    Settings(top=1),
                    path,
                    triggers=triggers,
                )
                detailed = explain(
                    history,
                    changed,
                    candidates,
                    Settings(top=1),
                    path,
                    triggers=triggers,
                    include_triggers=True,
                )
                self.assertEqual(original.status, expected)
                self.assertEqual(replace(detailed, trigger_details=None), original)
                assert detailed.trigger_details is not None
                self.assertEqual(
                    [row.trigger for row in detailed.trigger_details],
                    sorted(changed & triggers),
                )

    def test_all_trigger_details_are_absent_for_ineligible_paths(self) -> None:
        settings = Settings(exclude_suggestions=("excluded",))
        for changed, candidates, path, triggers, expected in (
            (set(), set(), "candidate", None, "no_changes"),
            ({"a"}, {"a"}, "a", None, "already_changed"),
            ({"a"}, {"candidate"}, "candidate", set(), "no_matching_changes"),
            ({"a"}, set(), "candidate", None, "untracked"),
            ({"a"}, {"excluded"}, "excluded", None, "excluded"),
        ):
            with self.subTest(expected=expected):
                result = explain(
                    [],
                    changed,
                    candidates,
                    settings,
                    path,
                    triggers=triggers,
                    include_triggers=True,
                )
                self.assertEqual(result.status, expected)
                self.assertIsNone(result.trigger_details)

    def test_empty_focus_status_preserves_no_changes_and_already_changed(self) -> None:
        settings = Settings(exclude_suggestions=("generated/**",))
        for triggers in (set(), {"other"}):
            with self.subTest(triggers=triggers):
                self.assertEqual(
                    explain([], set(), set(), settings, "a", triggers=triggers),
                    Explanation("no_changes"),
                )
                self.assertEqual(
                    explain([], {"a"}, set(), settings, "a", triggers=triggers),
                    Explanation("already_changed"),
                )
                self.assertEqual(
                    explain([], {"a"}, set(), settings, "missing", triggers=triggers),
                    Explanation("no_matching_changes"),
                )
                self.assertEqual(
                    explain(
                        [],
                        {"a"},
                        {"generated/file"},
                        settings,
                        "generated/file",
                        triggers=triggers,
                    ),
                    Explanation("no_matching_changes"),
                )

    def test_focused_explanation_uses_the_same_shortlist_and_failed_pairs(self) -> None:
        history = history_of(
            "a strong weak",
            "a strong weak",
            "a strong",
            "a",
            "b other",
            "b other",
            "b other",
            "noise",
            "noise",
        )
        changed = {"a", "b"}
        candidates = {"strong", "weak", "other"}
        triggers = {"a"}
        settings = Settings(broader=True, top=2)
        focused = rank(history, changed, candidates, settings, triggers=triggers)

        self.assertEqual(
            [(item.path, item.broader) for item in focused],
            [("strong", False), ("weak", True)],
        )
        for position, item in enumerate(focused, 1):
            score = similarity_score(history, settings, changed, item.path, triggers)
            self.assertEqual(
                explain(
                    history, changed, candidates, settings, item.path, triggers=triggers
                ),
                Explanation("recommended", item, position, similarity=score),
            )
        self.assertEqual(
            explain(
                history,
                changed,
                candidates,
                replace(settings, top=1),
                "weak",
                triggers=triggers,
            ),
            Explanation(
                "outside_top",
                focused[1],
                qualified_rank=2,
                similarity=similarity_score(
                    history, settings, changed, "weak", triggers
                ),
            ),
        )
        self.assertEqual(
            explain(history, changed, candidates, settings, "other", triggers=triggers),
            Explanation("no_cochanges", candidate_commits=3),
        )
        failed = explain(
            history,
            changed,
            candidates,
            replace(settings, broader=False),
            "weak",
            triggers=triggers,
        )
        self.assertEqual(failed.status, "below_threshold")
        self.assertEqual(failed.failed_thresholds, ("min-support", "min-confidence"))
        assert failed.suggestion is not None
        self.assertEqual(failed.suggestion.trigger, "a")
        self.assertEqual(
            failed.suggestion.evidence, tuple(row.oid for row in history[:2])
        )
        self.assertEqual(
            explain(
                history,
                changed,
                candidates,
                replace(settings, exclude_suggestions=("weak",)),
                "weak",
                triggers=triggers,
            ),
            Explanation("excluded", matched_patterns=("weak",)),
        )

    def test_ineligible_path_statuses_follow_review_precedence(self) -> None:
        path = "generated/file.py"
        settings = Settings(exclude_suggestions=("generated/**", "**/*.py", "other"))

        self.assertEqual(
            explain([], set(), set(), settings, path), Explanation("no_changes")
        )
        self.assertEqual(
            explain([], {path}, set(), settings, path), Explanation("already_changed")
        )
        self.assertEqual(
            explain([], {"a"}, set(), settings, path), Explanation("untracked")
        )
        self.assertEqual(
            explain([], {"a"}, {path}, settings, path),
            Explanation("excluded", matched_patterns=("generated/**", "**/*.py")),
        )

    def test_no_cochanges_ignores_evidence_from_over_limit_commits(self) -> None:
        history = history_of("a b noise", "a", "b")

        result = explain(history, {"a"}, {"a", "b"}, Settings(max_files=2), "b")
        unseen = explain(history[:2], {"a"}, {"a", "b"}, Settings(max_files=2), "b")

        self.assertEqual(result, Explanation("no_cochanges", candidate_commits=1))
        self.assertEqual(unseen, Explanation("no_cochanges", candidate_commits=0))

    def test_broader_explanation_reports_shared_lift_and_two_commit_minimum(
        self,
    ) -> None:
        history = history_of("source candidate", "source", "candidate", "candidate")

        result = explain(
            history, {"source"}, {"candidate"}, Settings(broader=True), "candidate"
        )

        self.assertEqual(result.status, "below_threshold")
        self.assertEqual(result.failed_broader_thresholds, ("min-support", "min-lift"))

    def test_below_threshold_explains_the_best_failed_pair(self) -> None:
        history = history_of(
            "candidate rare",
            "candidate beta",
            "candidate beta",
            "candidate beta",
            "beta",
            "beta",
            "beta",
            "noise",
            "noise",
        )

        result = explain(
            history, {"beta", "rare"}, {"candidate"}, Settings(), "candidate"
        )

        self.assertEqual(result.status, "below_threshold")
        self.assertIsNone(result.rank)
        self.assertEqual(result.failed_thresholds, ("min-support",))
        assert result.suggestion is not None
        self.assertEqual(result.suggestion.trigger, "rare")
        self.assertEqual(result.suggestion.together, 1)
        self.assertEqual(result.suggestion.evidence, (history[0].oid,))

    def test_below_threshold_identifies_all_failed_primary_gates(self) -> None:
        history = history_of("a b", "a", "a", "b")
        settings = Settings(min_lift=2)

        result = explain(history, {"a"}, {"a", "b"}, settings, "b")

        self.assertEqual(result.status, "below_threshold")
        self.assertEqual(
            result.failed_thresholds, ("min-support", "min-confidence", "min-lift")
        )

    def test_explanation_matches_rank_and_shows_a_qualifying_path_outside_the_cap(
        self,
    ) -> None:
        history = history_of("a b c", "a b c", "a b c", "a b c", "other", "d", "e", "f")
        changed = {"a"}
        candidates = {"a", "b", "c"}
        settings = Settings(top=2)
        second = rank(history, changed, candidates, settings)[1]

        self.assertEqual(
            explain(history, changed, candidates, settings, "c"),
            Explanation("recommended", second, 2),
        )
        self.assertEqual(
            explain(history, changed, candidates, replace(settings, top=1), "c"),
            Explanation("outside_top", second, qualified_rank=2),
        )

    def test_explanation_applies_broader_mode_and_keeps_primary_results_first(
        self,
    ) -> None:
        history = history_of(
            "a strict supplemental",
            "a strict supplemental",
            "a strict",
            "a",
            "b",
            "b",
            "c",
            "d",
        )
        changed = {"a"}
        candidates = {"a", "strict", "supplemental"}
        settings = Settings(top=2, broader=True)
        supplemental = rank(history, changed, candidates, settings)[1]
        self.assertTrue(supplemental.broader)

        result = explain(history, changed, candidates, settings, "supplemental")
        score = similarity_score(history, settings, changed, "supplemental")

        self.assertIsNotNone(score)
        self.assertEqual(
            result, Explanation("recommended", supplemental, 2, similarity=score)
        )
        self.assertEqual(
            explain(
                history, changed, candidates, replace(settings, top=1), "supplemental"
            ),
            Explanation(
                "outside_top", supplemental, qualified_rank=2, similarity=score
            ),
        )
        rejected = explain(history, changed, candidates, Settings(), "supplemental")
        self.assertEqual(rejected.status, "below_threshold")
        self.assertEqual(rejected.failed_thresholds, ("min-support", "min-confidence"))


class ReplayTests(unittest.TestCase):
    def test_top_curve_ranks_each_predictor_once_per_trial(self) -> None:
        history = history_of(*("a b visible",) * 5, "noise")
        with (
            patch.object(
                analysis._History,
                "_qualifying",
                autospec=True,
                side_effect=analysis._History._qualifying,
            ) as qualifying,
            patch.object(
                analysis._Qualifying,
                "shortlist",
                autospec=True,
                side_effect=analysis._Qualifying.shortlist,
            ) as shortlist,
            patch.object(
                analysis._History,
                "frequent_paths",
                autospec=True,
                side_effect=analysis._History.frequent_paths,
            ) as frequency,
        ):
            result = replay(history, Settings(top=7), 4, top_curve=(1, 3, 5))
        self.assertEqual(result.trials, 4)
        self.assertEqual(qualifying.call_count, result.trials)
        self.assertEqual(shortlist.call_count, result.trials)
        self.assertEqual(frequency.call_count, result.trials)
        self.assertEqual(
            [call.args[1] for call in shortlist.call_args_list], [7] * result.trials
        )
        self.assertEqual(
            [call.kwargs["top"] for call in frequency.call_args_list],
            [7] * result.trials,
        )

    def test_top_curve_matches_independent_replays_with_broader_and_output_policies(
        self,
    ) -> None:
        history = history_of(
            "a visible",
            *("visible a b excluded untracked",) * 3,
            *("visible keep",) * 2,
            "noise",
            "noise2",
        )
        tracked = {"a", "b", "keep", "excluded", "visible", "noise", "noise2"}
        for ranking, lookback in product(BROADER_RANKINGS, (None, 4)):
            settings = Settings(
                top=1,
                broader=True,
                min_lift=0,
                include_suggestions=("a", "b", "keep", "excluded", "untracked"),
                exclude_suggestions=("excluded",),
                broader_ranking=ranking,
            )
            with self.subTest(ranking=ranking, lookback=lookback):
                curve = replay(
                    history,
                    settings,
                    5,
                    details=True,
                    diagnose=True,
                    lookback=lookback,
                    tracked_at_tip=tracked,
                    top_curve=(4, 1, 2, 4),
                )
                baseline = replay(
                    history,
                    settings,
                    5,
                    details=True,
                    diagnose=True,
                    lookback=lookback,
                    tracked_at_tip=tracked,
                )
                self.assertEqual(replace(curve, top_curve=()), baseline)
                self.assertEqual([point.top for point in curve.top_curve], [1, 2, 4])
                for point in curve.top_curve:
                    oracle = replay(
                        history,
                        replace(settings, top=point.top),
                        5,
                        details=True,
                        lookback=lookback,
                        tracked_at_tip=tracked,
                    )
                    assert oracle.details is not None
                    self.assertEqual(
                        point,
                        ReplayTopPoint(
                            point.top,
                            oracle.hits,
                            oracle.covered,
                            sum(len(row.suggestions) for row in oracle.details),
                            oracle.frequency_hits,
                            oracle.frequency_covered,
                            sum(len(row.frequency) for row in oracle.details),
                        ),
                    )

    def test_top_curve_is_independent_of_configured_cap_and_diagnostic_evidence(
        self,
    ) -> None:
        history = history_of("n visible", *("a n visible",) * 3, "noise")
        settings = Settings(top=1)
        small = replay(
            history, settings, 1, details=True, diagnose=True, top_curve=(1, 3)
        )
        large = replay(
            history,
            replace(settings, top=5),
            1,
            details=True,
            diagnose=True,
            top_curve=(1, 3),
        )
        self.assertEqual(small.top_curve, large.top_curve)
        self.assertEqual([point.hits for point in small.top_curve], [0, 1])
        assert small.details is not None and large.details is not None
        self.assertEqual(small.details[0].hidden_status, "outside_top")
        self.assertEqual(large.details[0].hidden_status, "recommended")
        self.assertEqual(
            small.details[0].hidden_evidence, large.details[0].hidden_evidence
        )
        with patch(
            "whatelse.analysis._History.hidden_evidence",
            side_effect=AssertionError("curve must not enable evidence"),
        ):
            aggregate = replay(history, settings, 1, diagnose=True, top_curve=(1, 3))
            disabled = replay(
                history,
                settings,
                1,
                details=True,
                diagnose=True,
                diagnostic_evidence=False,
                top_curve=(1, 3),
            )
        self.assertEqual(aggregate, replace(small, details=None))
        assert disabled.details is not None
        self.assertIsNone(disabled.details[0].hidden_evidence)
        self.assertEqual(disabled.top_curve, small.top_curve)

    def test_top_curve_empty_sample_and_invalid_levels(self) -> None:
        self.assertEqual(replay([], Settings(), 1).top_curve, ())
        self.assertEqual(
            replay([], Settings(), 1, top_curve=(5, 2, 5)).top_curve,
            (ReplayTopPoint(2, 0, 0, 0, 0, 0, 0), ReplayTopPoint(5, 0, 0, 0, 0, 0, 0)),
        )
        for levels in ((0,), (-1,), (2, 0)):
            with (
                self.subTest(levels=levels),
                self.assertRaisesRegex(ReplayRangeError, "positive"),
            ):
                replay([], Settings(), 1, top_curve=levels)

    def test_diagnostic_evidence_positions_match_expanded_top_with_ties_and_dedup(
        self,
    ) -> None:
        scenarios = (
            ("a n z", ("a m n",) * 3 + ("z m n",) * 3 + ("noise",), "n", 2, False),
            (
                "a m z",
                ("a dup tie",) * 3 + ("z dup m n",) * 2 + ("z",) * 3 + ("noise",),
                "m",
                3,
                True,
            ),
        )
        for first, rows, hidden, expected_rank, broader in scenarios:
            for top in (1, 4):
                with self.subTest(hidden=hidden, top=top):
                    history = history_of(first, *rows)
                    settings = Settings(top=top, broader=True, min_lift=0)
                    result = replay(history, settings, 1, details=True, diagnose=True)
                    assert result.details is not None
                    trial = result.details[0]
                    self.assertEqual(trial.hidden, hidden)
                    expanded = rank(
                        history[1:],
                        set(trial.visible),
                        None,
                        replace(settings, top=100),
                    )
                    expected = next(item for item in expanded if item.path == hidden)
                    assert trial.hidden_evidence is not None
                    self.assertEqual(trial.hidden_evidence.suggestion, expected)
                    self.assertEqual(
                        trial.hidden_evidence.rank, expanded.index(expected) + 1
                    )
                    self.assertEqual(trial.hidden_evidence.rank, expected_rank)
                    self.assertEqual(
                        trial.hidden_status,
                        "recommended" if top >= expected_rank else "outside_top",
                    )
                    self.assertEqual(expected.broader, broader)
                    self.assertEqual(
                        trial.hidden_evidence.failed_primary_thresholds,
                        ("min-support", "min-confidence") if broader else (),
                    )
                    if not broader:
                        self.assertEqual(expected.trigger, "a")

    def test_diagnostic_failed_evidence_matches_explanation_pair_and_tiebreak(
        self,
    ) -> None:
        for rows in (
            ("a m", "z m", "z m", "z", "z", "z", "noise"),
            ("a m", "z m", "noise"),
        ):
            with self.subTest(rows=rows):
                history = history_of("a m z", *rows)
                result = replay(history, Settings(), 1, details=True, diagnose=True)
                assert result.details is not None
                trial = result.details[0]
                explanation = explain(
                    history[1:], set(trial.visible), {"m"}, Settings(), "m"
                )
                self.assertEqual(trial.hidden_status, "below_threshold")
                assert trial.hidden_evidence is not None
                self.assertIsNone(trial.hidden_evidence.rank)
                self.assertEqual(
                    trial.hidden_evidence.suggestion, explanation.suggestion
                )
                self.assertEqual(
                    trial.hidden_evidence.failed_primary_thresholds,
                    explanation.failed_thresholds,
                )
                self.assertEqual(trial.hidden_evidence.suggestion.trigger, "a")

    def test_diagnostic_evidence_can_be_disabled_without_changing_other_results(
        self,
    ) -> None:
        history = history_of(*("a visible",) * 4, "noise")
        enabled = replay(history, Settings(), 1, details=True, diagnose=True)
        disabled = replay(
            history,
            Settings(),
            1,
            details=True,
            diagnose=True,
            diagnostic_evidence=False,
        )
        assert enabled.details is not None and disabled.details is not None
        self.assertIsNotNone(enabled.details[0].hidden_evidence)
        self.assertIsNone(disabled.details[0].hidden_evidence)
        self.assertEqual(
            replace(
                enabled,
                details=tuple(
                    replace(row, hidden_evidence=None) for row in enabled.details
                ),
            ),
            disabled,
        )
        self.assertEqual(
            replay(history, Settings(), 1, diagnose=True),
            replace(enabled, details=None),
        )
        default = replay(history, Settings(), 1, details=True)
        assert default.details is not None
        self.assertIsNone(default.details[0].hidden_evidence)
        self.assertEqual(
            replay([], Settings(), 1, details=True, diagnose=True).details, ()
        )
        with patch(
            "whatelse.analysis._History.hidden_evidence",
            side_effect=AssertionError("Evidence should not be computed"),
        ):
            self.assertEqual(
                replay(
                    history,
                    Settings(),
                    1,
                    details=True,
                    diagnose=True,
                    diagnostic_evidence=False,
                ),
                disabled,
            )
            self.assertEqual(
                replay(history, Settings(), 1, diagnose=True),
                replace(enabled, details=None),
            )
            self.assertEqual(replay(history, Settings(), 1, details=True), default)

    def test_diagnostics_classify_history_thresholds_and_top_cuts_without_changing_results(
        self,
    ) -> None:
        scenarios = (
            ("recommended", ("a visible",) * 3 + ("noise",), Settings()),
            ("unseen_in_history", ("visible", "a visible bulk"), Settings(max_files=2)),
            ("no_cochanges", ("a", "visible", "a visible bulk"), Settings(max_files=2)),
            ("below_threshold", ("a visible",) * 2 + ("noise",), Settings()),
            ("below_threshold", ("a visible", "noise"), Settings(broader=True)),
            (
                "below_threshold",
                ("a visible",) * 2 + ("visible",) * 9 + ("noise",),
                Settings(broader=True, min_lift=0, broader_ranking="pair-confidence"),
            ),
            # The same 18% pair passes the similar-commit floor via small commits.
            (
                "recommended",
                ("a visible",) * 2 + ("visible",) * 9 + ("noise",),
                Settings(broader=True, min_lift=0),
            ),
            ("recommended", ("a visible",) * 2 + ("noise",), Settings(broader=True)),
            (
                "below_threshold",
                ("a visible",) * 3 + ("noise",),
                Settings(broader=True, min_lift=10),
            ),
            (
                "outside_top",
                ("a b visible",) * 3 + ("a", "noise"),
                Settings(top=1, min_lift=0),
            ),
            (
                "outside_top",
                ("b visible",) * 3 + ("a visible",) * 2 + ("noise",),
                Settings(top=1, broader=True, min_lift=0),
            ),
        )
        for expected, rows, settings in scenarios:
            with self.subTest(expected=expected, rows=rows, settings=settings):
                history = history_of("a visible", *rows)
                baseline = replay(history, settings, 1, details=True)
                detailed = replay(history, settings, 1, details=True, diagnose=True)
                aggregate = replay(history, settings, 1, diagnose=True)
                assert detailed.details is not None and detailed.diagnostics is not None
                self.assertEqual(detailed.details[0].hidden, "a")
                self.assertEqual(detailed.details[0].hidden_status, expected)
                if expected in ("unseen_in_history", "no_cochanges"):
                    self.assertIsNone(detailed.details[0].hidden_evidence)
                self.assertEqual(detailed.diagnostics[expected], 1)
                self.assertEqual(sum(detailed.diagnostics.values()), 1)
                self.assertEqual(detailed.diagnostics["recommended"], detailed.hits)
                self.assertEqual(replace(detailed, details=None), aggregate)
                self.assertEqual(
                    replace(
                        detailed,
                        diagnostics=None,
                        details=tuple(
                            replace(row, hidden_status=None, hidden_evidence=None)
                            for row in detailed.details
                        ),
                    ),
                    baseline,
                )

    def test_diagnostic_policy_gates_precede_history_and_keep_flags_independent(
        self,
    ) -> None:
        history = history_of("a visible", "noise")
        cases = (
            (
                {"visible"},
                Settings(exclude_suggestions=("a",), include_suggestions=("other",)),
                "untracked",
            ),
            (
                {"a", "visible"},
                Settings(exclude_suggestions=("a",), include_suggestions=("other",)),
                "excluded",
            ),
            (
                {"a", "visible"},
                Settings(include_suggestions=("other",)),
                "outside_inclusions",
            ),
            ({"a", "visible"}, Settings(), "unseen_in_history"),
        )
        for tracked, settings, expected in cases:
            with self.subTest(expected=expected):
                result = replay(
                    history,
                    settings,
                    1,
                    details=True,
                    diagnose=True,
                    tracked_at_tip=tracked,
                )
                assert result.details is not None and result.diagnostics is not None
                self.assertEqual(result.details[0].hidden_status, expected)
                self.assertIsNone(result.details[0].hidden_evidence)
                self.assertEqual(result.diagnostics[expected], 1)
                self.assertEqual(
                    result.excluded_hidden, int(bool(settings.exclude_suggestions))
                )
                self.assertEqual(
                    result.outside_inclusions_hidden,
                    int(bool(settings.include_suggestions)),
                )

    def test_diagnostics_have_stable_zero_counts_and_are_disabled_by_default(
        self,
    ) -> None:
        expected = {
            "recommended": 0,
            "untracked": 0,
            "excluded": 0,
            "outside_inclusions": 0,
            "unseen_in_history": 0,
            "no_cochanges": 0,
            "below_threshold": 0,
            "outside_top": 0,
        }
        empty = replay([], Settings(), 10, diagnose=True)
        self.assertEqual(empty.diagnostics, expected)
        assert empty.diagnostics is not None
        self.assertEqual(list(empty.diagnostics), list(expected))
        missing = replay(
            history_of("a visible"),
            Settings(),
            10,
            hidden_path_patterns=("missing",),
            details=True,
            diagnose=True,
        )
        self.assertEqual(missing.diagnostics, expected)
        self.assertEqual(missing.details, ())
        default = replay(history_of("a visible"), Settings(), 1, details=True)
        self.assertIsNone(default.diagnostics)
        assert default.details is not None
        self.assertIsNone(default.details[0].hidden_status)

    def test_diagnostics_use_projected_eligible_history(self) -> None:
        history = history_of("a visible", *("legacy visible",) * 3, "noise")

        def project(start: int, stop: int, parent: frozenset[str]) -> list[Commit]:
            return [
                replace(
                    row,
                    paths=frozenset(
                        "a" if path == "legacy" else path for path in row.paths
                    ),
                )
                for row in history[start:stop]
            ]

        original = replay(
            history, Settings(), 1, diagnose=True, tracked_at_tip={"a", "visible"}
        )
        projected = replay(
            history,
            Settings(),
            1,
            diagnose=True,
            tracked_at_tip={"a", "visible"},
            project_training=project,
        )
        assert original.diagnostics is not None and projected.diagnostics is not None
        self.assertEqual(original.diagnostics["unseen_in_history"], 1)
        self.assertEqual(projected.diagnostics["recommended"], 1)
        self.assertEqual((original.trials, projected.trials), (1, 1))

    def test_hidden_selection_matches_independent_slices_before_skip_and_count(
        self,
    ) -> None:
        history = history_of(
            *("src/input tests/a.py", "docs/guide tests/b.py", "src/input docs/guide")
            * 8,
            "noise",
            "other",
        )
        settings = Settings(min_support=2, min_lift=0, broader=True)
        for lookback in (None, 4):
            for focus in ((), ("src/**",)):
                with self.subTest(lookback=lookback, focus=focus):
                    baseline = replay(
                        history, settings, 100, details=True, lookback=lookback
                    )
                    assert baseline.details is not None
                    matching = tuple(
                        row
                        for row in baseline.details
                        if (
                            row.hidden.startswith("tests/")
                            or row.hidden == "docs/guide"
                        )
                        and (
                            not focus
                            or any(path.startswith("src/") for path in row.visible)
                        )
                    )
                    self.assertGreater(len(matching), 4)
                    expected = matching[1:4]
                    selected = replay(
                        history,
                        settings,
                        3,
                        details=True,
                        lookback=lookback,
                        skip_trials=1,
                        focus_patterns=focus,
                        hidden_path_patterns=("tests/**", "docs/guide"),
                    )
                    self.assertEqual(selected.details, expected)
                    self.assertEqual(selected.trials, 3)
                    self.assertEqual(
                        selected.covered, sum(bool(row.suggestions) for row in expected)
                    )
                    self.assertEqual(
                        selected.hits,
                        sum(row.hidden in row.suggestions for row in expected),
                    )
                    self.assertEqual(
                        selected.frequency_covered,
                        sum(bool(row.frequency) for row in expected),
                    )
                    self.assertEqual(
                        selected.frequency_hits,
                        sum(row.hidden in row.frequency for row in expected),
                    )

    def test_hidden_selection_does_not_reroll_a_matching_visible_path(self) -> None:
        history = history_of("src/a.py test.py", "noise")
        baseline = replay(history, Settings(), 1, details=True)
        assert baseline.details is not None
        self.assertEqual(baseline.details[0].hidden, "src/a.py")
        self.assertEqual(baseline.details[0].visible, ("test.py",))
        for patterns in (("test.py",), ("missing/**",)):
            self.assertEqual(
                replay(
                    history, Settings(), 1, details=True, hidden_path_patterns=patterns
                ),
                Replay(0, 0, 0, details=()),
            )
        self.assertEqual(
            replay(
                history,
                Settings(),
                1,
                details=True,
                hidden_path_patterns=("src/**",),
                skip_trials=1,
            ),
            Replay(0, 0, 0, details=()),
        )

    def test_hidden_selection_sample_is_independent_of_output_allowlist(self) -> None:
        history = history_of(
            "generated/a visible",
            *("generated/a visible tests/alt",) * 3,
            "noise",
            "noise2",
        )
        settings = Settings(top=1)
        baseline = replay(
            history, settings, 10, details=True, hidden_path_patterns=("generated/**",)
        )
        filtered = replay(
            history,
            replace(settings, include_suggestions=("tests/**",)),
            10,
            details=True,
            hidden_path_patterns=("generated/**",),
        )
        assert baseline.details is not None and filtered.details is not None
        self.assertGreater(baseline.trials, 0)
        self.assertEqual(filtered.trials, baseline.trials)
        self.assertEqual(filtered.outside_inclusions_hidden, filtered.trials)
        for before, after in zip(baseline.details, filtered.details, strict=True):
            self.assertEqual(
                replace(
                    after,
                    suggestions=before.suggestions,
                    frequency=before.frequency,
                    hidden_outside_inclusions=False,
                ),
                before,
            )
        self.assertNotEqual(
            baseline.details[0].suggestions, filtered.details[0].suggestions
        )

    def test_focus_matches_visible_paths_before_skip_and_limit(self) -> None:
        history = history_of(
            "src/a.py tests/a.py docs/a.md",
            "notes.txt config.ini",
            "src/a.py tests/a.py",
            "docs/a.md tests/a.py",
            "src/a.py tests/a.py",
            "notes.txt config.ini",
            "src/a.py tests/a.py docs/a.md",
            "src/a.py tests/a.py",
            "notes.txt",
            "config.ini",
        )
        settings = Settings(min_support=1, min_lift=0.1, broader=True)
        unscoped = replay(history, settings, len(history), lookback=2, details=True)
        assert unscoped.details is not None
        matching = tuple(
            row
            for row in unscoped.details
            if any(
                path.startswith("src/") or path.endswith(".md") for path in row.visible
            )
        )
        self.assertGreaterEqual(len(matching), 4)

        result = replay(
            history,
            settings,
            2,
            lookback=2,
            details=True,
            skip_trials=1,
            focus_patterns=("src/**", "**/*.md"),
        )

        self.assertEqual(result.details, matching[1:3])
        self.assertEqual(result.trials, 2)
        self.assertEqual(
            result.hits, sum(row.hidden in row.suggestions for row in matching[1:3])
        )
        self.assertEqual(
            result.covered, sum(bool(row.suggestions) for row in matching[1:3])
        )

    def test_focus_does_not_select_a_match_only_in_the_hidden_path(self) -> None:
        history = history_of("src/a.py tests/a.py")
        original = replay(history, Settings(), 1, details=True)
        assert original.details is not None
        self.assertEqual(original.details[0].hidden, "src/a.py")

        result = replay(
            history, Settings(), 1, details=True, focus_patterns=("src/**",)
        )

        self.assertEqual(result, Replay(0, 0, 0, details=()))

    def test_focus_keeps_nonmatching_records_in_training_and_all_visible_inputs(
        self,
    ) -> None:
        history = history_of(
            "src/a.py test.py zvisible",
            "test.py zvisible",
            "test.py zvisible",
            "test.py zvisible",
            "noise",
            "other",
        )
        settings = Settings(min_support=2, min_lift=0.1)
        original = replay(history, settings, 1, details=True, lookback=4)
        assert original.details is not None
        self.assertEqual(original.details[0].visible, ("src/a.py", "zvisible"))
        self.assertEqual(original.details[0].suggestions, ("test.py",))

        result = replay(
            history, settings, 1, details=True, lookback=4, focus_patterns=("src/**",)
        )

        self.assertEqual(result, original)

    def test_score_counts_cold_start_and_abstentions(self) -> None:
        history = history_of("a b", "a b", "a b", "a b", "c", "d", "e")
        self.assertEqual(
            replay(history, Settings(), 10),
            Replay(
                trials=4,
                covered=1,
                hits=1,
                frequency_hits=3,
                frequency_covered=4,
            ),
        )

    def test_replay_uses_neither_held_out_nor_newer_commits_to_train(self) -> None:
        history = history_of("a b", "a b", "a b", "a b", "c", "d", "e")
        self.assertEqual(
            replay(history[1:], Settings(), 1),
            Replay(
                trials=1,
                covered=0,
                hits=0,
                frequency_hits=1,
                frequency_covered=1,
            ),
        )

    def test_records_suggestions_that_miss_for_a_new_pair(self) -> None:
        # Both possible visible paths have an established alternative partner.
        history = history_of("a b", "a x", "a x", "a x", "b y", "b y", "b y")
        self.assertEqual(
            replay(history, Settings(), 1),
            Replay(
                trials=1,
                covered=1,
                hits=0,
                frequency_hits=1,
                frequency_covered=1,
            ),
        )

    def test_limit_counts_eligible_trials_and_skips_bulk_or_singletons(self) -> None:
        history = history_of("a b c", "a", "", "a b", "a b", "a b", "x", "y")
        settings = Settings(max_files=2, min_support=2)
        self.assertEqual(
            replay(history, settings, 1),
            Replay(
                trials=1,
                covered=1,
                hits=1,
                frequency_hits=1,
                frequency_covered=1,
            ),
        )
        self.assertEqual(
            replay(history, settings, 0), Replay(trials=0, covered=0, hits=0)
        )

    def test_first_observation_still_counts_when_no_paths_have_history(self) -> None:
        self.assertEqual(
            replay(history_of("new files"), Settings(), 1), Replay(1, 0, 0)
        )

    def test_frequency_uses_lexical_ties_after_excluding_visible_paths(self) -> None:
        # The first commit's digest selects "a". The visible file is most frequent.
        history = history_of("a visible", "visible", "z", "a", "visible")
        result = replay(history, Settings(top=1), 1)
        self.assertEqual((result.frequency_hits, result.frequency_covered), (1, 1))

    def test_frequency_excludes_newer_held_out_and_bulk_commits(self) -> None:
        # The second commit's digest selects "b". Only "z" is eligible and older.
        history = history_of("b", "a b", "b c d", "z")
        result = replay(history, Settings(top=1, max_files=2), 1)
        self.assertEqual((result.frequency_hits, result.frequency_covered), (0, 1))

    def test_trial_details_explain_coverage_and_have_no_lookahead(self) -> None:
        history = history_of("a b", "a b", "a b", "c", "d", "a", "b")
        result = replay(history, Settings(broader=True), 3, details=True)
        aggregate = replay(history, Settings(broader=True), 3)
        trials = result.details
        assert trials is not None

        self.assertEqual(replace(result, details=None), aggregate)
        self.assertEqual(
            [trial.oid for trial in trials], [row.oid for row in history[:3]]
        )
        self.assertEqual(
            [trial.hidden in trial.suggestions for trial in trials],
            [True, False, False],
        )
        self.assertEqual(
            [trial.seen_in_history for trial in trials], [True, True, True]
        )
        for trial in trials:
            self.assertEqual(set(trial.visible), {"a", "b"} - {trial.hidden})
            self.assertNotIn(trial.hidden, trial.visible)
            self.assertIn(trial.hidden, trial.frequency)

    def test_trial_details_mark_first_observations_and_empty_replay(self) -> None:
        history = history_of("a b", "c d", "a b z")
        settings = Settings(max_files=2)
        result = replay(history, settings, 1, details=True)

        trials = result.details
        assert trials is not None
        self.assertEqual(len(trials), 1)
        self.assertFalse(trials[0].seen_in_history)
        self.assertEqual(trials[0].suggestions, ())
        self.assertEqual(trials[0].frequency, ("c", "d"))
        self.assertEqual(replay([], settings, 1, details=True).details, ())

    def test_exclusion_does_not_resample_hidden_paths_or_reduce_the_denominator(
        self,
    ) -> None:
        history = history_of(
            "generated/a visible",
            *("generated/a visible tests/alt",) * 3,
            "noise",
            "noise2",
        )
        settings = Settings(top=1)
        original = replay(history, settings, 3, details=True)

        filtered = replay(
            history,
            replace(settings, exclude_suggestions=("generated/**",)),
            3,
            details=True,
        )

        old_trials = original.details
        new_trials = filtered.details
        assert old_trials is not None and new_trials is not None
        self.assertEqual(filtered.trials, original.trials)
        self.assertEqual(
            [
                (trial.oid, trial.hidden, trial.visible, trial.seen_in_history)
                for trial in new_trials
            ],
            [
                (trial.oid, trial.hidden, trial.visible, trial.seen_in_history)
                for trial in old_trials
            ],
        )
        self.assertEqual(
            filtered.excluded_hidden, sum(trial.hidden_excluded for trial in new_trials)
        )
        self.assertEqual(old_trials[0].hidden, "generated/a")
        self.assertEqual(old_trials[0].suggestions, ("generated/a",))
        self.assertEqual(old_trials[0].frequency, ("generated/a",))
        self.assertTrue(new_trials[0].hidden_excluded)
        self.assertEqual(new_trials[0].suggestions, ("tests/alt",))
        self.assertEqual(new_trials[0].frequency, ("tests/alt",))
        self.assertEqual(filtered.hits, original.hits - 1)
        self.assertLess(filtered.frequency_hits, original.frequency_hits)

    def test_inclusions_backfill_both_predictors_without_resampling(self) -> None:
        history = history_of(
            "generated/a visible",
            *("generated/a visible tests/alt",) * 3,
            "noise",
            "noise2",
        )
        settings = Settings(top=1)
        original = replay(
            history, settings, 3, details=True, focus_patterns=("visible",)
        )
        filtered = replay(
            history,
            replace(settings, include_suggestions=("tests/**",)),
            3,
            details=True,
            focus_patterns=("visible",),
        )
        assert original.details is not None and filtered.details is not None
        self.assertEqual(filtered.trials, original.trials)
        self.assertEqual(original.details[0].suggestions, ("generated/a",))
        self.assertEqual(original.details[0].frequency, ("generated/a",))
        self.assertEqual(filtered.details[0].suggestions, ("tests/alt",))
        self.assertEqual(filtered.details[0].frequency, ("tests/alt",))
        self.assertEqual(filtered.excluded_hidden, 0)
        self.assertEqual(
            filtered.outside_inclusions_hidden,
            sum(row.hidden_outside_inclusions for row in filtered.details),
        )
        self.assertTrue(filtered.details[0].hidden_outside_inclusions)
        for before, after in zip(original.details, filtered.details, strict=True):
            self.assertEqual(
                replace(
                    after,
                    suggestions=before.suggestions,
                    frequency=before.frequency,
                    hidden_outside_inclusions=False,
                ),
                before,
            )
        self.assertEqual(replay([], settings, 1).outside_inclusions_hidden, 0)

    def test_new_hidden_paths_count_outside_inclusions_independently_of_exclusions(
        self,
    ) -> None:
        history = history_of("generated/a visible", "noise")
        result = replay(
            history,
            Settings(
                include_suggestions=("tests/**",), exclude_suggestions=("generated/**",)
            ),
            1,
            details=True,
        )
        self.assertEqual(
            (result.trials, result.outside_inclusions_hidden, result.excluded_hidden),
            (1, 1, 1),
        )
        assert result.details is not None
        self.assertTrue(result.details[0].hidden_outside_inclusions)
        self.assertTrue(result.details[0].hidden_excluded)
        self.assertFalse(result.details[0].seen_in_history)

    def test_a_first_seen_hidden_path_is_still_counted_as_excluded(self) -> None:
        history = history_of("generated/a visible", "noise")

        result = replay(
            history, Settings(exclude_suggestions=("generated/**",)), 1, details=True
        )

        self.assertEqual((result.trials, result.excluded_hidden), (1, 1))
        trials = result.details
        assert trials is not None
        self.assertTrue(trials[0].hidden_excluded)
        self.assertFalse(trials[0].seen_in_history)

    def test_rolling_trials_match_independent_slices(self) -> None:
        history = history_of(
            "a b", "solo", "b c", "", "a c", "a b c d e", "a b", "b a c", "a c", "z"
        )
        settings = Settings(
            max_files=3, broader=True, min_support=1, exclude_suggestions=("b",)
        )
        lookback = 3
        # Skip the newest eligible trial at zero. A singleton, an empty row,
        # and an over-limit row between trials do not count as skipped trials.
        positions = (2, 4, 6)
        expected = []
        for position in positions:
            sliced = replay(
                history[position : position + lookback + 1], settings, 1, details=True
            )
            assert sliced.details is not None
            expected.extend(sliced.details)

        result = replay(
            history, settings, 3, details=True, lookback=lookback, skip_trials=1
        )

        self.assertEqual(result.details, tuple(expected))
        self.assertEqual(result.trials, len(expected))
        self.assertEqual(
            result.covered, sum(bool(trial.suggestions) for trial in expected)
        )
        self.assertEqual(
            result.hits, sum(trial.hidden in trial.suggestions for trial in expected)
        )
        self.assertEqual(
            result.frequency_covered, sum(bool(trial.frequency) for trial in expected)
        )
        self.assertEqual(
            result.frequency_hits,
            sum(trial.hidden in trial.frequency for trial in expected),
        )
        self.assertEqual(
            result.excluded_hidden, sum(trial.hidden_excluded for trial in expected)
        )

    def test_rolling_trial_excludes_the_target_newer_and_expired_rows(self) -> None:
        history = history_of("a z", "a z", "a z", "x y", "x y", "a z", "a z")
        settings = Settings(min_support=2)

        result = replay(history, settings, 1, details=True, lookback=2, skip_trials=2)

        assert result.details is not None
        trial = result.details[0]
        self.assertEqual(trial.oid, history[2].oid)
        self.assertFalse(trial.seen_in_history)
        self.assertEqual(trial.suggestions, ())
        self.assertEqual(trial.frequency, ("x", "y"))
        self.assertEqual(
            (trial.training_commits, trial.eligible_training_commits), (2, 2)
        )

    def test_empty_and_bulk_rows_consume_rolling_depth(self) -> None:
        history = history_of("a z", "", "a b c z", "a z", "a z")
        settings = Settings(max_files=3, min_support=1)

        result = replay(history, settings, 1, details=True, lookback=2)

        assert result.details is not None
        trial = result.details[0]
        self.assertEqual(
            (trial.training_commits, trial.eligible_training_commits), (2, 0)
        )
        self.assertFalse(trial.seen_in_history)
        self.assertEqual(trial.suggestions, ())
        self.assertEqual(trial.frequency, ())

    def test_rolling_reports_partial_or_zero_trials_with_missing_depth(self) -> None:
        history = history_of("a b", "alone", "c d", "e f")
        settings = Settings()

        partial = replay(history, settings, 30, details=True, lookback=2)
        after_skipping = replay(
            history, settings, 30, details=True, lookback=2, skip_trials=1
        )
        too_short = replay(history, settings, 30, details=True, lookback=4)

        self.assertEqual(partial.trials, 1)
        assert partial.details is not None
        self.assertEqual(partial.details[0].oid, history[0].oid)
        self.assertEqual(after_skipping, Replay(0, 0, 0, details=()))
        self.assertEqual(too_short, Replay(0, 0, 0, details=()))

    def test_rolling_rejects_invalid_depth_and_skip(self) -> None:
        with self.assertRaisesRegex(ReplayRangeError, "lookback"):
            replay([], Settings(), 0, lookback=0)
        with self.assertRaisesRegex(ReplayRangeError, "nonnegative"):
            replay([], Settings(), 0, skip_trials=-1)

    def test_tracked_replay_excludes_a_readded_path_even_when_seen_in_history(
        self,
    ) -> None:
        history = history_of(
            "a visible",
            "a",
            *("a alternate visible",) * 3,
            "a visible",
            "noise",
            "noise2",
        )
        history[0] = replace(history[0], additions=frozenset({"a"}))
        history[1] = replace(history[1], removals=frozenset({"a"}))
        tip = {"a", "alternate", "visible", "noise", "noise2"}
        settings = Settings(top=1)

        for mode in (settings, replace(settings, min_support=5, broader=True)):
            with self.subTest(settings=mode):
                original = replay(history, mode, 1, details=True)
                tracked = replay(history, mode, 1, details=True, tracked_at_tip=tip)

                assert original.details is not None and tracked.details is not None
                before, after = original.details[0], tracked.details[0]
                self.assertEqual(
                    (before.oid, before.hidden, before.visible),
                    (after.oid, after.hidden, after.visible),
                )
                self.assertEqual(before.hidden, "a")
                self.assertEqual(before.suggestions, ("a",))
                self.assertEqual(before.frequency, ("a",))
                self.assertIsNone(before.hidden_tracked)
                self.assertTrue(after.seen_in_history)
                self.assertFalse(after.hidden_tracked)
                self.assertEqual(after.suggestions, ("alternate",))
                self.assertEqual(after.frequency, ("alternate",))
                self.assertEqual(
                    (
                        tracked.trials,
                        tracked.hits,
                        tracked.frequency_hits,
                        tracked.untracked_hidden,
                    ),
                    (1, 0, 0, 1),
                )
        self.assertEqual(tip, {"a", "alternate", "visible", "noise", "noise2"})

    def test_tracked_replay_still_supports_a_hidden_path_deleted_by_the_trial(
        self,
    ) -> None:
        history = history_of("a visible", *("a visible",) * 3, "noise")
        history[0] = replace(history[0], removals=frozenset({"a"}))
        settings = Settings()

        result = replay(
            history, settings, 1, details=True, tracked_at_tip={"visible", "noise"}
        )

        assert result.details is not None
        self.assertEqual(result.details[0].hidden, "a")
        self.assertTrue(result.details[0].hidden_tracked)
        self.assertEqual(
            (result.hits, result.frequency_hits, result.untracked_hidden), (1, 1, 0)
        )

    def test_tracked_replay_rewinds_through_skipped_newer_records(self) -> None:
        history = history_of(
            "future old", "a z", "a noise one", "a old", "a old", "a stale"
        )
        history[0] = replace(
            history[0], additions=frozenset({"future"}), removals=frozenset({"old"})
        )
        history[1] = replace(history[1], additions=frozenset({"z"}))
        settings = Settings(max_files=2, min_support=2, min_lift=1)

        result = replay(
            history,
            settings,
            1,
            details=True,
            lookback=3,
            skip_trials=1,
            tracked_at_tip={"a", "z", "future", "noise", "one", "stale"},
        )

        assert result.details is not None
        row = result.details[0]
        self.assertEqual((row.oid, row.hidden), (history[1].oid, "z"))
        self.assertEqual((row.training_commits, row.eligible_training_commits), (3, 2))
        self.assertFalse(row.hidden_tracked)
        self.assertEqual(row.suggestions, ("old",))
        self.assertEqual(row.frequency, ("old",))
        self.assertEqual(result.untracked_hidden, 1)

    def test_tracked_replay_counts_new_hidden_paths_even_when_also_excluded(
        self,
    ) -> None:
        history = history_of("a visible", "other")
        history[0] = replace(history[0], additions=frozenset({"a", "visible"}))
        history[1] = replace(history[1], removals=frozenset({"other"}))

        result = replay(
            history,
            Settings(exclude_suggestions=("a",)),
            1,
            details=True,
            tracked_at_tip={"a", "visible"},
        )

        assert result.details is not None
        row = result.details[0]
        self.assertTrue(row.hidden_excluded)
        self.assertFalse(row.hidden_tracked)
        self.assertFalse(row.seen_in_history)
        self.assertEqual(
            (result.trials, result.covered, result.frequency_covered), (1, 0, 0)
        )
        self.assertEqual((result.excluded_hidden, result.untracked_hidden), (1, 1))

    def test_projector_gets_only_earlier_window_and_exact_immutable_parent(
        self,
    ) -> None:
        history = history_of("future old", "a z", "a other", "aux", "legacy", "expired")
        history[0] = replace(
            history[0], additions=frozenset({"future"}), removals=frozenset({"old"})
        )
        history[1] = replace(history[1], additions=frozenset({"z"}))
        history[2] = replace(history[2], additions=frozenset({"other"}))
        tip = {"a", "future", "z", "other", "aux"}
        calls: list[tuple[int, int, frozenset[str]]] = []

        def identity_projector(
            start: int, stop: int, parent: frozenset[str]
        ) -> list[Commit]:
            self.assertIsInstance(parent, frozenset)
            calls.append((start, stop, parent))
            return history[start:stop]

        original = replay(
            history,
            Settings(),
            2,
            details=True,
            lookback=2,
            skip_trials=1,
            tracked_at_tip=tip,
        )
        projected = replay(
            history,
            Settings(),
            2,
            details=True,
            lookback=2,
            skip_trials=1,
            tracked_at_tip=tip,
            project_training=identity_projector,
        )

        self.assertEqual(
            calls,
            [
                (3, 5, frozenset({"a", "old", "aux"})),
                (2, 4, frozenset({"a", "old", "aux", "other"})),
            ],
        )
        self.assertEqual(projected, original)
        self.assertEqual(tip, {"a", "future", "z", "other", "aux"})

    def test_projected_rows_supply_both_predictions_and_history_diagnostics(
        self,
    ) -> None:
        history = history_of(
            "a visible",
            "a legacy",
            *("legacy visible",) * 3,
            "outside",
            "outside",
        )
        history[1] = replace(
            history[1], additions=frozenset({"a"}), removals=frozenset({"legacy"})
        )
        tip = {"a", "visible", "outside"}
        settings = Settings(top=1)

        def canonicalize(start: int, stop: int, parent: frozenset[str]) -> list[Commit]:
            self.assertEqual((start, stop), (1, 7))
            return [
                replace(
                    commit,
                    paths=frozenset(
                        "a" if path == "legacy" else path for path in commit.paths
                    ),
                    total_edits=commit.edit_count,
                )
                for commit in history[start:stop]
            ]

        unprojected = replay(history, settings, 1, details=True, tracked_at_tip=tip)
        projected = replay(
            history,
            settings,
            1,
            details=True,
            tracked_at_tip=tip,
            project_training=canonicalize,
        )
        empty = replay(
            history,
            settings,
            1,
            details=True,
            tracked_at_tip=tip,
            project_training=lambda *_: [],
        )

        assert unprojected.details is not None
        assert projected.details is not None and empty.details is not None
        self.assertEqual(unprojected.details[0].suggestions, ())
        self.assertEqual(unprojected.details[0].frequency, ("outside",))
        row = projected.details[0]
        self.assertEqual(row.hidden, "a")
        self.assertEqual(row.suggestions, ("a",))
        self.assertEqual(row.frequency, ("a",))
        self.assertTrue(row.hidden_tracked)
        self.assertTrue(row.seen_in_history)
        self.assertEqual((row.training_commits, row.eligible_training_commits), (6, 6))
        omitted = empty.details[0]
        self.assertEqual(omitted.oid, row.oid)
        self.assertEqual(omitted.hidden, row.hidden)
        self.assertTrue(omitted.hidden_tracked)
        self.assertFalse(omitted.seen_in_history)
        self.assertEqual(
            (omitted.training_commits, omitted.eligible_training_commits), (6, 0)
        )
        self.assertEqual((empty.trials, empty.hits, empty.frequency_hits), (1, 0, 0))

    def test_projector_requires_tip_tree_even_when_no_trials_can_run(self) -> None:
        with self.assertRaisesRegex(ReplayRangeError, "tracked_at_tip"):
            replay([], Settings(), 0, project_training=lambda *_: [])
