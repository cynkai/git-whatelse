"""Command-line entry points for the local review, demo and history replay."""

from __future__ import annotations

import argparse
import errno
import json
import math
import os
import stat
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, fields, replace
from decimal import Decimal
from pathlib import Path

from . import __version__
from .action_workflow import run as init_action
from .analysis import (
    BROADER_MIN_CONFIDENCE,
    BROADER_MIN_SIMILARITY,
    BROADER_MIN_SUPPORT,
    BROADER_RANKING_LABELS,
    BROADER_RANKINGS,
    DEFAULT_BROADER_RANKING,
    BroaderRanking,
    Settings,
    Suggestion,
    TriggerExplanation,
    explain,
)
from .demo import demo_environment, demo_repository
from .path_patterns import PathPatternError, validate_patterns
from .policy import Policy, PolicyError, load_comparison_policy
from .policy import parse as parse_policy
from .replay_command import ReplayOptions, print_replay
from .replay_comparison import ReplayComparisonError
from .repository import POLICY_PATH, GitError, MissingMergeBaseError, Repository
from .review import Review, ReviewSnapshot, collect_review, inspect_diff
from .review_comparison import ReviewComparison, compare_review_policies
from .review_comparison_output import (
    render_review_comparison_json,
    render_review_comparison_markdown,
    render_review_comparison_text,
)
from .review_markdown import (
    MarkdownError,
    ReviewMarkdownOptions,
    code,
    commit_reference,
    empty_review_hint,
    empty_suggestions_line,
    normalize_repository_url,
    render_review_markdown,
    review_revision_lines,
    write_markdown,
)


@dataclass(frozen=True, slots=True)
class LoadedPolicy:
    policy: Policy
    source: str | None
    base: str | None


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


def _review_focus_line(
    patterns: tuple[str, ...],
    matched: int,
    total: int,
    *,
    quote: Callable[[str], str] = ascii,
) -> str:
    labels = ", ".join(map(quote, patterns))
    return f"Focus patterns {labels} matched {matched} of {total} changed paths."


def _broader_ranking_line(ranking: BroaderRanking) -> str:
    return f"Broader suggestions are ranked by {BROADER_RANKING_LABELS[ranking]}."


def show_review(result: Review) -> None:
    noun = "path" if len(result.changed) == 1 else "paths"
    print(
        f"{len(result.changed)} {result.scope} {noun} | "
        f"{result.eligible_commits} eligible historical commits"
    )
    for line in review_revision_lines(
        result.scope,
        result.history_tip,
        result.reviewed_head,
        review_base=result.review_base,
    ):
        print(line)
    if result.focus_paths is not None:
        print(
            _review_focus_line(
                result.focus_patterns, len(result.focus_paths), len(result.changed)
            )
        )
    if not result.changed:
        print(
            "No staged changes. Use --worktree to review local edits and new files. "
            "Stage files with git add, or compare a branch with --base REF."
            if result.scope == "staged"
            else (
                "No changes in the working tree. To review committed changes, "
                "use --base REF with your pull request's target branch as REF."
                if result.scope == "worktree"
                else "No changes since the merge base."
            )
        )
    elif result.focus_paths == []:
        print("No changed paths match the focus patterns.")
    elif not result.suggestions:
        print(empty_suggestions_line(result))
        if hint := empty_review_hint(result):
            print(hint)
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


def _explanation_score(
    measured: float, minimum: float, *, percent: bool = False
) -> tuple[str, str]:
    """Keep ordinary formatting unless it hides a failed numeric threshold."""
    notation = ".1%" if percent else ".2f"
    score, threshold = format(measured, notation), format(minimum, notation)
    if measured >= minimum or score != threshold:
        return score, threshold
    if percent:
        return (
            f"{Decimal(str(measured)).scaleb(2):f}%",
            f"{Decimal(str(minimum)).scaleb(2):f}%",
        )
    return str(measured), str(minimum)


