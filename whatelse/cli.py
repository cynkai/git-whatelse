"""Command-line entry points for the local review, demo and history replay."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from . import __version__
from .analysis import Replay, Settings, Suggestion, rank, replay
from .demo import demo_environment, demo_repository
from .lineage import project_history
from .repository import GitError, Repository


@dataclass(frozen=True, slots=True)
class Review:
    scope: str
    history_tip: str | None
    eligible_commits: int
    shallow: bool
    changed: list[str]
    suggestions: list[Suggestion]
    previous_paths: dict[str, list[str]] | None = None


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
        print("No companion files met the thresholds.")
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
        choices=("review", "demo", "replay"),
        nargs="?",
        default="review",
        help="review staged files (default), try a disposable demo, or replay history",
    )
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--base",
        metavar="REF",
        help="review merge-base to HEAD; train at the merge base",
    )
    scope.add_argument(
        "--worktree",
        action="store_true",
        help="review staged, unstaged and untracked non-ignored files",
    )
    parser.add_argument(
        "--follow-renames",
        action="store_true",
        help="use earlier paths across exact Git renames when reviewing a change",
    )
    parser.add_argument(
        "--json", action="store_true", help="emit a machine-readable report"
    )
    parser.add_argument(
        "--broader",
        action="store_true",
        help="fill open slots with weaker but historically supported suggestions",
    )
    parser.add_argument(
        "--history",
        type=int,
        default=500,
        metavar="N",
        help="inspect up to N first-parent commits (default 500)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=3,
        metavar="K",
        help="maximum number of suggestions (default 3)",
    )
    parser.add_argument(
        "--min-support", type=int, default=3, help="minimum joint commits (default 3)"
    )
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=0.6,
        help="minimum fraction of trigger changes accompanied by a file (default 0.6)",
    )
    parser.add_argument(
        "--min-lift",
        type=float,
        default=1.2,
        help="minimum multiple of a file's baseline frequency (default 1.2)",
    )
    parser.add_argument(
        "--max-files",
        type=int,
        default=25,
        help="ignore historical commits touching more paths (default 25)",
    )
    parser.add_argument(
        "--trials",
        type=int,
        default=None,
        help="multi-file commits to evaluate in replay mode (default 30)",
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


def main(argv: Sequence[str] | None = None) -> int:
    parser = make_parser()
    args = parser.parse_args(argv)
    if args.base is not None and args.mode != "review":
        parser.error("--base applies to review mode")
    if args.worktree and args.mode != "review":
        parser.error("--worktree applies to review mode")
    if args.follow_renames and args.mode != "review":
        parser.error("--follow-renames applies to review mode")
    if args.trials is not None and (args.mode != "replay" or args.trials < 1):
        parser.error("--trials requires replay mode and a positive integer")
    if args.details and (args.mode != "replay" or not args.json):
        parser.error("--details requires replay mode and --json")
    if min(args.history, args.top, args.min_support, args.max_files) < 1:
        parser.error("--history, --top, --min-support and --max-files must be positive")
    if (
        not 0 <= args.min_confidence <= 1
        or not math.isfinite(args.min_lift)
        or args.min_lift <= 0
    ):
        parser.error(
            "--min-confidence must be between 0 and 1 and --min-lift must be positive and finite"
        )
    settings = Settings(
        min_support=args.min_support,
        min_confidence=args.min_confidence,
        min_lift=args.min_lift,
        max_files=args.max_files,
        top=args.top,
        broader=args.broader,
    )
    try:
        if args.mode == "demo":
            with demo_repository() as path:
                result = inspect_diff(
                    Repository.discover(path, env=demo_environment()),
                    settings,
                    args.history,
                    None,
                )
            if not args.json:
                print("Demo: src/parser.py is staged in a temporary repository.\n")
        elif args.mode == "replay":
            repo = Repository.discover()
            tip = repo.head()
            history = repo.history(tip, args.history) if tip else []
            score = replay(history, settings, args.trials or 30, details=args.details)
            shallow = repo.shallow()
            if args.json:
                report = asdict(score)
                if not args.details:
                    del report["details"]
                if settings.broader:
                    report["broader"] = True
                print(
                    json.dumps(
                        {
                            "history_tip": tip,
                            "shallow": shallow,
                            "top": settings.top,
                            **report,
                        },
                        indent=2,
                    )
                )
            else:
                show_replay(score, settings.top)
                if shallow:
                    print("Shallow clone: replay uses the available history.")
            return 0
        else:
            result = inspect_diff(
                Repository.discover(),
                settings,
                args.history,
                args.base,
                worktree=args.worktree,
                follow_renames=args.follow_renames,
            )
    except GitError as error:
        print(f"git whatelse: {visible(str(error))}", file=sys.stderr)
        return 2
    if args.json:
        report = asdict(result)
        if result.previous_paths is None:
            del report["previous_paths"]
        print(json.dumps(report, indent=2))
    else:
        show_review(result)
    return 0
