"""Render current-review policy comparisons from one collected snapshot."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict

from . import __version__
from .analysis import BROADER_RANKING_LABELS
from .policy import Policy
from .review import Review
from .review_comparison import CandidateReview, ReviewComparison
from .review_markdown import (
    code,
    commit_reference,
    normalize_repository_url,
    review_revision_lines,
    suggestion_lines,
)


def render_review_comparison_json(
    comparison: ReviewComparison, *, policy_source: str | None = None
) -> str:
    """Serialize shared context and each policy's ranked recommendations."""
    review = comparison.baseline
    baseline = {
        "settings": asdict(comparison.baseline_policy.settings()),
        "suggestions": [asdict(item) for item in review.suggestions],
    }
    if review.previous_paths is not None:
        baseline["previous_paths"] = review.previous_paths
    candidates = []
    for item in comparison.candidates:
        candidate = {
            "comparison_policy": str(item.comparison_policy),
            "settings": asdict(item.policy.settings()),
            "suggestions": [
                asdict(suggestion) for suggestion in item.review.suggestions
            ],
            "added": item.added,
            "removed": item.removed,
            "rank_changes": [asdict(change) for change in item.rank_changes],
        }
        if item.review.previous_paths is not None:
            candidate["previous_paths"] = item.review.previous_paths
        if item.trigger_changes:
            candidate["trigger_changes"] = [
                asdict(change) for change in item.trigger_changes
            ]
        if item.tier_changes:
            candidate["tier_changes"] = [asdict(change) for change in item.tier_changes]
        candidates.append(candidate)
    report = {
        "tool_version": __version__,
        "scope": review.scope,
        "history_tip": review.history_tip,
        "history_limit": comparison.baseline_policy.history,
        "follow_renames": comparison.baseline_policy.follow_renames,
        "eligible_commits": review.eligible_commits,
        "shallow": review.shallow,
        "changed": review.changed,
        "baseline": baseline,
        "candidates": candidates,
    }
    if review.focus_paths is not None:
        report["focus_patterns"] = list(review.focus_patterns)
        report["focus_paths"] = review.focus_paths
    if review.reviewed_head is not None:
        report["reviewed_head"] = review.reviewed_head
    if review.review_base is not None:
        report["review_base"] = review.review_base
    if policy_source is not None:
        report["policy_source"] = policy_source
    return json.dumps(report, indent=2) + "\n"


def _policy_lines(policy: Policy, quote: Callable[[str], str]) -> list[str]:
    lines = [
        (
            f"Top {policy.top} with minimum support {policy.min_support}, "
            f"confidence {policy.min_confidence} and lift {policy.min_lift}. "
            f"Broader suggestions {'on' if policy.broader else 'off'}"
            + (
                f", ranked by {BROADER_RANKING_LABELS[policy.broader_ranking]}."
                if policy.broader
                else "."
            )
        )
    ]
    if policy.include_suggestions:
        lines.append("Including " + ", ".join(map(quote, policy.include_suggestions)))
    if policy.exclude_suggestions:
        lines.append("Excluding " + ", ".join(map(quote, policy.exclude_suggestions)))
    return lines


def _delta_lines(candidate: CandidateReview, quote: Callable[[str], str]) -> list[str]:
    lines: list[str] = []
    if candidate.added:
        lines.append("Added " + ", ".join(map(quote, candidate.added)))
    if candidate.removed:
        lines.append("Removed " + ", ".join(map(quote, candidate.removed)))
    if candidate.rank_changes:
        lines.append(
            "Rank changes "
            + ", ".join(
                f"{quote(change.path)} {change.before} -> {change.after}"
                for change in candidate.rank_changes
            )
        )
    if candidate.trigger_changes:
        lines.append(
            "Trigger changes "
            + ", ".join(
                f"{quote(change.path)} {quote(change.before)} -> {quote(change.after)}"
                for change in candidate.trigger_changes
            )
        )
    if candidate.tier_changes:
        lines.append(
            "Tier changes "
            + ", ".join(
                f"{quote(change.path)} {change.before} -> {change.after}"
                for change in candidate.tier_changes
            )
        )
    return lines or ["No path or rank changes."]