def _explanation_pair_scores(
    pair: Suggestion, settings: Settings, failed_broader: tuple[str, ...]
) -> tuple[str, str, str, str]:
    confidence, min_confidence = _explanation_score(
        pair.confidence, settings.min_confidence, percent=True
    )
    if "min-confidence" in failed_broader and confidence == f"{pair.confidence:.1%}":
        confidence, _ = _explanation_score(
            pair.confidence, BROADER_MIN_CONFIDENCE, percent=True
        )
    lift, min_lift = _explanation_score(pair.lift, settings.min_lift)
    return confidence, lift, min_confidence, min_lift


def _trigger_detail_lines(
    details: tuple[TriggerExplanation, ...],
    settings: Settings,
    quote: Callable[[str], str],
    evidence: Callable[[tuple[str, ...]], str],
    *,
    markdown: bool,
) -> list[str]:
    lines = (
        ["#### Evidence by changed path", ""]
        if markdown
        else ["", "Evidence by changed path"]
    )
    marker = "- " if markdown else "  "
    for detail in details:
        pair = detail.suggestion
        label = f"{marker}{quote(detail.trigger)} [{detail.status.replace('_', ' ')}]"
        if pair is None:
            lines.append(f"{label}  0/{detail.trigger_commits} joint edits.")
        else:
            confidence, lift, _, _ = _explanation_pair_scores(
                pair, settings, detail.failed_broader_thresholds
            )
            lines.append(
                f"{label}  {pair.together}/{detail.trigger_commits} joint edits "
                f"({confidence}), {lift}x baseline."
            )
            lines.append("    Evidence  " + evidence(pair.evidence))
        if detail.failed_thresholds:
            lines.append(
                "    Primary thresholds missed  " + ", ".join(detail.failed_thresholds)
            )
        if detail.failed_broader_thresholds:
            lines.append(
                "    Broader thresholds missed  "
                + ", ".join(detail.failed_broader_thresholds)
            )
    return lines


