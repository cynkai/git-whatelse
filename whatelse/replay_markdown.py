"""Render replay metrics and sampling context as a shareable Markdown report."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from . import __version__
from .analysis import (
    BROADER_RANKING_LABELS,
    Replay,
    ReplayStatus,
    ReplayTopPoint,
)
from .policy import Policy
from .replay_markdown_details import replay_details_lines
from .replay_policies import (
    REPLAY_STATUS_LABELS,
    ReplayCriteria,
    ReplayOptions,
    evaluate_criteria,
    fraction,
)
from .review_markdown import code, commit_reference, normalize_repository_url, table


def replay_context_lines(
    options: ReplayOptions,
    *,
    trials: int,
    history_tip: str | None,
    history_commits: int,
    shallow: bool,
    policy_source: str | None,
) -> list[str]:
    """Describe the shared replay sample, validating optional commit links."""
    url = (
        None
        if options.repository_url is None
        else normalize_repository_url(options.repository_url)
    )
    lines = [
        f"{trials} of {options.trials} requested trials · {history_commits} historical commits",
        "",
        "- History tip unavailable."
        if history_tip is None
        else f"- History tip {commit_reference(history_tip, url)}.",
        f"- git-whatelse {__version__}.",
    ]
    if options.revision is not None and options.revision != history_tip:
        lines.append(f"- Requested revision {code(options.revision)}.")
    lines.append(
        "- Training uses all loaded earlier first-parent commits."
        if options.lookback is None
        else f"- Training window {options.lookback} earlier first-parent commits per trial."
    )
    if options.skip_trials:
        lines.append(f"- Eligible-trial offset is {options.skip_trials}.")
    for label, patterns in (
        ("Visible-path filters", options.focus_patterns),
        ("Hidden-path filters", options.hidden_path_patterns),
    ):
        if patterns:
            lines.append(
                f"- {label} {', '.join(code(pattern) for pattern in patterns)}."
            )
    if options.focus_triggers:
        lines.append(
            "- Co-change scoring uses only matching visible paths as triggers."
        )
    if policy_source is not None:
        lines.append(f"- Settings from {code(policy_source)}.")
    if shallow:
        lines.append(
            "- Shallow clone. Available history limits the replay sample and training."
        )
    return lines


def diagnostics_lines(
    counts: Mapping[ReplayStatus, int],
    trials: int,
    *,
    heading: str = "Hidden-file outcomes",
) -> list[str]:
    """Show all outcome counts with the shared trial denominator."""
    return [
        "",
        f"#### {heading}",
        "",
        *table(
            ("Outcome", "Trials"),
            (
                (label, fraction(counts.get(status, 0), trials))
                for status, label in REPLAY_STATUS_LABELS.items()
            ),
        ),
    ]


def criteria_lines(criteria: ReplayCriteria | None) -> list[str]:
    """Render an acceptance verdict and its configured limits when supplied."""
    if criteria is None:
        return []
    verdict = "Passed" if criteria.passed else "Failed"
    if not criteria.evaluated:
        verdict = "Not evaluated (insufficient sample)"
    lines = ["", "#### Acceptance criteria", "", verdict, ""]
    for label, limit in (
        ("Minimum trials", criteria.min_trials),
        ("Minimum net hits", criteria.min_net_hits),
        ("Maximum lost hits", criteria.max_lost_hits),
    ):
        if limit is not None:
            lines.append(f"- {label} {limit}")
    for failure in criteria.failures:
        lines.extend(["", code(failure)])
    return lines


def top_curve_lines(
    points: Sequence[ReplayTopPoint],
    trials: int,
    *,
    heading: str = "Recovery by recommendation limit",
) -> list[str]:
    """Show both predictors' recovery, coverage and displayed suggestion counts."""
    return [
        "",
        f"#### {heading}",
        "",
        *table(
            (
                "K",
                "Co-change hits",
                "Co-change coverage",
                "Co-change suggestions",
                "Frequency hits",
                "Frequency coverage",
                "Frequency suggestions",
            ),
            (
                (
                    str(point.top),
                    fraction(point.hits, trials),
                    fraction(point.covered, trials),
                    str(point.suggestions),
                    fraction(point.frequency_hits, trials),
                    fraction(point.frequency_covered, trials),
                    str(point.frequency_suggestions),
                )
                for point in points
            ),
        ),
    ]


def render_replay_markdown(
    score: Replay,
    policy: Policy,
    options: ReplayOptions,
    *,
    history_tip: str | None,
    history_commits: int,
    shallow: bool,
    policy_source: str | None,
) -> str:
    """Render one replay while preserving its configured ranking and sample scope."""
    lines = [
        "### Git Whatelse replay",
        "",
        *replay_context_lines(
            options,
            trials=score.trials,
            history_tip=history_tip,
            history_commits=history_commits,
            shallow=shallow,
            policy_source=policy_source,
        ),
        "",
        f"Recommendation limit {policy.top} · history limit {policy.history} commits.",
        (
            f"Minimum support {policy.min_support} · minimum confidence {policy.min_confidence} · "
            f"minimum lift {policy.min_lift} · maximum files {policy.max_files}."
        ),
        (
            "Broader suggestions enabled, ranked by "
            f"{BROADER_RANKING_LABELS[policy.broader_ranking]}."
            if policy.broader
            else "Broader suggestions disabled."
        ),
    ]
    if options.tracked_only or options.follow_renames:
        lines.extend(
            [
                "Candidates must be tracked in each trial's first parent.",
                f"Hidden files absent from the first parent {fraction(score.untracked_hidden, score.trials)}.",
            ]
        )
    if options.follow_renames:
        lines.append("Exact-content renames are followed in training history.")
    if policy.include_suggestions:
        patterns = ", ".join(code(pattern) for pattern in policy.include_suggestions)
        lines.extend(
            [
                f"Suggestion inclusions {patterns}.",
                f"Hidden files outside suggestion inclusions {fraction(score.outside_inclusions_hidden, score.trials)}.",
            ]
        )
    if policy.exclude_suggestions:
        patterns = ", ".join(code(pattern) for pattern in policy.exclude_suggestions)
        lines.extend(
            [
                f"Suggestion exclusions {patterns}.",
                f"Hidden files matching exclusions {fraction(score.excluded_hidden, score.trials)}.",
            ]
        )
    lines.extend(
        [
            "",
            "#### Recovery",
            "",
            *table(
                ("Predictor", "Recovered hidden files", "Trials with suggestions"),
                (
                    (
                        "Co-change",
                        fraction(score.hits, score.trials),
                        fraction(score.covered, score.trials),
                    ),
                    (
                        "Frequency",
                        fraction(score.frequency_hits, score.trials),
                        fraction(score.frequency_covered, score.trials),
                    ),
                ),
            ),
        ]
    )
    if score.diagnostics is not None:
        lines.extend(diagnostics_lines(score.diagnostics, score.trials))
    if score.top_curve:
        lines.extend(top_curve_lines(score.top_curve, score.trials))
    if options.details and score.details is not None:
        url = (
            None
            if options.repository_url is None
            else normalize_repository_url(options.repository_url)
        )
        lines.extend(
            replay_details_lines(score.details, diagnose=options.diagnose, url=url)
        )
    lines.extend(criteria_lines(evaluate_criteria(options, score.trials)))
    return "\n".join(lines) + "\n"
