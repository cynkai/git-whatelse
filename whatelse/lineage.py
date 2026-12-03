"""Project first-parent edits onto the file paths used by the current review."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .analysis import Commit
from .git_changes import ChangeCommit, PathChange


@dataclass(frozen=True, slots=True)
class ProjectedHistory:
    commits: list[Commit]
    previous_paths: dict[str, list[str]]


def _rewind(
    active: dict[str, str],
    changes: tuple[PathChange, ...],
    previous_paths: dict[str, list[str]],
) -> None:
    # Resolve all moves against the same child snapshot before altering it.
    moves: list[tuple[str, str]] = []
    for change in changes:
        if (
            change.old_path is not None
            and (label := active.get(change.path)) is not None
        ):
            moves.append((change.old_path, label))
    for change in changes:
        if change.kind in ("A", "R"):
            active.pop(change.path, None)
        if change.old_path is not None:
            active.pop(change.old_path, None)
    for old_path, label in moves:
        active[old_path] = label
        if old_path != label:
            earlier = previous_paths.setdefault(label, [])
            if old_path not in earlier:
                earlier.append(old_path)


def project_history(
    history: Iterable[ChangeCommit],
    tracked: set[str],
    current_diff: tuple[PathChange, ...],
    *,
    branch_deltas: list[tuple[PathChange, ...]] | None = None,
) -> ProjectedHistory:
    """Carry current identities backwards, stopping at each file's creation."""
    active = {path: path for path in tracked}
    previous_paths: dict[str, list[str]] = {}
    for changes in (current_diff,) if branch_deltas is None else branch_deltas:
        _rewind(active, changes, previous_paths)
    # Paths removed by the review can still trigger a check under their base name.
    # Preserve any identity already traced through a move and subsequent edit.
    for change in current_diff:
        if change.kind == "D":
            active.setdefault(change.path, change.path)

    projected: list[Commit] = []
    for commit in history:
        # Exact moves supply lineage only. Count all remaining edits before
        # projecting so retired paths still count toward the bulk limit.
        edits = {change.path for change in commit.changes if change.kind != "R"}
        labels = frozenset(active[path] for path in edits if path in active)
        projected.append(Commit(commit.oid, labels, total_edits=len(edits)))
        _rewind(active, commit.changes, previous_paths)
    return ProjectedHistory(projected, previous_paths)
