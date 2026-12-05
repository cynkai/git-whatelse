"""Match repository-relative paths using segment globs and whole-segment **."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import PureWindowsPath
from unicodedata import category


class PathPatternError(ValueError):
    """A path pattern has unsupported or ambiguous syntax."""


def validate_patterns(patterns: Iterable[str]) -> tuple[str, ...]:
    """Validate patterns and remove duplicates while preserving their order."""
    result: dict[str, None] = {}
    for pattern in patterns:
        if not isinstance(pattern, str):
            raise PathPatternError("Path patterns must be strings.")
        if not pattern:
            raise PathPatternError("Path patterns must not be empty.")
        if pattern.startswith("!"):
            raise PathPatternError("Path patterns do not support leading ! negation.")
        if pattern.startswith("/") or PureWindowsPath(pattern).drive:
            raise PathPatternError(
                f"Path pattern {pattern!r} must be repository-relative."
            )
        if "\\" in pattern or any(category(char) == "Cc" for char in pattern):
            raise PathPatternError(
                f"Path pattern {pattern!r} contains a backslash or control character."
            )
        segments = pattern.split("/")
        if any(segment in ("", ".", "..") for segment in segments):
            raise PathPatternError(
                f"Path pattern {pattern!r} contains an empty, . or .. component."
            )
        if any("**" in segment and segment != "**" for segment in segments):
            raise PathPatternError(
                f"Path pattern {pattern!r} must use ** as a whole component."
            )
        result[pattern] = None
    return tuple(result)


def _matches(pattern: str, path: tuple[str, ...]) -> bool:
    """Match fixed ends directly, using prefix reachability for multiple **."""
    segments = pattern.split("/")
    recursive = segments.count("**")
    if recursive == 0:
        return len(segments) == len(path) and all(
            fnmatchcase(component, segment)
            for component, segment in zip(path, segments, strict=True)
        )
    if recursive == 1:
        if len(path) < len(segments) - 1:
            return False
        wildcard = segments.index("**")
        for index in range(wildcard):
            if not fnmatchcase(path[index], segments[index]):
                return False
        for offset in range(1, len(segments) - wildcard):
            if not fnmatchcase(path[-offset], segments[-offset]):
                return False
        return True
    prefixes = [True] + [False] * len(path)
    for segment in segments:
        if segment == "**":
            for index in range(1, len(prefixes)):
                prefixes[index] = prefixes[index] or prefixes[index - 1]
        else:
            prefixes = [False] + [
                prefixes[index] and fnmatchcase(component, segment)
                for index, component in enumerate(path)
            ]
    return prefixes[-1]


@dataclass(frozen=True, slots=True)
class PathPatterns:
    """Match a tuple of patterns already checked by validate_patterns."""

    patterns: tuple[str, ...]

    def matches(self, path: str) -> bool:
        components = tuple(path.split("/"))
        if any(component in ("", ".", "..") for component in components):
            return False
        return any(_matches(pattern, components) for pattern in self.patterns)
