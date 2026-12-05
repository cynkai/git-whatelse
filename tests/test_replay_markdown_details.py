"""Opt-in replay rows keep their order and safely display stored diagnostics."""

import math
import unittest
from dataclasses import asdict, replace

from whatelse.analysis import Replay, ReplayEvidence, ReplayTrial, Suggestion
from whatelse.policy import Policy
from whatelse.replay_markdown import render_replay_markdown
from whatelse.replay_markdown_details import details_table, diagnosis_cell, paths_cell
from whatelse.replay_policies import ReplayOptions, include_similarity_threshold
from whatelse.review_markdown import MarkdownError, code


def options() -> ReplayOptions:
    return ReplayOptions(
        revision=None,
        trials=2,
        lookback=None,
        skip_trials=0,
        focus_patterns=(),
        hidden_path_patterns=(),
        tracked_only=False,
        follow_renames=False,
        compare=None,
        compare_policies=(),
        details=True,
        diagnose=True,
        top_curve=(),
        as_json=False,
        as_markdown=True,
    )


def evidence() -> ReplayEvidence:
    return ReplayEvidence(
        Suggestion(
            "hidden",
            "src/trigger|[x]<script>\nnext",
            2,
            5,
            2,
            10,
            0.4,
            2.0,
            ("a" * 40, "b" * 64),
            True,
        ),
        4,
        ("min-support", "min-confidence"),
    )


def render(score: Replay, selected: ReplayOptions) -> str:
    return render_replay_markdown(
        score,
        Policy(),
        selected,
        history_tip="c" * 40,
        history_commits=12,
        shallow=False,
        policy_source=None,
    )


