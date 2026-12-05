"""Rank possible companion files from co-changes in local Git history."""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from heapq import nsmallest
from typing import Final, Literal

from .path_patterns import PathPatterns

BroaderRanking = Literal["pair-confidence", "similar-commits"]
BROADER_RANKINGS: Final[tuple[BroaderRanking, ...]] = (
    "pair-confidence",
    "similar-commits",
)
DEFAULT_BROADER_RANKING: Final[BroaderRanking] = "similar-commits"
# Reports name a broader ranking only when it is not the default.
BROADER_RANKING_LABELS: Final[dict[BroaderRanking, str]] = {
    "pair-confidence": "pair confidence",
    "similar-commits": "similar earlier commits",
}
BROADER_MIN_SUPPORT: Final = 2
BROADER_MIN_CONFIDENCE: Final = 0.20
# Chosen on the 420 development trials in docs/benchmark.md before the
# 420 held-out trials were scored with it, then checked on 600 trials from
# five repositories that played no part in choosing it.
BROADER_MIN_SIMILARITY: Final = 0.075


@dataclass(frozen=True, slots=True)
class Commit:
    oid: str
    paths: frozenset[str]
    total_edits: int | None = None
    additions: frozenset[str] = frozenset()
    removals: frozenset[str] = frozenset()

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
    include_suggestions: tuple[str, ...] = ()
    broader_ranking: BroaderRanking = DEFAULT_BROADER_RANKING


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


ExplanationStatus = Literal[
    "no_changes",
    "already_changed",
    "no_matching_changes",
    "untracked",
    "excluded",
    "outside_inclusions",
    "no_cochanges",
    "below_threshold",
    "outside_top",
    "recommended",
]


@dataclass(frozen=True, slots=True)
class TriggerExplanation:
    """One changed path's evidence for the explained candidate."""

    trigger: str
    status: Literal["primary", "broader", "below_threshold", "no_cochanges"]
    trigger_commits: int
    suggestion: Suggestion | None = None
    failed_thresholds: tuple[str, ...] = ()
    failed_broader_thresholds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Explanation:
    """The outcome for a single candidate in the current review."""

    status: ExplanationStatus
    suggestion: Suggestion | None = None
    rank: int | None = None
    failed_thresholds: tuple[str, ...] = ()
    matched_patterns: tuple[str, ...] = ()
    trigger_details: tuple[TriggerExplanation, ...] | None = None
    similarity: float | None = None
    qualified_rank: int | None = None
    candidate_commits: int | None = None
    failed_broader_thresholds: tuple[str, ...] = ()


ReplayStatus = Literal[
    "recommended",
    "untracked",
    "excluded",
    "outside_inclusions",
    "unseen_in_history",
    "no_cochanges",
    "below_threshold",
    "outside_top",
]

REPLAY_STATUSES: Final[tuple[ReplayStatus, ...]] = (
    "recommended",
    "untracked",
    "excluded",
    "outside_inclusions",
    "unseen_in_history",
    "no_cochanges",
    "below_threshold",
    "outside_top",
)


@dataclass(frozen=True, slots=True)
class ReplayEvidence:
    """The hidden path's winning or closest failed pair in its training history."""

    suggestion: Suggestion
    rank: int | None
    failed_primary_thresholds: tuple[str, ...]
    similarity: float | None = None
    failed_broader_thresholds: tuple[str, ...] = ()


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
    hidden_tracked: bool | None = None
    hidden_outside_inclusions: bool = False
    hidden_status: ReplayStatus | None = None
    hidden_evidence: ReplayEvidence | None = None


@dataclass(frozen=True, slots=True)
class ReplayTopPoint:
    """Recovery, coverage, and suggestion counts at one replay output budget."""

    top: int
    hits: int
    covered: int
    suggestions: int
    frequency_hits: int
    frequency_covered: int
    frequency_suggestions: int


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
    untracked_hidden: int = 0
    outside_inclusions_hidden: int = 0
    diagnostics: dict[ReplayStatus, int] | None = None
    top_curve: tuple[ReplayTopPoint, ...] = ()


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


