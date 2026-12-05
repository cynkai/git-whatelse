"""Render opt-in replay trial rows with escaped paths and stored evidence."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from .analysis import BROADER_MIN_SIMILARITY, ReplayEvidence, ReplayStatus, ReplayTrial
from .replay_policies import REPLAY_STATUS_LABELS
from .review_markdown import code, commit_reference, table


def details_table(
    trials: int,
    headers: Sequence[str],
    rows: Iterable[Sequence[str]],
    *,
    summary: str | None = None,
    empty_message: str = "No trials to show.",
) -> list[str]:
    """Wrap escaped rows and trusted labels in a collapsed Markdown details block."""
    heading = summary if summary is not None else f"Trial details ({trials})"
    return [
        "",
        "<details>",
        f"<summary>{heading}</summary>",
        "",
        *(table(headers, rows) if trials else [empty_message]),
        "",
        "</details>",
    ]


def paths_cell(paths: Sequence[str]) -> str:
    """Preserve ranked path order without allowing table or HTML injection."""
    return "<br>".join(code(path) for path in paths) or "—"


def diagnosis_cell(
    status: ReplayStatus | None, evidence: ReplayEvidence | None, url: str | None
) -> str:
    """Show a stored outcome and pair evidence using a normalized repository URL."""
    parts = [] if status is None else [REPLAY_STATUS_LABELS[status]]
    if evidence is not None:
        if evidence.rank is not None:
            parts.append(f"Rank {evidence.rank}")
            tier = "Broader" if evidence.suggestion.broader else "Primary"
            parts.append(f"Recommendation tier: {tier}")
        if evidence.similarity is not None:
            parts.append(
                f"Similar-commit score {evidence.similarity} "
                f"(broader minimum {BROADER_MIN_SIMILARITY})"
            )
        if evidence.failed_primary_thresholds:
            labels = ", ".join(
                code(name) for name in evidence.failed_primary_thresholds
            )
            parts.append(f"Failed primary thresholds {labels}")
        if evidence.failed_broader_thresholds:
            labels = ", ".join(
                code(name) for name in evidence.failed_broader_thresholds
            )
            parts.append(f"Failed broader thresholds {labels}")
        pair = evidence.suggestion
        parts.append(
            f"Trigger {code(pair.trigger)} ({pair.together}/{pair.trigger_commits} commits)"
        )
        parts.append(f"Confidence {pair.confidence} · lift {pair.lift}× baseline")
        references = " ".join(commit_reference(oid, url) for oid in pair.evidence)
        if references:
            parts.append(f"Evidence {references}")
    return "<br>".join(parts) or "—"


def replay_details_lines(
    trials: Sequence[ReplayTrial], *, diagnose: bool, url: str | None
) -> list[str]:
    """Format existing trial rows without changing their order or predictions."""
    headers = [
        "Commit",
        "Hidden path",
        "Visible paths",
        "Co-change suggestions",
        "Frequency suggestions",
        "Training commits",
    ]
    if diagnose:
        headers.append("Diagnosis")
    rows = []
    for trial in trials:
        row = [
            commit_reference(trial.oid, url),
            code(trial.hidden),
            paths_cell(trial.visible),
            paths_cell(trial.suggestions),
            paths_cell(trial.frequency),
            f"{trial.training_commits} raw<br>{trial.eligible_training_commits} eligible",
        ]
        if diagnose:
            row.append(diagnosis_cell(trial.hidden_status, trial.hidden_evidence, url))
        rows.append(row)
    return details_table(len(trials), headers, rows)
