"""Compare predictions from two runs over the same replay trials."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Literal

from .analysis import (
    REPLAY_STATUSES,
    Replay,
    ReplayEvidence,
    ReplayStatus,
    ReplayTopPoint,
    ReplayTrial,
)

ReplayOutcome = Literal["gained", "lost", "both_hit", "neither"]


class ReplayComparisonError(ValueError):
    """The supplied results cannot be compared as paired trials."""


@dataclass(frozen=True, slots=True)
class ReplayMetrics:
    hits: int
    covered: int
    suggestions: int
    frequency_hits: int
    frequency_covered: int
    frequency_suggestions: int


@dataclass(frozen=True, slots=True)
class PairedTrial:
    oid: str
    hidden: str
    visible: tuple[str, ...]
    outcome: ReplayOutcome
    baseline_suggestions: tuple[str, ...]
    variant_suggestions: tuple[str, ...]
    baseline_frequency: tuple[str, ...]
    variant_frequency: tuple[str, ...]
    training_commits: int
    baseline_eligible_training_commits: int
    variant_eligible_training_commits: int
    baseline_hidden_status: ReplayStatus | None = None
    variant_hidden_status: ReplayStatus | None = None
    baseline_hidden_evidence: ReplayEvidence | None = None
    variant_hidden_evidence: ReplayEvidence | None = None


@dataclass(frozen=True, slots=True)
class ReplayComparison:
    trials: int
    baseline: ReplayMetrics
    variant: ReplayMetrics
    gained: int
    lost: int
    both_hit: int
    neither: int
    details: tuple[PairedTrial, ...] | None = None
    baseline_diagnostics: dict[ReplayStatus, int] | None = None
    variant_diagnostics: dict[ReplayStatus, int] | None = None
    baseline_top_curve: tuple[ReplayTopPoint, ...] = ()
    variant_top_curve: tuple[ReplayTopPoint, ...] = ()


def _metrics(replay: Replay, rows: tuple[ReplayTrial, ...], name: str) -> ReplayMetrics:
    metrics = ReplayMetrics(
        hits=sum(row.hidden in row.suggestions for row in rows),
        covered=sum(bool(row.suggestions) for row in rows),
        suggestions=sum(len(row.suggestions) for row in rows),
        frequency_hits=sum(row.hidden in row.frequency for row in rows),
        frequency_covered=sum(bool(row.frequency) for row in rows),
        frequency_suggestions=sum(len(row.frequency) for row in rows),
    )
    reported = (
        replay.trials,
        replay.hits,
        replay.covered,
        replay.frequency_hits,
        replay.frequency_covered,
        replay.excluded_hidden,
        replay.untracked_hidden,
        replay.outside_inclusions_hidden,
    )
    observed = (
        len(rows),
        metrics.hits,
        metrics.covered,
        metrics.frequency_hits,
        metrics.frequency_covered,
        sum(row.hidden_excluded for row in rows),
        sum(row.hidden_tracked is False for row in rows),
        sum(row.hidden_outside_inclusions for row in rows),
    )
    if reported != observed:
        raise ReplayComparisonError(
            f"The {name} replay totals do not match its trial details."
        )
    _validate_diagnostics(replay, rows, name)
    return metrics


def _validate_diagnostics(
    replay: Replay, rows: tuple[ReplayTrial, ...], name: str
) -> None:
    if replay.diagnostics is None:
        if any(row.hidden_status is not None for row in rows):
            raise ReplayComparisonError(
                f"The {name} replay has trial statuses without diagnostics."
            )
        return
    expected = dict.fromkeys(REPLAY_STATUSES, 0)
    for row in rows:
        status = row.hidden_status
        if (
            status is None
            or status not in expected
            or (status == "recommended") != (row.hidden in row.suggestions)
        ):
            raise ReplayComparisonError(
                f"The {name} replay statuses do not match its trial predictions."
            )
        expected[status] += 1
    if replay.diagnostics != expected:
        raise ReplayComparisonError(
            f"The {name} replay diagnostics do not match its trial details."
        )


def _sample(row: ReplayTrial) -> tuple[str, str, tuple[str, ...], int]:
    return row.oid, row.hidden, row.visible, row.training_commits


def _outcome(baseline: ReplayTrial, variant: ReplayTrial) -> ReplayOutcome:
    baseline_hit = baseline.hidden in baseline.suggestions
    variant_hit = variant.hidden in variant.suggestions
    if baseline_hit:
        return "both_hit" if variant_hit else "lost"
    return "gained" if variant_hit else "neither"


def compare_replays(
    baseline: Replay, variant: Replay, *, details: bool = False
) -> ReplayComparison:
    """Pair equal trial samples and count changes in hidden-path recovery."""
    left = baseline.details
    right = variant.details
    if left is None or right is None:
        raise ReplayComparisonError(
            "Paired comparison requires both replays' trial details."
        )
    if len(left) != len(right):
        raise ReplayComparisonError("Replays have different numbers of trial details.")

    baseline_metrics = _metrics(baseline, left, "baseline")
    variant_metrics = _metrics(variant, right, "variant")
    outcomes: Counter[ReplayOutcome] = Counter()
    paired: list[PairedTrial] = []
    for position, (before, after) in enumerate(zip(left, right, strict=True), 1):
        if _sample(before) != _sample(after):
            raise ReplayComparisonError(
                f"Replay trial {position} differs in commit, hidden path, visible paths, or training depth."
            )
        outcome = _outcome(before, after)
        outcomes[outcome] += 1
        if details:
            paired.append(
                PairedTrial(
                    oid=before.oid,
                    hidden=before.hidden,
                    visible=before.visible,
                    outcome=outcome,
                    baseline_suggestions=before.suggestions,
                    variant_suggestions=after.suggestions,
                    baseline_frequency=before.frequency,
                    variant_frequency=after.frequency,
                    training_commits=before.training_commits,
                    baseline_eligible_training_commits=before.eligible_training_commits,
                    variant_eligible_training_commits=after.eligible_training_commits,
                    baseline_hidden_status=before.hidden_status,
                    variant_hidden_status=after.hidden_status,
                    baseline_hidden_evidence=before.hidden_evidence,
                    variant_hidden_evidence=after.hidden_evidence,
                )
            )
    return ReplayComparison(
        trials=len(left),
        baseline=baseline_metrics,
        variant=variant_metrics,
        gained=outcomes["gained"],
        lost=outcomes["lost"],
        both_hit=outcomes["both_hit"],
        neither=outcomes["neither"],
        details=tuple(paired) if details else None,
        baseline_diagnostics=baseline.diagnostics,
        variant_diagnostics=variant.diagnostics,
        baseline_top_curve=baseline.top_curve,
        variant_top_curve=variant.top_curve,
    )