def _similar_order(
    similarity: Mapping[str, float],
) -> Callable[[Suggestion], tuple[float, int, float, str, str]]:
    """Order broader candidates by their score across the whole change."""

    def key(suggestion: Suggestion) -> tuple[float, int, float, str, str]:
        return (
            -similarity[suggestion.path],
            -suggestion.together,
            -suggestion.lift,
            suggestion.path,
            suggestion.trigger,
        )

    return key


@dataclass(frozen=True, slots=True)
class _Qualifying:
    primary: dict[str, Suggestion]
    broader: dict[str, Suggestion]
    broader_key: Callable[[Suggestion], tuple[float, int, float, str, str]] = (
        _broader_order
    )
    similarity: Mapping[str, float] | None = None

    def position(self, path: str) -> tuple[Suggestion, int] | None:
        """Locate one candidate in the full ordering without sorting it again."""
        primary = self.primary.get(path)
        if primary is not None:
            key = _order(primary)
            return primary, 1 + sum(
                _order(item) < key for item in self.primary.values()
            )
        broader = self.broader.get(path)
        if broader is None:
            return None
        key = self.broader_key(broader)
        position = (
            1
            + len(self.primary)
            + sum(
                self.broader_key(item) < key
                for candidate, item in self.broader.items()
                if candidate not in self.primary
            )
        )
        return broader, position

    def shortlist(self, top: int) -> list[Suggestion]:
        """Apply the same primary-first limit for reviews and replays."""
        result = sorted(self.primary.values(), key=_order)[:top]
        if self.broader and len(result) < top:
            result.extend(
                nsmallest(
                    top - len(result),
                    (
                        item
                        for path, item in self.broader.items()
                        if path not in self.primary
                    ),
                    key=self.broader_key,
                )
            )
        return result


