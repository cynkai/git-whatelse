"""Render paired and batch replay comparisons as escaped Markdown reports."""

from __future__ import annotations

from .analysis import BROADER_RANKING_LABELS, DEFAULT_BROADER_RANKING
from .policy import Policy
from .replay_comparison import (
    ReplayComparison,
    ReplayMetrics,
    ReplayOutcome,
    ReplayTrialGroup,
)
from .replay_markdown import (
    diagnostics_lines,
    replay_context_lines,
    table,
    top_curve_lines,
)
from .replay_markdown_details import details_table, diagnosis_cell, paths_cell
from .replay_policies import (
    PolicyComparisons,
    ReplayOptions,
    evaluate_criteria,
    fraction,
)
from .replay_run import ReplayProfile
from .review_markdown import code, commit_reference, normalize_repository_url


def _settings_lines(policy: Policy, profile: ReplayProfile) -> list[str]:
    lines = [
        (
            f"Top {policy.top} with minimum support {policy.min_support}, "
            f"confidence {policy.min_confidence} and lift {policy.min_lift}."
        ),
        "",
        (
            f"Broader suggestions {'on' if profile.broader else 'off'}"
            + (
                f" (ranked by {BROADER_RANKING_LABELS[policy.broader_ranking]})"
                if profile.broader
                and policy.broader_ranking != DEFAULT_BROADER_RANKING
                else ""
            )
            + f", tracked paths only {'on' if profile.tracked_only else 'off'} "
            f"and rename following {'on' if profile.follow_renames else 'off'}."
        ),
        "",
    ]
    for label, patterns in (
        ("Suggestion inclusions", policy.include_suggestions),
        ("Suggestion exclusions", policy.exclude_suggestions),
    ):
        if patterns:
            lines.extend([f"{label} {', '.join(map(code, patterns))}.", ""])
    return lines


def _metrics_lines(metrics: ReplayMetrics, trials: int) -> list[str]:
    return table(
        ("Measure", "Co-change", "Frequency only"),
        (
            (
                "Hidden-file recovery",
                fraction(metrics.hits, trials),
                fraction(metrics.frequency_hits, trials),
            ),
            (
                "Trials with suggestions",
                fraction(metrics.covered, trials),
                fraction(metrics.frequency_covered, trials),
            ),
            (
                "Suggestions displayed",
                str(metrics.suggestions),
                str(metrics.frequency_suggestions),
            ),
        ),
    )


def _overview_lines(result: PolicyComparisons, labels: tuple[str, ...]) -> list[str]:
    """Summarize existing comparisons using already escaped policy labels."""
    first = result.comparisons[0]
    points = {(first.baseline.suggestions, first.baseline.hits)}
    points.update(
        (comparison.variant.suggestions, comparison.variant.hits)
        for comparison in result.comparisons
    )
    tradeoffs = dict.fromkeys(points, "—")
    if first.trials:
        best_hits = -1
        for point in sorted(points, key=lambda item: (item[0], -item[1])):
            if point[1] > best_hits:
                tradeoffs[point] = "On frontier"
                best_hits = point[1]
            else:
                tradeoffs[point] = "Dominated"
    rows = [
        (
            "Baseline",
            fraction(first.baseline.hits, first.trials),
            "—",
            "—",
            "—",
            str(first.baseline.suggestions),
            fraction(first.baseline.frequency_hits, first.trials),
            tradeoffs[(first.baseline.suggestions, first.baseline.hits)],
        )
    ]
    for label, comparison in zip(labels, result.comparisons, strict=True):
        net = comparison.gained - comparison.lost
        rows.append(
            (
                label,
                fraction(comparison.variant.hits, comparison.trials),
                f"{net:+d}" if net else "0",
                str(comparison.gained),
                str(comparison.lost),
                str(comparison.variant.suggestions),
                fraction(comparison.variant.frequency_hits, comparison.trials),
                tradeoffs[(comparison.variant.suggestions, comparison.variant.hits)],
            )
        )
    return [
        "",
        "#### Policy overview",
        "",
        *table(
            (
                "Policy",
                "Co-change recovery",
                "Net hits",
                "Gained",
                "Lost",
                "Co-change suggestions",
                "Frequency-only recovery",
                "Co-change trade-off",
            ),
            rows,
        ),
        "",
        "A dominated policy has an alternative with at least as many co-change hits and at most as many suggestions, with an improvement on either measure.",
    ]


