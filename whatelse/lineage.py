"""Project first-parent edits onto the file paths used by the current review."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from .analysis import Commit
from .git_changes import ChangeCommit, PathChange


@dataclass(frozen=True, slots=True)
class ProjectedHistory:
    commits: list[Commit]
    previous_paths: dict[str, list[str]]


@dataclass(frozen=True, slots=True)
class _ProjectionCommit:
    oid: str
    edits: frozenset[str]
    transitions: tuple[PathChange, ...]


def prepare_history(history: Iterable[ChangeCommit]) -> Iterator[_ProjectionCommit]:
    """Separate static edit counts and identity transitions from each projection."""
    for commit in history:
        yield _ProjectionCommit(
            commit.oid,
            frozenset(change.path for change in commit.changes if change.kind != "R"),
            tuple(
                change
                for change in commit.changes
                if change.kind in ("A", "R") or change.old_path is not None
            ),
        )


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
    return _project_history(history, tracked, current_diff, branch_deltas=branch_deltas)


def project_prepared_history(
    history: Iterable[_ProjectionCommit],
    tracked: set[str],
    current_diff: tuple[PathChange, ...],
    *,
    branch_deltas: list[tuple[PathChange, ...]] | None = None,
) -> ProjectedHistory:
    """Project prepared rows with a fresh identity map for this parent snapshot."""
    return _project_history(
        (), tracked, current_diff, branch_deltas=branch_deltas, prepared=history
    )


def _project_history(
    history: Iterable[ChangeCommit],
    tracked: set[str],
    current_diff: tuple[PathChange, ...],
    *,
    branch_deltas: list[tuple[PathChange, ...]] | None,
    prepared: Iterable[_ProjectionCommit] | None = None,
) -> ProjectedHistory:
    """Share identity setup while keeping one-shot reviews free of preparation."""
    active = {path: path for path in tracked}
    previous_paths: dict[str, list[str]] = {}
    for changes in (current_diff,) if branch_deltas is None else branch_deltas:
        _rewind(active, changes, previous_paths)
    # Removed paths can trigger under their base names unless a current file
    # occupies that name. Preserve any identity already traced through a move.
    for change in current_diff:
        if change.kind == "D" and change.path not in tracked:
            active.setdefault(change.path, change.path)

    projected: list[Commit] = []
    # Exact moves supply lineage only. Count all remaining edits before
    # projecting so retired paths still count toward the bulk limit.
    if prepared is None:
        for commit in history:
            edits = {change.path for change in commit.changes if change.kind != "R"}
            labels = frozenset(active[path] for path in edits if path in active)
            projected.append(Commit(commit.oid, labels, total_edits=len(edits)))
            _rewind(active, commit.changes, previous_paths)
    else:
        for row in prepared:
            labels = frozenset(active[path] for path in row.edits if path in active)
            projected.append(Commit(row.oid, labels, total_edits=len(row.edits)))
            if row.transitions:
                _rewind(active, row.transitions, previous_paths)
    return ProjectedHistory(projected, previous_paths)
