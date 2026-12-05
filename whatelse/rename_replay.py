"""Replay raw changes while projecting only the history before each trial."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Final

from .analysis import Commit, Replay, Settings, replay
from .git_changes import ChangeCommit
from .lineage import prepare_history, project_prepared_history

TrainingProjector = Callable[[int, int, frozenset[str]], Sequence[Commit]]
_PROJECTION_CACHE_BUDGET: Final = 50_000


def _raw_commit(commit: ChangeCommit) -> Commit:
    """Restore no-renames path sampling and lifecycle transitions."""
    paths: set[str] = set()
    additions: set[str] = set()
    removals: set[str] = set()
    for change in commit.changes:
        paths.add(change.path)
        if change.kind == "R":
            if change.old_path is None:
                message = "A rename must include its original path."
                raise ValueError(message)
            paths.add(change.old_path)
            additions.add(change.path)
            removals.add(change.old_path)
        if change.kind == "A":
            additions.add(change.path)
        if change.kind == "D":
            removals.add(change.path)
    return Commit(
        commit.oid,
        frozenset(paths),
        additions=frozenset(additions),
        removals=frozenset(removals),
    )


def _training_projector(
    history: Sequence[ChangeCommit], *, cache_windows: bool = False
) -> TrainingProjector:
    """Prepare rename history, optionally retaining a bounded set of trial windows."""
    prepared = list(prepare_history(history))

    def project(start: int, stop: int, parent_paths: frozenset[str]) -> list[Commit]:
        return project_prepared_history(
            prepared[start:stop], set(parent_paths), ()
        ).commits

    if not cache_windows:
        return project

    windows: dict[tuple[int, int, frozenset[str]], tuple[Commit, ...]] = {}
    remaining = _PROJECTION_CACHE_BUDGET

    def reuse(start: int, stop: int, parent_paths: frozenset[str]) -> Sequence[Commit]:
        nonlocal remaining
        key = (start, stop, parent_paths)
        if (cached := windows.get(key)) is not None:
            return cached
        rows = project(start, stop, parent_paths)
        # Count the entry, its parent paths, and the projected rows and path labels.
        size = 1 + len(parent_paths) + len(rows)
        if size <= remaining:
            size += sum(len(row.paths) for row in rows)
            if size <= remaining:
                stored = tuple(rows)
                windows[key] = stored
                remaining -= size
                return stored
        return rows

    return reuse


def replay_with_renames(
    history: Sequence[ChangeCommit],
    settings: Settings,
    count: int,
    *,
    tracked_at_tip: set[str],
    details: bool = False,
    lookback: int | None = None,
    skip_trials: int = 0,
    focus_patterns: tuple[str, ...] = (),
    focus_triggers: bool = False,
    hidden_path_patterns: tuple[str, ...] = (),
    diagnose: bool = False,
    diagnostic_evidence: bool = True,
    top_curve: tuple[int, ...] = (),
    project_training: TrainingProjector | None = None,
) -> Replay:
    """Project each earlier training window onto that trial's parent paths."""
    raw = [_raw_commit(commit) for commit in history]
    # Projection and ranking only consult paths from the loaded history.
    # Keep both spellings of each rename and skip untouched tree paths.
    relevant_tracked = tracked_at_tip.intersection(
        path for commit in raw for path in commit.paths
    )

    return replay(
        raw,
        settings,
        count,
        tracked_at_tip=relevant_tracked,
        details=details,
        lookback=lookback,
        skip_trials=skip_trials,
        project_training=project_training
        if project_training is not None
        else _training_projector(history),
        focus_patterns=focus_patterns,
        focus_triggers=focus_triggers,
        hidden_path_patterns=hidden_path_patterns,
        diagnose=diagnose,
        diagnostic_evidence=diagnostic_evidence,
        top_curve=top_curve,
    )
