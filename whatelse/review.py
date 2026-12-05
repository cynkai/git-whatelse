"""Collect the same repository snapshot for review and explanation."""

from __future__ import annotations

from dataclasses import dataclass

from .analysis import Commit, Settings, Suggestion, rank
from .git_changes import PathChange
from .lineage import project_history
from .path_patterns import PathPatterns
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
    focus_patterns: tuple[str, ...] = ()
    focus_paths: list[str] | None = None
    reviewed_head: str | None = None
    review_base: str | None = None


@dataclass(frozen=True, slots=True)
class ReviewSnapshot:
    scope: str
    history_tip: str | None
    shallow: bool
    changed: set[str]
    candidates: set[str]
    history: list[Commit]
    previous_paths: dict[str, list[str]] | None
    reviewed_head: str | None = None
    review_base: str | None = None

    def eligible_count(self, max_files: int) -> int:
        return sum(0 < commit.edit_count <= max_files for commit in self.history)

    def focused_paths(self, patterns: tuple[str, ...]) -> set[str] | None:
        if not patterns:
            return None
        matcher = PathPatterns(patterns)
        return {path for path in self.changed if matcher.matches(path)}

    def aliases_for(self, paths: set[str]) -> dict[str, list[str]] | None:
        if self.previous_paths is None:
            return None
        return {
            path: self.previous_paths[path]
            for path in sorted(paths & self.previous_paths.keys())
        }

    def review(
        self, settings: Settings, *, focus_patterns: tuple[str, ...] = ()
    ) -> Review:
        """Rank one policy against this snapshot without collecting Git state again."""
        focused = self.focused_paths(focus_patterns)
        suggestions = rank(
            self.history,
            self.changed,
            self.candidates,
            settings,
            triggers=focused,
        )
        displayed = self.changed | {item.path for item in suggestions}
        return Review(
            self.scope,
            self.history_tip,
            self.eligible_count(settings.max_files),
            self.shallow,
            sorted(self.changed),
            suggestions,
            self.aliases_for(displayed),
            focus_patterns=focus_patterns,
            focus_paths=None if focused is None else sorted(focused),
            reviewed_head=self.reviewed_head,
            review_base=self.review_base,
        )


def _changed_paths(changes: tuple[PathChange, ...]) -> set[str]:
    """Include both sides of a rename in the changed paths."""
    paths = {change.path for change in changes}
    paths.update(change.old_path for change in changes if change.old_path is not None)
    return paths


def collect_review(
    repo: Repository,
    limit: int,
    base: str | None,
    *,
    head: str | None = None,
    worktree: bool = False,
    follow_renames: bool = False,
) -> ReviewSnapshot:
    if head is not None and (base is None or worktree):
        raise GitError(
            "An explicit review head requires a committed branch comparison."
        )
    worktree_snapshot = None
    head_oid = None
    review_base = None
    delta: tuple[PathChange, ...] = ()
    if base is None:
        tip = repo.head()
        if worktree:
            worktree_snapshot = repo.worktree_snapshot()
            changed = worktree_snapshot.changed
        elif follow_renames and tip:
            delta = repo.staged_changes(base_oid=tip)
            changed = _changed_paths(delta)
        else:
            changed = repo.staged(base_oid=tip or repo.empty_tree())
        candidates = repo.tracked()
        if follow_renames and not worktree and tip:
            candidates.difference_update(repo.intent_to_add(base_oid=tip))
        scope = "worktree" if worktree else "staged"
    else:
        head_oid = repo.head() if head is None else repo.resolve_revision(head)
        if head_oid is None:
            raise GitError(
                "HEAD did not point to a commit when the branch review began."
            )
        review_base = repo.resolve_revision(base)
        tip = repo.merge_base(review_base, head_oid=head_oid)
        if follow_renames:
            delta = repo.branch_path_changes(tip, head_oid=head_oid)
            changed = _changed_paths(delta)
        else:
            changed = repo.branch_changes(tip, head_oid=head_oid)
        candidates = repo.head_paths(head_oid=head_oid)
        scope = "branch"

    bridge: list[tuple[PathChange, ...]] | None = None
    if worktree_snapshot is not None:
        if follow_renames and tip:
            # Intent-to-add paths acquire lineage only through a recognized move.
            candidates.difference_update(worktree_snapshot.intent_to_add)
            delta = repo.staged_changes(base_oid=tip)
            staged_deletions = {change.path for change in delta if change.kind == "D"}
            staged_additions = {change.path for change in delta if change.kind == "A"}
            moves = repo.worktree_moves(
                worktree_snapshot,
                staged_deletions=staged_deletions,
                staged_additions=staged_additions,
            )
            if moves:
                candidates.update(move.path for move in moves)
                bridge = [moves, delta]
        # Git status resolves HEAD independently of the pinned history below.
        if repo.head() != tip:
            raise GitError(
                "HEAD changed while reading the working tree. Retry the review."
            )

    previous_paths: dict[str, list[str]] | None = {} if follow_renames else None
    if follow_renames and tip:
        if base is not None:
            bridge = repo.branch_rename_deltas(tip, limit, head_oid=head_oid)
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

    return ReviewSnapshot(
        scope,
        tip,
        repo.shallow(),
        changed,
        candidates,
        history,
        previous_paths,
        reviewed_head=head_oid,
        review_base=review_base,
    )


def inspect_diff(
    repo: Repository,
    settings: Settings,
    limit: int,
    base: str | None,
    *,
    head: str | None = None,
    worktree: bool = False,
    follow_renames: bool = False,
    focus_patterns: tuple[str, ...] = (),
) -> Review:
    snapshot = collect_review(
        repo, limit, base, head=head, worktree=worktree, follow_renames=follow_renames
    )
    return snapshot.review(settings, focus_patterns=focus_patterns)
