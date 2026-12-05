"""Replay diagnoses distinguish qualifying tiers from failed evidence pairs."""

import unittest
from dataclasses import replace

from whatelse.analysis import ReplayEvidence, ReplayStatus, Suggestion
from whatelse.replay_markdown_details import diagnosis_cell


class ReplayMarkdownTierTests(unittest.TestCase):
    def test_qualified_pairs_show_their_stored_recommendation_tier(self) -> None:
        # Given a qualified hidden path with independently varied tiers and ranks.
        pair = Suggestion("hidden", "trigger", 3, 5, 3, 10, 0.6, 2.0, ())
        statuses: tuple[ReplayStatus, ...] = ("recommended", "outside_top")
        for status in statuses:
            for broader, expected in ((False, "Primary"), (True, "Broader")):
                with self.subTest(status=status, broader=broader):
                    evidence = ReplayEvidence(replace(pair, broader=broader), 4, ())

                    # When the pair is rendered in a replay diagnosis.
                    parts = diagnosis_cell(status, evidence, None).split("<br>")

                    # Then the winning tier is visible independently of its rank.
                    self.assertIn(f"Recommendation tier: {expected}", parts)

    def test_failed_pair_does_not_claim_a_qualifying_tier(self) -> None:
        # Given a closest pair that never passed the recommendation thresholds.
        pair = Suggestion("hidden", "trigger", 1, 5, 1, 10, 0.2, 2.0, ())
        evidence = ReplayEvidence(pair, None, ("min-support", "min-confidence"))

        # When its evidence is rendered.
        parts = diagnosis_cell("below_threshold", evidence, None).split("<br>")

        # Then the false broader flag does not imply primary qualification.
        self.assertFalse(any(part.startswith("Recommendation tier:") for part in parts))
