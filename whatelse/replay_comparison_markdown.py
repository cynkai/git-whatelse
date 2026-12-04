"""Render paired and batch replay comparisons as escaped Markdown reports."""

from __future__ import annotations

from .policy import Policy
from .replay_comparison import ReplayMetrics
from .replay_markdown import (
    diagnostics_lines,
    replay_context_lines,
    table,
    top_curve_lines,
)
from .replay_policies import PolicyComparisons, ReplayOptions, fraction
from .replay_run import ReplayProfile
from .review_markdown import code


def _settings_lines(policy: Policy, profile: ReplayProfile) -> list[str]:
    lines = [
        (
            f"Top {policy.top} with minimum support {policy.min_support}, "
            f"confidence {policy.min_confidence} and lift {policy.min_lift}."
        ),
        "",
        (
            f"Broader suggestions {'on' if profile.broader else 'off'}, "
            f"tracked paths only {'on' if profile.tracked_only else 'off'} "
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


def _variant_label(options: ReplayOptions) -> str:
    match options.compare:
        case "broader":
            return "Variant with broader suggestions"
        case "tracked-only":
            return "Variant using tracked paths only"
        case "follow-renames":
            return "Variant following exact renames"
        case None:
            return "Variant"


def render_replay_comparison_markdown(
    result: PolicyComparisons, options: ReplayOptions
) -> str:
    """Show each policy on the same trial sample, with one shared baseline."""
    first = result.comparisons[0]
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
            "",
            "#### Baseline",
            "",
        ]
    )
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
        tuple(f"Policy {code(str(path))}" for path in options.compare_policies)
        if options.compare_policies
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
    return "\n".join(lines).rstrip() + "\n"
