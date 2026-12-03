"""Run and render individual and paired replay evaluations."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .analysis import Replay
from .policy import Policy, PolicyError, parse_comparison
from .replay_comparison import ReplayComparison, compare_replays
from .replay_run import ReplayAxis, ReplayProfile, comparison_profiles, run_replays
from .repository import Repository, read_policy_file


@dataclass(frozen=True, slots=True)
class ReplayOptions:
    revision: str | None
    trials: int
    lookback: int | None
    skip_trials: int
    tracked_only: bool
    follow_renames: bool
    compare: ReplayAxis | None
    compare_policy: Path | None
    details: bool
    as_json: bool


def fraction(numerator: int, denominator: int) -> str:
    return (
        f"{numerator}/{denominator} ({numerator / denominator:.0%})"
        if denominator
        else "0/0 (n/a)"
    )


def show_replay(result: Replay, top: int) -> None:
    print(
        f"Recovered hidden file in top {top}   {fraction(result.hits, result.trials)}"
    )
    print(f"Returned any suggestions        {fraction(result.covered, result.trials)}")
    print(f"Hits when suggestions existed   {fraction(result.hits, result.covered)}")
    print(
        f"Frequency-only hits in top {top}    {fraction(result.frequency_hits, result.trials)}"
    )


def _load_variant(path: Path, baseline: Policy) -> Policy:
    raw = read_policy_file(path, label=str(path))
    if raw is None:
        raise PolicyError(f"{path}: Comparison policy file does not exist.")
    try:
        return parse_comparison(raw, baseline)
    except PolicyError as error:
        raise PolicyError(f"{path}: {error}") from error


def print_replay(
    repo: Repository,
    policy: Policy,
    source: str | None,
    options: ReplayOptions,
) -> None:
    tip = (
        repo.head()
        if options.revision is None
        else repo.resolve_revision(options.revision)
    )
    active = ReplayProfile(policy.broader, options.tracked_only, options.follow_renames)
    paired_profiles = (
        comparison_profiles(options.compare, active) if options.compare else None
    )
    variant_policy = None
    if options.compare_policy is not None:
        variant_policy = _load_variant(options.compare_policy, policy)
        paired_profiles = active, replace(active, broader=variant_policy.broader)
    scores, history_commits = run_replays(
        repo,
        tip,
        policy,
        paired_profiles if paired_profiles is not None else (active,),
        trials=options.trials,
        lookback=options.lookback,
        skip_trials=options.skip_trials,
        details=options.details or paired_profiles is not None,
        variant_policy=variant_policy,
    )
    shallow = repo.shallow()
    if paired_profiles is not None:
        comparison = compare_replays(scores[0], scores[1], details=options.details)
        if options.as_json:
            report = asdict(comparison)
            if not options.details:
                del report["details"]
            report.update(
                compare=options.compare,
                baseline_profile=asdict(paired_profiles[0]),
                variant_profile=asdict(paired_profiles[1]),
                history_tip=tip,
                shallow=shallow,
                history_commits=history_commits,
                lookback=options.lookback,
                skip_trials=options.skip_trials,
                requested_trials=options.trials,
            )
            if source:
                report["policy_source"] = source
            if variant_policy is None:
                report["top"] = policy.top
                if policy.exclude_suggestions:
                    report["exclude_suggestions"] = policy.exclude_suggestions
            else:
                report.update(
                    compare="policy",
                    comparison_policy=str(options.compare_policy),
                    history_limit=policy.history,
                    baseline_settings=asdict(policy.settings()),
                    variant_settings=asdict(variant_policy.settings()),
                )
            print(json.dumps(report, indent=2))
        else:
            variant_top = (
                variant_policy.top if variant_policy is not None else policy.top
            )
            show_comparison(comparison, options, policy.top, variant_top)
            if shallow:
                print("Shallow clone: replay uses the available history.")
            if source:
                print(f"Policy source: {source}")
        return
    score = scores[0]
    if options.as_json:
        report = asdict(score)
        if (
            options.lookback is not None
            or options.skip_trials
            or options.follow_renames
        ):
            report.update(
                lookback=options.lookback,
                skip_trials=options.skip_trials,
                requested_trials=options.trials,
                history_commits=history_commits,
            )
        if not options.details:
            del report["details"]
        else:
            for trial in report["details"]:
                if options.lookback is None and not options.follow_renames:
                    del trial["training_commits"]
                    del trial["eligible_training_commits"]
                if not policy.exclude_suggestions:
                    del trial["hidden_excluded"]
                if not options.tracked_only:
                    del trial["hidden_tracked"]
        if policy.broader:
            report["broader"] = True
        if source:
            report["policy_source"] = source
        if policy.exclude_suggestions:
            report["exclude_suggestions"] = policy.exclude_suggestions
        else:
            del report["excluded_hidden"]
        if options.tracked_only:
            report["tracked_only"] = True
        else:
            del report["untracked_hidden"]
        if options.follow_renames:
            report["follow_renames"] = True
        print(
            json.dumps(
                {"history_tip": tip, "shallow": shallow, "top": policy.top, **report},
                indent=2,
            )
        )
    else:
        if options.follow_renames:
            print("Training follows exact renames recorded before each trial.")
        if options.tracked_only:
            print("Suggestions use paths tracked just before each trial.")
            print(
                f"Hidden paths absent from the first parent  {fraction(score.untracked_hidden, score.trials)}"
            )
        if options.lookback is not None:
            print(
                f"Training uses {options.lookback} earlier first-parent commits per trial."
            )
        if options.skip_trials:
            print(f"Eligible-trial offset is {options.skip_trials}.")
        if score.trials < options.trials and (
            options.lookback is not None
            or options.skip_trials
            or options.follow_renames
        ):
            print(
                f"Ran {score.trials} of {options.trials} requested trials from {history_commits} history commits."
            )
        show_replay(score, policy.top)
        if shallow:
            print("Shallow clone: replay uses the available history.")
        if source:
            print(f"Policy source: {source}")
        if policy.exclude_suggestions:
            print(
                f"Hidden paths excluded from suggestions  {fraction(score.excluded_hidden, score.trials)}"
            )


def show_comparison(
    result: ReplayComparison,
    options: ReplayOptions,
    baseline_top: int,
    variant_top: int,
) -> None:
    if options.compare_policy is not None:
        print(f"Replay comparison for policy {str(options.compare_policy)!a}")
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