class ReplayMarkdownDetailsTests(unittest.TestCase):
    def test_failed_broader_gates_survive_json_and_markdown_rendering(self) -> None:
        # Given a hidden file whose closest pair fails the broader cutoff.
        failed = replace(
            evidence(), rank=None, failed_broader_thresholds=("min-confidence",)
        )
        payload = asdict(failed)

        # When its stored evidence is rendered for both report formats.
        include_similarity_threshold(payload)
        markdown = diagnosis_cell("below_threshold", failed, None)

        # Then the failed gate survives independently of the primary gates.
        self.assertEqual(payload["failed_broader_thresholds"], ("min-confidence",))
        self.assertIn("Failed broader thresholds " + code("min-confidence"), markdown)

    def test_absent_broader_failures_keep_existing_json_shape(self) -> None:
        # Given a trial without failed broader criteria.
        payload = asdict(evidence())

        # When serialized for the public replay report.
        include_similarity_threshold(payload)

        # Then optional diagnostics do not add an empty field.
        self.assertNotIn("failed_broader_thresholds", payload)

    def test_similarity_display_distinguishes_both_sides_of_the_threshold(self) -> None:
        threshold = 0.075
        for score in (
            math.nextafter(threshold, 0),
            threshold,
            math.nextafter(threshold, 1),
        ):
            with self.subTest(score=score):
                output = diagnosis_cell(
                    "below_threshold" if score < threshold else "recommended",
                    replace(evidence(), similarity=score),
                    None,
                )
                shown = output.split("Similar-commit score ", 1)[1].split(" ", 1)[0]
                self.assertEqual(float(shown), score)

    def test_pair_scores_preserve_the_precision_used_by_thresholds(self) -> None:
        stored = evidence()
        for toward in (0.0, math.inf):
            confidence = math.nextafter(0.6, toward)
            lift = math.nextafter(1.2, toward)
            with self.subTest(confidence=confidence, lift=lift):
                result = replace(
                    stored,
                    suggestion=replace(
                        stored.suggestion, confidence=confidence, lift=lift
                    ),
                )
                markdown = diagnosis_cell("below_threshold", result, None)
                self.assertIn(
                    f"<br>Confidence {confidence} · lift {lift}× baseline<br>",
                    markdown,
                )

    def test_trial_rows_preserve_order_paths_training_and_safe_links(self) -> None:
        hidden = "bad|[link](javascript:x)<details>\nnext"
        first = ReplayTrial(
            "1" * 40,
            hidden,
            ("src/z", "src/a"),
            ("z|path", "a"),
            ("a", "z|path"),
            True,
            training_commits=12,
            eligible_training_commits=9,
            hidden_status="outside_top",
            hidden_evidence=evidence(),
        )
        second = ReplayTrial(
            "2" * 64,
            "other",
            (),
            (),
            (),
            False,
            training_commits=4,
            eligible_training_commits=0,
            hidden_status="unseen_in_history",
        )
        output = render(
            Replay(2, 1, 0, details=(first, second)),
            replace(options(), repository_url="https://github.com/example/project/"),
        )
        section = output.split("<summary>Trial details (2)</summary>", 1)[1]
        self.assertIn("\n\n<details>\n<summary>", output)
        self.assertIn(
            "| Commit | Hidden path | Visible paths | Co-change suggestions | Frequency suggestions | Training commits | Diagnosis |",
            section,
        )
        rows = [line for line in section.splitlines() if line.startswith("| ")][2:]
        self.assertEqual(len(rows), 2)
        cells = [cell.strip() for cell in rows[0].split("|")[1:-1]]
        self.assertEqual(
            cells[:6],
            [
                f"[{'1' * 12}](https://github.com/example/project/commit/{'1' * 40})",
                code(hidden),
                f"{code('src/z')}<br>{code('src/a')}",
                f"{code('z|path')}<br>{code('a')}",
                f"{code('a')}<br>{code('z|path')}",
                "12 raw<br>9 eligible",
            ],
        )
        self.assertIn("Rank 4", cells[6])
        self.assertIn(code(evidence().suggestion.trigger), cells[6])
        self.assertIn(f"/commit/{'b' * 64}", cells[6])
        self.assertIn(f"[{'2' * 12}]", rows[1])
        self.assertIn("| — | — | — | 4 raw<br>0 eligible |", rows[1])
        self.assertNotIn("javascript:", section)
        self.assertNotIn("<script>", section)
        self.assertEqual(output.count("<details>"), 1)
        self.assertTrue(output.endswith("\n</details>\n"))

    def test_details_and_diagnosis_are_independently_opt_in(self) -> None:
        row = ReplayTrial(
            "a" * 40,
            "hidden",
            ("src",),
            (),
            (),
            True,
            hidden_status="below_threshold",
            hidden_evidence=replace(evidence(), rank=None),
        )
        score = Replay(1, 0, 0, details=(row,))
        hidden = render(score, replace(options(), details=False))
        absent = render(replace(score, details=None), options())
        self.assertEqual(hidden, absent)
        self.assertNotIn("<details>", hidden)
        plain = render(score, replace(options(), diagnose=False))
        self.assertIn("<summary>Trial details (1)</summary>", plain)
        self.assertNotIn("| Diagnosis |", plain)
        self.assertNotIn("Failed primary thresholds", plain)
        self.assertIn(code("a" * 40), plain)
        diagnosed = render(score, options())
        self.assertIn("Failed primary thresholds", diagnosed)
        self.assertNotIn("Rank None", diagnosed)

    def test_zero_rows_use_explicit_empty_message_without_a_table(self) -> None:
        output = render(Replay(0, 0, 0, details=()), options())
        self.assertIn(
            "<summary>Trial details (0)</summary>\n\nNo trials to show.\n\n</details>",
            output,
        )
        self.assertNotIn("| Commit |", output)
        self.assertEqual(
            details_table(0, ("Unused",), ()),
            [
                "",
                "<details>",
                "<summary>Trial details (0)</summary>",
                "",
                "No trials to show.",
                "",
                "</details>",
            ],
        )

    def test_diagnosis_helpers_preserve_rank_failed_gates_and_evidence(self) -> None:
        qualified = diagnosis_cell("outside_top", evidence(), None)
        self.assertTrue(
            qualified.startswith("Qualified and ranked below the shortlist<br>Rank 4")
        )
        self.assertIn("(2/5 commits)", qualified)
        self.assertIn(
            "Failed primary thresholds "
            + code("min-support")
            + ", "
            + code("min-confidence"),
            qualified,
        )
        self.assertIn("Evidence " + code("a" * 40) + " " + code("b" * 64), qualified)
        failed = diagnosis_cell("below_threshold", replace(evidence(), rank=None), None)
        self.assertNotIn("Rank ", failed)
        self.assertEqual(diagnosis_cell("excluded", None, None), "Matched an exclusion")
        self.assertEqual(diagnosis_cell(None, None, None), "—")
        self.assertEqual(paths_cell(()), "—")
        self.assertEqual(
            paths_cell(("x|y", "z\nline")), code("x|y") + "<br>" + code("z\nline")
        )

    def test_invalid_detail_commit_and_evidence_ids_are_rejected(self) -> None:
        bad = replace(
            evidence(),
            suggestion=replace(evidence().suggestion, evidence=("bad)[link]",)),
        )
        with self.assertRaises(MarkdownError):
            diagnosis_cell("recommended", bad, "https://github.com/example/project")
        row = ReplayTrial("bad)[link]", "hidden", (), (), (), False)
        with self.assertRaises(MarkdownError):
            render(Replay(1, 0, 0, details=(row,)), options())
