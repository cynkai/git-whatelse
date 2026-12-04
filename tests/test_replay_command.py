"""Replay criteria evaluate the actual shared sample after rendering its report."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace

from whatelse.demo import demo_environment, demo_repository
from whatelse.policy import Policy
from whatelse.replay_command import print_replay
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


def _render(repo: Repository, options: ReplayOptions) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = print_replay(repo, Policy(), None, options)
    return status, stdout.getvalue(), stderr.getvalue()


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


if __name__ == "__main__":
    unittest.main()
