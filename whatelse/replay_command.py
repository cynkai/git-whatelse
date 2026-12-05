"""Run and render individual and paired replay evaluations."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, replace

from .analysis import Replay
from .policy import Policy, load_comparison_policy
from .replay_comparison import compare_replays
from .replay_comparison_markdown import render_replay_comparison_markdown
from .replay_markdown import render_replay_markdown
from .replay_policies import (
    PolicyComparisons,
    ReplayOptions,
    fraction,
    include_similarity_threshold,
    print_comparisons,
    show_diagnostics,
    show_top_curve,
    show_trial_filters,
)
from .replay_run import ReplayProfile, comparison_profiles, run_replays
from .repository import Repository
from .review_markdown import write_markdown


def show_replay(result: Replay, top: int) -> None:
    print(
        f"Recovered hidden file in top {top}   {fraction(result.hits, result.trials)}"
    )
    print(f"Returned any suggestions        {fraction(result.covered, result.trials)}")
    print(f"Hits when suggestions existed   {fraction(result.hits, result.covered)}")
    print(
        f"Frequency-only hits in top {top}    {fraction(result.frequency_hits, result.trials)}"
    )


def _criteria_exit_code(result: PolicyComparisons, options: ReplayOptions) -> int:
    """Evaluate optional inclusive criteria after the complete paired report."""
    if (
        options.min_net_hits is None
        and options.max_lost_hits is None
        and options.min_trials is None
    ):
        return 0
    sys.stdout.flush()
    trials = result.comparisons[0].trials
    if not trials:
        print(
            "git whatelse: replay criteria could not be evaluated (no trials selected).",
            file=sys.stderr,
        )
        return 1
    if options.min_trials is not None and trials < options.min_trials:
        noun = "trial" if trials == 1 else "trials"
        print(
            "git whatelse: replay criteria could not be evaluated "
            f"(selected {trials} {noun}, below minimum {options.min_trials}).",
            file=sys.stderr,
        )
        return 1
    labels = (
        tuple(ascii(str(path)) for path in options.compare_policies)
        if options.compare_policies
        else (f"--compare {options.compare}",)
    )
    failed = False
    for comparison, label in zip(result.comparisons, labels, strict=True):
        reasons: list[str] = []
        net_hits = comparison.gained - comparison.lost
        if options.min_net_hits is not None and net_hits < options.min_net_hits:
            reasons.append(f"net hits {net_hits} below minimum {options.min_net_hits}")
        if (
            options.max_lost_hits is not None
            and comparison.lost > options.max_lost_hits
        ):
            reasons.append(
                f"lost hits {comparison.lost} above maximum {options.max_lost_hits}"
            )
        if reasons:
            failed = True
            print(
                f"git whatelse: replay criteria failed for {label} ({', '.join(reasons)}).",
                file=sys.stderr,
            )
    return int(failed)


def print_replay(
    repo: Repository,
    policy: Policy,
    source: str | None,
    options: ReplayOptions,
) -> int:
    tip = (
        repo.head()
        if options.revision is None
        else repo.resolve_revision(options.revision)
    )
    active = ReplayProfile(
        policy.broader,
        options.tracked_only,
        options.follow_renames,
        focus_triggers=options.focus_triggers,
    )
    paired_profiles = (
        comparison_profiles(options.compare, active) if options.compare else None
    )
    variants = tuple(
        load_comparison_policy(path, policy) for path in options.compare_policies
    )
    profiles = paired_profiles if paired_profiles is not None else (active,)
    if variants:
        profiles = (
            active,
            *(replace(active, broader=item.broader) for item in variants),
        )
    scores, history_commits = run_replays(
        repo,
        tip,
        policy,
        profiles,
        trials=options.trials,
        lookback=options.lookback,
        skip_trials=options.skip_trials,
        focus_patterns=options.focus_patterns,
        hidden_path_patterns=options.hidden_path_patterns,
        details=options.details or len(profiles) > 1,
        diagnose=options.diagnose,
        diagnostic_evidence=options.details,
        top_curve=options.top_curve,
        variant_policies=variants,
    )
    shallow = repo.shallow()
    if len(profiles) > 1:
        comparisons = tuple(
            compare_replays(
                scores[0],
                score,
                details=options.details,
                group_trials=options.group_trials,
                skip_trials=options.skip_trials,
            )
            for score in scores[1:]
        )
        report = PolicyComparisons(
            comparisons=comparisons,
            policies=(policy, *variants) if variants else (policy, policy),
            profiles=profiles,
            history_tip=tip,
            history_commits=history_commits,
            shallow=shallow,
            policy_source=source,
        )
        if options.as_markdown:
            write_markdown(render_replay_comparison_markdown(report, options))
        else:
            print_comparisons(report, options)
        return _criteria_exit_code(report, options)
    score = scores[0]
    if options.as_markdown:
        write_markdown(
            render_replay_markdown(
                score,
                policy,
                options,
                history_tip=tip,
                history_commits=history_commits,
                shallow=shallow,
                policy_source=source,
            )
        )
        return 0
    show_training = bool(
        options.lookback is not None
        or options.follow_renames
        or options.focus_patterns
        or options.hidden_path_patterns
    )
    show_sample = show_training or options.skip_trials > 0
    if options.as_json:
        report = asdict(score)
        if score.diagnostics is None:
            del report["diagnostics"]
        if not score.top_curve:
            del report["top_curve"]
        if show_sample:
            report.update(
                lookback=options.lookback,
                skip_trials=options.skip_trials,
                requested_trials=options.trials,
                history_commits=history_commits,
            )
        if options.focus_patterns:
            report["focus_patterns"] = list(options.focus_patterns)
        if options.focus_triggers:
            report["focus_triggers"] = True
        if options.hidden_path_patterns:
            report["hidden_path_patterns"] = list(options.hidden_path_patterns)
        if not options.details:
            del report["details"]
        else:
            for trial in report["details"]:
                if trial["hidden_status"] is None:
                    del trial["hidden_status"]
                if trial["hidden_evidence"] is None:
                    del trial["hidden_evidence"]
                else:
                    include_similarity_threshold(trial["hidden_evidence"])
                if not show_training:
                    del trial["training_commits"]
                    del trial["eligible_training_commits"]
                if not policy.exclude_suggestions:
                    del trial["hidden_excluded"]
                if not policy.include_suggestions:
                    del trial["hidden_outside_inclusions"]
                if not options.tracked_only:
                    del trial["hidden_tracked"]
        if policy.broader:
            report["broader"] = True
            if policy.broader_ranking != "pair-confidence":
                report["broader_ranking"] = policy.broader_ranking
        if source:
            report["policy_source"] = source
        if policy.exclude_suggestions:
            report["exclude_suggestions"] = policy.exclude_suggestions
        else:
            del report["excluded_hidden"]
        if policy.include_suggestions:
            report["include_suggestions"] = policy.include_suggestions
        else:
            del report["outside_inclusions_hidden"]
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
        show_trial_filters(options)
        if options.follow_renames:
            print("Training follows exact renames recorded before each trial.")
        if policy.broader and policy.broader_ranking == "similar-commits":
            print("Broader suggestions are ranked by similar earlier commits.")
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
        if score.trials < options.trials and show_sample:
            print(
                f"Ran {score.trials} of {options.trials} requested trials from {history_commits} history commits."
            )
        show_replay(score, policy.top)
        if score.diagnostics is not None:
            show_diagnostics(score.diagnostics)
        if score.top_curve:
            show_top_curve(score.top_curve, score.trials)
        if shallow:
            print("Shallow clone: replay uses the available history.")
        if source:
            print(f"Policy source: {source}")
        if policy.exclude_suggestions:
            print(
                f"Hidden paths excluded from suggestions  {fraction(score.excluded_hidden, score.trials)}"
            )
        if policy.include_suggestions:
            print(
                f"Hidden paths outside suggestion inclusions  {fraction(score.outside_inclusions_hidden, score.trials)}"
            )
    return 0