def print_explanation(
    snapshot: ReviewSnapshot,
    policy: Policy,
    path: str,
    source: str | None,
    *,
    as_json: bool,
    as_markdown: bool = False,
    repository_url: str | None = None,
    focus_patterns: tuple[str, ...] = (),
    all_triggers: bool = False,
) -> None:
    settings = policy.settings()
    focus_paths = snapshot.focused_paths(focus_patterns)
    result = explain(
        snapshot.history,
        snapshot.changed,
        snapshot.candidates,
        settings,
        path,
        triggers=focus_paths,
        include_triggers=all_triggers,
    )
    pair = result.suggestion
    shown_paths = {path, pair.trigger} if pair else {path}
    if result.trigger_details is not None:
        shown_paths.update(detail.trigger for detail in result.trigger_details)
    aliases = snapshot.aliases_for(shown_paths)
    eligible = snapshot.eligible_count(settings.max_files)
    if as_json:
        report_settings = asdict(settings)
        if not settings.include_suggestions:
            del report_settings["include_suggestions"]
        if not settings.broader and settings.broader_ranking == DEFAULT_BROADER_RANKING:
            del report_settings["broader_ranking"]
        report_outcome = asdict(result)
        if not all_triggers:
            del report_outcome["trigger_details"]
        else:
            trigger_rows = report_outcome["trigger_details"] or []
            for row in trigger_rows:
                if not row["failed_broader_thresholds"]:
                    del row["failed_broader_thresholds"]
            report_outcome["trigger_details"] = trigger_rows
        report = {
            "tool_version": __version__,
            "path": path,
            "scope": snapshot.scope,
            "history_tip": snapshot.history_tip,
            "history_limit": policy.history,
            "follow_renames": policy.follow_renames,
            "shallow": snapshot.shallow,
            "eligible_commits": eligible,
            "changed": sorted(snapshot.changed),
            "settings": report_settings,
            **report_outcome,
        }
        if result.qualified_rank is None:
            del report["qualified_rank"]
        if result.candidate_commits is None:
            del report["candidate_commits"]
        if not result.failed_broader_thresholds:
            del report["failed_broader_thresholds"]
        if result.similarity is None:
            del report["similarity"]
        else:
            report["broader_min_similarity"] = BROADER_MIN_SIMILARITY
        if source:
            report["policy_source"] = source
        if snapshot.reviewed_head is not None:
            report["reviewed_head"] = snapshot.reviewed_head
        if snapshot.review_base is not None:
            report["review_base"] = snapshot.review_base
        if aliases is not None:
            report["previous_paths"] = aliases
        if focus_paths is not None:
            report["focus_patterns"] = focus_patterns
            report["focus_paths"] = sorted(focus_paths)
        print(json.dumps(report, indent=2))
        return

    messages = {
        "no_changes": "the reviewed change has no changed paths",
        "no_matching_changes": "no changed paths match the focus patterns",
        "already_changed": "the path is already part of the reviewed change",
        "untracked": "the path is outside the tracked files in this review",
        "excluded": "suggestion rules exclude the path",
        "outside_inclusions": "the path falls outside the included suggestion patterns",
        "no_cochanges": (
            "the eligible history has no joint edits with the focused paths"
            if focus_patterns
            else "the eligible history has no joint edits with the changed paths"
        ),
        "below_threshold": (
            "no focused path meets all enabled thresholds for this candidate"
            if focus_patterns
            else "no changed path meets all enabled thresholds for this candidate"
        ),
        "outside_top": (
            f"the path ranks {result.qualified_rank} among qualified candidates "
            f"and falls outside the top {settings.top}"
        ),
        "recommended": f"the path is recommended at position {result.rank}",
    }
    quote = code if as_markdown else visible

    def reference(oid: str) -> str:
        return commit_reference(oid, repository_url) if as_markdown else oid[:12]

    def evidence(oids: tuple[str, ...]) -> str:
        separator = " · " if as_markdown else "  "
        return separator.join(map(reference, oids))

    lines = [
        f"{quote(path)} | {messages[result.status]}.",
        f"{snapshot.scope.capitalize()} review | {eligible} eligible historical commits",
        *review_revision_lines(
            snapshot.scope,
            snapshot.history_tip,
            snapshot.reviewed_head,
            reference if as_markdown else str,
            review_base=snapshot.review_base,
        ),
    ]
    if settings.broader:
        lines.append(_broader_ranking_line(settings.broader_ranking))
    if focus_paths is not None:
        lines.append(
            _review_focus_line(
                focus_patterns,
                len(focus_paths),
                len(snapshot.changed),
                quote=code if as_markdown else ascii,
            )
        )
    if pair:
        qualifier = " [broader]" if pair.broader else ""
        confidence, lift, min_confidence, min_lift = _explanation_pair_scores(
            pair, settings, result.failed_broader_thresholds
        )
        lines.append(
            f"  With {quote(pair.trigger)}{qualifier}: {pair.together}/{pair.trigger_commits} "
            f"joint edits ({confidence}), {lift}x baseline."
        )
        lines.append("  Evidence  " + evidence(pair.evidence))
        if result.failed_thresholds:
            lines.append(
                "  Shown pair missed primary settings: "
                + ", ".join(result.failed_thresholds)
            )
            lines.append(
                f"  Primary minimums: {settings.min_support} joint edits, "
                f"{min_confidence} confidence, {min_lift}x lift."
            )
    elif result.candidate_commits is not None:
        lines.append(
            f"  Candidate appears in {result.candidate_commits}/{eligible} "
            "eligible historical commits."
        )
    if result.failed_broader_thresholds:
        limits = {
            "min-support": f"{BROADER_MIN_SUPPORT} joint edits",
            "min-confidence": f"{BROADER_MIN_CONFIDENCE:.0%} confidence",
            "min-similarity": f"{BROADER_MIN_SIMILARITY} similarity",
            "min-lift": f"{settings.min_lift}x lift",
        }
        missed = ", ".join(
            f"{name} ({limits[name]})" for name in result.failed_broader_thresholds
        )
        lines.append(f"  Shown pair missed broader settings  {missed}")
    if result.similarity is not None:
        lines.append(
            f"  Similar-commit score {result.similarity}. "
            f"Broader suggestions need at least {BROADER_MIN_SIMILARITY}."
        )
    if result.matched_patterns:
        lines.append(
            "  Matching patterns: " + ", ".join(map(quote, result.matched_patterns))
        )
    if result.status == "outside_inclusions":
        lines.append(
            "  Included suggestion patterns  "
            + ", ".join(map(quote, settings.include_suggestions))
        )
    if result.trigger_details:
        details = _trigger_detail_lines(
            result.trigger_details, settings, quote, evidence, markdown=as_markdown
        )
        lines.extend(("\n".join(details),) if as_markdown else details)
    if aliases:
        for current, earlier in aliases.items():
            lines.append(
                f"  Earlier paths for {quote(current)}: "
                + ", ".join(map(quote, earlier))
            )
    if snapshot.shallow:
        lines.append("Shallow clone: the available history limits the evidence.")
    if source:
        lines.append(f"Policy source: {quote(source)}")
    if as_markdown:
        body = "\n\n".join(line.lstrip() for line in lines)
        write_markdown(f"### Git Whatelse explanation\n\n{body}\n")
    else:
        print("\n".join(lines))


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="git whatelse",
        description="Find companion files your diff may have missed, with evidence from Git history.",
        epilog="Install the GitHub Actions starter with: git whatelse init-action",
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
    review_scope = parser.add_argument_group("Review scope")
    path_filters = parser.add_argument_group("Path filters")
    ranking = parser.add_argument_group("Ranking")
    replay = parser.add_argument_group("Replay")
    comparison = parser.add_argument_group("Comparison")
    reports = parser.add_argument_group("Output")
    scope = review_scope.add_mutually_exclusive_group()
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
    review_scope.add_argument(
        "--head",
        metavar="REF",
        help="review this commit with --base without switching the checkout",
    )
    ranking.add_argument(
        "--follow-renames",
        action=argparse.BooleanOptionalAction,
        help="use earlier paths across exact Git renames in review or replay",
    )
    output = reports.add_mutually_exclusive_group()
    output.add_argument(
        "--json", action="store_true", help="emit a machine-readable report"
    )
    output.add_argument(
        "--markdown",
        action="store_true",
        help="emit a Markdown review, explanation or replay summary",
    )
    reports.add_argument(
        "--repository-url",
        metavar="URL",
        help="HTTPS repository web URL used for commit links in Markdown",
    )
    ranking.add_argument(
        "--broader",
        action=argparse.BooleanOptionalAction,
        help="fill open slots with weaker but historically supported suggestions",
    )
    ranking.add_argument(
        "--broader-ranking",
        choices=BROADER_RANKINGS,
        help="select and order broader suggestions by similar earlier commits "
        "(similar-commits, default) or by their strongest pair (pair-confidence)",
    )
    ranking.add_argument(
        "--no-config",
        action="store_true",
        help="ignore .whatelse.json and use built-in defaults plus explicit flags",
    )
    exclude = path_filters.add_mutually_exclusive_group()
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
    include = path_filters.add_mutually_exclusive_group()
    include.add_argument(
        "--include-suggestion",
        dest="include_suggestions",
        action="append",
        metavar="PATTERN",
        help="only suggest matching paths. Repeat to replace the policy's pattern list.",
    )
    include.add_argument(
        "--clear-inclusions",
        dest="include_suggestions",
        action="store_const",
        const=(),
        help="run without the policy's suggestion allowlist",
    )
    ranking.add_argument(
        "--history",
        type=int,
        metavar="N",
        help="inspect up to N first-parent commits (default 500)",
    )
    ranking.add_argument(
        "--top",
        type=int,
        metavar="K",
        help="maximum number of suggestions (default 3)",
    )
    ranking.add_argument(
        "--min-support", type=int, help="minimum joint commits (default 3)"
    )
    ranking.add_argument(
        "--min-confidence",
        type=float,
        help="minimum fraction of trigger changes accompanied by a file (default 0.6)",
    )
    ranking.add_argument(
        "--min-lift",
        type=float,
        help="minimum multiple of a file's baseline frequency (default 1.2)",
    )
    ranking.add_argument(
        "--max-files",
        type=int,
        help="ignore historical commits touching more paths (default 25)",
    )
    replay.add_argument(
        "--trials",
        type=int,
        default=None,
        help="multi-file commits to evaluate in replay mode (default 30)",
    )
    replay.add_argument(
        "--revision",
        metavar="REF",
        help="pin replay history and repository policy to a commit, tag or branch",
    )
    replay.add_argument(
        "--lookback",
        type=int,
        metavar="N",
        help="replay using exactly N earlier first-parent commits per trial",
    )
    replay.add_argument(
        "--skip-trials",
        type=int,
        metavar="N",
        help="skip the newest N eligible trials before running replay",
    )
    comparison.add_argument(
        "--group-trials",
        type=int,
        metavar="N",
        help="summarize consecutive groups of N eligible trials in replay comparisons",
    )
    path_filters.add_argument(
        "--focus",
        action="append",
        metavar="PATTERN",
        help="focus review triggers or select replay trials by visible path. Repeat for more patterns.",
    )
    replay.add_argument(
        "--focus-triggers",
        action="store_true",
        help="use only visible paths matching --focus to score replay co-changes",
    )
    replay.add_argument(
        "--hidden-path",
        action="append",
        metavar="PATTERN",
        help="select replay trials by their hidden path. Repeat for more patterns.",
    )
    replay.add_argument(
        "--tracked-only",
        action="store_true",
        help="only suggest paths tracked in the first parent of each replayed commit",
    )
    compare = comparison.add_mutually_exclusive_group()
    compare.add_argument(
        "--compare",
        choices=("broader", "tracked-only", "follow-renames", "focus-triggers"),
        help="compare one replay option off and on using the same trials",
    )
    compare.add_argument(
        "--compare-policy",
        action="append",
        type=Path,
        metavar="PATH",
        help="compare a JSON ranking policy in review or replay. Repeat for more policies.",
    )
    replay.add_argument(
        "--min-trials",
        type=int,
        metavar="N",
        help="require at least N evaluated trials in replay mode",
    )
    comparison.add_argument(
        "--min-net-hits",
        type=int,
        metavar="N",
        help="require at least N net co-change hits gained for each replay candidate",
    )
    comparison.add_argument(
        "--max-lost-hits",
        type=int,
        metavar="N",
        help="allow at most N co-change hits lost for each replay candidate",
    )
    reports.add_argument(
        "--details",
        action="store_true",
        help="include hidden paths and per-commit predictions in replay reports",
    )
    reports.add_argument(
        "--detail-outcome",
        choices=("changed", "gained", "lost", "reranked"),
        help="filter Markdown comparison details by co-change hits or shortlist position",
    )
    reports.add_argument(
        "--diagnose",
        action="store_true",
        help="report why replay recovered or missed each hidden file",
    )
    replay.add_argument(
        "--top-curve",
        action="append",
        type=int,
        metavar="K",
        help="measure replay recovery and list length at this limit. Repeat for more limits.",
    )
    reports.add_argument(
        "--all-triggers",
        action="store_true",
        help="show evidence for every scoped changed path in explain mode",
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
    if args.head is not None and (
        args.base is None or args.mode not in ("review", "explain")
    ):
        parser.error("--head requires --base in review or explain mode")
    if args.worktree and args.mode not in ("review", "explain"):
        parser.error("--worktree applies to review mode and explain")
    if args.markdown and args.mode not in ("review", "demo", "replay", "explain"):
        parser.error("--markdown applies to review, demo, replay and explain")
    if args.repository_url is not None:
        if not args.markdown:
            parser.error("--repository-url requires --markdown")
        try:
            args.repository_url = normalize_repository_url(args.repository_url)
        except MarkdownError as error:
            parser.error(f"--repository-url {error}")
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
    if args.focus is not None:
        if args.mode not in ("review", "explain", "replay"):
            parser.error("--focus applies to review, explain and replay")
        try:
            args.focus = validate_patterns(args.focus)
        except PathPatternError as error:
            parser.error(f"--focus {error}")
    if args.focus_triggers and (args.mode != "replay" or not args.focus):
        parser.error("--focus-triggers requires replay with --focus")
    if args.hidden_path is not None:
        if args.mode != "replay":
            parser.error("--hidden-path applies to replay mode")
        try:
            args.hidden_path = validate_patterns(args.hidden_path)
        except PathPatternError as error:
            parser.error(f"--hidden-path {error}")
    if args.tracked_only and args.mode != "replay":
        parser.error("--tracked-only applies to replay mode")
    if args.compare is not None and args.mode != "replay":
        parser.error("--compare applies to replay mode")
    if args.compare == "focus-triggers":
        if not args.focus:
            parser.error("--compare focus-triggers requires --focus")
        if args.focus_triggers:
            parser.error("omit --focus-triggers when using --compare focus-triggers")
    if args.compare_policy is not None and args.mode not in ("review", "replay"):
        parser.error("--compare-policy applies to review and replay")
    is_replay_comparison = args.mode == "replay" and bool(
        args.compare or args.compare_policy
    )
    if args.max_lost_hits is not None and args.max_lost_hits < 0:
        parser.error("--max-lost-hits requires a nonnegative integer")
    if args.min_trials is not None:
        if args.min_trials < 1:
            parser.error("--min-trials requires a positive integer")
        if args.mode != "replay":
            parser.error("--min-trials requires replay mode")
    if (
        args.min_net_hits is not None or args.max_lost_hits is not None
    ) and not is_replay_comparison:
        parser.error(
            "--min-net-hits and --max-lost-hits require replay with --compare or --compare-policy"
        )
    if args.group_trials is not None and (
        args.group_trials < 1
        or not is_replay_comparison
        or not (args.json or args.markdown)
    ):
        parser.error(
            "--group-trials requires a positive integer and replay comparison with --json or --markdown"
        )
    if args.compare == "tracked-only" and args.follow_renames is True:
        parser.error(
            "--compare tracked-only requires literal paths without --follow-renames"
        )
    if args.details and (args.mode != "replay" or not (args.json or args.markdown)):
        parser.error("--details requires replay mode and either --json or --markdown")
    if args.detail_outcome is not None and (
        not is_replay_comparison or not args.markdown
    ):
        parser.error(
            "--detail-outcome requires replay --markdown with --compare or --compare-policy"
        )
    if args.diagnose and args.mode != "replay":
        parser.error("--diagnose applies to replay mode")
    if args.top_curve is not None and (
        args.mode != "replay" or any(top < 1 for top in args.top_curve)
    ):
        parser.error("--top-curve requires replay mode and positive integers")
    if args.all_triggers and args.mode != "explain":
        parser.error("--all-triggers applies to explain mode")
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
    for name, option in (
        ("exclude_suggestions", "--exclude-suggestion"),
        ("include_suggestions", "--include-suggestion"),
    ):
        if (patterns := getattr(args, name)) is not None:
            try:
                setattr(args, name, validate_patterns(patterns))
            except PathPatternError as error:
                parser.error(f"{option} {error}")


def show_config(policy: Policy, source: str | None, *, as_json: bool) -> None:
    settings = {key.replace("_", "-"): value for key, value in asdict(policy).items()}
    if not policy.include_suggestions:
        del settings["include-suggestions"]
    if not policy.broader and policy.broader_ranking == DEFAULT_BROADER_RANKING:
        del settings["broader-ranking"]
    if as_json:
        print(json.dumps({"source": source, "settings": settings}, indent=2))
    else:
        print(f"Policy source: {visible(source) if source else 'built-in defaults'}")
        print(json.dumps(settings, indent=2))


def escape_unencodable_output() -> None:
    """Escape characters the output encoding lacks instead of failing mid-report.

    Text reports print path names as they are. A Windows pipe, for example,
    may use a code page without the characters in a non-English file name.
    """
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="backslashreplace")


