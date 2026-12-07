"""Show review suggestions as GitHub Actions notices on the changed files."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Final

from .analysis import Suggestion

# The runner keeps 10 notices from one step, and a composite action's steps
# share the budget of the step that runs the action.
MAX_NOTICES: Final = 10


def escape_data(value: str) -> str:
    """Escape the message of a workflow command."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(value: str) -> str:
    """Escape a property value of a workflow command."""
    return escape_data(value).replace(":", "%3A").replace(",", "%2C")


def suggestion_notice(suggestion: Suggestion, line: int) -> str:
    """Place one suggestion on the changed file it came from.

    Line 0 annotates the file without a line.
    """
    message = (
        f"{suggestion.path} changed with {suggestion.trigger} in "
        f"{suggestion.together}/{suggestion.trigger_commits} commits "
        f"({suggestion.confidence:.0%}), {suggestion.lift:.2f}x baseline."
        + (" Broader suggestion." if suggestion.broader else "")
        + " Check whether this change missed it."
    )
    properties = [f"file={escape_property(suggestion.trigger)}"]
    if line:
        properties.append(f"line={line}")
    properties.append("title=Git Whatelse")
    return f"::notice {','.join(properties)}::{escape_data(message)}"


def suggestion_notices(
    suggestions: Sequence[Suggestion],
    first_changed_line: Callable[[str], int | None],
    *,
    commit: str,
    limit: int,
) -> tuple[list[str], list[str]]:
    """Render the notices for ranked suggestions, and notes on any left out.

    first_changed_line returns where the annotated commit changes a path: 0
    for no line, or None when that commit leaves the path unchanged.
    """
    notices: list[str] = []
    lines: dict[str, int | None] = {}
    unprintable = unchanged = 0
    for suggestion in suggestions:
        # Escaping covers only line breaks. Other control or invisible characters
        # would reach the log and the annotation as they are.
        if not (suggestion.path.isprintable() and suggestion.trigger.isprintable()):
            unprintable += 1
            continue
        if suggestion.trigger not in lines:
            lines[suggestion.trigger] = first_changed_line(suggestion.trigger)
        line = lines[suggestion.trigger]
        if line is None:
            unchanged += 1
            continue
        notices.append(suggestion_notice(suggestion, line))
    notes: list[str] = []
    if unprintable:
        paths = "path has" if unprintable == 1 else "paths have"
        notes.append(
            f"Skipped annotating {_suggestions(unprintable)} whose {paths} "
            "unprintable characters."
        )
    if unchanged:
        files = "file it" if unchanged == 1 else "files they"
        notes.append(
            f"Skipped annotating {_suggestions(unchanged)}: commit {commit[:12]} "
            f"does not change the {files} came from."
        )
    if len(notices) > limit:
        notes.append(
            f"Annotated the first {limit} of {len(notices)} suggestions. "
            f"GitHub keeps {MAX_NOTICES} notices from one step."
        )
        del notices[limit:]
    return notices, notes


def _suggestions(count: int) -> str:
    return f"{count} suggestion" + ("" if count == 1 else "s")
