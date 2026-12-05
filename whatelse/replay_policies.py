"""Render paired and multiple-policy replay comparisons."""

from __future__ import annotations

import json
from collections.abc import MutableMapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal

from . import __version__
from .analysis import (
    BROADER_MIN_SIMILARITY,
    BROADER_RANKING_LABELS,
    DEFAULT_BROADER_RANKING,
    BroaderRanking,
    ReplayStatus,
    ReplayTopPoint,
)
from .policy import Policy
from .replay_comparison import ReplayComparison
from .replay_run import ReplayAxis, ReplayProfile

ReplayDetailOutcome = Literal["changed", "gained", "lost", "reranked"]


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
    diagnose: bool
    top_curve: tuple[int, ...]
    as_json: bool
    as_markdown: bool = False
    repository_url: str | None = None
    detail_outcome: ReplayDetailOutcome | None = None
    group_trials: int | None = None
    min_net_hits: int | None = None
    max_lost_hits: int | None = None
    min_trials: int | None = None
    focus_triggers: bool = False


@dataclass(frozen=True, slots=True)
class PolicyComparisons:
    comparisons: tuple[ReplayComparison, ...]
    policies: tuple[Policy, ...]
    profiles: tuple[ReplayProfile, ...]
    history_tip: str | None
    history_commits: int
    shallow: bool
    policy_source: str | None


@dataclass(frozen=True, slots=True)
class ReplayCriteria:
    min_net_hits: int | None
    max_lost_hits: int | None
    min_trials: int | None
    evaluated: bool
    passed: bool
    failures: tuple[str, ...]


def evaluate_criteria(
    options: ReplayOptions,
    trials: int,
    comparisons: tuple[ReplayComparison, ...] = (),
) -> ReplayCriteria | None:
    """Evaluate shared sample sufficiency before any candidate hit limits."""
    if all(
        limit is None
        for limit in (options.min_net_hits, options.max_lost_hits, options.min_trials)
    ):
        return None
    failures: list[str] = []
    evaluated = True
    if not trials:
        evaluated = False
        failures.append(
            "git whatelse: replay criteria could not be evaluated (no trials selected)."
        )
    elif options.min_trials is not None and trials < options.min_trials:
        evaluated = False
        noun = "trial" if trials == 1 else "trials"
        failures.append(
            "git whatelse: replay criteria could not be evaluated "
            f"(selected {trials} {noun}, below minimum {options.min_trials})."
        )
    elif comparisons:
        labels = (
            tuple(ascii(str(path)) for path in options.compare_policies)
            if options.compare_policies
            else (f"--compare {options.compare}",)
        )
        for comparison, label in zip(comparisons, labels, strict=True):
            reasons: list[str] = []
            net_hits = comparison.gained - comparison.lost
            if options.min_net_hits is not None and net_hits < options.min_net_hits:
                reasons.append(
                    f"net hits {net_hits} below minimum {options.min_net_hits}"
                )
            if (
                options.max_lost_hits is not None
                and comparison.lost > options.max_lost_hits
            ):
                reasons.append(
                    f"lost hits {comparison.lost} above maximum {options.max_lost_hits}"
                )
            if reasons:
                failures.append(
                    f"git whatelse: replay criteria failed for {label} ({', '.join(reasons)})."
                )
    return ReplayCriteria(
        min_net_hits=options.min_net_hits,
        max_lost_hits=options.max_lost_hits,
        min_trials=options.min_trials,
        evaluated=evaluated,
        passed=not failures,
        failures=tuple(failures),
    )


REPLAY_STATUS_LABELS: dict[ReplayStatus, str] = {
    "recommended": "Recovered in the shortlist",
    "untracked": "Absent from the first parent",
    "excluded": "Matched an exclusion",
    "outside_inclusions": "Outside suggestion inclusions",
    "unseen_in_history": "Unseen in eligible history",
    "no_cochanges": "No eligible co-changes",
    "below_threshold": "Below ranking thresholds",
    "outside_top": "Qualified and ranked below the shortlist",
}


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
    if options.focus_triggers:
        print("Co-change scoring uses only matching visible paths as triggers.")


