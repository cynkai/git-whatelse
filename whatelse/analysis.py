"""Rank possible companion files from co-changes in local Git history."""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from heapq import nsmallest


@dataclass(frozen=True, slots=True)
class Commit:
    oid: str
    paths: frozenset[str]


@dataclass(frozen=True, slots=True)
class Settings:
    min_support: int = 3
    min_confidence: float = 0.6
    min_lift: float = 1.2
    max_files: int = 25
    top: int = 3


@dataclass(frozen=True, slots=True)
class Suggestion:
    path: str
    trigger: str
    together: int
    trigger_commits: int
    candidate_commits: int
    eligible_commits: int
    confidence: float
    lift: float
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Replay:
    """Count coverage and top-K recoveries for both predictors on the same trials."""

    trials: int
    covered: int
    hits: int
    frequency_hits: int = 0
    frequency_covered: int = 0


def _order(suggestion: Suggestion) -> tuple[float, int, float, str, str]:
    return (
        -suggestion.confidence,
        -suggestion.together,
        -suggestion.lift,
        suggestion.path,
        suggestion.trigger,
    )


class _History:
    """Index eligible commits incrementally, oldest first, for use during replay."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.by_path: dict[str, list[Commit]] = defaultdict(list)
        self.total = 0

    def add(self, commit: Commit) -> None:
        if 0 < len(commit.paths) <= self.settings.max_files:
            self.total += 1
            for path in commit.paths:
                self.by_path[path].append(commit)

    def frequent_paths(self, visible: set[str]) -> list[str]:
        """Pick frequent paths outside the visible set, breaking ties lexically."""
        return nsmallest(
            self.settings.top,
            (path for path in self.by_path if path not in visible),
            key=lambda path: (-len(self.by_path[path]), path),
        )

    def suggestions(
        self, changed: set[str], candidates: set[str] | None
    ) -> list[Suggestion]:
        best: dict[str, Suggestion] = {}
        for trigger in changed:
            commits = self.by_path.get(trigger, [])
            if len(commits) < self.settings.min_support:
                continue
            counts: Counter[str] = Counter()
            evidence: dict[str, list[str]] = defaultdict(list)
            for commit in reversed(commits):
                for path in commit.paths - changed:
                    if candidates is not None and path not in candidates:
                        continue
                    counts[path] += 1
                    if counts[path] <= 3:
                        evidence[path].append(commit.oid)

            for path, together in counts.items():
                if together < self.settings.min_support:
                    continue
                candidate_commits = len(self.by_path[path])
                confidence = together / len(commits)
                lift = (together * self.total) / (len(commits) * candidate_commits)
                if (
                    confidence < self.settings.min_confidence
                    or lift < self.settings.min_lift
                ):
                    continue
                suggestion = Suggestion(
                    path=path,
                    trigger=trigger,
                    together=together,
                    trigger_commits=len(commits),
                    candidate_commits=candidate_commits,
                    eligible_commits=self.total,
                    confidence=confidence,
                    lift=lift,
                    evidence=tuple(evidence[path]),
                )
                if path not in best or _order(suggestion) < _order(best[path]):
                    best[path] = suggestion
        return sorted(best.values(), key=_order)[: self.settings.top]


def rank(
    history: Sequence[Commit],
    changed: set[str],
    candidates: set[str] | None,
    settings: Settings,
) -> list[Suggestion]:
    """Rank from newest-first history, choosing one winning trigger per candidate.

    Prefer higher confidence, support, then lift. Break ties by candidate path,
    then trigger path, in ascending lexical order. Each commit counts once.
    """
    if not changed or (candidates is not None and not candidates):
        return []
    index = _History(settings)
    for commit in reversed(history):
        index.add(commit)
    return index.suggestions(changed, candidates)


def replay(history: Sequence[Commit], settings: Settings, count: int) -> Replay:
    """Hide one path in each of the latest eligible multi-path commits.

    Score against entries strictly older in the supplied newest-first ordering.
    Every trial counts, including those with new paths or no predictions. The
    historical candidate pool consists of every previously observed path.
    """
    selected: set[int] = set()
    for position, commit in enumerate(history):
        if len(selected) >= count:
            break
        if 2 <= len(commit.paths) <= settings.max_files:
            selected.add(position)

    if not selected:
        return Replay(trials=0, covered=0, hits=0)

    index = _History(settings)
    covered = hits = 0
    frequency_covered = frequency_hits = 0
    for position in range(len(history) - 1, -1, -1):
        commit = history[position]
        if position in selected:
            paths = sorted(commit.paths)
            digest = hashlib.sha256(commit.oid.encode("ascii")).digest()
            hidden = paths[int.from_bytes(digest, "big") % len(paths)]
            visible = set(commit.paths) - {hidden}
            suggestions = index.suggestions(visible, None)
            covered += bool(suggestions)
            hits += any(item.path == hidden for item in suggestions)
            frequent = index.frequent_paths(visible)
            frequency_covered += bool(frequent)
            frequency_hits += hidden in frequent
        index.add(commit)
    return Replay(
        trials=len(selected),
        covered=covered,
        hits=hits,
        frequency_hits=frequency_hits,
        frequency_covered=frequency_covered,
    )
