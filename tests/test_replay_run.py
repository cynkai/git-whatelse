import unittest
from dataclasses import replace
from unittest.mock import patch

from whatelse.analysis import Commit, ReplayTopPoint, replay
from whatelse.demo import _git, demo_environment, demo_repository
from whatelse.lineage import project_prepared_history
from whatelse.policy import Policy
from whatelse.rename_replay import replay_with_renames
from whatelse.replay_comparison import ReplayComparisonError, compare_replays
from whatelse.replay_run import ReplayProfile, comparison_profiles, run_replays
from whatelse.repository import Repository


class ReplayRunTests(unittest.TestCase):
    def test_top_curves_match_individual_limits_in_raw_and_rename_profiles(
        self,
    ) -> None:
        with demo_repository() as root:
            env = demo_environment()
            env.update(
                GIT_AUTHOR_DATE="2025-02-01T12:00:00+00:00",
                GIT_COMMITTER_DATE="2025-02-01T12:00:00+00:00",
            )
            _git(root, env, "restore", "--source=HEAD", "--staged", "--worktree", ".")
            _git(root, env, "mv", "src/parser.py", "src/flags.py")
            _git(root, env, "commit", "-qm", "Rename parser for curve evaluation")
            repo = Repository.discover(root, env=env)
            tip = repo.head()
            policy = Policy(top=2, min_support=1, min_confidence=0, min_lift=0.01)
            profiles = comparison_profiles(
                "follow-renames", ReplayProfile(False, False, False)
            )
            ordinary, ordinary_count = run_replays(
                repo,
                tip,
                policy,
                profiles,
                trials=5,
                lookback=None,
                skip_trials=0,
                details=True,
            )

            curved, count = run_replays(
                repo,
                tip,
                policy,
                profiles,
                trials=5,
                lookback=None,
                skip_trials=0,
                details=True,
                top_curve=(1, 3, 5),
            )

            self.assertEqual(count, ordinary_count)
            self.assertEqual(
                [replace(result, top_curve=()) for result in curved], ordinary
            )
            for result in curved:
                self.assertEqual(
                    tuple(point.top for point in result.top_curve), (1, 3, 5)
                )
            for position, limit in enumerate((1, 3, 5)):
                singles, _ = run_replays(
                    repo,
                    tip,
                    replace(policy, top=limit),
                    profiles,
                    trials=5,
                    lookback=None,
                    skip_trials=0,
                    details=True,
                )
                for result, single in zip(curved, singles, strict=True):
                    assert single.details is not None
                    self.assertEqual(
                        result.top_curve[position],
                        ReplayTopPoint(
                            top=limit,
                            hits=single.hits,
                            covered=single.covered,
                            suggestions=sum(
                                len(row.suggestions) for row in single.details
                            ),
                            frequency_hits=single.frequency_hits,
                            frequency_covered=single.frequency_covered,
                            frequency_suggestions=sum(
                                len(row.frequency) for row in single.details
                            ),
                        ),
                    )

    def test_diagnostic_evidence_can_be_disabled_for_paired_raw_and_rename_rows(
        self,
    ) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            tip = repo.head()
            policy = Policy(min_support=1, min_confidence=0, min_lift=0.01)
            profiles = comparison_profiles(
                "follow-renames", ReplayProfile(False, False, False)
            )
            detailed, count = run_replays(
                repo,
                tip,
                policy,
                profiles,
                trials=4,
                lookback=None,
                skip_trials=0,
                details=True,
                diagnose=True,
            )

            light, light_count = run_replays(
                repo,
                tip,
                policy,
                profiles,
                trials=4,
                lookback=None,
                skip_trials=0,
                details=True,
                diagnose=True,
                diagnostic_evidence=False,
            )

            self.assertEqual(light_count, count)
            for full, compact in zip(detailed, light, strict=True):
                assert full.details is not None
                assert compact.details is not None
                self.assertTrue(
                    any(row.hidden_evidence is not None for row in full.details)
                )
                self.assertTrue(
                    all(row.hidden_evidence is None for row in compact.details)
                )
                self.assertEqual(
                    compact,
                    replace(
                        full,
                        details=tuple(
                            replace(row, hidden_evidence=None) for row in full.details
                        ),
                    ),
                )
            self.assertEqual(compare_replays(*light), compare_replays(*detailed))

    def test_multiple_policies_share_reads_and_match_individual_runs(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            tip = repo.head()
            baseline = Policy()
            variants = (
                replace(baseline, top=1, min_support=1, min_confidence=0.1, min_lift=1),
                replace(baseline, exclude_suggestions=("tests/**",)),
                replace(baseline, min_support=100, broader=True),
            )
            profile = ReplayProfile(False, True, False)
            expected = [
                run_replays(
                    repo,
                    tip,
                    policy,
                    (profile,),
                    trials=4,
                    lookback=None,
                    skip_trials=0,
                    details=True,
                )
                for policy in (baseline, *variants)
            ]
            expected_results = [row[0][0] for row in expected]
            for selected in (variants[:1], variants):
                with (
                    patch.object(
                        Repository, "lifecycle_history", wraps=repo.lifecycle_history
                    ) as reads,
                    patch.object(
                        Repository, "tree_paths", wraps=repo.tree_paths
                    ) as trees,
                    patch("whatelse.replay_run.replay", wraps=replay) as evaluations,
                ):
                    results, count = run_replays(
                        repo,
                        tip,
                        baseline,
                        (profile,) * (1 + len(selected)),
                        trials=4,
                        lookback=None,
                        skip_trials=0,
                        details=True,
                        variant_policies=selected,
                    )
                self.assertEqual((reads.call_count, trees.call_count), (1, 1))
                self.assertEqual(evaluations.call_count, len(selected) + 1)
                self.assertEqual(results, expected_results[: len(results)])
                self.assertEqual(count, expected[0][1])
                for variant in results[1:]:
                    compare_replays(results[0], variant)
            self.assertGreater(results[0].covered, 0)
            self.assertEqual(results[-1].covered, 0)

    def test_equivalent_policies_reuse_scoring_and_rename_projections(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            baseline = Policy(min_support=1, min_confidence=0, min_lift=0.01)
            strict = replace(baseline, min_support=100)
            renamed = ReplayProfile(False, True, True)
            literal = replace(renamed, follow_renames=False)
            profiles = (renamed, renamed, literal, renamed, renamed)
            # This broader setting is overridden by the shared rename profile.
            variants = (strict, baseline, replace(baseline, broader=True), strict)
            with (
                patch(
                    "whatelse.replay_run.replay_with_renames", wraps=replay_with_renames
                ) as rename_runs,
                patch("whatelse.replay_run.replay", wraps=replay) as literal_runs,
                patch(
                    "whatelse.rename_replay.project_prepared_history",
                    wraps=project_prepared_history,
                ) as projections,
            ):
                results, _ = run_replays(
                    repo,
                    repo.head(),
                    baseline,
                    profiles,
                    trials=3,
                    lookback=3,
                    skip_trials=0,
                    details=True,
                    diagnose=True,
                    variant_policies=variants,
                )

        first, strict_first, _, repeat, strict_repeat = results
        self.assertEqual((rename_runs.call_count, literal_runs.call_count), (2, 1))
        self.assertEqual(projections.call_count, 3)
        self.assertEqual(repeat, first)
        self.assertEqual(strict_repeat, strict_first)
        self.assertGreater(first.covered, 0)
        self.assertEqual(strict_first.covered, 0)
        self.assertIsNot(first.diagnostics, repeat.diagnostics)

    def test_policy_variants_require_profiles_and_equal_sample_settings(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            profile = ReplayProfile(False, False, False)
            for profiles, variants in (
                ((), (Policy(),)),
                ((profile,), (Policy(),)),
                ((profile, profile, profile), (Policy(),)),
                ((profile, profile), (Policy(history=100),)),
                ((profile, profile), (Policy(max_files=10),)),
                ((profile,) * 3, (Policy(), Policy(history=100))),
                ((profile,) * 3, (Policy(), Policy(max_files=10))),
            ):
                with (
                    self.subTest(profiles=profiles, variants=variants),
                    patch.object(
                        Repository,
                        "_git",
                        side_effect=AssertionError("unexpected read"),
                    ),
                    self.assertRaises(ReplayComparisonError),
                ):
                    run_replays(
                        repo,
                        "HEAD",
                        Policy(),
                        profiles,
                        trials=4,
                        lookback=None,
                        skip_trials=0,
                        details=True,
                        variant_policies=variants,
                    )

    def test_comparison_profiles_vary_only_the_requested_feature(self) -> None:
        active = ReplayProfile(True, False, False)
        self.assertEqual(
            comparison_profiles("broader", active),
            (ReplayProfile(False, False, False), active),
        )
        self.assertEqual(
            comparison_profiles("tracked-only", active),
            (active, ReplayProfile(True, True, False)),
        )
        self.assertEqual(
            comparison_profiles("follow-renames", active),
            (ReplayProfile(True, True, False), ReplayProfile(True, True, True)),
        )
        with self.assertRaises(ReplayComparisonError):
            comparison_profiles("tracked-only", ReplayProfile(False, True, True))

    def test_shared_tracked_comparison_matches_individual_replays(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            tip = repo.head()
            history = repo.lifecycle_history(tip, 500)
            tracked = repo.tree_paths(tip)
            profiles = comparison_profiles(
                "tracked-only", ReplayProfile(False, False, False)
            )
            with patch.object(
                Repository, "lifecycle_history", return_value=history
            ) as reads:
                result, count = run_replays(
                    repo,
                    tip,
                    Policy(),
                    profiles,
                    trials=3,
                    lookback=3,
                    skip_trials=1,
                    details=True,
                )
            self.assertEqual(reads.call_count, 1)
            expected = [
                replay(
                    history,
                    Policy().settings(),
                    3,
                    details=True,
                    lookback=3,
                    skip_trials=1,
                    tracked_at_tip=tracked if p.tracked_only else None,
                )
                for p in profiles
            ]
            self.assertEqual(result, expected)
            self.assertEqual(count, len(history))
            compare_replays(*result)

    def test_broader_rename_profiles_share_reads_and_match_direct_calls(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            tip = repo.head()
            history = repo.rename_history(tip, 500)
            tracked = repo.tree_paths(tip)
            profiles = comparison_profiles("broader", ReplayProfile(False, True, True))
            with (
                patch.object(
                    Repository, "rename_history", return_value=history
                ) as reads,
                patch.object(Repository, "tree_paths", return_value=tracked) as trees,
                patch.object(
                    Repository,
                    "lifecycle_history",
                    side_effect=AssertionError("extra read"),
                ),
                patch(
                    "whatelse.rename_replay.project_prepared_history",
                    wraps=project_prepared_history,
                ) as projections,
            ):
                result, count = run_replays(
                    repo,
                    tip,
                    Policy(),
                    profiles,
                    trials=4,
                    lookback=None,
                    skip_trials=0,
                    details=True,
                )
            self.assertEqual((reads.call_count, trees.call_count), (1, 1))
            self.assertEqual(
                projections.call_count, sum(score.trials for score in result)
            )
            expected = [
                replay_with_renames(
                    history,
                    replace(Policy().settings(), broader=p.broader),
                    4,
                    tracked_at_tip=tracked,
                    details=True,
                )
                for p in profiles
            ]
            self.assertEqual(result, expected)
            self.assertEqual(count, len(history))
            compare_replays(*result)

    def test_rename_comparison_rejects_a_changed_raw_sample(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            profiles = comparison_profiles(
                "follow-renames", ReplayProfile(False, False, False)
            )
            result, _ = run_replays(
                repo,
                repo.head(),
                Policy(),
                profiles,
                trials=4,
                lookback=None,
                skip_trials=0,
                details=True,
            )
            compare_replays(*result)
            with (
                patch.object(
                    Repository,
                    "lifecycle_history",
                    return_value=[Commit("different", frozenset())],
                ),
                self.assertRaisesRegex(ReplayComparisonError, "raw commit samples"),
            ):
                run_replays(
                    repo,
                    repo.head(),
                    Policy(),
                    profiles,
                    trials=4,
                    lookback=None,
                    skip_trials=0,
                    details=True,
                )

    def test_focused_rename_comparison_preserves_raw_trials_and_history(self) -> None:
        with demo_repository() as root:
            env = demo_environment()
            env.update(
                GIT_AUTHOR_DATE="2025-02-01T12:00:00+00:00",
                GIT_COMMITTER_DATE="2025-02-01T12:00:00+00:00",
            )
            _git(root, env, "restore", "--source=HEAD", "--staged", "--worktree", ".")
            for old, new in (
                ("src/parser.py", "src/flags.py"),
                ("tests/test_parser.py", "tests/test_flags.py"),
            ):
                _git(root, env, "mv", old, new)
            _git(root, env, "commit", "-qm", "Move parser and tests")
            for name in ("src/flags.py", "tests/test_flags.py"):
                with (root / name).open("a") as stream:
                    stream.write("\n# Changed after move\n")
            _git(root, env, "commit", "-qam", "Edit moved paths")
            for name in ("notes-a.md", "notes-b.md"):
                (root / name).write_text("Outside focus\n")
            _git(root, env, "add", ".")
            _git(root, env, "commit", "-qm", "Add unrelated notes")
            repo = Repository.discover(root, env=env)
            tip = repo.head()
            policy = Policy()
            raw = repo.lifecycle_history(tip, policy.history)
            renamed = repo.rename_history(tip, policy.history)
            tracked = repo.tree_paths(tip)
            profiles = comparison_profiles(
                "follow-renames", ReplayProfile(False, False, False)
            )
            focus = ("src/**", "tests/**")
            result, count = run_replays(
                repo,
                tip,
                policy,
                profiles,
                trials=2,
                lookback=3,
                skip_trials=1,
                details=True,
                focus_patterns=focus,
            )
            unscoped = replay(
                raw,
                policy.settings(),
                100,
                details=True,
                lookback=3,
                tracked_at_tip=tracked,
            )
            assert unscoped.details is not None
            matching = [
                row
                for row in unscoped.details
                if any(path.startswith(("src/", "tests/")) for path in row.visible)
            ]
            self.assertGreater(len(unscoped.details), len(matching))
            self.assertEqual(result[0].details, tuple(matching[1:3]))
            self.assertEqual(result[0].trials, 2)
            self.assertEqual(
                result[1],
                replay_with_renames(
                    renamed,
                    policy.settings(),
                    2,
                    tracked_at_tip=tracked,
                    details=True,
                    lookback=3,
                    skip_trials=1,
                    focus_patterns=focus,
                ),
            )
            self.assertEqual(count, len(raw))
            compare_replays(*result)

            hidden_patterns = ("tests/**",)
            with (
                patch.object(
                    Repository, "lifecycle_history", wraps=repo.lifecycle_history
                ) as lifecycle_reads,
                patch.object(
                    Repository, "rename_history", wraps=repo.rename_history
                ) as rename_reads,
                patch.object(Repository, "tree_paths", wraps=repo.tree_paths) as trees,
            ):
                filtered, filtered_count = run_replays(
                    repo,
                    tip,
                    policy,
                    profiles,
                    trials=2,
                    lookback=3,
                    skip_trials=1,
                    details=True,
                    focus_patterns=focus,
                    hidden_path_patterns=hidden_patterns,
                )
            self.assertEqual(
                (lifecycle_reads.call_count, rename_reads.call_count, trees.call_count),
                (1, 1, 1),
            )
            hidden_matching = [
                row for row in matching if row.hidden.startswith("tests/")
            ]
            self.assertGreater(len(matching), len(hidden_matching))
            self.assertGreaterEqual(len(hidden_matching), 2)
            self.assertEqual(filtered[0].details, tuple(hidden_matching[1:3]))
            self.assertEqual(filtered[0].trials, len(hidden_matching[1:3]))
            self.assertEqual(
                filtered[1],
                replay_with_renames(
                    renamed,
                    policy.settings(),
                    2,
                    tracked_at_tip=tracked,
                    details=True,
                    lookback=3,
                    skip_trials=1,
                    focus_patterns=focus,
                    hidden_path_patterns=hidden_patterns,
                ),
            )
            self.assertEqual(filtered_count, len(raw))
            compare_replays(*filtered)

            for details in (False, True):
                diagnosed, diagnosed_count = run_replays(
                    repo,
                    tip,
                    policy,
                    profiles,
                    trials=2,
                    lookback=3,
                    skip_trials=1,
                    details=details,
                    focus_patterns=focus,
                    hidden_path_patterns=hidden_patterns,
                    diagnose=True,
                )
                self.assertEqual(diagnosed_count, filtered_count)
                for plain, result in zip(filtered, diagnosed, strict=True):
                    assert result.diagnostics is not None
                    self.assertEqual(sum(result.diagnostics.values()), result.trials)
                    self.assertEqual(result.diagnostics["recommended"], result.hits)
                    stripped_details = (
                        tuple(
                            replace(row, hidden_status=None, hidden_evidence=None)
                            for row in result.details
                        )
                        if result.details is not None
                        else None
                    )
                    self.assertEqual(
                        replace(result, diagnostics=None, details=stripped_details),
                        plain if details else replace(plain, details=None),
                    )
                if details:
                    compared = compare_replays(*diagnosed, details=True)
                    self.assertEqual(
                        compared.baseline_diagnostics, diagnosed[0].diagnostics
                    )
                    self.assertEqual(
                        compared.variant_diagnostics, diagnosed[1].diagnostics
                    )

    def test_empty_tip_has_no_history_or_tree_reads(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            with patch.object(
                Repository, "_git", side_effect=AssertionError("unexpected git read")
            ):
                result, count = run_replays(
                    repo,
                    None,
                    Policy(),
                    comparison_profiles(
                        "follow-renames", ReplayProfile(False, False, False)
                    ),
                    trials=4,
                    lookback=None,
                    skip_trials=0,
                    details=True,
                )
            self.assertEqual(count, 0)
            self.assertEqual([row.trials for row in result], [0, 0])
            compare_replays(*result)