def _group_lines(groups: tuple[ReplayTrialGroup, ...], size: int) -> list[str]:
    lines = ["", f"Trial groups (up to {size} trials each, newest first)", ""]
    if not groups:
        return [*lines, "No trials in the selected sample."]
    rows = []
    for group in groups:
        trials = group.last_trial - group.first_trial + 1
        rows.append(
            (
                f"{group.first_trial}–{group.last_trial}",
                fraction(group.baseline_hits, trials),
                fraction(group.variant_hits, trials),
                str(group.gained),
                str(group.lost),
                str(group.baseline_suggestions),
                str(group.variant_suggestions),
            )
        )
    lines.extend(
        table(
            (
                "Trial range",
                "Baseline hits",
                "Candidate hits",
                "Gained",
                "Lost",
                "Baseline suggestions",
                "Candidate suggestions",
            ),
            rows,
        )
    )
    return lines


def _variant_label(options: ReplayOptions) -> str:
    match options.compare:
        case "broader":
            return "Variant with broader suggestions"
        case "tracked-only":
            return "Variant using tracked paths only"
        case "follow-renames":
            return "Variant following exact renames"
        case "focus-triggers":
            return "Variant scoring focus-matched visible paths"
        case None:
            return "Variant"


def _predictions_cell(
    suggestions: tuple[str, ...], frequency: tuple[str, ...], diagnosis: str | None
) -> str:
    cell = f"Co-change {paths_cell(suggestions)}<br>Frequency {paths_cell(frequency)}"
    return cell if diagnosis is None else cell + "<br>" + diagnosis


def _trial_details_lines(
    comparison: ReplayComparison, options: ReplayOptions
) -> list[str]:
    url = (
        normalize_repository_url(options.repository_url)
        if options.repository_url is not None
        else None
    )
    outcomes: dict[ReplayOutcome, str] = {
        "gained": "Gained",
        "lost": "Lost",
        "both_hit": "Both hit",
        "neither": "Neither hit",
    }
    selected = comparison.details or ()
    label: str | None
    match options.detail_outcome:
        case "changed":
            selected = tuple(
                trial for trial in selected if trial.outcome in ("gained", "lost")
            )
            label = "gained or lost"
        case "gained" | "lost" as outcome:
            selected = tuple(trial for trial in selected if trial.outcome == outcome)
            label = outcome
        case "reranked":
            label = "reranked"
        case None:
            label = None
    show_positions = options.detail_outcome == "reranked"
    position_headers = ("Hidden path position",) if show_positions else ()
    rows: list[tuple[str, ...]] = []
    for trial in selected:
        position_cells: tuple[str, ...] = ()
        if show_positions:
            if trial.outcome != "both_hit":
                continue
            before = trial.baseline_suggestions.index(trial.hidden) + 1
            after = trial.variant_suggestions.index(trial.hidden) + 1
            if before == after:
                continue
            position_cells = (f"{before} → {after}",)
        baseline = _predictions_cell(
            trial.baseline_suggestions,
            trial.baseline_frequency,
            diagnosis_cell(
                trial.baseline_hidden_status,
                trial.baseline_hidden_evidence,
                url,
            )
            if options.diagnose
            else None,
        )
        variant = _predictions_cell(
            trial.variant_suggestions,
            trial.variant_frequency,
            diagnosis_cell(
                trial.variant_hidden_status,
                trial.variant_hidden_evidence,
                url,
            )
            if options.diagnose
            else None,
        )
        rows.append(
            (
                commit_reference(trial.oid, url),
                code(trial.hidden),
                paths_cell(trial.visible),
                outcomes[trial.outcome],
                *position_cells,
                baseline,
                variant,
                (
                    f"Raw {trial.training_commits}<br>"
                    f"Baseline eligible {trial.baseline_eligible_training_commits}<br>"
                    f"Variant eligible {trial.variant_eligible_training_commits}"
                ),
            )
        )
    return details_table(
        comparison.trials if label is None else len(rows),
        (
            "Commit",
            "Hidden path",
            "Visible paths",
            "Co-change outcome",
            *position_headers,
            "Baseline predictions",
            "Variant predictions",
            "Training commits",
        ),
        rows,
        summary=None
        if label is None
        else f"Trial details ({len(rows)} of {comparison.trials}, {label})",
        empty_message="No trials to show."
        if label is None
        else "No trials match this outcome filter.",
    )