def _context_lines(
    review: Review, quote: Callable[[str], str], format_tip: Callable[[str], str] = str
) -> list[str]:
    lines = [
        (
            f"{len(review.changed)} {quote(review.scope)} changed paths with "
            f"{review.eligible_commits} eligible historical commits."
        ),
        *review_revision_lines(
            review.scope,
            review.history_tip,
            review.reviewed_head,
            format_tip,
            review_base=review.review_base,
        ),
    ]
    if not review.changed:
        lines.append("No changed paths.")
    if review.focus_paths is not None:
        lines.append(
            "Focus patterns "
            + ", ".join(map(quote, review.focus_patterns))
            + f" matched {len(review.focus_paths)} changed paths."
        )
    if review.shallow:
        lines.append("Shallow clone. The available history limits the evidence.")
    return lines


def _previous_lines(review: Review, quote: Callable[[str], str]) -> list[str]:
    return [
        f"Earlier paths for {quote(path)} included {', '.join(map(quote, previous))}."
        for path, previous in sorted((review.previous_paths or {}).items())
        if previous
    ]


def _text_suggestions(review: Review) -> list[str]:
    return [
        f"{position}. {item.path!a} with {item.trigger!a} in "
        f"{item.together}/{item.trigger_commits} commits ({item.confidence:.0%}), "
        f"{item.lift:.2f}x baseline." + (" Broader suggestion." if item.broader else "")
        for position, item in enumerate(review.suggestions, 1)
    ] or ["No companion files matched the review settings."]


def render_review_comparison_text(
    comparison: ReviewComparison, *, policy_source: str | None = None
) -> str:
    """Show ranked recommendations and changes without terminal control bytes."""
    lines = [
        "Git Whatelse policy comparison",
        *_context_lines(comparison.baseline, ascii),
    ]
    if policy_source is not None:
        lines.append(f"Settings from {policy_source!a}.")
    lines.extend(["", "Baseline", *_policy_lines(comparison.baseline_policy, ascii)])
    lines.extend(_text_suggestions(comparison.baseline))
    lines.extend(_previous_lines(comparison.baseline, ascii))
    for candidate in comparison.candidates:
        lines.extend(
            [
                "",
                f"Policy {str(candidate.comparison_policy)!a}",
                *_policy_lines(candidate.policy, ascii),
                *_delta_lines(candidate, ascii),
            ]
        )
        if candidate.review.suggestions != comparison.baseline.suggestions:
            lines.extend(_text_suggestions(candidate.review))
        if candidate.review.previous_paths != comparison.baseline.previous_paths:
            lines.extend(_previous_lines(candidate.review, ascii))
    return "\n".join(lines).rstrip() + "\n"


def render_review_comparison_markdown(
    comparison: ReviewComparison,
    url: str | None = None,
    *,
    policy_source: str | None = None,
) -> str:
    """Share one comparison with escaped deltas and linked ranked evidence."""
    if url is not None:
        url = normalize_repository_url(url)
    lines = ["### Git Whatelse policy comparison", ""]
    lines.extend(
        _context_lines(
            comparison.baseline, code, lambda tip: commit_reference(tip, url)
        )
    )
    if policy_source is not None:
        lines.append(f"Settings from {code(policy_source)}.")
    lines.extend(
        ["", "#### Baseline", "", *_policy_lines(comparison.baseline_policy, code), ""]
    )
    lines.extend(suggestion_lines(comparison.baseline.suggestions, url, numbered=True))
    if not comparison.baseline.suggestions:
        lines.append("No companion files matched the review settings.")
    lines.extend(_previous_lines(comparison.baseline, code))
    for candidate in comparison.candidates:
        lines.extend(
            [
                "",
                f"#### Policy {code(str(candidate.comparison_policy))}",
                "",
                *_policy_lines(candidate.policy, code),
                "",
                *_delta_lines(candidate, code),
                "",
            ]
        )
        if candidate.review.suggestions != comparison.baseline.suggestions:
            if candidate.review.suggestions:
                lines.extend(
                    suggestion_lines(candidate.review.suggestions, url, numbered=True)
                )
            else:
                lines.append("No companion files matched the review settings.")
        if candidate.review.previous_paths != comparison.baseline.previous_paths:
            lines.extend(_previous_lines(candidate.review, code))
    return "\n".join(lines).rstrip() + "\n"
