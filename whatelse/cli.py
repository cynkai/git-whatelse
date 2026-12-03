"""Command-line entry points for the local review, demo and history replay."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, fields, replace

from . import __version__
from .analysis import Replay, Settings, explain, replay
from .demo import demo_environment, demo_repository
from .path_patterns import PathPatternError, validate_patterns
from .policy import Policy, PolicyError
from .policy import parse as parse_policy
from .rename_replay import replay_with_renames
from .repository import POLICY_PATH, GitError, Repository
from .review import Review, ReviewSnapshot, collect_review, inspect_diff


@dataclass(frozen=True, slots=True)
class LoadedPolicy:
    policy: Policy
    source: str | None
    base: str | None


@dataclass(frozen=True, slots=True)
class ReplayOptions:
    revision: str | None
    trials: int
    lookback: int | None
    skip_trials: int
    tracked_only: bool
    follow_renames: bool
    details: bool
    as_json: bool


def load_policy(repo: Repository, base: str | None, *, enabled: bool) -> LoadedPolicy:
    if not enabled:
        return LoadedPolicy(Policy(), None, base)
    if base is None:
        raw = repo.local_policy()
        source = POLICY_PATH
    else:
        base, raw = repo.branch_policy(base)
        source = f"{base}:{POLICY_PATH}"
    if raw is None:
        return LoadedPolicy(Policy(), None, base)
    try:
        return LoadedPolicy(parse_policy(raw), source, base)
    except PolicyError as exc:
        raise PolicyError(f"{source}: {exc}") from exc


def visible(value: str) -> str:
    """Quote paths containing terminal controls or undecodable file-name bytes."""
    return value if value and value.isprintable() else ascii(value)


def show_review(result: Review) -> None:
    noun = "path" if len(result.changed) == 1 else "paths"
    print(
        f"{len(result.changed)} {result.scope} {noun} | "
        f"{result.eligible_commits} eligible historical commits"
    )
    if not result.changed:
        print(
            "Stage files with git add, or compare a branch with --base REF."
            if result.scope == "staged"
            else (
                "No changes in the working tree."
                if result.scope == "worktree"
                else "No changes since the merge base."
            )
        )
    elif not result.suggestions:
        print("No companion files matched the review settings.")
    else:
        print()
        for suggestion in result.suggestions:
            label = " [broader]" if suggestion.broader else ""
            print(f"  {visible(suggestion.path)}{label}")
            print(
                f"    changed with {visible(suggestion.trigger)} in "
                f"{suggestion.together}/{suggestion.trigger_commits} commits "
                f"({suggestion.confidence:.0%}), {suggestion.lift:.2f}x baseline"
            )
            print("    evidence  " + "  ".join(oid[:12] for oid in suggestion.evidence))
    if result.previous_paths:
        print("\nEarlier paths in the evidence window")
        for path, aliases in result.previous_paths.items():
            names = ", ".join(visible(alias) for alias in aliases)
            print(f"  {visible(path)}  <-  {names}")
    if result.shallow:
        print("Shallow clone: the available history limits the evidence.")


def print_explanation(
    snapshot: ReviewSnapshot,
    settings: Settings,
    path: str,
    source: str | None,
    *,
    as_json: bool,
) -> None:
    result = explain(
        snapshot.history, snapshot.changed, snapshot.candidates, settings, path
    )
    pair = result.suggestion
    aliases = snapshot.aliases_for({path, pair.trigger} if pair else {path})
    eligible = snapshot.eligible_count(settings.max_files)
    if as_json:
        report = {
            "path": path,
            "scope": snapshot.scope,
            "history_tip": snapshot.history_tip,
            "shallow": snapshot.shallow,
            "eligible_commits": eligible,
            "changed": sorted(snapshot.changed),
            "settings": asdict(settings),
            **asdict(result),
        }
        if source:
            report["policy_source"] = source
        if aliases is not None:
            report["previous_paths"] = aliases
        print(json.dumps(report, indent=2))
        return

    messages = {
        "no_changes": "the reviewed change has no changed paths",
        "already_changed": "the path is already part of the reviewed change",
        "untracked": "the path is outside the tracked files in this review",
        "excluded": "suggestion rules exclude the path",
        "no_cochanges": "the eligible history has no joint edits with the changed paths",
        "below_threshold": "no changed path meets all enabled thresholds for this candidate",
        "outside_top": f"the path qualifies and falls outside the top {settings.top}",
        "recommended": f"the path is recommended at position {result.rank}",
    }
    print(f"{visible(path)} | {messages[result.status]}.")
    print(
        f"{snapshot.scope.capitalize()} review | {eligible} eligible historical commits"
    )
    if pair:
        qualifier = " [broader]" if pair.broader else ""
        print(
            f"  With {visible(pair.trigger)}{qualifier}: {pair.together}/{pair.trigger_commits} "
            f"joint edits ({pair.confidence:.1%}), {pair.lift:.2f}x baseline."
        )
        print("  Evidence  " + "  ".join(oid[:12] for oid in pair.evidence))
    if result.failed_thresholds:
        print(
            "  Shown pair missed primary settings: "
            + ", ".join(result.failed_thresholds)
        )
        print(
            f"  Primary minimums: {settings.min_support} joint edits, "
            f"{settings.min_confidence:.1%} confidence, {settings.min_lift:.2f}x lift."
        )
    if result.matched_patterns:
        print(
            "  Matching patterns: "
            + ", ".join(visible(item) for item in result.matched_patterns)
        )
    if aliases:
        for current, earlier in aliases.items():
            print(
                f"  Earlier paths for {visible(current)}: "
                + ", ".join(visible(item) for item in earlier)
            )
    if snapshot.shallow:
        print("Shallow clone: the available history limits the evidence.")
    if source:
        print(f"Policy source: {visible(source)}")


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


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="git whatelse",
        description="Find companion files your diff may have missed, with evidence from Git history.",
    )
    parser.add_argument(
        "mode",
        choices=("review", "demo", "replay", "config", "explain"),
        nargs="?",
        default="review",
        help="review changes (default), explain a path, try the demo, replay history, or show config",
    )
    parser.add_argument(
        "path",
        nargs="?",
        metavar="PATH",
        help="literal repository-relative path for explain",
    )
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--base",
        metavar="REF",
        help="review merge-base to HEAD; load policy from REF and train at the merge base",
    )
    scope.add_argument(
        "--worktree",
        action="store_true",
        help="review staged, unstaged and untracked non-ignored files",
    )
    parser.add_argument(
        "--follow-renames",
        action=argparse.BooleanOptionalAction,
        help="use earlier paths across exact Git renames in review or replay",
    )
    parser.add_argument(
        "--json", action="store_true", help="emit a machine-readable report"
    )
    parser.add_argument(
        "--broader",
        action=argparse.BooleanOptionalAction,
        help="fill open slots with weaker but historically supported suggestions",
    )
    parser.add_argument(
        "--no-config",
        action="store_true",
        help="ignore .whatelse.json and use built-in defaults plus explicit flags",
    )
    exclude = parser.add_mutually_exclusive_group()
    exclude.add_argument(
        "--exclude-suggestion",
        dest="exclude_suggestions",
        action="append",
        metavar="PATTERN",
        help="exclude matching suggestions. Repeat to replace the policy's pattern list.",
    )
    exclude.add_argument(
        "--clear-exclusions",
        dest="exclude_suggestions",
        action="store_const",
        const=(),
        help="run without the policy's suggestion exclusions",
    )
    parser.add_argument(
        "--history",
        type=int,
        metavar="N",
        help="inspect up to N first-parent commits (default 500)",
    )
    parser.add_argument(
        "--top",
        type=int,
        metavar="K",
        help="maximum number of suggestions (default 3)",
    )
    parser.add_argument(
        "--min-support", type=int, help="minimum joint commits (default 3)"
    )
    parser.add_argument(
        "--min-confidence",
        type=float,
        help="minimum fraction of trigger changes accompanied by a file (default 0.6)",
    )
    parser.add_argument(
        "--min-lift",
        type=float,
        help="minimum multiple of a file's baseline frequency (default 1.2)",
    )
    parser.add_argument(
        "--max-files",
        type=int,
        help="ignore historical commits touching more paths (default 25)",
    )
    parser.add_argument(
        "--trials",
        type=int,
        default=None,
        help="multi-file commits to evaluate in replay mode (default 30)",
    )
    parser.add_argument(
        "--revision",
        metavar="REF",
        help="pin replay history and repository policy to a commit, tag or branch",
    )
    parser.add_argument(
        "--lookback",
        type=int,
        metavar="N",
        help="replay using exactly N earlier first-parent commits per trial",
    )
    parser.add_argument(
        "--skip-trials",
        type=int,
        metavar="N",
        help="skip the newest N eligible trials before running replay",
    )
    parser.add_argument(
        "--tracked-only",
        action="store_true",
        help="only suggest paths tracked in the first parent of each replayed commit",
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help="include hidden paths and per-commit predictions in replay JSON",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    return parser


def validate_flags(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.mode == "explain":
        if args.path is None:
            parser.error("explain requires a repository-relative PATH")
        args.path = args.path.removeprefix("./")
        if "\0" in args.path or any(
            part in ("", ".", "..") for part in args.path.split("/")
        ):
            parser.error("explain PATH must be a literal repository-relative Git path")
    elif args.path is not None:
        parser.error("PATH only applies to explain mode")
    if args.base is not None and args.mode not in ("review", "config", "explain"):
        parser.error("--base applies to review mode, explain and config")
    if args.worktree and args.mode not in ("review", "explain"):
        parser.error("--worktree applies to review mode and explain")
    if args.follow_renames is not None and args.mode == "demo":
        parser.error("--follow-renames applies to review, explain, replay and config")
    if args.trials is not None and (args.mode != "replay" or args.trials < 1):
        parser.error("--trials requires replay mode and a positive integer")
    if args.revision is not None and args.mode != "replay":
        parser.error("--revision applies to replay mode")
    if args.lookback is not None and (args.mode != "replay" or args.lookback < 1):
        parser.error("--lookback requires replay mode and a positive integer")
    if args.skip_trials is not None and (args.mode != "replay" or args.skip_trials < 0):
        parser.error("--skip-trials requires replay mode and a nonnegative integer")
    if args.tracked_only and args.mode != "replay":
        parser.error("--tracked-only applies to replay mode")
    if args.details and (args.mode != "replay" or not args.json):
        parser.error("--details requires replay mode and --json")
    if any(
        value is not None and value < 1
        for value in (args.history, args.top, args.min_support, args.max_files)
    ):
        parser.error("--history, --top, --min-support and --max-files must be positive")
    if args.history is not None and args.history > 2**31 - 1:
        parser.error("--history must be at most 2147483647")
    if args.min_confidence is not None and not 0 <= args.min_confidence <= 1:
        parser.error("--min-confidence must be between 0 and 1")
    if args.min_lift is not None and (
        not math.isfinite(args.min_lift) or args.min_lift <= 0
    ):
        parser.error("--min-lift must be positive and finite")
    if args.exclude_suggestions is not None:
        try:
            args.exclude_suggestions = validate_patterns(args.exclude_suggestions)
        except PathPatternError as error:
            parser.error(f"--exclude-suggestion {error}")


def show_config(policy: Policy, source: str | None, *, as_json: bool) -> None:
    settings = {key.replace("_", "-"): value for key, value in asdict(policy).items()}
    if as_json:
        print(json.dumps({"source": source, "settings": settings}, indent=2))
    else:
        print(f"Policy source: {visible(source) if source else 'built-in defaults'}")
        print(json.dumps(settings, indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    parser = make_parser()
    args = parser.parse_intermixed_args(argv)
    validate_flags(parser, args)
    overrides = {
        field.name: value
        for field in fields(Policy)
        if (value := getattr(args, field.name)) is not None
    }
    source = None
    try:
        if args.mode == "demo":
            policy = replace(Policy(), **overrides)
            with demo_repository() as path:
                result = inspect_diff(
                    Repository.discover(path, env=demo_environment()),
                    policy.settings(),
                    policy.history,
                    None,
                )
            if not args.json:
                print("Demo: src/parser.py is staged in a temporary repository.\n")
        else:
            repo = Repository.discover()
            reference = args.revision if args.mode == "replay" else args.base
            loaded = load_policy(repo, reference, enabled=not args.no_config)
            policy = replace(loaded.policy, **overrides)
            source = loaded.source
            if args.mode == "config":
                show_config(policy, source, as_json=args.json)
                return 0
            if args.mode == "replay":
                print_replay(
                    repo,
                    policy,
                    source,
                    ReplayOptions(
                        revision=loaded.base,
                        trials=args.trials or 30,
                        lookback=args.lookback,
                        skip_trials=args.skip_trials or 0,
                        tracked_only=args.tracked_only or args.follow_renames is True,
                        follow_renames=args.follow_renames is True,
                        details=args.details,
                        as_json=args.json,
                    ),
                )
                return 0
            if args.mode == "explain":
                snapshot = collect_review(
                    repo,
                    policy.history,
                    loaded.base,
                    worktree=args.worktree,
                    follow_renames=policy.follow_renames,
                )
                print_explanation(
                    snapshot, policy.settings(), args.path, source, as_json=args.json
                )
                return 0
            result = inspect_diff(
                repo,
                policy.settings(),
                policy.history,
                loaded.base,
                worktree=args.worktree,
                follow_renames=policy.follow_renames,
            )
    except (GitError, PolicyError) as error:
        print(f"git whatelse: {visible(str(error))}", file=sys.stderr)
        return 2
    if args.json:
        report = asdict(result)
        if result.previous_paths is None:
            del report["previous_paths"]
        if source:
            report["policy_source"] = source
        if policy.exclude_suggestions:
            report["exclude_suggestions"] = policy.exclude_suggestions
        print(json.dumps(report, indent=2))
    else:
        show_review(result)
        if source:
            print(f"Policy source: {visible(source)}")
        if policy.exclude_suggestions:
            print(
                f"Suggestion exclusion patterns applied: {len(policy.exclude_suggestions)}"
            )
    return 0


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
    tracked = repo.tree_paths(tip) if tip and options.tracked_only else set()
    settings = policy.settings()
    if options.follow_renames:
        rename_history = repo.rename_history(tip, policy.history) if tip else []
        score = replay_with_renames(
            rename_history,
            settings,
            options.trials,
            tracked_at_tip=tracked,
            details=options.details,
            lookback=options.lookback,
            skip_trials=options.skip_trials,
        )
        history_commits = len(rename_history)
    else:
        if tip is None:
            history = []
        elif options.tracked_only:
            history = repo.lifecycle_history(tip, policy.history)
        else:
            history = repo.history(tip, policy.history)
        score = replay(
            history,
            settings,
            options.trials,
            details=options.details,
            lookback=options.lookback,
            skip_trials=options.skip_trials,
            tracked_at_tip=tracked if options.tracked_only else None,
        )
        history_commits = len(history)
    shallow = repo.shallow()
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
            print(f"Policy source: {visible(source)}")
        if policy.exclude_suggestions:
            print(
                f"Hidden paths excluded from suggestions  {fraction(score.excluded_hidden, score.trials)}"
            )