def show_diagnostics(
    counts: dict[ReplayStatus, int], heading: str = "Hidden-file outcomes"
) -> None:
    print(f"\n{heading}")
    if not any(counts.values()):
        print("No trials.")
    for status, count in counts.items():
        if count:
            print(f"  {count:>4}  {REPLAY_STATUS_LABELS[status]}")


def show_top_curve(
    points: tuple[ReplayTopPoint, ...],
    trials: int,
    heading: str = "Recovery by recommendation limit",
) -> None:
    print(f"\n{heading}")
    print(
        f"{'K':>3}  {'Co-change hits':>16}  {'With suggestions':>16}  {'Displayed':>9}"
        f"  {'Frequency hits':>16}  {'Frequency shown':>15}"
    )
    for point in points:
        print(
            f"{point.top:>3}  {fraction(point.hits, trials):>16}"
            f"  {fraction(point.covered, trials):>16}  {point.suggestions:>9}"
            f"  {fraction(point.frequency_hits, trials):>16}"
            f"  {point.frequency_suggestions:>15}"
        )


def include_similarity_threshold(evidence: MutableMapping[str, object]) -> None:
    """Prepare optional broader-ranking diagnostics for the evidence report."""
    if not evidence.get("failed_broader_thresholds"):
        evidence.pop("failed_broader_thresholds", None)
    if evidence["similarity"] is None:
        del evidence["similarity"]
    else:
        evidence["broader_min_similarity"] = BROADER_MIN_SIMILARITY


def _comparison_json(comparison: ReplayComparison) -> dict[str, object]:
    report = asdict(comparison)
    if comparison.trial_groups is None:
        del report["trial_groups"]
    for key in ("baseline_diagnostics", "variant_diagnostics"):
        if report[key] is None:
            del report[key]
    for key in ("baseline_top_curve", "variant_top_curve"):
        if not report[key]:
            del report[key]
    if comparison.details is None:
        del report["details"]
    else:
        for row in report["details"]:
            for key in ("baseline_hidden_status", "variant_hidden_status"):
                if row[key] is None:
                    del row[key]
            for key in ("baseline_hidden_evidence", "variant_hidden_evidence"):
                if row[key] is None:
                    del row[key]
                else:
                    include_similarity_threshold(row[key])
    return report


def _broader_ranking(result: PolicyComparisons) -> BroaderRanking | None:
    """Name the shared broader ranking when a paired option comparison uses it."""
    if any(profile.broader for profile in result.profiles):
        return result.policies[0].broader_ranking
    return None


def _profile_json(
    profile: ReplayProfile, *, compare_focus: bool = False
) -> dict[str, bool]:
    """Keep shared focus settings at report level and paired focus on each side."""
    report = {
        "broader": profile.broader,
        "tracked_only": profile.tracked_only,
        "follow_renames": profile.follow_renames,
    }
    if compare_focus:
        report["focus_triggers"] = profile.focus_triggers
    return report


