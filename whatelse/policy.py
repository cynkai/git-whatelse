"""Parse the repository's declarative recommendation settings."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from .analysis import (
    BROADER_RANKINGS,
    DEFAULT_BROADER_RANKING,
    BroaderRanking,
    Settings,
)
from .path_patterns import PathPatternError, validate_patterns
from .repository import read_policy_file

JsonValue: TypeAlias = (
    "str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]"
)


class PolicyError(ValueError):
    """The repository policy is malformed or contains an unsupported setting."""


@dataclass(frozen=True, slots=True)
class Policy:
    history: int = 500
    top: int = 3
    min_support: int = 3
    min_confidence: float = 0.6
    min_lift: float = 1.2
    max_files: int = 25
    broader: bool = False
    follow_renames: bool = False
    exclude_suggestions: tuple[str, ...] = ()
    include_suggestions: tuple[str, ...] = ()
    broader_ranking: BroaderRanking = DEFAULT_BROADER_RANKING

    def settings(self) -> Settings:
        return Settings(
            min_support=self.min_support,
            min_confidence=self.min_confidence,
            min_lift=self.min_lift,
            max_files=self.max_files,
            top=self.top,
            broader=self.broader,
            exclude_suggestions=self.exclude_suggestions,
            include_suggestions=self.include_suggestions,
            broader_ranking=self.broader_ranking,
        )


def _unique_object(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise PolicyError(f"Duplicate policy key {key!r}.")
        result[key] = value
    return result


def _integer(values: dict[str, JsonValue], key: str, default: int) -> int:
    value = values.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise PolicyError(f"{key} must be an integer.")
    if value < 1:
        raise PolicyError(f"{key} must be positive.")
    if key == "history" and value > 2**31 - 1:
        raise PolicyError("history must be between 1 and 2147483647.")
    return value


def _number(values: dict[str, JsonValue], key: str, default: float) -> float:
    value = values.get(key, default)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise PolicyError(f"{key} must be a number.")
    try:
        number = float(value)
    except OverflowError as error:
        raise PolicyError(f"{key} must be finite.") from error
    if not math.isfinite(number):
        raise PolicyError(f"{key} must be finite.")
    return number


def _boolean(values: dict[str, JsonValue], key: str, default: bool) -> bool:
    value = values.get(key, default)
    if not isinstance(value, bool):
        raise PolicyError(f"{key} must be true or false.")
    return value


def _broader_ranking(
    values: dict[str, JsonValue], default: BroaderRanking
) -> BroaderRanking:
    value = values.get("broader-ranking", default)
    for ranking in BROADER_RANKINGS:
        if value == ranking:
            return ranking
    choices = " or ".join(repr(item) for item in BROADER_RANKINGS)
    raise PolicyError(f"broader-ranking must be {choices}.")


def _patterns(
    values: dict[str, JsonValue], key: str, default: tuple[str, ...]
) -> tuple[str, ...]:
    if key not in values:
        return default
    value = values[key]
    if not isinstance(value, list):
        raise PolicyError(f"{key} must be an array of path patterns.")
    patterns: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise PolicyError(f"{key} must contain only strings.")
        patterns.append(item)
    try:
        return validate_patterns(patterns)
    except PathPatternError as error:
        raise PolicyError(f"{key}: {error}") from error


def parse(raw: bytes) -> Policy:
    """Decode a UTF-8 JSON object with supported policy values."""
    return _parse(raw, Policy(), comparison=False)


def parse_comparison(raw: bytes, baseline: Policy) -> Policy:
    """Apply a partial ranking policy to the effective baseline settings."""
    return _parse(raw, baseline, comparison=True)


def load_comparison_policy(path: Path, baseline: Policy) -> Policy:
    """Read a proposed ranking policy over the effective baseline."""
    raw = read_policy_file(path, label=str(path))
    if raw is None:
        raise PolicyError(f"{path}: Comparison policy file does not exist.")
    try:
        return parse_comparison(raw, baseline)
    except PolicyError as error:
        raise PolicyError(f"{path}: {error}") from error


def _parse(raw: bytes, defaults: Policy, *, comparison: bool) -> Policy:
    try:
        text = raw.decode("utf-8").removeprefix("\ufeff")
    except UnicodeDecodeError as error:
        raise PolicyError(
            f"Policy must be UTF-8 (invalid byte at offset {error.start})."
        ) from error
    try:
        values: JsonValue = json.loads(text, object_pairs_hook=_unique_object)
    except json.JSONDecodeError as error:
        raise PolicyError(
            f"Invalid policy JSON at line {error.lineno}, column {error.colno}: {error.msg}."
        ) from error
    except RecursionError as error:
        raise PolicyError("Policy JSON is nested too deeply.") from error
    except ValueError as error:
        # Python can reject excessively long integer literals before field validation.
        if isinstance(error, PolicyError):
            raise
        raise PolicyError(f"Invalid policy JSON number: {error}.") from error

    if not isinstance(values, dict):
        raise PolicyError("Policy must be a JSON object.")
    supported = {
        "history",
        "top",
        "min-support",
        "min-confidence",
        "min-lift",
        "max-files",
        "broader",
        "broader-ranking",
        "follow-renames",
        "exclude-suggestions",
        "include-suggestions",
    }
    unknown = values.keys() - supported
    if unknown:
        raise PolicyError(f"Unknown policy key {min(unknown)!r}.")

    restricted = values.keys() & {"history", "max-files", "follow-renames"}
    if comparison and restricted:
        raise PolicyError(
            f"Comparison policy cannot set {min(restricted)!r}. "
            "Use top, min-support, min-confidence, min-lift, broader, broader-ranking, "
            "include-suggestions, or exclude-suggestions."
        )

    confidence = _number(values, "min-confidence", defaults.min_confidence)
    lift = _number(values, "min-lift", defaults.min_lift)
    if not 0 <= confidence <= 1:
        raise PolicyError("min-confidence must be between 0 and 1.")
    if lift <= 0:
        raise PolicyError("min-lift must be positive.")
    return Policy(
        history=_integer(values, "history", defaults.history),
        top=_integer(values, "top", defaults.top),
        min_support=_integer(values, "min-support", defaults.min_support),
        min_confidence=confidence,
        min_lift=lift,
        max_files=_integer(values, "max-files", defaults.max_files),
        broader=_boolean(values, "broader", defaults.broader),
        follow_renames=_boolean(values, "follow-renames", defaults.follow_renames),
        exclude_suggestions=_patterns(
            values, "exclude-suggestions", defaults.exclude_suggestions
        ),
        include_suggestions=_patterns(
            values, "include-suggestions", defaults.include_suggestions
        ),
        broader_ranking=_broader_ranking(values, defaults.broader_ranking),
    )
