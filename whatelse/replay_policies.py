"""Render paired and multiple-policy replay comparisons."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .policy import Policy
from .replay_comparison import ReplayComparison
from .replay_run import ReplayAxis, ReplayProfile


@dataclass(frozen=True, slots=True)
class ReplayOptions:
    revision: str | None
    trials: int
    lookback: int | None
    skip_trials: int
    focus_patterns: tuple[str, ...]
    hidden_path_patterns: tuple[str, ...]
    tracked_only: bool
    follow_renames: bool
    compare: ReplayAxis | None
    compare_policies: tuple[Path, ...]
    details: bool
    as_json: bool


@dataclass(frozen=True, slots=True)
class PolicyComparisons:
    comparisons: tuple[ReplayComparison, ...]
    policies: tuple[Policy, ...]
    profiles: tuple[ReplayProfile, ...]
    history_tip: str | None
    history_commits: int
    shallow: bool
    policy_source: str | None


def fraction(numerator: int, denominator: int) -> str:
    return (
        f"{numerator}/{denominator} ({numerator / denominator:.0%})"
        if denominator
        else "0/0 (n/a)"
    )


def show_trial_filters(options: ReplayOptions) -> None:
    for side, patterns in (
        ("visible", options.focus_patterns),
        ("hidden", options.hidden_path_patterns),
    ):
        if patterns:
            labels = ", ".join(ascii(pattern) for pattern in patterns)
            print(f"Trials are selected by matching {side} paths against {labels}.")


def print_comparisons(result: PolicyComparisons, options: ReplayOptions) -> None:
    """Print validated comparisons, sharing the baseline for multiple policies."""
    policy = result.policies[0]
    comparison = result.comparisons[0]
    if options.as_json:
        settings = [asdict(item.settings()) for item in result.policies]
        if not any(item.include_suggestions for item in result.policies):
            for item in settings:
                del item["include_suggestions"]
        context = {
            "history_tip": result.history_tip,
            "shallow": result.shallow,
            "history_commits": result.history_commits,
            "lookback": options.lookback,
            "skip_trials": options.skip_trials,
            "requested_trials": options.trials,
        }
        if len(options.compare_policies) > 1:
            candidates = []
            for path, candidate_settings, profile, compared in zip(
                options.compare_policies,
                settings[1:],
                result.profiles[1:],
                result.comparisons,
                strict=True,
            ):
                details = (
                    {"details": [asdict(row) for row in compared.details or ()]}
                    if options.details
                    else {}
                )
                candidate = {
                    "comparison_policy": str(path),
                    "variant_profile": asdict(profile),
                    "variant_settings": candidate_settings,
                    "variant": asdict(compared.variant),
                    "gained": compared.gained,
                    "lost": compared.lost,
                    "both_hit": compared.both_hit,
                    "neither": compared.neither,
                    **details,
                }
                candidates.append(candidate)
            report = dict(
                compare="policies",
                baseline_profile=asdict(result.profiles[0]),
                baseline_settings=settings[0],
                baseline=asdict(comparison.baseline),
                trials=comparison.trials,
                **context,
                history_limit=policy.history,
                candidates=candidates,
            )
            if result.policy_source:
                report["policy_source"] = result.policy_source
        else:
            report = asdict(comparison)
            if not options.details:
                del report["details"]
            report.update(
                compare=options.compare,
                baseline_profile=asdict(result.profiles[0]),
                variant_profile=asdict(result.profiles[1]),
                **context,
            )
            if result.policy_source:
                report["policy_source"] = result.policy_source
            if options.compare_policies:
                report.update(
                    compare="policy",
                    comparison_policy=str(options.compare_policies[0]),
                    history_limit=policy.history,
                    baseline_settings=settings[0],
                    variant_settings=settings[1],
                )
            else:
                report["top"] = policy.top
                if policy.exclude_suggestions:
                    report["exclude_suggestions"] = policy.exclude_suggestions
                if policy.include_suggestions:
                    report["include_suggestions"] = policy.include_suggestions
        if options.focus_patterns:
            report["focus_patterns"] = list(options.focus_patterns)
        if options.hidden_path_patterns:
            report["hidden_path_patterns"] = list(options.hidden_path_patterns)
        print(json.dumps(report, indent=2))
    else:
        show_trial_filters(options)
        if len(options.compare_policies) > 1:
            show_policies(result, options)
        else:
            show_comparison(comparison, options, policy.top, result.policies[1].top)
        if result.shallow:
            print("Shallow clone: replay uses the available history.")
        if result.policy_source:
            print(f"Policy source: {result.policy_source}")


def show_policies(result: PolicyComparisons, options: ReplayOptions) -> None:
    """Show each candidate in input order against the shared baseline."""
    trials = result.comparisons[0].trials
    print("Replay comparison for policies")
    print(
        f"{trials} of {options.trials} requested trials, using the same sample for every policy."
    )
    if options.lookback is not None:
        print(
            f"Training uses {options.lookback} earlier first-parent commits per trial."
        )
    if options.skip_trials:
        print(f"Eligible-trial offset is {options.skip_trials}.")
    labels = ["Baseline", *(ascii(str(path)) for path in options.compare_policies)]
    print()
    print(
        f"{'K':>3}  {'Co-change hits':>16}  {'With suggestions':>16}"
        f"  {'Displayed':>9}  {'Frequency hits':>16}  {'Gained':>6}  {'Lost':>4}  Policy"
    )
    baseline = result.comparisons[0].baseline
    rows = [(result.policies[0], baseline, 0, 0)]
    rows.extend(
        (policy, comparison.variant, comparison.gained, comparison.lost)
        for policy, comparison in zip(
            result.policies[1:], result.comparisons, strict=True
        )
    )
    for label, (policy, metrics, gained, lost) in zip(labels, rows, strict=True):
        print(
            f"{policy.top:>3}  {fraction(metrics.hits, trials):>16}"
            f"  {fraction(metrics.covered, trials):>16}  {metrics.suggestions:>9}"
            f"  {fraction(metrics.frequency_hits, trials):>16}  {gained:>6}  {lost:>4}  {label}"
        )


def show_comparison(
    result: ReplayComparison,
    options: ReplayOptions,
    baseline_top: int,
    variant_top: int,
) -> None:
    if options.compare_policies:
        print(f"Replay comparison for policy {str(options.compare_policies[0])!a}")
    else:
        print(f"Replay comparison for {options.compare}")
    print(
        f"{result.trials} of {options.trials} requested trials, using the same sample on each side."
    )
    if options.lookback is not None:
        print(
            f"Training uses {options.lookback} earlier first-parent commits per trial."
        )
    if options.skip_trials:
        print(f"Eligible-trial offset is {options.skip_trials}.")
    print()
    baseline, variant = result.baseline, result.variant
    same_top = baseline_top == variant_top
    baseline_heading = "Baseline" if same_top else f"Baseline (K={baseline_top})"
    variant_heading = "Variant" if same_top else f"Variant (K={variant_top})"
    print(f"{'':30}{baseline_heading:>16}{variant_heading:>16}")
    top_label = f" in top {baseline_top}" if same_top else ""
    rows = (
        (
            f"Co-change hits{top_label}",
            fraction(baseline.hits, result.trials),
            fraction(variant.hits, result.trials),
        ),
        (
            "Trials with suggestions",
            fraction(baseline.covered, result.trials),
            fraction(variant.covered, result.trials),
        ),
        ("Suggestions displayed", str(baseline.suggestions), str(variant.suggestions)),
        (
            f"Frequency hits{top_label}",
            fraction(baseline.frequency_hits, result.trials),
            fraction(variant.frequency_hits, result.trials),
        ),
    )
    for label, left, right in rows:
        print(f"{label:30}{left:>16}{right:>16}")
    print()
    print(
        f"Gained {result.gained} | Lost {result.lost} | Both hit {result.both_hit} | Neither hit {result.neither}"
    )