def print_comparisons(result: PolicyComparisons, options: ReplayOptions) -> None:
    """Print validated comparisons, sharing the baseline for multiple policies."""
    policy = result.policies[0]
    comparison = result.comparisons[0]
    if options.as_json:
        report: dict[str, object]
        settings = [
            asdict(replace(item.settings(), broader=profile.broader))
            for item, profile in zip(result.policies, result.profiles, strict=True)
        ]
        if not any(item.include_suggestions for item in result.policies):
            for item in settings:
                del item["include_suggestions"]
        shared_ranking = not options.compare_policies and any(
            profile.broader for profile in result.profiles
        )
        for item, profile, lane_policy in zip(
            settings, result.profiles, result.policies, strict=True
        ):
            if (
                not shared_ranking
                and not profile.broader
                and lane_policy.broader_ranking == DEFAULT_BROADER_RANKING
            ):
                del item["broader_ranking"]
        context = {
            "tool_version": __version__,
            "history_tip": result.history_tip,
            "shallow": result.shallow,
            "history_limit": policy.history,
            "history_commits": result.history_commits,
            "lookback": options.lookback,
            "skip_trials": options.skip_trials,
            "requested_trials": options.trials,
        }
        if options.group_trials is not None:
            context["group_trials"] = options.group_trials
        if len(options.compare_policies) > 1:
            candidates = []
            for path, candidate_settings, profile, compared in zip(
                options.compare_policies,
                settings[1:],
                result.profiles[1:],
                result.comparisons,
                strict=True,
            ):
                pair = _comparison_json(compared)
                for key in (
                    "trials",
                    "baseline",
                    "baseline_diagnostics",
                    "baseline_top_curve",
                ):
                    pair.pop(key, None)
                candidate = {
                    "comparison_policy": str(path),
                    "variant_profile": _profile_json(profile),
                    "variant_settings": candidate_settings,
                    **pair,
                }
                candidates.append(candidate)
            report = dict(
                compare="policies",
                baseline_profile=_profile_json(result.profiles[0]),
                baseline_settings=settings[0],
                baseline=asdict(comparison.baseline),
                trials=comparison.trials,
                **context,
                candidates=candidates,
            )
            if comparison.baseline_diagnostics is not None:
                report["baseline_diagnostics"] = comparison.baseline_diagnostics
            if comparison.baseline_top_curve:
                report["baseline_top_curve"] = [
                    asdict(point) for point in comparison.baseline_top_curve
                ]
            if result.policy_source:
                report["policy_source"] = result.policy_source
        else:
            report = _comparison_json(comparison)
            compare_focus = options.compare == "focus-triggers"
            report.update(
                compare=options.compare,
                baseline_profile=_profile_json(
                    result.profiles[0], compare_focus=compare_focus
                ),
                variant_profile=_profile_json(
                    result.profiles[1], compare_focus=compare_focus
                ),
                baseline_settings=settings[0],
                variant_settings=settings[1],
                **context,
            )
            if result.policy_source:
                report["policy_source"] = result.policy_source
            if options.compare_policies:
                report.update(
                    compare="policy",
                    comparison_policy=str(options.compare_policies[0]),
                )
            else:
                report["top"] = policy.top
                if policy.exclude_suggestions:
                    report["exclude_suggestions"] = policy.exclude_suggestions
                if policy.include_suggestions:
                    report["include_suggestions"] = policy.include_suggestions
                if (ranking := _broader_ranking(result)) is not None:
                    report["broader_ranking"] = ranking
        if options.focus_patterns:
            report["focus_patterns"] = list(options.focus_patterns)
        if options.focus_triggers:
            report["focus_triggers"] = True
        if options.hidden_path_patterns:
            report["hidden_path_patterns"] = list(options.hidden_path_patterns)
        criteria = evaluate_criteria(options, comparison.trials, result.comparisons)
        if criteria is not None:
            report["criteria"] = asdict(criteria)
        print(json.dumps(report, indent=2))
    else:
        show_trial_filters(options)
        labels = (
            tuple(ascii(str(path)) for path in options.compare_policies)
            if options.compare_policies
            else ("Variant",)
        )
        if (
            not options.compare_policies
            and (ranking := _broader_ranking(result)) is not None
        ):
            label = BROADER_RANKING_LABELS[ranking]
            print(f"Broader suggestions are ranked by {label}.")
        if len(options.compare_policies) > 1:
            show_policies(result, options)
        else:
            show_comparison(comparison, options, policy.top, result.policies[1].top)
        if options.compare_policies:
            for label, lane_policy, profile in zip(
                ("Baseline", *labels), result.policies, result.profiles, strict=True
            ):
                if profile.broader:
                    ranking_label = BROADER_RANKING_LABELS[lane_policy.broader_ranking]
                    print(f"{label} broader suggestions are ranked by {ranking_label}.")
        if comparison.baseline_diagnostics is not None:
            show_diagnostics(
                comparison.baseline_diagnostics, "Baseline hidden-file outcomes"
            )
        if comparison.baseline_top_curve:
            show_top_curve(
                comparison.baseline_top_curve,
                comparison.trials,
                "Baseline recovery by recommendation limit",
            )
        for label, compared in zip(labels, result.comparisons, strict=True):
            if compared.variant_diagnostics is not None:
                show_diagnostics(
                    compared.variant_diagnostics, f"{label} hidden-file outcomes"
                )
            if compared.variant_top_curve:
                show_top_curve(
                    compared.variant_top_curve,
                    compared.trials,
                    f"{label} recovery by recommendation limit",
                )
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
    if options.compare == "focus-triggers":
        print("Baseline co-changes use all visible paths.")
        print("Variant co-changes use only focus-matched visible paths.")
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
