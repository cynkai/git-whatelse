"""Replay criteria evaluate the actual shared sample after rendering its report."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from unittest.mock import patch

from whatelse.demo import _git, demo_environment, demo_repository
from whatelse.policy import Policy
from whatelse.replay_command import print_replay
from whatelse.replay_comparison import ReplayComparisonError
from whatelse.replay_policies import ReplayOptions
from whatelse.repository import Repository


def _options() -> ReplayOptions:
    return ReplayOptions(
        revision=None,
        trials=30,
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


def _render(
    repo: Repository, options: ReplayOptions, policy: Policy | None = None
) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = print_replay(repo, policy or Policy(), None, options)
    report = stdout.getvalue()
    if options.as_json:
        parsed = json.loads(report)
        guarded = any(
            limit is not None
            for limit in (
                options.min_trials,
                options.min_net_hits,
                options.max_lost_hits,
            )
        )
        if guarded:
            criteria = parsed.pop("criteria")
            assert criteria["passed"] == (status == 0)
            assert criteria["failures"] == stderr.getvalue().splitlines()
            assert criteria["evaluated"] == (
                "could not be evaluated" not in stderr.getvalue()
            )
            assert criteria["min_trials"] == options.min_trials
            assert criteria["min_net_hits"] == options.min_net_hits
            assert criteria["max_lost_hits"] == options.max_lost_hits
        else:
            assert "criteria" not in parsed
        report = json.dumps(parsed, indent=2) + "\n"
    elif options.as_markdown:
        report = report.split("\n#### Acceptance criteria\n")[0].rstrip() + "\n"
    return status, report, stderr.getvalue()


class ReplayCriteriaTests(unittest.TestCase):
    def test_minimum_trials_uses_actual_count_and_preserves_every_report_format(
        self,
    ) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            for as_json, as_markdown in ((False, False), (True, False), (False, True)):
                with self.subTest(as_json=as_json, as_markdown=as_markdown):
                    options = replace(
                        _options(),
                        as_json=as_json,
                        as_markdown=as_markdown,
                        details=as_json or as_markdown,
                        diagnose=True,
                        top_curve=(1, 3),
                        group_trials=2 if as_json or as_markdown else None,
                    )
                    status, report, diagnostic = _render(repo, options)
                    self.assertEqual((status, diagnostic), (0, ""))
                    self.assertEqual(
                        _render(repo, replace(options, min_trials=4)), (0, report, "")
                    )
                    self.assertEqual(
                        _render(repo, replace(options, min_trials=5)),
                        (
                            1,
                            report,
                            "git whatelse: replay criteria could not be evaluated (selected 4 trials, below minimum 5).\n",
                        ),
                    )
                    if as_json:
                        parsed = json.loads(report)
                        self.assertEqual(
                            (parsed["trials"], parsed["requested_trials"]), (4, 30)
                        )
                        self.assertEqual(parsed["history_limit"], Policy().history)

    def test_minimum_trials_checks_the_selected_sample_after_offset(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            options = replace(
                _options(), skip_trials=3, as_json=True, min_net_hits=0, max_lost_hits=0
            )
            status, report, diagnostic = _render(repo, options)
            self.assertEqual((status, diagnostic), (0, ""))
            self.assertEqual(json.loads(report)["trials"], 1)
            self.assertEqual(
                _render(repo, replace(options, min_trials=1)), (0, report, "")
            )
            self.assertEqual(
                _render(repo, replace(options, min_trials=2)),
                (
                    1,
                    report,
                    "git whatelse: replay criteria could not be evaluated (selected 1 trial, below minimum 2).\n",
                ),
            )

    def test_zero_trials_retain_existing_diagnostic_with_or_without_other_limits(
        self,
    ) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            options = replace(
                _options(), hidden_path_patterns=("unmatched/**",), as_json=True
            )
            status, report, diagnostic = _render(repo, options)
            self.assertEqual((status, diagnostic), (0, ""))
            self.assertEqual(json.loads(report)["trials"], 0)
            for guarded in (
                replace(options, min_trials=1),
                replace(options, min_net_hits=0),
                replace(options, min_trials=1, max_lost_hits=0),
            ):
                with self.subTest(guarded=guarded):
                    self.assertEqual(
                        _render(repo, guarded),
                        (
                            1,
                            report,
                            "git whatelse: replay criteria could not be evaluated (no trials selected).\n",
                        ),
                    )

    def test_sample_minimum_is_shared_and_precedes_candidate_limits(self) -> None:
        with demo_repository() as root:
            paths = (root / "same.json", root / "gain.json")
            for path, contents in zip(
                paths, ("{}", '{"min-support":1,"broader":true}'), strict=True
            ):
                path.write_text(contents, encoding="utf-8")
            repo = Repository.discover(root, env=demo_environment())
            for candidates in ((paths[0],), paths):
                with self.subTest(candidates=candidates):
                    options = replace(
                        _options(),
                        compare=None,
                        compare_policies=candidates,
                        as_json=True,
                        skip_trials=3,
                        min_net_hits=99,
                    )
                    status, report, diagnostic = _render(repo, options)
                    self.assertEqual(status, 1)
                    self.assertEqual(len(diagnostic.splitlines()), len(candidates))
                    self.assertEqual(
                        _render(repo, replace(options, min_trials=1)),
                        (status, report, diagnostic),
                    )
                    self.assertEqual(
                        _render(repo, replace(options, min_trials=2)),
                        (
                            1,
                            report,
                            "git whatelse: replay criteria could not be evaluated (selected 1 trial, below minimum 2).\n",
                        ),
                    )


class ReplaySampleReportingTests(unittest.TestCase):
    def test_active_default_broader_ranking_is_visible_in_single_and_axis_reports(
        self,
    ) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            policy = Policy(broader=True)
            for axis in (None, "broader"):
                options = replace(_options(), trials=1, compare=axis)
                with self.subTest(axis=axis):
                    status, report, diagnostic = _render(repo, options, policy)
                    self.assertEqual((status, diagnostic), (0, ""))
                    self.assertIn(
                        "Broader suggestions are ranked by similar earlier commits.",
                        report,
                    )

                    status, report, diagnostic = _render(
                        repo, replace(options, as_markdown=True), policy
                    )
                    self.assertEqual((status, diagnostic), (0, ""))
                    self.assertIn("ranked by similar earlier commits", report)

                    status, report, diagnostic = _render(
                        repo, replace(options, as_json=True), policy
                    )
                    self.assertEqual((status, diagnostic), (0, ""))
                    payload = json.loads(report)
                    self.assertEqual(payload["broader_ranking"], "similar-commits")
                    settings = (
                        ("settings",)
                        if axis is None
                        else ("baseline_settings", "variant_settings")
                    )
                    for name in settings:
                        self.assertEqual(
                            payload[name]["broader_ranking"], "similar-commits"
                        )

            options = replace(_options(), trials=1, compare="tracked-only")
            status, report, diagnostic = _render(repo, replace(options, as_json=True))
            self.assertEqual((status, diagnostic), (0, ""))
            payload = json.loads(report)
            self.assertNotIn("broader_ranking", payload)
            self.assertNotIn("broader_ranking", payload["baseline_settings"])
            self.assertNotIn("broader_ranking", payload["variant_settings"])

    def test_policy_replay_reports_the_ranking_for_each_broader_lane(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            similar = root / "similar.json"
            similar.write_text('{"broader": true}', encoding="utf-8")
            pair = root / "pair.json"
            pair.write_text(
                '{"broader": true, "broader-ranking": "pair-confidence"}',
                encoding="utf-8",
            )
            similar_top_two = root / "similar-top-two.json"
            similar_top_two.write_text('{"broader": true, "top": 2}', encoding="utf-8")
            inactive = root / "inactive.json"
            inactive.write_text("{}", encoding="utf-8")
            options = replace(
                _options(), compare=None, compare_policies=(similar, pair), trials=1
            )
            status, report, diagnostic = _render(repo, options)
            self.assertEqual((status, diagnostic), (0, ""))
            self.assertIn(
                f"{str(similar)!a} broader suggestions are ranked by similar earlier commits.",
                report,
            )
            self.assertIn(
                f"{str(pair)!a} broader suggestions are ranked by pair confidence.",
                report,
            )
            self.assertNotIn("Baseline broader suggestions", report)

            status, report, diagnostic = _render(
                repo, replace(options, compare_policies=(similar,), as_json=True)
            )
            self.assertEqual((status, diagnostic), (0, ""))
            payload = json.loads(report)
            self.assertNotIn("broader_ranking", payload["baseline_settings"])
            self.assertEqual(
                payload["variant_settings"]["broader_ranking"], "similar-commits"
            )

            status, report, diagnostic = _render(
                repo,
                replace(
                    options,
                    compare_policies=(similar, inactive, pair, similar_top_two),
                    as_json=True,
                ),
            )
            self.assertEqual((status, diagnostic), (0, ""))
            batch = json.loads(report)
            self.assertEqual(batch["baseline_settings"], payload["baseline_settings"])
            self.assertEqual(
                [
                    item["variant_settings"].get("broader_ranking")
                    for item in batch["candidates"]
                ],
                ["similar-commits", None, "pair-confidence", "similar-commits"],
            )

    def test_text_reports_resolved_history_once_for_each_replay_shape(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            tip = repo.resolve_revision("HEAD^")
            proposals = (root / "same.json", root / "strict.json")
            proposals[0].write_text("{}", encoding="utf-8")
            proposals[1].write_text('{"min-support":10}', encoding="utf-8")
            defaults = replace(_options(), revision="HEAD^", trials=2)
            for options in (
                replace(defaults, compare=None),
                defaults,
                replace(defaults, compare=None, compare_policies=proposals),
            ):
                with self.subTest(options=options):
                    status, report, diagnostic = _render(
                        repo, options, Policy(history=4)
                    )
                    self.assertEqual((status, diagnostic), (0, ""))
                    history = f"History tip {tip} (4 historical commits)."
                    self.assertEqual(report.splitlines().count(history), 1)

    def test_unborn_text_reports_unavailable_history(self) -> None:
        with demo_repository() as root:
            env = demo_environment()
            _git(root, env, "symbolic-ref", "HEAD", "refs/heads/unborn")
            repo = Repository.discover(root, env=env)
            status, report, diagnostic = _render(
                repo, replace(_options(), compare=None)
            )
        self.assertEqual((status, diagnostic), (0, ""))
        history = "History tip unavailable (0 historical commits)."
        self.assertEqual(report.splitlines().count(history), 1)

    def test_invalid_pair_does_not_print_a_history_header(self) -> None:
        stdout = io.StringIO()
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            with (
                redirect_stdout(stdout),
                patch(
                    "whatelse.replay_command.compare_replays",
                    side_effect=ReplayComparisonError("The trial samples differ."),
                ),
                self.assertRaises(ReplayComparisonError),
            ):
                print_replay(repo, Policy(), None, _options())
        self.assertEqual(stdout.getvalue(), "")

    def test_json_records_effective_ranking_settings_for_single_and_axis_replay(
        self,
    ) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            policy = Policy(
                top=2,
                min_support=2,
                min_confidence=0.4,
                min_lift=1.1,
                max_files=8,
                broader=True,
                include_suggestions=("src/**",),
                exclude_suggestions=("src/generated/**",),
                broader_ranking="pair-confidence",
            )
            expected = {
                "top": 2,
                "min_support": 2,
                "min_confidence": 0.4,
                "min_lift": 1.1,
                "max_files": 8,
                "broader": True,
                "include_suggestions": ["src/**"],
                "exclude_suggestions": ["src/generated/**"],
                "broader_ranking": "pair-confidence",
            }
            for axis in (
                None,
                "broader",
                "tracked-only",
                "follow-renames",
                "focus-triggers",
            ):
                with self.subTest(axis=axis):
                    options = replace(
                        _options(), compare=axis, as_json=True, focus_patterns=("**",)
                    )
                    status, report, diagnostic = _render(repo, options, policy)
                    self.assertEqual((status, diagnostic), (0, ""))
                    payload = json.loads(report)
                    if axis is None:
                        self.assertEqual(payload["settings"], expected)
                    else:
                        baseline = {**expected, "broader": axis != "broader"}
                        self.assertEqual(payload["baseline_settings"], baseline)
                        self.assertEqual(payload["variant_settings"], expected)

    def test_single_replay_reports_short_sample_without_extra_flags(self) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            options = replace(_options(), compare=None)
            status, report, diagnostic = _render(repo, options)
            self.assertEqual((status, diagnostic), (0, ""))
            self.assertIn(
                "Ran 4 of 30 requested trials from 10 history commits.", report
            )

    def test_single_json_reports_sample_context_and_variable_training_windows(
        self,
    ) -> None:
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            options = replace(_options(), compare=None, trials=2, as_json=True)
            for details in (False, True):
                with self.subTest(details=details):
                    status, report, diagnostic = _render(
                        repo, replace(options, details=details)
                    )
                    self.assertEqual((status, diagnostic), (0, ""))
                    payload = json.loads(report)
                    context = {
                        "trials": 2,
                        "requested_trials": 2,
                        "history_limit": Policy().history,
                        "history_commits": 10,
                        "lookback": None,
                        "skip_trials": 0,
                    }
                    self.assertEqual(
                        {field: payload[field] for field in context}, context
                    )
                    if details:
                        windows = [
                            (row["training_commits"], row["eligible_training_commits"])
                            for row in payload["details"]
                        ]
                        self.assertEqual(windows, [(7, 7), (5, 5)])
                    else:
                        self.assertNotIn("details", payload)


if __name__ == "__main__":
    unittest.main()
