"""Run the CLI with Action inputs and append a navigable GitHub job summary."""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import asdict
from pathlib import Path, PureWindowsPath
from typing import BinaryIO, Final
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from whatelse.analysis import BROADER_RANKINGS
from whatelse.cli import main as cli_main
from whatelse.repository import (
    AmbiguousMergeBaseError,
    GitError,
    PartialClonePolicyError,
    Repository,
)
from whatelse.review import Review
from whatelse.review_comparison import CandidateReview, ReviewComparison
from whatelse.review_markdown import (
    code,
    normalize_repository_url,
    review_revision_lines,
)

MAX_STEP_SUMMARY_BYTES: Final = 1024 * 1024
MAX_ACTION_OUTPUT_BYTES: Final = 1024 * 1024
SUMMARY_PREVIEW_LIMIT: Final = 5


class ActionOutputLimitError(ValueError):
    """The review's Action outputs alone exceed GitHub's per-job budget."""

    def __init__(self, size: int) -> None:
        super().__init__(
            f"This Action alone would emit {size:,} UTF-16 output bytes, exceeding "
            "GitHub's 1 MiB job output limit. Lower top, compare fewer policies, "
            "or split policy comparisons across jobs."
        )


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


def append_review(markdown: str, review: Review) -> None:
    """Write one evaluation's summary and safely encoded Action outputs."""
    _append_outputs(markdown, review, None)


def append_comparison(markdown: str, comparison: ReviewComparison) -> None:
    """Write candidate deltas together with the same evaluation's baseline outputs."""
    _append_outputs(markdown, comparison.baseline, comparison)


def _append_outputs(
    markdown: str, review: Review, comparison: ReviewComparison | None
) -> None:
    paths = [suggestion.path for suggestion in review.suggestions]
    candidates = comparison.candidates if comparison is not None else ()
    candidate_outputs = []
    for item in candidates:
        candidate = {
            "comparison_policy": item.comparison_policy.as_posix(),
            "suggested_paths": [
                suggestion.path for suggestion in item.review.suggestions
            ],
            "added": item.added,
            "removed": item.removed,
            "rank_changes": [asdict(change) for change in item.rank_changes],
        }
        if item.trigger_changes:
            candidate["trigger_changes"] = [
                asdict(change) for change in item.trigger_changes
            ]
        if item.tier_changes:
            candidate["tier_changes"] = [asdict(change) for change in item.tier_changes]
        candidate_outputs.append(candidate)
    payload = {
        "changed": any(
            item.added or item.removed or item.rank_changes for item in candidates
        ),
        "candidates": candidate_outputs,
    }
    provenance = {
        "review_base": review.review_base,
        "reviewed_head": review.reviewed_head,
        "history_tip": review.history_tip,
        "shallow": review.shallow,
    }
    outputs = {
        "suggestion-count": str(len(paths)),
        "suggested-paths": json.dumps(paths, ensure_ascii=True, separators=(",", ":")),
        "policy-comparison": json.dumps(
            payload, ensure_ascii=True, separators=(",", ":")
        ),
        "review-provenance": json.dumps(
            provenance, ensure_ascii=True, separators=(",", ":")
        ),
    }
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path is not None:
        size = sum(len(value.encode("utf-16-le")) for value in outputs.values())
        if size > MAX_ACTION_OUTPUT_BYTES:
            raise ActionOutputLimitError(size)
    with ExitStack() as stack:
        summary = stack.enter_context(
            Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a+b")
        )
        output = (
            stack.enter_context(Path(output_path).open("a+b"))
            if output_path is not None
            else None
        )
        output_bytes = (
            _line_separator(output)
            + "".join(
                f"{name}={value}{os.linesep}" for name, value in outputs.items()
            ).encode("utf-8")
            if output is not None
            else b""
        )
        summary_written = _append_step_summary(
            summary, markdown, review, candidates, has_outputs=output is not None
        )
        summary.flush()
        if output is not None:
            output.write(output_bytes)
    if summary_written and os.environ.get("WHATELSE_SUMMARY_NOTICE") == "true":
        print(
            f"::notice title=Git Whatelse::Review complete. Suggestions: {len(paths)}. "
            "Open the workflow run Summary for the review."
        )


