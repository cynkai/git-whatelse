"""Read pinned Git data once and run comparable replay profiles."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

from .analysis import Replay, Settings, replay
from .policy import Policy
from .rename_replay import _raw_commit, _training_projector, replay_with_renames
from .replay_comparison import ReplayComparisonError
from .repository import Repository

ReplayAxis = Literal["broader", "tracked-only", "follow-renames", "focus-triggers"]


@dataclass(frozen=True, slots=True)
class ReplayProfile:
    broader: bool
    tracked_only: bool
    follow_renames: bool
    focus_triggers: bool = False


def comparison_profiles(
    axis: ReplayAxis, active: ReplayProfile
) -> tuple[ReplayProfile, ReplayProfile]:
    """Vary one feature while holding the other evaluation settings fixed."""
    match axis:
        case "broader":
            return replace(active, broader=False), replace(active, broader=True)
        case "tracked-only":
            if active.follow_renames:
                raise ReplayComparisonError(
                    "Comparing tracked-only requires follow-renames to be disabled."
                )
            return (
                replace(active, tracked_only=False),
                replace(active, tracked_only=True),
            )
        case "follow-renames":
            return (
                replace(active, tracked_only=True, follow_renames=False),
                replace(active, tracked_only=True, follow_renames=True),
            )
        case "focus-triggers":
            return (
                replace(active, focus_triggers=False),
                replace(active, focus_triggers=True),
            )


def run_replays(
    repo: Repository,
    tip: str | None,
    policy: Policy,
    profiles: tuple[ReplayProfile, ...],
    *,
    trials: int,
    lookback: int | None,
    skip_trials: int,
    details: bool,
    variant_policies: tuple[Policy, ...] = (),
    focus_patterns: tuple[str, ...] = (),
    hidden_path_patterns: tuple[str, ...] = (),
    diagnose: bool = False,
    diagnostic_evidence: bool = True,
    top_curve: tuple[int, ...] = (),
) -> tuple[list[Replay], int]:
    """Share Git reads and score each effective replay configuration once."""
    if variant_policies:
        if len(profiles) != 1 + len(variant_policies):
            raise ReplayComparisonError(
                "Policy comparison requires one baseline profile and one per variant."
            )
        if any(
            (policy.history, policy.max_files) != (variant.history, variant.max_files)
            for variant in variant_policies
        ):
            raise ReplayComparisonError(
                "Compared policies must use the same history and max-files."
            )
    if any(profile.follow_renames and not profile.tracked_only for profile in profiles):
        raise ReplayComparisonError("Following renames requires tracked-only replay.")
    if not profiles:
        return [], 0
    needs_renames = any(profile.follow_renames for profile in profiles)
    needs_raw = any(not profile.follow_renames for profile in profiles)
    needs_tracking = any(profile.tracked_only for profile in profiles)
    tracked = repo.tree_paths(tip) if tip and needs_tracking else set()
    renamed = repo.rename_history(tip, policy.history) if tip and needs_renames else []
    raw = []
    if tip and needs_raw:
        raw = (
            repo.lifecycle_history(tip, policy.history)
            if needs_tracking
            else repo.history(tip, policy.history)
        )
    if needs_renames and needs_raw and [_raw_commit(row) for row in renamed] != raw:
        raise ReplayComparisonError(
            "Exact-rename and lifecycle histories have different raw commit samples."
        )

    results: list[Replay] = []
    evaluated: dict[tuple[ReplayProfile, Settings], Replay] = {}
    policies = (
        (policy, *variant_policies) if variant_policies else (policy,) * len(profiles)
    )
    configurations = tuple(
        (profile, replace(effective.settings(), broader=profile.broader))
        for profile, effective in zip(profiles, policies, strict=True)
    )
    rename_configurations = {key for key in configurations if key[0].follow_renames}
    project_training = (
        _training_projector(renamed, cache_windows=lookback is not None)
        if len(rename_configurations) > 1
        else None
    )
    for profile, settings in configurations:
        key = profile, settings
        if (previous := evaluated.get(key)) is not None:
            if previous.diagnostics is not None:
                previous = replace(previous, diagnostics=previous.diagnostics.copy())
            results.append(previous)
            continue
        if profile.follow_renames:
            result = replay_with_renames(
                renamed,
                settings,
                trials,
                tracked_at_tip=tracked,
                details=details,
                lookback=lookback,
                skip_trials=skip_trials,
                focus_patterns=focus_patterns,
                focus_triggers=profile.focus_triggers,
                hidden_path_patterns=hidden_path_patterns,
                diagnose=diagnose,
                diagnostic_evidence=diagnostic_evidence,
                top_curve=top_curve,
                project_training=project_training,
            )
        else:
            result = replay(
                raw,
                settings,
                trials,
                tracked_at_tip=tracked if profile.tracked_only else None,
                details=details,
                lookback=lookback,
                skip_trials=skip_trials,
                focus_patterns=focus_patterns,
                focus_triggers=profile.focus_triggers,
                hidden_path_patterns=hidden_path_patterns,
                diagnose=diagnose,
                diagnostic_evidence=diagnostic_evidence,
                top_curve=top_curve,
            )
        evaluated[key] = result
        results.append(result)
    return results, len(renamed) if needs_renames else len(raw)