def render_replay_comparison_markdown(
    result: PolicyComparisons, options: ReplayOptions
) -> str:
    """Show each policy on the same trial sample, with one shared baseline."""
    first = result.comparisons[0]
    policy_labels = tuple(code(str(path)) for path in options.compare_policies)
    lines = ["### Git Whatelse replay comparison", ""]
    lines.extend(
        replay_context_lines(
            options,
            trials=first.trials,
            history_tip=result.history_tip,
            history_commits=result.history_commits,
            shallow=result.shallow,
            policy_source=result.policy_source,
        )
    )
    lines.extend(
        [
            "",
            "All policies use the same trial sample.",
            "",
            (
                f"History limit {result.policies[0].history} commits with at most "
                f"{result.policies[0].max_files} changed paths per eligible commit."
            ),
        ]
    )
    if len(policy_labels) >= 2:
        lines.extend(_overview_lines(result, policy_labels))
    baseline_label = (
        "Baseline scoring all visible paths"
        if options.compare == "focus-triggers"
        else "Baseline"
    )
    lines.extend(["", f"#### {baseline_label}", ""])
    lines.extend(_settings_lines(result.policies[0], result.profiles[0]))
    lines.extend(_metrics_lines(first.baseline, first.trials))
    if first.baseline_diagnostics is not None:
        lines.extend(
            diagnostics_lines(
                first.baseline_diagnostics,
                first.trials,
                heading="Baseline hidden-file outcomes",
            )
        )
    if first.baseline_top_curve:
        lines.extend(
            top_curve_lines(
                first.baseline_top_curve,
                first.trials,
                heading="Baseline recovery by recommendation limit",
            )
        )
    labels = (
        tuple(f"Policy {label}" for label in policy_labels)
        if policy_labels
        else (_variant_label(options),)
    )
    for label, policy, profile, comparison in zip(
        labels,
        result.policies[1:],
        result.profiles[1:],
        result.comparisons,
        strict=True,
    ):
        lines.extend(["", f"#### {label}", ""])
        lines.extend(_settings_lines(policy, profile))
        lines.extend(_metrics_lines(comparison.variant, comparison.trials))
        lines.extend(["", "Recovery changes from baseline", ""])
        lines.extend(
            table(
                ("Gained", "Lost", "Both hit", "Neither hit"),
                (
                    (
                        str(comparison.gained),
                        str(comparison.lost),
                        str(comparison.both_hit),
                        str(comparison.neither),
                    ),
                ),
            )
        )
        if options.group_trials is not None and comparison.trial_groups is not None:
            lines.extend(_group_lines(comparison.trial_groups, options.group_trials))
        if comparison.variant_diagnostics is not None:
            lines.extend(
                diagnostics_lines(
                    comparison.variant_diagnostics,
                    comparison.trials,
                    heading=f"{label} hidden-file outcomes",
                )
            )
        if comparison.variant_top_curve:
            lines.extend(
                top_curve_lines(
                    comparison.variant_top_curve,
                    comparison.trials,
                    heading=f"{label} recovery by recommendation limit",
                )
            )
        if options.details and comparison.details is not None:
            lines.extend(_trial_details_lines(comparison, options))
    criteria = evaluate_criteria(result, options)
    if criteria is not None:
        verdict = "Passed" if criteria.passed else "Failed"
        if not criteria.evaluated:
            verdict = "Not evaluated (insufficient sample)"
        lines.extend(["", "#### Acceptance criteria", "", verdict, ""])
        for label, limit in (
            ("Minimum trials", criteria.min_trials),
            ("Minimum net hits", criteria.min_net_hits),
            ("Maximum lost hits", criteria.max_lost_hits),
        ):
            if limit is not None:
                lines.append(f"- {label} {limit}")
        for failure in criteria.failures:
            lines.extend(["", code(failure)])
    return "\n".join(lines).rstrip() + "\n"