def _write_markdown(
    markdown: str,
    baseline: Review,
    options: ReviewMarkdownOptions,
    writer: Callable[[str, Review, ReviewMarkdownOptions], None] | None,
) -> None:
    if writer is not None:
        writer(markdown, baseline, options)
    else:
        write_markdown(markdown)


def _markdown_options(policy: Policy, source: str | None) -> ReviewMarkdownOptions:
    """Describe the effective policy the way review reports state it."""
    return ReviewMarkdownOptions(
        policy_source=source,
        exclude_suggestions=policy.exclude_suggestions,
        include_suggestions=policy.include_suggestions,
        broader_ranking=policy.broader_ranking if policy.broader else None,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    markdown_writer: Callable[[str, Review, ReviewMarkdownOptions], None] | None = None,
    comparison_writer: Callable[[str, ReviewComparison], None] | None = None,
    comparison_policy_root: Path | None = None,
) -> int:
    """Run the command and handle an early close of the console output pipe."""
    if markdown_writer is not None or comparison_writer is not None:
        return _run(
            argv,
            markdown_writer=markdown_writer,
            comparison_writer=comparison_writer,
            comparison_policy_root=comparison_policy_root,
        )
    try:
        try:
            return _run(argv, comparison_policy_root=comparison_policy_root)
        finally:
            # Include buffered output and argparse's early --help exit.
            sys.stdout.flush()
    except OSError as error:
        if not _closed_output_pipe(error):
            raise
        # Prevent the interpreter from retrying the broken pipe at shutdown.
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        return 1


