"""Compare current ranking policies against one immutable repository snapshot."""

import json
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from whatelse.analysis import Commit
from whatelse.demo import demo_environment, demo_repository
from whatelse.policy import Policy
from whatelse.repository import Repository
from whatelse.review import ReviewSnapshot, collect_review, inspect_diff
from whatelse.review_comparison import RankChange, compare_review_policies
from whatelse.review_comparison_output import (
    render_review_comparison_json,
    render_review_comparison_markdown,
    render_review_comparison_text,
)


def snapshot_fixture() -> ReviewSnapshot:
    rows = ["src/input src/sibling a b c"] * 3 + ["src/sibling outside"] * 5 + ["noise"]
    return ReviewSnapshot(
        "staged",
        "a" * 40,
        False,
        {"src/input", "src/sibling"},
        {"src/input", "src/sibling", "a", "b", "c", "outside"},
        [
            Commit(f"{index:040x}", frozenset(row.split()))
            for index, row in enumerate(rows, 1)
        ],
        {
            "src/input": ["old-input"],
            "a": ["old-a"],
            "c": ["old-c"],
            "unused": ["old-unused"],
        },
    )


class ReviewComparisonTests(unittest.TestCase):
    def test_candidates_compare_to_baseline_in_rank_order_and_keep_shared_evidence(
        self,
    ) -> None:
        snapshot = snapshot_fixture()
        before = asdict(snapshot)
        baseline = Policy(top=2, min_lift=1)
        policies = (
            (Path("remove-a.json"), replace(baseline, exclude_suggestions=("a",))),
            (Path("expand.json"), replace(baseline, top=3)),
            (Path("only-c.json"), replace(baseline, include_suggestions=("c",))),
        )
        result = compare_review_policies(
            snapshot, baseline, policies, focus_patterns=("src/input",)
        )

        self.assertEqual(result.baseline_policy, baseline)
        self.assertEqual([row.path for row in result.baseline.suggestions], ["a", "b"])
        self.assertEqual(
            [row.comparison_policy for row in result.candidates],
            [item[0] for item in policies],
        )
        removed, expanded, only_c = result.candidates
        self.assertEqual(
            (removed.added, removed.removed, removed.rank_changes),
            (("c",), ("a",), (RankChange("b", 2, 1),)),
        )
        self.assertEqual(
            (expanded.added, expanded.removed, expanded.rank_changes), (("c",), (), ())
        )
        self.assertEqual(
            (only_c.added, only_c.removed, only_c.rank_changes),
            (("c",), ("a", "b"), ()),
        )
        self.assertEqual(removed.review.suggestions[0], result.baseline.suggestions[1])
        self.assertEqual(removed.review.suggestions[1], expanded.review.suggestions[2])
        self.assertEqual(
            result.baseline.previous_paths, {"src/input": ["old-input"], "a": ["old-a"]}
        )
        self.assertEqual(
            removed.review.previous_paths, {"src/input": ["old-input"], "c": ["old-c"]}
        )
        self.assertEqual(asdict(snapshot), before)

    def test_focus_shields_all_changed_paths_and_empty_matches_across_policies(
        self,
    ) -> None:
        snapshot = snapshot_fixture()
        baseline = Policy(top=10, min_lift=1)
        candidates = ((Path("relaxed.json"), replace(baseline, min_support=1)),)
        focused = compare_review_policies(
            snapshot, baseline, candidates, focus_patterns=("src/input",)
        )
        plain = compare_review_policies(snapshot, baseline, candidates)
        empty = compare_review_policies(
            snapshot, baseline, candidates, focus_patterns=("missing/**",)
        )

        for review in (focused.baseline, focused.candidates[0].review):
            self.assertEqual([row.path for row in review.suggestions], ["a", "b", "c"])
            self.assertEqual(review.changed, ["src/input", "src/sibling"])
            self.assertEqual(review.focus_paths, ["src/input"])
            self.assertEqual(review.eligible_commits, len(snapshot.history))
        self.assertIn("outside", [row.path for row in plain.baseline.suggestions])
        self.assertIsNone(plain.baseline.focus_paths)
        for review in (empty.baseline, empty.candidates[0].review):
            self.assertEqual(review.suggestions, [])
            self.assertEqual(review.focus_paths, [])
        self.assertEqual(empty.candidates[0].added, ())
        self.assertEqual(empty.candidates[0].removed, ())

    def test_rank_changes_follow_candidate_order(self) -> None:
        snapshot = snapshot_fixture()
        baseline = Policy(top=4, min_lift=1)
        result = compare_review_policies(
            snapshot,
            baseline,
            ((Path("remove-a.json"), replace(baseline, exclude_suggestions=("a",))),),
        )
        (candidate,) = result.candidates
        self.assertEqual(candidate.removed, ("a",))
        self.assertEqual(
            candidate.rank_changes,
            (RankChange("b", 2, 1), RankChange("c", 3, 2), RankChange("outside", 4, 3)),
        )

    def test_trigger_changes_at_the_same_rank(self) -> None:
        rows = ["first candidate"] * 3 + ["second candidate"] * 4
        rows += ["second"] + ["noise"] * 4
        snapshot = ReviewSnapshot(
            "staged",
            "a" * 40,
            False,
            {"first", "second"},
            {"first", "second", "candidate", "noise"},
            [
                Commit(f"{index:040x}", frozenset(row.split()))
                for index, row in enumerate(rows, 1)
            ],
            {},
        )
        baseline = Policy()
        result = compare_review_policies(
            snapshot,
            baseline,
            (
                (Path("higher-support.json"), replace(baseline, min_support=4)),
                (Path("same.json"), baseline),
                (Path("remove.json"), replace(baseline, min_support=5)),
            ),
        )

        changed, same, removed = result.candidates
        self.assertEqual(result.baseline.suggestions[0].trigger, "first")
        self.assertEqual(changed.review.suggestions[0].trigger, "second")
        self.assertEqual(
            (changed.added, changed.removed, changed.rank_changes), ((), (), ())
        )
        self.assertEqual(
            [asdict(change) for change in changed.trigger_changes],
            [{"path": "candidate", "before": "first", "after": "second"}],
        )
        self.assertEqual(same.trigger_changes, ())
        self.assertEqual(removed.removed, ("candidate",))
        self.assertEqual(removed.trigger_changes, ())

    def test_tier_changes_without_changing_path_rank_or_trigger(self) -> None:
        primary = Policy(top=1, broader=True, min_lift=1)
        broader = replace(primary, min_support=4)
        for starting, proposed, before, after in (
            (primary, broader, "primary", "broader"),
            (broader, primary, "broader", "primary"),
        ):
            with self.subTest(before=before, after=after):
                comparison = compare_review_policies(
                    snapshot_fixture(),
                    starting,
                    (
                        (Path("proposed.json"), proposed),
                        (Path("same.json"), starting),
                    ),
                    focus_patterns=("src/input",),
                )
                report = json.loads(render_review_comparison_json(comparison))
                changed, same = report["candidates"]
                self.assertEqual(changed["added"], [])
                self.assertEqual(changed["removed"], [])
                self.assertEqual(changed["rank_changes"], [])
                self.assertNotIn("trigger_changes", changed)
                self.assertEqual(
                    changed["tier_changes"],
                    [{"path": "a", "before": before, "after": after}],
                )
                self.assertNotIn("tier_changes", same)
                self.assertIn(
                    f"Tier changes 'a' {before} -> {after}",
                    render_review_comparison_text(comparison),
                )
                self.assertIn(
                    f"Tier changes <code>a</code> {before} -> {after}",
                    render_review_comparison_markdown(comparison),
                )

    def test_real_repository_snapshot_matches_ordinary_review_without_more_reads(
        self,
    ) -> None:
        with demo_repository() as root:
            repo = Repository(root, demo_environment())
            for follow_renames in (False, True):
                for worktree in (False, True):
                    with self.subTest(follow_renames=follow_renames, worktree=worktree):
                        policy = Policy(follow_renames=follow_renames)
                        expected = inspect_diff(
                            repo,
                            policy.settings(),
                            policy.history,
                            None,
                            worktree=worktree,
                            follow_renames=follow_renames,
                            focus_patterns=("src/**",),
                        )
                        snapshot = collect_review(
                            repo,
                            policy.history,
                            None,
                            worktree=worktree,
                            follow_renames=follow_renames,
                        )
                        with patch.object(
                            Repository,
                            "_git",
                            side_effect=AssertionError(
                                "Comparison must reuse the collected snapshot"
                            ),
                        ):
                            result = compare_review_policies(
                                snapshot,
                                policy,
                                ((Path("same.json"), policy),),
                                focus_patterns=("src/**",),
                            )
                        self.assertEqual(asdict(result.baseline), asdict(expected))
                        self.assertEqual(result.candidates[0].review, expected)
                        self.assertEqual(result.candidates[0].added, ())
                        self.assertEqual(result.candidates[0].removed, ())
                        self.assertEqual(result.candidates[0].rank_changes, ())

    def test_no_candidate_policies_keeps_the_baseline(self) -> None:
        snapshot = snapshot_fixture()
        policy = Policy()
        result = compare_review_policies(snapshot, policy, ())
        self.assertEqual(result.baseline, snapshot.review(policy.settings()))
        self.assertEqual(result.candidates, ())
