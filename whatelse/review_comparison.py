"""Compare current review policies using one collected repository snapshot."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .policy import Policy
from .review import Review, ReviewSnapshot


@dataclass(frozen=True, slots=True)
class RankChange:
    path: str
    before: int
    after: int


@dataclass(frozen=True, slots=True)
class TriggerChange:
    path: str
    before: str
    after: str


@dataclass(frozen=True, slots=True)
class CandidateReview:
    comparison_policy: Path
    policy: Policy
    review: Review
    added: tuple[str, ...]
    removed: tuple[str, ...]
    rank_changes: tuple[RankChange, ...]
    trigger_changes: tuple[TriggerChange, ...] = ()


@dataclass(frozen=True, slots=True)
class ReviewComparison:
    baseline_policy: Policy
    baseline: Review
    candidates: tuple[CandidateReview, ...]


def compare_review_policies(
    snapshot: ReviewSnapshot,
    baseline: Policy,
    candidates: Sequence[tuple[Path, Policy]],
    *,
    focus_patterns: tuple[str, ...] = (),
) -> ReviewComparison:
    """Rank policy overlays and describe their changes from the shared baseline."""
    original = snapshot.review(baseline.settings(), focus_patterns=focus_patterns)
    original_triggers = {item.path: item.trigger for item in original.suggestions}
    before = {path: position for position, path in enumerate(original_triggers, 1)}
    results: list[CandidateReview] = []
    for comparison_policy, policy in candidates:
        review = snapshot.review(policy.settings(), focus_patterns=focus_patterns)
        after = {
            item.path: position for position, item in enumerate(review.suggestions, 1)
        }
        results.append(
            CandidateReview(
                comparison_policy=comparison_policy,
                policy=policy,
                review=review,
                added=tuple(path for path in after if path not in before),
                removed=tuple(path for path in before if path not in after),
                rank_changes=tuple(
                    RankChange(path, before[path], position)
                    for path, position in after.items()
                    if path in before and before[path] != position
                ),
                trigger_changes=tuple(
                    TriggerChange(item.path, original_triggers[item.path], item.trigger)
                    for item in review.suggestions
                    if item.path in original_triggers
                    and original_triggers[item.path] != item.trigger
                ),
            )
        )
    return ReviewComparison(baseline, original, tuple(results))