class _History:
    """Index eligible commits incrementally, oldest first, for use during replay."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.exclusions = PathPatterns(settings.exclude_suggestions)
        self._excluded: dict[str, bool] = {}
        self.inclusions = PathPatterns(settings.include_suggestions)
        self._included: dict[str, bool] = {}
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

    def includes(self, path: str) -> bool:
        """Match the optional output allowlist without changing scoring history."""
        if not self.settings.include_suggestions:
            return True
        if path not in self._included:
            self._included[path] = self.inclusions.matches(path)
        return self._included[path]

    def frequent_paths(
        self,
        visible: set[str],
        candidates: set[str] | None,
        *,
        top: int | None = None,
    ) -> list[str]:
        """Pick frequent output candidates, breaking ties lexically."""
        return nsmallest(
            self.settings.top if top is None else top,
            (
                path
                for path in self.by_path
                if path not in visible
                and (candidates is None or path in candidates)
                and not self.excludes(path)
                and self.includes(path)
            ),
            key=lambda path: (-len(self.by_path[path]), path),
        )

    def similarity(self, changed: set[str], triggers: set[str]) -> dict[str, float]:
        """Score candidates by how often they changed in commits like this one.

        Every eligible commit that touched a trigger counts once, with weight
        overlap squared over its edit count: commits sharing more triggers
        count more and bulk commits count less. A candidate's score is its
        weighted share of those commits. One extra weighted commit at the
        candidate's overall change rate tempers small samples.
        """
        weights: defaultdict[str, float] = defaultdict(float)
        total = 0.0
        seen: set[str] = set()
        # Sorted triggers and the indexed commit order fix the summation order.
        for trigger in sorted(triggers):
            for commit in self.by_path.get(trigger, ()):
                if commit.oid in seen:
                    continue
                seen.add(commit.oid)
                overlap = len(commit.paths & triggers)
                weight = overlap * overlap / commit.edit_count
                total += weight
                for path in commit.paths - changed:
                    weights[path] += weight
        return {
            path: (weight + len(self.by_path[path]) / self.total) / (total + 1)
            for path, weight in weights.items()
        }

    def _broader_similarity(
        self, changed: set[str], triggers: set[str] | None
    ) -> dict[str, float] | None:
        """Return similar-commit scores only when they decide broader results."""
        if not (
            self.settings.broader and self.settings.broader_ranking == "similar-commits"
        ):
            return None
        return self.similarity(changed, changed if triggers is None else triggers)

    def _scored_pairs(
        self,
        changed: set[str],
        candidates: set[str] | None,
        *,
        triggers: set[str] | None = None,
        include_failed: bool = False,
        similarity: Mapping[str, float] | None = None,
    ) -> Iterator[Suggestion]:
        """Score observed pairs with the same counts and evidence for each mode.

        With similarity scores, a broader pair needs its candidate's score
        instead of 20% pair confidence.
        """
        support_floor = 1 if include_failed else self.settings.min_support
        if self.settings.broader:
            support_floor = min(BROADER_MIN_SUPPORT, support_floor)
        for trigger in changed if triggers is None else triggers:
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
                if (
                    together < support_floor
                    or self.excludes(path)
                    or not self.includes(path)
                ):
                    continue
                candidate_commits = len(self.by_path[path])
                confidence = together / len(commits)
                lift = (together * self.total) / (len(commits) * candidate_commits)
                enough_support, enough_confidence, enough_lift = self._primary_gates(
                    together, confidence, lift
                )
                primary = enough_support and enough_confidence and enough_lift
                broader = (
                    not primary
                    and self.settings.broader
                    and all(
                        self._broader_gates(
                            together,
                            confidence,
                            enough_lift,
                            None if similarity is None else similarity.get(path, 0.0),
                        )
                    )
                )
                if not (primary or broader or include_failed):
                    continue
                yield Suggestion(
                    path=path,
                    trigger=trigger,
                    together=together,
                    trigger_commits=len(commits),
                    candidate_commits=candidate_commits,
                    eligible_commits=self.total,
                    confidence=confidence,
                    lift=lift,
                    evidence=tuple(evidence[path]),
                    broader=broader,
                )

    def _primary_gates(
        self, together: int, confidence: float, lift: float
    ) -> tuple[bool, bool, bool]:
        return (
            together >= self.settings.min_support,
            confidence >= self.settings.min_confidence,
            lift >= self.settings.min_lift,
        )

    @staticmethod
    def _broader_gates(
        together: int, confidence: float, enough_lift: bool, similarity: float | None
    ) -> tuple[bool, bool, bool]:
        return (
            together >= BROADER_MIN_SUPPORT,
            confidence >= BROADER_MIN_CONFIDENCE
            if similarity is None
            else similarity >= BROADER_MIN_SIMILARITY,
            enough_lift,
        )

    def _failed_broader_thresholds(
        self, suggestion: Suggestion, similarity: float | None
    ) -> tuple[str, ...]:
        if not self.settings.broader:
            return ()
        gates = self._broader_gates(
            suggestion.together,
            suggestion.confidence,
            suggestion.lift >= self.settings.min_lift,
            similarity,
        )
        names = (
            "min-support",
            "min-confidence" if similarity is None else "min-similarity",
            "min-lift",
        )
        return tuple(
            name for name, passed in zip(names, gates, strict=True) if not passed
        )

    def _failed_thresholds(self, suggestion: Suggestion) -> tuple[str, ...]:
        gates = self._primary_gates(
            suggestion.together, suggestion.confidence, suggestion.lift
        )
        return tuple(
            name
            for name, passed in zip(
                ("min-support", "min-confidence", "min-lift"), gates, strict=True
            )
            if not passed
        )

    def _qualifying(
        self,
        changed: set[str],
        candidates: set[str] | None,
        *,
        triggers: set[str] | None = None,
    ) -> _Qualifying:
        similarity = self._broader_similarity(changed, triggers)
        broader_key = (
            _broader_order if similarity is None else _similar_order(similarity)
        )
        best: dict[str, Suggestion] = {}
        additional: dict[str, Suggestion] = {}
        for suggestion in self._scored_pairs(
            changed, candidates, triggers=triggers, similarity=similarity
        ):
            group, order = (
                (additional, broader_key) if suggestion.broader else (best, _order)
            )
            path = suggestion.path
            if path not in group or order(suggestion) < order(group[path]):
                group[path] = suggestion
        return _Qualifying(best, additional, broader_key, similarity)

    def suggestions(
        self,
        changed: set[str],
        candidates: set[str] | None,
        *,
        triggers: set[str] | None = None,
    ) -> list[Suggestion]:
        return self._qualifying(changed, candidates, triggers=triggers).shortlist(
            self.settings.top
        )

    def diagnose_hidden(
        self,
        hidden: str,
        triggers: set[str],
        candidates: set[str] | None,
        qualifying: _Qualifying,
        hidden_hit: bool,
    ) -> ReplayStatus:
        """Classify a held-out path using the trial's already computed ranking."""
        if hidden_hit:
            return "recommended"
        if candidates is not None and hidden not in candidates:
            return "untracked"
        if self.excludes(hidden):
            return "excluded"
        if not self.includes(hidden):
            return "outside_inclusions"
        commits = self.by_path.get(hidden)
        if commits is None:
            return "unseen_in_history"
        if hidden in qualifying.primary or hidden in qualifying.broader:
            return "outside_top"
        if not any(not commit.paths.isdisjoint(triggers) for commit in commits):
            return "no_cochanges"
        return "below_threshold"

    def hidden_evidence(
        self,
        hidden: str,
        visible: set[str],
        qualifying: _Qualifying,
        *,
        triggers: set[str],
    ) -> ReplayEvidence | None:
        """Reuse qualifying winners or the explanation's closest failed pair."""
        similarity = qualifying.similarity
        score = None if similarity is None else similarity.get(hidden)
        qualified = qualifying.position(hidden)
        if qualified is not None:
            suggestion, position = qualified
            return ReplayEvidence(
                suggestion, position, self._failed_thresholds(suggestion), score
            )
        closest = self._closest_pair(
            self._scored_pairs(
                visible,
                {hidden},
                triggers=triggers,
                include_failed=True,
                similarity=similarity,
            )
        )
        if closest is None:
            return None
        return ReplayEvidence(
            closest,
            None,
            self._failed_thresholds(closest),
            score,
            self._failed_broader_thresholds(closest, score),
        )

    def _closest_pair(self, pairs: Iterable[Suggestion]) -> Suggestion | None:
        return min(
            pairs,
            key=lambda item: (len(self._failed_thresholds(item)), _order(item)),
            default=None,
        )

    def explain(
        self,
        changed: set[str],
        candidates: set[str],
        path: str,
        *,
        triggers: set[str] | None = None,
        include_triggers: bool = False,
    ) -> Explanation:
        qualifying = self._qualifying(changed, candidates, triggers=triggers)
        similarity = qualifying.similarity
        score = None if similarity is None else similarity.get(path)
        pairs: tuple[Suggestion, ...] | None = None
        trigger_details: tuple[TriggerExplanation, ...] | None = None
        if include_triggers:
            pairs = tuple(
                self._scored_pairs(
                    changed,
                    {path},
                    triggers=triggers,
                    include_failed=True,
                    similarity=similarity,
                )
            )
            by_trigger = {pair.trigger: pair for pair in pairs}
            trigger_details = tuple(
                self._trigger_explanation(trigger, by_trigger.get(trigger), score)
                for trigger in sorted(changed if triggers is None else triggers)
            )
        qualified = qualifying.position(path)
        if qualified is not None:
            suggestion, position = qualified
            if position <= self.settings.top:
                return Explanation(
                    "recommended",
                    suggestion,
                    position,
                    trigger_details=trigger_details,
                    similarity=score,
                )
            return Explanation(
                "outside_top",
                suggestion,
                trigger_details=trigger_details,
                similarity=score,
                qualified_rank=position,
            )

        closest = self._closest_pair(
            pairs
            if pairs is not None
            else self._scored_pairs(
                changed,
                {path},
                triggers=triggers,
                include_failed=True,
                similarity=similarity,
            ),
        )
        if closest is None:
            return Explanation(
                "no_cochanges",
                trigger_details=trigger_details,
                similarity=score,
                candidate_commits=len(self.by_path.get(path, ())),
            )
        return Explanation(
            "below_threshold",
            closest,
            failed_thresholds=self._failed_thresholds(closest),
            trigger_details=trigger_details,
            similarity=score,
            failed_broader_thresholds=self._failed_broader_thresholds(closest, score),
        )

    def _trigger_explanation(
        self, trigger: str, suggestion: Suggestion | None, similarity: float | None
    ) -> TriggerExplanation:
        if suggestion is None:
            commits = self.by_path.get(trigger)
            return TriggerExplanation(
                trigger, "no_cochanges", 0 if commits is None else len(commits)
            )
        failed = self._failed_thresholds(suggestion)
        failed_broader = (
            self._failed_broader_thresholds(suggestion, similarity)
            if failed and not suggestion.broader
            else ()
        )
        return TriggerExplanation(
            trigger,
            "broader"
            if suggestion.broader
            else "below_threshold"
            if failed
            else "primary",
            suggestion.trigger_commits,
            suggestion,
            failed,
            failed_broader,
        )