def _line_separator(stream: BinaryIO) -> bytes:
    """Complete an existing last line without adding a blank line."""
    if stream.seek(0, os.SEEK_END) == 0:
        return b""
    stream.seek(-1, os.SEEK_END)
    return b"" if stream.read(1) == b"\n" else b"\n"


def _append_step_summary(
    summary: BinaryIO,
    markdown: str,
    review: Review,
    candidates: tuple[CandidateReview, ...],
    *,
    has_outputs: bool,
) -> bool:
    """Keep the review readable when the runner would reject a large summary."""
    existing_bytes = os.fstat(summary.fileno()).st_size
    available = MAX_STEP_SUMMARY_BYTES - existing_bytes
    content = _line_separator(summary) + markdown.encode("utf-8")
    if len(content) <= available:
        summary.write(content)
        return True

    notice = (
        "The full report exceeds GitHub's 1 MiB step summary limit. "
        "Lower `top` or split `compare-policies` across steps to see the full evidence."
    )
    if review.shallow:
        notice += " Shallow clone. The available history limits the evidence."
    notice += " " + " ".join(
        review_revision_lines(
            review.scope,
            review.history_tip,
            review.reviewed_head,
            review_base=review.review_base,
        )
    )
    print(f"git whatelse action: {notice}", file=sys.stderr)
    heading = "\n\n### Git Whatelse\n\n" if existing_bytes else "### Git Whatelse\n\n"
    notice_markdown = heading + notice + "\n"
    if has_outputs:
        notice_markdown += "\nStep outputs retain the ranked paths, policy differences, and review provenance.\n"
    suggestion_count = len(review.suggestions)
    noun = "suggestion" if suggestion_count == 1 else "suggestions"
    lines = [notice_markdown, f"Baseline ranked {suggestion_count} {noun}.", ""]
    lines.extend(
        f"{position}. {code(item.path)}"
        for position, item in enumerate(review.suggestions[:SUMMARY_PREVIEW_LIMIT], 1)
    )
    if candidates:
        noun = "policy" if len(candidates) == 1 else "policies"
        changed = sum(
            bool(item.added or item.removed or item.rank_changes) for item in candidates
        )
        lines.extend(
            [
                "",
                f"Compared {len(candidates)} {noun}. Path or rank changes in {changed}.",
                "",
            ]
        )
        lines.extend(
            f"- {code(item.comparison_policy.as_posix())} · {len(item.added)} added, "
            f"{len(item.removed)} removed, {len(item.rank_changes)} reordered"
            + (
                f", changed triggers: {len(item.trigger_changes)}"
                if item.trigger_changes
                else ""
            )
            + (f", tier changes {len(item.tier_changes)}" if item.tier_changes else "")
            for item in candidates[:SUMMARY_PREVIEW_LIMIT]
        )
    preview = ("\n".join(lines) + "\n").encode("utf-8")
    if len(preview) <= available:
        summary.write(preview)
        return True
    elif len(notice_bytes := notice_markdown.encode("utf-8")) <= available:
        summary.write(notice_bytes)
        return True
    return False


def input_strings(value: str, name: str, *, items: str = "strings") -> list[str]:
    """Decode an optional string-array input at the Action boundary."""
    if not value:
        return []
    message = f"The {name} input must be a JSON array of {items}."
    try:
        patterns = json.loads(value)
    except (ValueError, RecursionError) as error:
        raise ValueError(message) from error
    if not isinstance(patterns, list) or not all(
        isinstance(pattern, str) for pattern in patterns
    ):
        raise ValueError(message)
    return patterns


def comparison_paths(value: str, root: Path) -> list[str]:
    """Validate candidate labels without reading policy data outside the checkout."""
    names = input_strings(value, "compare-policies", items="file names")
    paths: list[str] = []
    for name in names:
        parts = name.split("/")
        if (
            not name
            or Path(name).is_absolute()
            or PureWindowsPath(name).drive
            or "\\" in name
            or any(part in ("", ".", "..") for part in parts)
            or any(ord(char) < 32 or ord(char) == 127 for char in name)
            or (
                os.name == "nt"
                and (":" in name or any(part != part.rstrip(" .") for part in parts))
            )
        ):
            raise ValueError(
                f"Comparison policy {name!r} must be a relative checkout file name."
            )
        try:
            resolved = (root / name).resolve()
        except (OSError, RuntimeError) as error:
            raise ValueError(
                f"Cannot resolve comparison policy {name!r}: {error}"
            ) from error
        if not resolved.is_relative_to(root):
            raise ValueError(
                f"Comparison policy {name!r} must remain inside the checkout."
            )
        paths.append(name)
    return paths