def _closed_output_pipe(error: OSError) -> bool:
    if isinstance(error, BrokenPipeError):
        return True
    # Windows can report a closing pipe as EINVAL. Restrict that case to
    # unnamed I/O errors when stdout is a pipe (CPython issue #79935).
    if os.name != "nt" or error.errno != errno.EINVAL or error.filename is not None:
        return False
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except OSError:
        return False


def _run(
    argv: Sequence[str] | None,
    *,
    markdown_writer: Callable[[str, Review, ReviewMarkdownOptions], None] | None = None,
    comparison_writer: Callable[[str, ReviewComparison], None] | None = None,
    comparison_policy_root: Path | None = None,
) -> int:
    escape_unencodable_output()
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["init-action"]:
        return init_action(arguments[1:])
    parser = make_parser()
    args = parser.parse_intermixed_args(arguments)
    validate_flags(parser, args)
    overrides = {
        field.name: value
        for field in fields(Policy)
        if (value := getattr(args, field.name)) is not None
    }
    source = None
    focus_patterns = args.focus or ()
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
            if not args.json and not args.markdown:
                print("Demo: src/parser.py is staged in a temporary repository.\n")
        else:
            reference = args.revision if args.mode == "replay" else args.base
            repo = Repository.discover(allow_bare=reference is not None)
            loaded = load_policy(repo, reference, enabled=not args.no_config)
            policy = replace(loaded.policy, **overrides)
            source = loaded.source
            if args.mode == "config":
                show_config(policy, source, as_json=args.json)
                return 0
            if args.mode == "replay":
                return print_replay(
                    repo,
                    policy,
                    source,
                    ReplayOptions(
                        revision=args.revision,
                        trials=args.trials or 30,
                        lookback=args.lookback,
                        skip_trials=args.skip_trials or 0,
                        focus_patterns=focus_patterns,
                        focus_triggers=args.focus_triggers,
                        hidden_path_patterns=args.hidden_path or (),
                        tracked_only=args.tracked_only or args.follow_renames is True,
                        follow_renames=args.follow_renames is True,
                        compare=args.compare,
                        compare_policies=tuple(args.compare_policy or ()),
                        details=args.details or args.detail_outcome is not None,
                        diagnose=args.diagnose,
                        top_curve=tuple(args.top_curve or ()),
                        as_json=args.json,
                        as_markdown=args.markdown,
                        repository_url=args.repository_url,
                        detail_outcome=args.detail_outcome,
                        group_trials=args.group_trials,
                        min_trials=args.min_trials,
                        min_net_hits=args.min_net_hits,
                        max_lost_hits=args.max_lost_hits,
                    ),
                    pinned_tip=loaded.base if not args.no_config else None,
                )
            if args.mode == "explain":
                snapshot = collect_review(
                    repo,
                    policy.history,
                    loaded.base,
                    head=args.head,
                    worktree=args.worktree,
                    follow_renames=policy.follow_renames,
                )
                print_explanation(
                    snapshot,
                    policy,
                    args.path,
                    source,
                    as_json=args.json,
                    as_markdown=args.markdown,
                    repository_url=args.repository_url,
                    focus_patterns=focus_patterns,
                    all_triggers=args.all_triggers,
                )
                return 0
            if args.compare_policy:
                policy_directory = comparison_policy_root or Path()
                candidates = tuple(
                    (path, load_comparison_policy(policy_directory / path, policy))
                    for path in args.compare_policy
                )
                snapshot = collect_review(
                    repo,
                    policy.history,
                    loaded.base,
                    head=args.head,
                    worktree=args.worktree,
                    follow_renames=policy.follow_renames,
                )
                comparison = compare_review_policies(
                    snapshot, policy, candidates, focus_patterns=focus_patterns
                )
                if args.markdown:
                    markdown = render_review_comparison_markdown(
                        comparison, args.repository_url, policy_source=source
                    )
                    if comparison_writer is not None:
                        comparison_writer(markdown, comparison)
                    else:
                        _write_markdown(
                            markdown,
                            comparison.baseline,
                            _markdown_options(policy, source),
                            markdown_writer,
                        )
                else:
                    render = (
                        render_review_comparison_json
                        if args.json
                        else render_review_comparison_text
                    )
                    sys.stdout.write(render(comparison, policy_source=source))
                return 0
            result = inspect_diff(
                repo,
                policy.settings(),
                policy.history,
                loaded.base,
                head=args.head,
                worktree=args.worktree,
                follow_renames=policy.follow_renames,
                focus_patterns=focus_patterns,
            )
        if args.markdown:
            options = _markdown_options(policy, source)
            markdown = render_review_markdown(
                result, args.repository_url, **asdict(options)
            )
            _write_markdown(markdown, result, options, markdown_writer)
            return 0
    except (GitError, PolicyError, ReplayComparisonError, MarkdownError) as error:
        detail = str(error)
        if (
            markdown_writer is None
            and comparison_writer is None
            and isinstance(error, MissingMergeBaseError)
            and error.shallow
        ):
            detail += (
                " This is a shallow checkout. If these revisions share history upstream, "
                "fetch more history. With a complete remote, run git fetch --unshallow "
                "and retry."
            )
        print(f"git whatelse: {visible(detail)}", file=sys.stderr)
        return 2
    if args.json:
        report = asdict(result)
        report.update(
            tool_version=__version__,
            settings=asdict(policy.settings()),
            history_limit=policy.history,
            follow_renames=policy.follow_renames,
        )
        if result.previous_paths is None:
            del report["previous_paths"]
        if result.reviewed_head is None:
            del report["reviewed_head"]
        if result.review_base is None:
            del report["review_base"]
        if result.focus_paths is None:
            del report["focus_paths"]
            del report["focus_patterns"]
        if source:
            report["policy_source"] = source
        if policy.exclude_suggestions:
            report["exclude_suggestions"] = policy.exclude_suggestions
        if policy.include_suggestions:
            report["include_suggestions"] = policy.include_suggestions
        if policy.broader:
            report["broader_ranking"] = policy.broader_ranking
        print(json.dumps(report, indent=2))
    else:
        show_review(result)
        if source:
            print(f"Policy source: {visible(source)}")
        if policy.exclude_suggestions:
            print(
                f"Suggestion exclusion patterns applied: {len(policy.exclude_suggestions)}"
            )
        if policy.include_suggestions:
            print(
                f"Suggestion inclusion patterns applied  {len(policy.include_suggestions)}"
            )
        if policy.broader:
            print(_broader_ranking_line(policy.broader_ranking))
    return 0