def _index_history(history: Sequence[Commit], settings: Settings) -> _History:
    index = _History(settings)
    for commit in reversed(history):
        index.add(commit)
    return index


def rank(
    history: Sequence[Commit],
    changed: set[str],
    candidates: set[str] | None,
    settings: Settings,
    *,
    triggers: set[str] | None = None,
) -> list[Suggestion]:
    """Rank from newest-first history, choosing one winning trigger per candidate.

    Prefer higher confidence, support, then lift. Break ties by candidate path,
    then trigger path, in ascending lexical order. With broader ranking, fill
    unused slots with weaker associations ordered by similar-commit scores, or
    by adjusted pair confidence when settings select that broader ranking.
    Inclusions and exclusions limit output without affecting scoring history.
    Triggers select which changed paths score pairs. All changed paths stay out of the suggestions.
    """
    if not changed or (candidates is not None and not candidates):
        return []
    selected = changed if triggers is None else changed & triggers
    if not selected:
        return []
    return _index_history(history, settings).suggestions(
        changed, candidates, triggers=selected
    )


def explain(
    history: Sequence[Commit],
    changed: set[str],
    candidates: set[str],
    settings: Settings,
    path: str,
    *,
    triggers: set[str] | None = None,
    include_triggers: bool = False,
) -> Explanation:
    """Explain why a path appears or is absent from the current shortlist."""
    if not changed:
        return Explanation("no_changes")
    if path in changed:
        return Explanation("already_changed")
    selected = changed if triggers is None else changed & triggers
    if not selected:
        return Explanation("no_matching_changes")
    if path not in candidates:
        return Explanation("untracked")
    patterns = tuple(
        pattern
        for pattern in settings.exclude_suggestions
        if PathPatterns((pattern,)).matches(path)
    )
    if patterns:
        return Explanation("excluded", matched_patterns=patterns)
    if settings.include_suggestions and not PathPatterns(
        settings.include_suggestions
    ).matches(path):
        return Explanation("outside_inclusions")
    return _index_history(history, settings).explain(
        changed, candidates, path, triggers=selected, include_triggers=include_triggers
    )