@contextmanager
def checkout_directory() -> Iterator[None]:
    """Select a checkout inside the Actions workspace for this invocation."""
    value = os.environ.get("WHATELSE_WORKING_DIRECTORY", "")
    if not value:
        yield
        return
    if (
        Path(value).is_absolute()
        or PureWindowsPath(value).drive
        or "\\" in value
        or ".." in value.split("/")
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError(
            "The working-directory input must be relative to GITHUB_WORKSPACE."
        )
    workspace_value = os.environ.get("GITHUB_WORKSPACE", "")
    if not workspace_value:
        raise ValueError(
            "GITHUB_WORKSPACE is required for the working-directory input."
        )
    try:
        workspace = Path(workspace_value).resolve(strict=True)
        target = (workspace / value).resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError(
            f"Cannot resolve working-directory {value!r}: {error}"
        ) from error
    if not target.is_relative_to(workspace) or not target.is_dir():
        raise ValueError(
            "The working-directory input must name a directory inside GITHUB_WORKSPACE."
        )
    try:
        checkout_root = Repository.discover(target).root.resolve()
    except GitError as error:
        raise ValueError(
            f"working-directory {value!r} must select a Git worktree root. "
            "Set it to the path used by actions/checkout."
        ) from error
    if checkout_root != target:
        raise ValueError(
            f"working-directory {value!r} resolves inside another checkout. "
            "Set it to the Git worktree root used by actions/checkout."
        )
    previous = Path.cwd()
    os.chdir(target)
    try:
        yield
    finally:
        os.chdir(previous)


def annotate_setup_error(message: str) -> None:
    """Publish program-authored recovery guidance on a GitHub Actions runner."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        escaped = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=Git Whatelse::{escaped}")


def main() -> int:
    try:
        with checkout_directory():
            return review_action()
    except (OSError, ValueError) as error:
        print(f"git whatelse action: {str(error)!a}", file=sys.stderr)
        annotate_setup_error(
            "Could not select the checkout. Set working-directory to the path used "
            "by actions/checkout, relative to GITHUB_WORKSPACE."
        )
        return 2


def discover_checkout() -> Repository:
    """Explain how to set up a checkout when Git discovery fails."""
    try:
        return Repository.discover()
    except GitError:
        message = (
            "Could not find a Git worktree in the current directory. "
            "Add actions/checkout as an earlier step with fetch-depth: 0. "
            "If actions/checkout uses path, "
            "set this Action's working-directory input to the same path."
        )
        print(f"git whatelse action: {message}", file=sys.stderr)
        annotate_setup_error(message)
        raise


def explain_incomplete_checkout(base: str, *, head: str, use_config: bool) -> None:
    """Add checkout guidance when the failed review lacks local Git data."""
    try:
        repo = discover_checkout()
        shallow = repo.shallow()
    except GitError:
        return
    merge_base: str | None = None
    try:
        head_oid = repo.resolve_revision(head) if head else None
        if shallow:
            merge_base = repo.merge_base(base, head_oid=head_oid)
    except AmbiguousMergeBaseError:
        return
    except GitError:
        if shallow:
            message = (
                "This checkout is shallow and Git could not resolve "
                "the head input or a common ancestor with the base input. "
                "Set fetch-depth: 0 on actions/checkout for this checkout, "
                "and verify base names an available "
                "commit or ref, along with any explicit head input."
            )
            print(f"git whatelse action: {message}", file=sys.stderr)
            annotate_setup_error(message)
        return
    try:
        if not repo.partial_clone():
            return
    except GitError:
        return
    if use_config:
        with suppress(GitError):
            try:
                _ = repo.branch_policy(base)
            except PartialClonePolicyError:
                message = (
                    "Use a fresh actions/checkout without filter or "
                    "sparse-checkout to include the base policy, or set use-config: 'false' "
                    "to skip shared policy."
                )
                print(f"git whatelse action: {message}", file=sys.stderr)
                annotate_setup_error(message)
                return
    try:
        if merge_base is None:
            merge_base = repo.merge_base(base, head_oid=head_oid)
    except GitError:
        return
    try:
        _ = repo.branch_changes(merge_base, head_oid=head_oid)
    except GitError:
        message = (
            "This partial checkout could not read the Git trees "
            "needed for review. Use a fresh actions/checkout without filter or "
            "sparse-checkout and set fetch-depth: 0."
        )
        print(f"git whatelse action: {message}", file=sys.stderr)
        annotate_setup_error(message)


def review_action() -> int:
    try:
        summary_notice = os.environ.get("WHATELSE_SUMMARY_NOTICE", "")
        if summary_notice not in ("", "true", "false"):
            message = "The summary-notice input must be true or false."
            raise ValueError(message)
        base = os.environ.get("WHATELSE_BASE", "")
        if not base:
            message = "Supply the base input when the event has no pull request or merge group base."
            annotate_setup_error(message)
            raise ValueError(message)
        override_url = os.environ.get("WHATELSE_REPOSITORY_URL", "")
        url = (
            normalize_repository_url(override_url)
            if override_url
            else repository_url(
                os.environ["GITHUB_SERVER_URL"], os.environ["GITHUB_REPOSITORY"]
            )
        )
        command = [
            "--markdown",
            f"--repository-url={url}",
            f"--base={base}",
        ]
        head = os.environ.get("WHATELSE_HEAD", "")
        if head:
            command.append(f"--head={head}")
        comparison_policy_root = None
        candidate_paths = os.environ.get("WHATELSE_COMPARE_POLICIES", "")
        if candidate_paths:
            comparison_policy_root = discover_checkout().root.resolve()
            command.extend(
                f"--compare-policy={name}"
                for name in comparison_paths(candidate_paths, comparison_policy_root)
            )
        for flag in ("broader", "follow-renames"):
            value = os.environ.get("WHATELSE_" + flag.upper().replace("-", "_"), "")
            if value not in ("", "true", "false"):
                message = f"The {flag} input must be true or false."
                raise ValueError(message)
            if value == "true":
                command.append(f"--{flag}")
            if value == "false":
                command.append(f"--no-{flag}")
        ranking = os.environ.get("WHATELSE_BROADER_RANKING", "")
        if ranking and ranking not in BROADER_RANKINGS:
            choices = " or ".join(BROADER_RANKINGS)
            message = f"The broader-ranking input must be {choices}."
            raise ValueError(message)
        if ranking:
            command.append(f"--broader-ranking={ranking}")
        use_config = os.environ.get("WHATELSE_USE_CONFIG", "")
        if use_config not in ("", "true", "false"):
            message = "The use-config input must be true or false."
            raise ValueError(message)
        if use_config == "false":
            command.append("--no-config")
        for action, clear in (("exclude", "exclusions"), ("include", "inclusions")):
            value = os.environ.get(f"WHATELSE_{action.upper()}_SUGGESTIONS", "")
            if not value:
                continue
            patterns = input_strings(value, f"{action}-suggestions")
            if patterns:
                command.extend(
                    f"--{action}-suggestion={pattern}" for pattern in patterns
                )
            else:
                command.append(f"--clear-{clear}")
        focus = os.environ.get("WHATELSE_FOCUS", "")
        if focus:
            patterns = input_strings(focus, "focus")
            command.extend(f"--focus={pattern}" for pattern in patterns)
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
        require_full_history = os.environ.get("WHATELSE_REQUIRE_FULL_HISTORY", "")
        if require_full_history not in ("", "true", "false"):
            message = "The require-full-history input must be true or false."
            raise ValueError(message)
        if require_full_history == "true" and discover_checkout().shallow():
            message = (
                "This checkout is shallow. Set fetch-depth: 0 on actions/checkout "
                "to use require-full-history."
            )
            annotate_setup_error(message)
            raise ValueError(message)
        status = cli_main(
            command,
            markdown_writer=append_review,
            comparison_writer=append_comparison,
            comparison_policy_root=comparison_policy_root,
        )
        if status == 2:
            explain_incomplete_checkout(
                base, head=head, use_config=use_config != "false"
            )
        return status
    except (OSError, ValueError, KeyError, GitError) as error:
        print(f"git whatelse action: {str(error)!a}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if sys.getfilesystemencoding() != "utf-8":
        # Decode Git's path bytes in UTF-8 even when the runner's locale is ASCII.
        os.execv(
            sys.executable,
            [sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve())],
        )
    raise SystemExit(main())
