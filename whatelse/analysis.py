"""Rank possible companion files from co-changes in local Git history."""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from heapq import nsmallest

from .path_patterns import PathPatterns


@dataclass(frozen=True, slots=True)
class Commit:
    oid: str
    paths: frozenset[str]
    total_edits: int | None = None

    @property
    def edit_count(self) -> int:
        """Include paths outside the active set when history is projected."""
        return len(self.paths) if self.total_edits is None else self.total_edits


@dataclass(frozen=True, slots=True)
class Settings:
    min_support: int = 3
    min_confidence: float = 0.6
    min_lift: float = 1.2
    max_files: int = 25
    top: int = 3
    broader: bool = False
    exclude_suggestions: tuple[str, ...] = ()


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
    broader: bool = False


@dataclass(frozen=True, slots=True)
class ReplayTrial:
    """One hidden path and the predictions made using its earlier history."""

    oid: str
    hidden: str
    visible: tuple[str, ...]
    suggestions: tuple[str, ...]
    frequency: tuple[str, ...]
    seen_in_history: bool
    hidden_excluded: bool = False
    training_commits: int = 0
    eligible_training_commits: int = 0


@dataclass(frozen=True, slots=True)
class Replay:
    """Count coverage and top-K recoveries for both predictors on the same trials."""

    trials: int
    covered: int
    hits: int
    frequency_hits: int = 0
    frequency_covered: int = 0
    details: tuple[ReplayTrial, ...] | None = None
    excluded_hidden: int = 0


class ReplayRangeError(ValueError):
    """A fixed replay window or skipped trial count is outside its valid range."""


def _order(suggestion: Suggestion) -> tuple[float, int, float, str, str]:
    return (
        -suggestion.confidence,
        -suggestion.together,
        -suggestion.lift,
        suggestion.path,
        suggestion.trigger,
    )


def _broader_order(suggestion: Suggestion) -> tuple[float, int, float, str, str]:
    """Include five prior observations at the path's overall change rate."""
    frequency = suggestion.candidate_commits / suggestion.eligible_commits
    adjusted = (suggestion.together + 5 * frequency) / (suggestion.trigger_commits + 5)
    return (
        -adjusted,
        -suggestion.together,
        -suggestion.lift,
        suggestion.path,
        suggestion.trigger,
    )