def replay(
    history: Sequence[Commit],
    settings: Settings,
    count: int,
    *,
    details: bool = False,
    diagnose: bool = False,
    diagnostic_evidence: bool = True,
    top_curve: tuple[int, ...] = (),
    lookback: int | None = None,
    skip_trials: int = 0,
    focus_patterns: tuple[str, ...] = (),
    focus_triggers: bool = False,
    hidden_path_patterns: tuple[str, ...] = (),
    tracked_at_tip: set[str] | None = None,
    project_training: Callable[[int, int, frozenset[str]], Sequence[Commit]]
    | None = None,
) -> Replay:
    """Hide one path in each of the latest eligible multi-path commits.

    Score against entries strictly older in the supplied newest-first ordering.
    Every trial counts, including those with new or excluded hidden paths, or
    no predictions. Output candidates are previously observed paths accepted by
    the optional inclusions and exclusions.
    With lookback, each trial uses exactly that many earlier raw records and
    commits without a full window are ineligible. Skip counts otherwise eligible
    trials from newest to oldest. Trial details follow that same order.
    With focus_patterns, select trials with matching visible paths after hiding
    the usual path, before counting skipped trials. All raw training rows remain.
    With focus_triggers, use only matching visible paths to score co-changes.
    All visible paths stay unavailable as candidates in both predictors.
    With hidden_path_patterns, also require the usual hidden path to match at
    least one pattern. Selection never changes which path is hidden.
    With tracked_at_tip, use the commits' additions and removals to restrict
    candidates to paths tracked immediately before each trial.
    A training projector receives the start and exclusive stop of the earlier
    raw history plus that trial's immutable parent-tree path set. Predictions
    use its newest-first rows while trials and raw depth come from history.
    With diagnose, classify each held-out path using its actual predictions and
    the same eligible history, without changing trial selection or ranking.
    Detailed diagnostics include the winning or closest failing pair unless
    diagnostic_evidence is disabled.
    With top_curve, measure additional output budgets using prefixes of one
    ranking per predictor while configured top controls the ordinary results.
    """
    if lookback is not None and lookback <= 0:
        raise ReplayRangeError("Replay lookback must be positive.")
    if skip_trials < 0:
        raise ReplayRangeError("Skipped replay trials must be nonnegative.")
    if focus_triggers and not focus_patterns:
        raise ReplayRangeError("Focusing replay triggers requires focus patterns.")
    if project_training is not None and tracked_at_tip is None:
        raise ReplayRangeError("A replay training projector requires tracked_at_tip.")
    if any(top <= 0 for top in top_curve):
        raise ReplayRangeError("Replay top-curve budgets must be positive.")
    curve = [ReplayTopPoint(top, 0, 0, 0, 0, 0, 0) for top in sorted(set(top_curve))]
    ranking_top = max(settings.top, max(top_curve, default=settings.top))

    focus = PathPatterns(focus_patterns)
    hidden_paths = PathPatterns(hidden_path_patterns)
    selected: dict[int, str] = {}
    for position in range(len(history) - (lookback or 0)):
        if len(selected) >= count:
            break
        commit = history[position]
        if not 2 <= len(commit.paths) <= settings.max_files:
            continue
        if skip_trials and not focus_patterns and not hidden_path_patterns:
            skip_trials -= 1
            continue
        paths = sorted(commit.paths)
        digest = hashlib.sha256(commit.oid.encode("ascii")).digest()
        hidden = paths[int.from_bytes(digest, "big") % len(paths)]
        if hidden_path_patterns and not hidden_paths.matches(hidden):
            continue
        if focus_patterns and not any(
            path != hidden and focus.matches(path) for path in paths
        ):
            continue
        if skip_trials:
            skip_trials -= 1
        else:
            selected[position] = hidden

    diagnostics = dict.fromkeys(REPLAY_STATUSES, 0) if diagnose else None
    if not selected:
        return Replay(
            trials=0,
            covered=0,
            hits=0,
            details=() if details else None,
            diagnostics=diagnostics,
            top_curve=tuple(curve),
        )

    index = _History(settings) if project_training is None else None
    covered = hits = excluded_hidden = untracked_hidden = 0
    outside_inclusions_hidden = 0
    frequency_covered = frequency_hits = 0
    trials: list[ReplayTrial] = []
    oldest_trial = max(selected)
    oldest_record = oldest_trial
    if index is not None:
        oldest_record = (
            len(history) - 1 if lookback is None else oldest_trial + lookback
        )
    tracked = None if tracked_at_tip is None else tracked_at_tip.copy()
    if tracked is not None:
        for position in range(oldest_record + 1):
            undo = history[position]
            tracked.difference_update(undo.additions)
            tracked.update(undo.removals)
    for position in range(oldest_record, min(selected) - 1, -1):
        commit = history[position]
        if position in selected:
            trial_index = index
            training_start = position + 1
            training_stop = (
                len(history) if lookback is None else training_start + lookback
            )
            if project_training is not None:
                assert tracked is not None
                projected = project_training(
                    training_start, training_stop, frozenset(tracked)
                )
                trial_index = _index_history(projected, settings)
            assert trial_index is not None
            hidden = selected[position]
            hidden_excluded = trial_index.excludes(hidden)
            excluded_hidden += hidden_excluded
            hidden_outside_inclusions = not trial_index.includes(hidden)
            outside_inclusions_hidden += hidden_outside_inclusions
            hidden_tracked = None if tracked is None else hidden in tracked
            untracked_hidden += hidden_tracked is False
            visible = set(commit.paths) - {hidden}
            triggers = (
                {path for path in visible if focus.matches(path)}
                if focus_triggers
                else visible
            )
            qualifying = trial_index._qualifying(visible, tracked, triggers=triggers)
            ranked = qualifying.shortlist(ranking_top)
            suggestions = ranked[: settings.top]
            hidden_position = next(
                (index for index, item in enumerate(ranked, 1) if item.path == hidden),
                None,
            )
            hidden_hit = hidden_position is not None and hidden_position <= settings.top
            hidden_status = None
            hidden_evidence = None
            if diagnostics is not None:
                hidden_status = trial_index.diagnose_hidden(
                    hidden, triggers, tracked, qualifying, hidden_hit
                )
                diagnostics[hidden_status] += 1
                if (
                    details
                    and diagnostic_evidence
                    and hidden_status
                    in ("recommended", "outside_top", "below_threshold")
                ):
                    hidden_evidence = trial_index.hidden_evidence(
                        hidden, visible, qualifying, triggers=triggers
                    )
            covered += bool(suggestions)
            hits += hidden_hit
            ranked_frequency = trial_index.frequent_paths(
                visible, tracked, top=ranking_top
            )
            frequent = ranked_frequency[: settings.top]
            frequency_position = next(
                (
                    index
                    for index, path in enumerate(ranked_frequency, 1)
                    if path == hidden
                ),
                None,
            )
            frequency_covered += bool(frequent)
            frequency_hits += (
                frequency_position is not None and frequency_position <= settings.top
            )
            for curve_index, point in enumerate(curve):
                prefix_count = min(point.top, len(ranked))
                frequency_count = min(point.top, len(ranked_frequency))
                curve[curve_index] = ReplayTopPoint(
                    top=point.top,
                    hits=point.hits
                    + (hidden_position is not None and hidden_position <= point.top),
                    covered=point.covered + bool(prefix_count),
                    suggestions=point.suggestions + prefix_count,
                    frequency_hits=point.frequency_hits
                    + (
                        frequency_position is not None
                        and frequency_position <= point.top
                    ),
                    frequency_covered=point.frequency_covered + bool(frequency_count),
                    frequency_suggestions=point.frequency_suggestions + frequency_count,
                )
            if details:
                trials.append(
                    ReplayTrial(
                        oid=commit.oid,
                        hidden=hidden,
                        visible=tuple(sorted(visible)),
                        suggestions=tuple(item.path for item in suggestions),
                        frequency=tuple(frequent),
                        seen_in_history=hidden in trial_index.by_path,
                        hidden_excluded=hidden_excluded,
                        training_commits=training_stop - training_start,
                        eligible_training_commits=trial_index.total,
                        hidden_tracked=hidden_tracked,
                        hidden_outside_inclusions=hidden_outside_inclusions,
                        hidden_status=hidden_status,
                        hidden_evidence=hidden_evidence,
                    )
                )
        if index is not None:
            if lookback is not None and position <= oldest_trial:
                index.drop_oldest(history[position + lookback])
            index.add(commit)
        if tracked is not None:
            tracked.difference_update(commit.removals)
            tracked.update(commit.additions)
    return Replay(
        trials=len(selected),
        covered=covered,
        hits=hits,
        frequency_hits=frequency_hits,
        frequency_covered=frequency_covered,
        details=tuple(reversed(trials)) if details else None,
        excluded_hidden=excluded_hidden,
        untracked_hidden=untracked_hidden,
        outside_inclusions_hidden=outside_inclusions_hidden,
        diagnostics=diagnostics,
        top_curve=tuple(curve),
    )
