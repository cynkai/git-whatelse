"""Run the CLI with Action inputs and append a navigable GitHub job summary."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlsplit


class SuggestionOptions(TypedDict, total=False):
    broader: bool


class Suggestion(SuggestionOptions):
    path: str
    trigger: str
    together: int
    trigger_commits: int
    confidence: float
    lift: float
    evidence: list[str]


class ReviewOptions(TypedDict, total=False):
    previous_paths: dict[str, list[str]]
    policy_source: str
    exclude_suggestions: list[str]


class Review(ReviewOptions):
    changed: list[str]
    eligible_commits: int
    shallow: bool
    suggestions: list[Suggestion]


def code(value: str) -> str:
    """Escape punctuation as entities so file names cannot form Markdown or HTML."""
    visible = value if value.isprintable() else ascii(value)
    content = "".join(
        char if char.isalnum() or char == " " else f"&#{ord(char)};" for char in visible
    )
    return f"<code>{content}</code>"


def repository_url(server: str, repository: str) -> str:
    """Accept the HTTPS server and owner/repo values supplied by GitHub Actions."""
    parts = urlsplit(server)
    if (
        parts.scheme != "https"
        or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?", parts.netloc)
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
        or any(part in (".", "..") for part in repository.split("/"))
    ):
        message = "Expected an HTTPS GitHub server and an owner/repository name."
        raise ValueError(message)
    return f"{parts.scheme}://{parts.netloc}/{repository}"


def render(review: Review, url: str) -> str:
    noun = "path" if len(review["changed"]) == 1 else "paths"
    lines = [
        "### Git Whatelse",
        "",
        (
            f"{len(review['changed'])} changed {noun} · "
            f"{review['eligible_commits']} eligible historical commits"
        ),
        "",
    ]
    if "policy_source" in review:
        lines.extend([f"Settings from {code(review['policy_source'])}.", ""])
    if patterns := review.get("exclude_suggestions"):
        noun = "pattern" if len(patterns) == 1 else "patterns"
        lines.extend([f"Excluding suggestions matching {len(patterns)} {noun}.", ""])
    if not review["changed"]:
        lines.append("No changes since the merge base.")
    elif not review["suggestions"]:
        lines.append("No companion files matched the review settings.")
    for item in review["suggestions"]:
        links = []
        for oid in item["evidence"]:
            if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", oid):
                message = "CLI returned an invalid evidence commit ID."
                raise ValueError(message)
            links.append(f"[{oid[:12]}]({url}/commit/{oid})")
        lines.extend(
            [
                f"- {code(item['path'])} changed with {code(item['trigger'])} in "
                f"{item['together']}/{item['trigger_commits']} commits "
                f"({item['confidence']:.0%}), {item['lift']:.2f}× baseline."
                + (" Broader suggestion." if item.get("broader", False) else ""),
                f"  Evidence {' · '.join(links)}",
                "",
            ]
        )
    if review["shallow"]:
        lines.append("Shallow clone. The available history limits the evidence.")
    for path, previous in sorted(review.get("previous_paths", {}).items()):
        if previous:
            earlier = ", ".join(code(name) for name in previous)
            lines.append(f"Earlier paths for {code(path)} included {earlier}.")
    return "\n".join(lines) + "\n"


def main() -> int:
    try:
        base = os.environ.get("WHATELSE_BASE", "")
        if not base:
            message = "Supply the base input outside a pull_request event."
            raise ValueError(message)
        url = repository_url(
            os.environ["GITHUB_SERVER_URL"], os.environ["GITHUB_REPOSITORY"]
        )
        launcher = Path(__file__).resolve().parents[1] / "git-whatelse"
        command = [sys.executable, "-I", str(launcher), "--json", f"--base={base}"]
        for flag in ("broader", "follow-renames"):
            value = os.environ.get("WHATELSE_" + flag.upper().replace("-", "_"), "")
            if value not in ("", "true", "false"):
                message = f"The {flag} input must be true or false."
                raise ValueError(message)
            if value == "true":
                command.append(f"--{flag}")
            if value == "false":
                command.append(f"--no-{flag}")
        use_config = os.environ.get("WHATELSE_USE_CONFIG", "")
        if use_config not in ("", "true", "false"):
            message = "The use-config input must be true or false."
            raise ValueError(message)
        if use_config == "false":
            command.append("--no-config")
        excluded = os.environ.get("WHATELSE_EXCLUDE_SUGGESTIONS", "")
        if excluded:
            patterns = json.loads(excluded)
            if not isinstance(patterns, list) or not all(
                isinstance(pattern, str) for pattern in patterns
            ):
                message = (
                    "The exclude-suggestions input must be a JSON array of strings."
                )
                raise ValueError(message)
            if patterns:
                command.extend(
                    f"--exclude-suggestion={pattern}" for pattern in patterns
                )
            else:
                command.append("--clear-exclusions")
        for option in (
            "history",
            "top",
            "min-support",
            "min-confidence",
            "min-lift",
            "max-files",
        ):
            value = os.environ.get("WHATELSE_" + option.upper().replace("-", "_"), "")
            if value:
                command.append(f"--{option}={value}")
        result = subprocess.run(command, capture_output=True, check=False, text=True)
        if result.returncode:
            sys.stderr.write(result.stderr)
            return result.returncode
        review: Review = json.loads(result.stdout)
        summary = render(review, url)
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open(
            "a", encoding="utf-8"
        ) as file:
            file.write(summary)
    except (OSError, ValueError, KeyError) as error:
        print(f"git whatelse action: {str(error)!a}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