class _History:
    """Index eligible commits incrementally, oldest first, for use during replay."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.exclusions = PathPatterns(settings.exclude_suggestions)
        self._excluded: dict[str, bool] = {}
        self.by_path: dict[str, deque[Commit]] = defaultdict(deque)
        self.total = 0

    def _eligible(self, commit: Commit) -> bool:
        return 0 < commit.edit_count <= self.settings.max_files

    def add(self, commit: Commit) -> None:
        if self._eligible(commit):
            self.total += 1
            for path in commit.paths:
                self.by_path[path].append(commit)

    def drop_oldest(self, commit: Commit) -> None:
        """Remove the oldest in-window commit from the paths it indexed."""
        if self._eligible(commit):
            self.total -= 1
            for path in commit.paths:
                history = self.by_path[path]
                history.popleft()
                if not history:
                    del self.by_path[path]

    def excludes(self, path: str) -> bool:
        """Test a path against the output policy without changing the index."""
        if not self.settings.exclude_suggestions:
            return False
        if path not in self._excluded:
            self._excluded[path] = self.exclusions.matches(path)
        return self._excluded[path]

    def frequent_paths(self, visible: set[str]) -> list[str]:
        """Pick frequent output candidates, breaking ties lexically."""
        return nsmallest(
            self.settings.top,
            (
                path
                for path in self.by_path
                if path not in visible and not self.excludes(path)
            ),
            key=lambda path: (-len(self.by_path[path]), path),
        )

    def suggestions(
        self, changed: set[str], candidates: set[str] | None
    ) -> list[Suggestion]:
        best: dict[str, Suggestion] = {}
        additional: dict[str, Suggestion] = {}
        support_floor = (
            min(2, self.settings.min_support)
            if self.settings.broader
            else self.settings.min_support
        )
        for trigger in changed:
            commits = self.by_path.get(trigger)
            if commits is None or len(commits) < support_floor:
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
                if together < support_floor or self.excludes(path):
                    continue
                candidate_commits = len(self.by_path[path])
                confidence = together / len(commits)
                lift = (together * self.total) / (len(commits) * candidate_commits)
                if lift < self.settings.min_lift:
                    continue
                primary = (
                    together >= self.settings.min_support
                    and confidence >= self.settings.min_confidence
                )
                if not primary and not (
                    self.settings.broader and together >= 2 and confidence >= 0.20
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
                    broader=not primary,
                )
                group, order = (
                    (best, _order) if primary else (additional, _broader_order)
                )
                if path not in group or order(suggestion) < order(group[path]):
                    group[path] = suggestion

        shortlist = sorted(best.values(), key=_order)[: self.settings.top]
        open_slots = self.settings.top - len(shortlist)
        if self.settings.broader and open_slots:
            shortlist.extend(
                nsmallest(
                    open_slots,
                    (item for path, item in additional.items() if path not in best),
                    key=_broader_order,
                )
            )
        return shortlist


def rank(
    history: Sequence[Commit],
    changed: set[str],
    candidates: set[str] | None,
    settings: Settings,
) -> list[Suggestion]:
    """Rank from newest-first history, choosing one winning trigger per candidate.

    Prefer higher confidence, support, then lift. Break ties by candidate path,
    then trigger path, in ascending lexical order. With broader ranking, fill
    unused slots with weaker associations ordered by adjusted confidence.
    Exclusions limit output candidates without affecting their scoring history.
    """
    if not changed or (candidates is not None and not candidates):
        return []
    index = _History(settings)
    for commit in reversed(history):
        index.add(commit)
    return index.suggestions(changed, candidates)


def replay(
    history: Sequence[Commit],
    settings: Settings,
    count: int,
    *,
    details: bool = False,
    lookback: int | None = None,
    skip_trials: int = 0,
) -> Replay:
    """Hide one path in each of the latest eligible multi-path commits.

    Score against entries strictly older in the supplied newest-first ordering.
    Every trial counts, including those with new or excluded hidden paths, or
    no predictions. Output candidates are previously observed non-excluded paths.
    With lookback, each trial uses exactly that many earlier raw records and
    commits without a full window are ineligible. Skip counts otherwise eligible
    trials from newest to oldest. Trial details follow that same order.
    """
    if lookback is not None and lookback <= 0:
        raise ReplayRangeError("Replay lookback must be positive.")
    if skip_trials < 0:
        raise ReplayRangeError("Skipped replay trials must be nonnegative.")

    selected: set[int] = set()
    for position in range(len(history) - (lookback or 0)):
        if len(selected) >= count:
            break
        if 2 <= len(history[position].paths) <= settings.max_files:
            if skip_trials:
                skip_trials -= 1
            else:
                selected.add(position)

    if not selected:
        return Replay(trials=0, covered=0, hits=0, details=() if details else None)

    index = _History(settings)
    covered = hits = excluded_hidden = 0
    frequency_covered = frequency_hits = 0
    trials: list[ReplayTrial] = []
    oldest_trial = max(selected)
    oldest_record = len(history) - 1 if lookback is None else oldest_trial + lookback
    for position in range(oldest_record, min(selected) - 1, -1):
        commit = history[position]
        if position in selected:
            paths = sorted(commit.paths)
            digest = hashlib.sha256(commit.oid.encode("ascii")).digest()
            hidden = paths[int.from_bytes(digest, "big") % len(paths)]
            hidden_excluded = index.excludes(hidden)
            excluded_hidden += hidden_excluded
            visible = set(commit.paths) - {hidden}
            suggestions = index.suggestions(visible, None)
            covered += bool(suggestions)
            hits += any(item.path == hidden for item in suggestions)
            frequent = index.frequent_paths(visible)
            frequency_covered += bool(frequent)
            frequency_hits += hidden in frequent
            if details:
                trials.append(
                    ReplayTrial(
                        oid=commit.oid,
                        hidden=hidden,
                        visible=tuple(path for path in paths if path != hidden),
                        suggestions=tuple(item.path for item in suggestions),
                        frequency=tuple(frequent),
                        seen_in_history=hidden in index.by_path,
                        hidden_excluded=hidden_excluded,
                        training_commits=(
                            len(history) - position - 1
                            if lookback is None
                            else lookback
                        ),
                        eligible_training_commits=index.total,
                    )
                )
        if lookback is not None and position <= oldest_trial:
            index.drop_oldest(history[position + lookback])
        index.add(commit)
    return Replay(
        trials=len(selected),
        covered=covered,
        hits=hits,
        frequency_hits=frequency_hits,
        frequency_covered=frequency_covered,
        details=tuple(reversed(trials)) if details else None,
        excluded_hidden=excluded_hidden,
    )
