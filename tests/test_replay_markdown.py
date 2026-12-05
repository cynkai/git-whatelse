"""Replay Markdown metrics, sampling context, and safe repository labels."""

import unittest
from dataclasses import replace

from whatelse.analysis import REPLAY_STATUSES, Replay, ReplayTopPoint
from whatelse.policy import Policy
from whatelse.replay_markdown import (
    diagnostics_lines,
    render_replay_markdown,
    replay_context_lines,
    table,
    top_curve_lines,
)
from whatelse.replay_policies import REPLAY_STATUS_LABELS, ReplayOptions
from whatelse.review_markdown import MarkdownError, code


def replay_options() -> ReplayOptions:
    return ReplayOptions(
        revision=None,
        trials=30,
        lookback=None,
        skip_trials=0,
        focus_patterns=(),
        hidden_path_patterns=(),
        tracked_only=False,
        follow_renames=False,
        compare=None,
        compare_policies=(),
        details=False,
        diagnose=False,
        top_curve=(),
        as_json=False,
        as_markdown=True,
    )


class ReplayMarkdownTests(unittest.TestCase):
    def test_summary_keeps_both_predictors_and_configured_sample_context(self) -> None:
        score = Replay(5, 4, 2, frequency_hits=1, frequency_covered=5)
        options = replace(
            replay_options(), lookback=12, skip_trials=2, trials=8, revision="a" * 40
        )
        output = render_replay_markdown(
            score,
            Policy(top=7, min_confidence=0.123456789, min_lift=1.23456789),
            options,
            history_tip="a" * 40,
            history_commits=50,
            shallow=False,
            policy_source=None,
        )
        self.assertTrue(output.startswith("### Git Whatelse replay\n"))
        self.assertTrue(output.endswith("\n"))
        self.assertIn("5 of 8 requested trials · 50 historical commits", output)
        self.assertIn(
            "Training window 12 earlier first-parent commits per trial.", output
        )
        self.assertIn("Eligible-trial offset is 2.", output)
        self.assertIn("Recommendation limit 7", output)
        self.assertIn("minimum confidence 0.123456789", output)
        self.assertIn("minimum lift 1.23456789", output)
        self.assertIn("| Co-change | 2/5 (40%) | 4/5 (80%) |", output)
        self.assertIn("| Frequency | 1/5 (20%) | 5/5 (100%) |", output)
        self.assertIn(code("a" * 40), output)
        self.assertIn("\n\n- History tip ", output)
        self.assertNotIn("Requested revision", output)
        self.assertNotIn("Hidden-file outcomes", output)
        self.assertNotIn("Recovery by recommendation limit", output)

    def test_context_escapes_labels_and_links_the_validated_history_tip(self) -> None:
        label = "src/evil|[x](javascript:alert(1))<script>\nname"
        options = replace(
            replay_options(),
            revision=label,
            focus_patterns=(label,),
            hidden_path_patterns=(label,),
            repository_url="https://git.example.test:8443/owner/repo/",
            tracked_only=True,
            follow_renames=True,
        )
        output = render_replay_markdown(
            Replay(
                2,
                0,
                0,
                excluded_hidden=1,
                outside_inclusions_hidden=2,
                untracked_hidden=1,
            ),
            Policy(exclude_suggestions=(label,), include_suggestions=(label,)),
            options,
            history_tip="b" * 64,
            history_commits=10,
            shallow=True,
            policy_source=label,
        )
        self.assertIn(code(label), output)
        self.assertNotIn("<script>", output)
        self.assertNotIn("javascript:", output)
        self.assertIn(
            f"[{'b' * 12}](https://git.example.test:8443/owner/repo/commit/{'b' * 64})",
            output,
        )
        self.assertIn("Visible-path filters", output)
        self.assertIn("Hidden-path filters", output)
        self.assertIn("Shallow clone", output)
        self.assertIn("Hidden files matching exclusions 1/2 (50%).", output)
        self.assertIn("Hidden files outside suggestion inclusions 2/2 (100%).", output)
        self.assertIn("Hidden files absent from the first parent 1/2 (50%).", output)

    def test_optional_diagnostics_and_curve_preserve_zero_and_nonzero_metrics(
        self,
    ) -> None:
        counts = dict.fromkeys(REPLAY_STATUSES, 0)
        counts.update(recommended=2, below_threshold=3)
        point = ReplayTopPoint(4, 3, 5, 12, 2, 4, 10)
        score = Replay(5, 4, 2, diagnostics=counts, top_curve=(point,))
        output = render_replay_markdown(
            score,
            Policy(),
            replay_options(),
            history_tip=None,
            history_commits=10,
            shallow=False,
            policy_source=None,
        )
        self.assertIn("#### Hidden-file outcomes", output)
        self.assertIn("| Recovered in the shortlist | 2/5 (40%) |", output)
        self.assertIn("| Below ranking thresholds | 3/5 (60%) |", output)
        self.assertIn(
            "| 4 | 3/5 (60%) | 5/5 (100%) | 12 | 2/5 (40%) | 4/5 (80%) | 10 |", output
        )
        for label in REPLAY_STATUS_LABELS.values():
            self.assertIn(label, output)
        empty = render_replay_markdown(
            Replay(
                0,
                0,
                0,
                diagnostics=dict.fromkeys(REPLAY_STATUSES, 0),
                top_curve=(ReplayTopPoint(1, 0, 0, 0, 0, 0, 0),),
            ),
            Policy(),
            replace(replay_options(), skip_trials=1000),
            history_tip=None,
            history_commits=0,
            shallow=False,
            policy_source=None,
        )
        self.assertIn("0 of 30 requested trials", empty)
        self.assertIn("0/0 (n/a)", empty)
        self.assertIn("History tip unavailable.", empty)
        self.assertIn("Eligible-trial offset is 1000.", empty)
        self.assertNotIn("Skipped 1000", empty)

    def test_invalid_repository_url_or_tip_is_rejected(self) -> None:
        for url, tip in (
            ("javascript:alert(1)", None),
            ("https://github.com/owner/repo?x=1", "a" * 40),
            (None, "bad)[link]"),
        ):
            with self.subTest(url=url, tip=tip), self.assertRaises(MarkdownError):
                replay_context_lines(
                    replace(replay_options(), repository_url=url),
                    trials=0,
                    history_tip=tip,
                    history_commits=0,
                    shallow=False,
                    policy_source=None,
                )

    def test_shared_helpers_preserve_preescaped_cells_and_custom_headings(self) -> None:
        cell = code("unsafe|name\n<script>")
        self.assertEqual(
            table(("Name", "Value"), ((cell, str(value)) for value in (1, 2))),
            ["| Name | Value |", "| --- | --- |", f"| {cell} | 1 |", f"| {cell} | 2 |"],
        )
        self.assertEqual(
            diagnostics_lines(
                dict.fromkeys(REPLAY_STATUSES, 0), 0, heading="Baseline outcomes"
            )[:3],
            ["", "#### Baseline outcomes", ""],
        )
        self.assertEqual(
            top_curve_lines((), 0, heading="Candidate recovery")[:3],
            ["", "#### Candidate recovery", ""],
        )
