"""Command-line entry points for the local review, demo and history replay."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, fields, replace

from . import __version__
from .analysis import Replay, Settings, Suggestion, rank, replay
from .demo import demo_environment, demo_repository
from .lineage import project_history
from .path_patterns import PathPatternError, validate_patterns
from .policy import Policy, PolicyError
from .policy import parse as parse_policy
from .repository import POLICY_PATH, GitError, Repository


@dataclass(frozen=True, slots=True)
class Review:
    scope: str
    history_tip: str | None
    eligible_commits: int
    shallow: bool
    changed: list[str]
    suggestions: list[Suggestion]
    previous_paths: dict[str, list[str]] | None = None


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


def inspect_diff(
    repo: Repository,
    settings: Settings,
    limit: int,
    base: str | None,
    *,
    worktree: bool = False,
    follow_renames: bool = False,
) -> Review:
    if base is None:
        tip = repo.head()
        changed = repo.worktree() if worktree else repo.staged()
        candidates = repo.tracked()
        scope = "worktree" if worktree else "staged"
    else:
        tip = repo.merge_base(base)
        changed = repo.branch_changes(tip)
        candidates = repo.head_paths()
        scope = "branch"

    previous_paths: dict[str, list[str]] | None = {} if follow_renames else None
    if follow_renames and tip:
        delta = repo.staged_changes() if base is None else repo.branch_path_changes(tip)
        bridge = repo.branch_rename_deltas(tip, limit) if base is not None else None
        projected = project_history(
            repo.rename_history(tip, limit),
            candidates,
            delta,
            branch_deltas=bridge,
        )
        history = projected.commits
        previous_paths = projected.previous_paths
    else:
        history = repo.history(tip, limit) if tip else []

    suggestions = rank(history, changed, candidates, settings)
    if previous_paths:
        displayed = changed | {item.path for item in suggestions}
        previous_paths = {
            path: previous_paths[path]
            for path in sorted(displayed & previous_paths.keys())
        }
    eligible = sum(0 < commit.edit_count <= settings.max_files for commit in history)
    return Review(
        scope,
        tip,
        eligible,
        repo.shallow(),
        sorted(changed),
        suggestions,
        previous_paths,
    )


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
        choices=("review", "demo", "replay", "config"),
        nargs="?",
        default="review",
        help="review changes (default), try the demo, replay history, or show effective config",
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
        help="use earlier paths across exact Git renames when reviewing a change",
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
        "--details",
        action="store_true",
        help="include hidden paths and per-commit predictions in replay JSON",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    return parser


def validate_flags(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.base is not None and args.mode not in ("review", "config"):
        parser.error("--base applies to review mode and config")
    if args.worktree and args.mode != "review":
        parser.error("--worktree applies to review mode")
    if args.follow_renames is not None and args.mode not in ("review", "config"):
        parser.error("--follow-renames applies to review mode and config")
    if args.trials is not None and (args.mode != "replay" or args.trials < 1):
        parser.error("--trials requires replay mode and a positive integer")
    if args.revision is not None and args.mode != "replay":
        parser.error("--revision applies to replay mode")
    if args.lookback is not None and (args.mode != "replay" or args.lookback < 1):
        parser.error("--lookback requires replay mode and a positive integer")
    if args.skip_trials is not None and (args.mode != "replay" or args.skip_trials < 0):
        parser.error("--skip-trials requires replay mode and a nonnegative integer")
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
    args = parser.parse_args(argv)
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
                        details=args.details,
                        as_json=args.json,
                    ),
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
    history = repo.history(tip, policy.history) if tip else []
    score = replay(
        history,
        policy.settings(),
        options.trials,
        details=options.details,
        lookback=options.lookback,
        skip_trials=options.skip_trials,
    )
    shallow = repo.shallow()
    if options.as_json:
        report = asdict(score)
        if options.lookback is not None or options.skip_trials:
            report.update(
                lookback=options.lookback,
                skip_trials=options.skip_trials,
                requested_trials=options.trials,
                history_commits=len(history),
            )
        if not options.details:
            del report["details"]
        else:
            for trial in report["details"]:
                if options.lookback is None:
                    del trial["training_commits"]
                    del trial["eligible_training_commits"]
                if not policy.exclude_suggestions:
                    del trial["hidden_excluded"]
        if policy.broader:
            report["broader"] = True
        if source:
            report["policy_source"] = source
        if policy.exclude_suggestions:
            report["exclude_suggestions"] = policy.exclude_suggestions
        else:
            del report["excluded_hidden"]
        print(
            json.dumps(
                {"history_tip": tip, "shallow": shallow, "top": policy.top, **report},
                indent=2,
            )
        )
    else:
        if options.lookback is not None:
            print(
                f"Training uses {options.lookback} earlier first-parent commits per trial."
            )
        if options.skip_trials:
            print(f"Eligible-trial offset is {options.skip_trials}.")
        if score.trials < options.trials and (
            options.lookback is not None or options.skip_trials
        ):
            print(
                f"Ran {score.trials} of {options.trials} requested trials from {len(history)} history commits."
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
