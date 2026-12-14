"""Review this pull request with Action inputs and append a navigable GitHub job summary."""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import asdict, dataclass
from pathlib import Path, PureWindowsPath
from typing import BinaryIO, Final
from urllib.parse import urljoin, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from whatelse.action_annotations import MAX_NOTICES, suggestion_notices
from whatelse.analysis import BROADER_RANKINGS, EmptyReason, Suggestion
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
    ReviewMarkdownOptions,
    code,
    normalize_repository_url,
    render_review_markdown,
    review_revision_lines,
)

MAX_STEP_SUMMARY_BYTES: Final = 1024 * 1024
MAX_ACTION_OUTPUT_BYTES: Final = 1024 * 1024
SUMMARY_PREVIEW_LIMIT: Final = 5
EMPTY_NOTICES: Final[dict[EmptyReason, str]] = {
    "unseen_in_history": "No selected paths in eligible history.",
    "no_cochanges": "No eligible companion changed with the selected paths.",
    "filtered": "Path filters excluded all candidates.",
    "below_threshold": "No companion met the ranking thresholds.",
}
# GitHub rejects issue comment bodies longer than 65,536 characters.
MAX_COMMENT_LENGTH: Final = 65536
COMMENT_EVENTS: Final = frozenset({"pull_request", "pull_request_target"})
COMMENT_PAGE_LIMIT: Final = 100
GITHUB_API_TIMEOUT: Final = 30
PROJECT_URL: Final = "https://github.com/cynkai/git-whatelse"
COMMIT_ID: Final = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
COMMENT_KEY: Final = re.compile(r"[0-9a-f]{16}")
# With pr-comment: relay, a pull_request run from a fork, whose token is read-only,
# saves its review in an artifact. A workflow_run run then posts the comment.
RELAY_ARTIFACT: Final = re.compile(r"git-whatelse-pr-comment-([0-9a-f]{16})")
RELAY_FILE: Final = "pr-comment.json"
RELAY_VERSION: Final = 1
MAX_RELAY_BYTES: Final = 8 * 1024 * 1024
RELAY_TOO_LARGE: Final = f"The saved review exceeds {MAX_RELAY_BYTES >> 20} MiB."
MAX_RELAY_ARTIFACTS: Final = 10
ARTIFACT_PAGE_LIMIT: Final = 10
REDIRECT_CODES: Final = frozenset({301, 302, 303, 307, 308})
REVIEW_SCOPES: Final = frozenset({"branch", "staged", "worktree"})
SUGGESTION_KEYS: Final = (
    "path",
    "trigger",
    "together",
    "trigger_commits",
    "candidate_commits",
    "eligible_commits",
    "confidence",
    "lift",
    "evidence",
    "broader",
)
REVIEW_KEYS: Final = (
    "scope",
    "history_tip",
    "eligible_commits",
    "shallow",
    "changed",
    "suggestions",
    "previous_paths",
    "focus_patterns",
    "focus_paths",
    "reviewed_head",
    "review_base",
)
MARKDOWN_KEYS: Final = (
    "policy_source",
    "exclude_suggestions",
    "include_suggestions",
    "broader_ranking",
)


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
        if summary_written and _uses_merge_checkout(review):
            setting = code("head: ${{ github.event.pull_request.head.sha }}")
            note = (
                "\n\nThis review uses GitHub's merge checkout. "
                f"To review the PR head instead, set {setting} under {code('with')}.\n"
            ).encode()
            if summary.tell() + len(note) <= MAX_STEP_SUMMARY_BYTES:
                summary.write(note)
        summary.flush()
        if output is not None:
            output.write(output_bytes)
    if summary_written and os.environ.get("WHATELSE_SUMMARY_NOTICE") == "true":
        message = f"Review complete. Suggestions: {len(paths)}."
        if not paths and (reason := _empty_notice(review)):
            message += f" {reason}"
        print(
            f"::notice title=Git Whatelse::{message} "
            "Open the workflow run Summary for the review."
        )


def _uses_merge_checkout(review: Review) -> bool:
    """Only explain a default PR checkout when local Git confirms its head parent."""
    merge = review.reviewed_head
    if (
        os.environ.get("GITHUB_EVENT_NAME") != "pull_request"
        or os.environ.get("WHATELSE_HEAD")
        or not merge
        or merge != os.environ.get("GITHUB_SHA")
        or not COMMIT_ID.fullmatch(merge)
    ):
        return False
    try:
        head = pull_request_event().head_sha
        if not head or head == merge:
            return False
        return Repository.discover().resolve_revision(f"{merge}^2") == head
    except (OSError, ValueError, GitError):
        return False


def _empty_notice(review: Review) -> str:
    """Keep user-provided paths and patterns out of the workflow command."""
    if not review.changed:
        return "No changes since the merge base. Check the base and head."
    if review.focus_paths == []:
        return "No changed paths match the focus patterns."
    if not review.eligible_commits:
        return "No eligible history. Check history and max-files."
    return EMPTY_NOTICES[review.empty_reason] if review.empty_reason else ""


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
    lines = [notice_markdown, *_preview_lines(review, candidates)]
    preview = ("\n".join(lines) + "\n").encode("utf-8")
    if len(preview) <= available:
        summary.write(preview)
        return True
    elif len(notice_bytes := notice_markdown.encode("utf-8")) <= available:
        summary.write(notice_bytes)
        return True
    return False


def _preview_lines(
    review: Review, candidates: tuple[CandidateReview, ...]
) -> list[str]:
    """List the top-ranked paths and policy differences without their evidence."""
    suggestion_count = len(review.suggestions)
    noun = "suggestion" if suggestion_count == 1 else "suggestions"
    lines = [f"Baseline ranked {suggestion_count} {noun}.", ""]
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
    return lines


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
    if (
        os.environ.get("GITHUB_EVENT_NAME") == "workflow_run"
        and os.environ.get("WHATELSE_PR_COMMENT") == "relay"
    ):
        # The comment workflow has no checkout. It only posts saved reviews.
        return relay_comments()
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
    target_run = os.environ.get("GITHUB_EVENT_NAME") == "pull_request_target"
    merge_base: str | None = None
    try:
        head_oid = repo.resolve_revision(head) if head else None
    except GitError:
        if shallow and not target_run:
            explain_shallow_checkout()
        else:
            explain_missing_head(head, target_run=target_run)
        return
    try:
        if shallow:
            merge_base = repo.merge_base(base, head_oid=head_oid)
    except AmbiguousMergeBaseError:
        return
    except GitError:
        if shallow:
            explain_shallow_checkout()
        return
    try:
        if not repo.partial_clone():
            if not shallow:
                try:
                    _ = repo.resolve_revision(base)
                except GitError:
                    message = (
                        "The base input does not resolve to a local commit. "
                        "Verify the base ref or commit ID and fetch it in an earlier "
                        "step if it exists only on the remote."
                    )
                    print(f"git whatelse action: {message}", file=sys.stderr)
                    annotate_setup_error(message)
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


def explain_shallow_checkout() -> None:
    message = (
        "This checkout is shallow and Git could not resolve "
        "the head input or a common ancestor with the base input. "
        "Set fetch-depth: 0 on actions/checkout for this checkout, "
        "and verify base names an available "
        "commit or ref, along with any explicit head input."
    )
    print(f"git whatelse action: {message}", file=sys.stderr)
    annotate_setup_error(message)


def explain_missing_head(head: str, *, target_run: bool) -> None:
    """Explain how to provide a head commit that the checkout lacks."""
    if target_run:
        message = (
            "pull_request_target runs check out the default branch, so this checkout "
            "lacks the pull request head. Review pull requests in a pull_request "
            "workflow, which checks out the pull request."
        )
        print(f"git whatelse action: {message}", file=sys.stderr)
        annotate_setup_error(message)
        return
    advice = (
        "If the head commit exists only on the remote, fetch it in an earlier "
        "step without checking it out: git fetch --no-tags origin "
    )
    # Only a validated commit ID reaches the log; the annotation stays static.
    target = head if COMMIT_ID.fullmatch(head) else "<commit>"
    print(f"git whatelse action: {advice}{target}", file=sys.stderr)
    annotate_setup_error(f"{advice}<commit>")


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Keep the token on the configured API host by refusing redirects."""

    def redirect_request(self, *args: object) -> None:
        return None


@dataclass(frozen=True, slots=True)
class IssueComment:
    id: int
    body: str


class CommentApi:
    """Read and write pull request comments through the GitHub REST API."""

    def __init__(self, api_url: str, repository: str, token: str) -> None:
        parts = urlsplit(api_url)
        if (
            parts.scheme not in ("http", "https")
            or not parts.netloc
            or parts.query
            or parts.fragment
        ):
            message = "GITHUB_API_URL must be an HTTP or HTTPS URL."
            raise ValueError(message)
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or any(
            part in (".", "..") for part in repository.split("/")
        ):
            message = "GITHUB_REPOSITORY must name an owner/repository."
            raise ValueError(message)
        if not token:
            message = "No GitHub token is available."
            raise ValueError(message)
        self._origin = (parts.scheme, parts.netloc)
        self._repository = f"{api_url.rstrip('/')}/repos/{repository}"
        self._token = token
        self._opener = urllib.request.build_opener(_NoRedirects)

    def _authorized(
        self, method: str, url: str, data: bytes | None = None
    ) -> urllib.request.Request:
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("Authorization", f"Bearer {self._token}")
        request.add_header("User-Agent", "git-whatelse-action")
        request.add_header("X-GitHub-Api-Version", "2022-11-28")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        return request

    def _request(
        self, method: str, url: str, body: str | None = None
    ) -> tuple[object, str]:
        data = None if body is None else json.dumps({"body": body}).encode("utf-8")
        request = self._authorized(method, url, data)
        with self._opener.open(request, timeout=GITHUB_API_TIMEOUT) as response:
            content = response.read()
            link = response.headers.get("Link", "")
        try:
            return (json.loads(content) if content else None), link
        except (ValueError, RecursionError) as error:
            message = "GitHub returned a response that is not JSON."
            raise ValueError(message) from error

    def find(self, number: int, marker: str) -> IssueComment | None:
        """Return the first comment the workflow bot wrote with this marker."""
        url = f"{self._repository}/issues/{number}/comments?per_page=100"
        for _ in range(COMMENT_PAGE_LIMIT):
            comments, link = self._request("GET", url)
            if not isinstance(comments, list):
                message = "GitHub returned an unexpected comment list."
                raise ValueError(message)
            for comment in comments:
                if _is_marked_bot_comment(comment, marker):
                    return IssueComment(comment["id"], comment["body"])
            following = self._next_page(link)
            if following is None:
                return None
            url = following
        message = f"Stopped after {COMMENT_PAGE_LIMIT} pages of pull request comments."
        raise ValueError(message)

    def _next_page(self, link: str) -> str | None:
        for target, relations in re.findall(r'<([^>]*)>\s*;\s*rel="([^"]*)"', link):
            if "next" in relations.split():
                parts = urlsplit(target)
                if (parts.scheme, parts.netloc) != self._origin:
                    message = "GitHub linked the next page on another host."
                    raise ValueError(message)
                return target
        return None

    def pull_request_head(self, number: int) -> PullRequestHead:
        """Return the pull request's head commit and repository right now."""
        pull_request, _ = self._request("GET", f"{self._repository}/pulls/{number}")
        head = pull_request.get("head") if isinstance(pull_request, dict) else None
        sha = head.get("sha") if isinstance(head, dict) else None
        if not isinstance(sha, str) or not COMMIT_ID.fullmatch(sha):
            message = "GitHub returned a pull request without a head commit."
            raise ValueError(message)
        return PullRequestHead(sha, _positive(_repository(head).get("id")))

    def relay_artifacts(self, run_id: int) -> list[RelayArtifact]:
        """List the unexpired reviews that a workflow run saved for comments."""
        url = f"{self._repository}/actions/runs/{run_id}/artifacts?per_page=100"
        found: list[RelayArtifact] = []
        for _ in range(ARTIFACT_PAGE_LIMIT):
            listing, link = self._request("GET", url)
            artifacts = listing.get("artifacts") if isinstance(listing, dict) else None
            if not isinstance(artifacts, list):
                message = "GitHub returned an unexpected artifact list."
                raise ValueError(message)
            for item in artifacts:
                artifact = _relay_artifact(item)
                if artifact is not None:
                    found.append(artifact)
            following = self._next_page(link)
            if following is None:
                return found
            url = following
        message = (
            f"Stopped after {ARTIFACT_PAGE_LIMIT} pages of workflow run artifacts."
        )
        raise ValueError(message)

    def download_artifact(self, artifact_id: int) -> bytes:
        """Fetch an artifact archive. Only the API host receives the token."""
        url = f"{self._repository}/actions/artifacts/{artifact_id}/zip"
        try:
            return self._download(self._authorized("GET", url))
        except urllib.error.HTTPError as error:
            if error.code not in REDIRECT_CODES:
                raise
            location = error.headers.get("Location", "")
            error.close()
        # GitHub answers with a short-lived signed URL on a storage host. The
        # signature grants access, so that request carries no credentials.
        target = urljoin(url, location)
        parts = urlsplit(target)
        if not location or parts.scheme not in ("https", self._origin[0]):
            message = "GitHub redirected the artifact download to an unexpected URL."
            raise ValueError(message)
        request = urllib.request.Request(target, method="GET")
        request.add_header("User-Agent", "git-whatelse-action")
        try:
            return self._download(request)
        except urllib.error.HTTPError as error:
            error.close()
            # Permissions apply to the API request. Storage errors need no grant.
            message = f"The artifact storage returned HTTP {error.code}."
            raise ValueError(message) from error

    def _download(self, request: urllib.request.Request) -> bytes:
        with self._opener.open(request, timeout=GITHUB_API_TIMEOUT) as response:
            length = response.headers.get("Content-Length", "")
            if re.fullmatch(r"[0-9]+", length) and int(length) > MAX_RELAY_BYTES:
                raise RelayError(RELAY_TOO_LARGE)
            data = response.read(MAX_RELAY_BYTES + 1)
        if len(data) > MAX_RELAY_BYTES:
            raise RelayError(RELAY_TOO_LARGE)
        return data

    def create(self, number: int, body: str) -> None:
        self._request("POST", f"{self._repository}/issues/{number}/comments", body)

    def update(self, comment_id: int, body: str) -> None:
        self._request("PATCH", f"{self._repository}/issues/comments/{comment_id}", body)


def _is_marked_bot_comment(comment: object, marker: str) -> bool:
    """Skip people's comments, so quoting the marker cannot redirect updates."""
    if not isinstance(comment, dict):
        return False
    user, body, comment_id = (comment.get(key) for key in ("user", "body", "id"))
    return (
        isinstance(user, dict)
        and user.get("type") == "Bot"
        and isinstance(body, str)
        and body.startswith(marker)
        and isinstance(comment_id, int)
        and not isinstance(comment_id, bool)
    )


def comment_key() -> str:
    """Identify one workflow job's comment across runs on a pull request."""
    names = ("GITHUB_WORKFLOW", "GITHUB_JOB", "WHATELSE_WORKING_DIRECTORY")
    identity = "\0".join(os.environ.get(name, "") for name in names)
    digest = hashlib.sha256(identity.encode("utf-8", "surrogateescape")).hexdigest()
    return digest[:16]


def comment_marker(key: str | None = None) -> str:
    """Mark this job's comment, or the comment of the job that saved a review."""
    return f"<!-- git-whatelse:pr-comment:{comment_key() if key is None else key} -->"


def comment_body(
    marker: str,
    markdown: str,
    review: Review,
    candidates: tuple[CandidateReview, ...],
    run_url: str | None,
) -> str:
    """Fit the report into one comment, falling back to its ranked paths."""
    footer = f"\n<sub>Posted by [Git Whatelse]({PROJECT_URL})" + (
        f" from [this workflow run]({run_url}).</sub>\n"
        if run_url is not None
        else ".</sub>\n"
    )
    too_long = [
        "### Git Whatelse",
        "",
        "The full report is too long for a pull request comment. "
        "Open the workflow run Summary for the evidence.",
        "",
    ]
    preview = "\n".join([*too_long, *_preview_lines(review, candidates)]) + "\n"
    count = len(review.suggestions)
    noun = "suggestion" if count == 1 else "suggestions"
    minimal = "\n".join([*too_long, f"Baseline ranked {count} {noun}."]) + "\n"
    for content in (markdown, preview):
        body = f"{marker}\n{content.rstrip()}\n{footer}"
        if len(body.encode("utf-16-le")) // 2 <= MAX_COMMENT_LENGTH:
            return body
    return f"{marker}\n{minimal}{footer}"


def workflow_run_url() -> str | None:
    """Link the run that produced the comment, when the runner identifies it."""
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    if not re.fullmatch(r"[0-9]+", run_id):
        return None
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    return run_url(run_id, attempt if re.fullmatch(r"[1-9][0-9]*", attempt) else None)


def run_url(run_id: int | str, attempt: int | str | None) -> str | None:
    """Link a run of the workflow repository, or give None outside GitHub Actions."""
    try:
        url = repository_url(
            os.environ.get("GITHUB_SERVER_URL", ""),
            os.environ.get("GITHUB_REPOSITORY", ""),
        )
    except ValueError:
        return None
    suffix = "" if attempt is None else f"/attempts/{attempt}"
    return f"{url}/actions/runs/{run_id}{suffix}"


def evidence_url() -> str:
    """Link evidence to the repository-url input or to the workflow repository."""
    override = os.environ.get("WHATELSE_REPOSITORY_URL", "")
    if override:
        return normalize_repository_url(override)
    return repository_url(
        os.environ.get("GITHUB_SERVER_URL", ""),
        os.environ.get("GITHUB_REPOSITORY", ""),
    )


@dataclass(frozen=True, slots=True)
class PullRequestEvent:
    """The pull request fields that the review and its comment rely on."""

    number: int
    head_sha: str | None
    from_fork: bool
    public: bool


@dataclass(frozen=True, slots=True)
class PullRequestHead:
    sha: str
    repository: int | None


@dataclass(frozen=True, slots=True)
class TriggeringRun:
    """The pull_request run whose saved reviews a workflow_run run posts."""

    id: int
    attempt: int | None
    head_sha: str
    head_repository: int | None


def event_payload() -> object:
    """Load the webhook payload of the event that started the run."""
    path = os.environ.get("GITHUB_EVENT_PATH", "")
    if not path:
        message = "GITHUB_EVENT_PATH is not set."
        raise ValueError(message)
    try:
        with Path(path).open("rb") as stream:
            return json.load(stream)
    except (ValueError, RecursionError) as error:
        message = "The event payload is not valid JSON."
        raise ValueError(message) from error


def pull_request_event() -> PullRequestEvent:
    """Read the pull request from the event that started the run."""
    event = event_payload()
    pull_request = event.get("pull_request") if isinstance(event, dict) else None
    if not isinstance(pull_request, dict):
        pull_request = {}
    number = pull_request.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        message = "The event payload has no pull request number."
        raise ValueError(message)
    head = pull_request.get("head")
    sha = head.get("sha") if isinstance(head, dict) else None
    base = _repository(pull_request.get("base"))
    return PullRequestEvent(
        number,
        sha if isinstance(sha, str) and COMMIT_ID.fullmatch(sha) else None,
        _from_fork(pull_request),
        base.get("private") is False,
    )


def triggering_run() -> TriggeringRun | None:
    """Read the finished run from a workflow_run event, if it ran for a pull request."""
    event = event_payload()
    run = event.get("workflow_run") if isinstance(event, dict) else None
    if not isinstance(run, dict):
        message = "The event payload has no workflow run."
        raise ValueError(message)
    if run.get("event") != "pull_request":
        return None
    run_id, sha = _positive(run.get("id")), run.get("head_sha")
    if run_id is None or not isinstance(sha, str) or not COMMIT_ID.fullmatch(sha):
        message = "The event payload has no workflow run ID or head commit."
        raise ValueError(message)
    head = run.get("head_repository")
    return TriggeringRun(
        run_id,
        _positive(run.get("run_attempt")),
        sha,
        _positive(head.get("id")) if isinstance(head, dict) else None,
    )


def _repository(side: object) -> dict[str, object]:
    repository = side.get("repo") if isinstance(side, dict) else None
    return repository if isinstance(repository, dict) else {}


def _positive(value: object) -> int | None:
    """Accept a GitHub ID or run attempt, which a JSON boolean must not pass for."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _from_fork(pull_request: dict[str, object]) -> bool:
    """Tell whether the head branch lives outside the base repository."""
    base = _repository(pull_request.get("base")).get("id")
    if not isinstance(base, int) or isinstance(base, bool):
        return False
    # A deleted fork leaves the head without a repository.
    return _repository(pull_request.get("head")).get("id") != base


def review_head(event: str) -> str:
    """Review the pull request head when pull_request_target checks out the base."""
    head = os.environ.get("WHATELSE_HEAD", "")
    if head or event != "pull_request_target":
        return head
    sha = pull_request_event().head_sha
    if sha is None:
        message = (
            "The event payload has no pull request head commit. Set the head input."
        )
        raise ValueError(message)
    return sha


def _http_error_detail(error: urllib.error.HTTPError) -> str:
    """Quote GitHub's short error message, such as a locked conversation."""
    try:
        payload = json.loads(error.read(65536) or b"null")
    except (OSError, ValueError, RecursionError):
        return ""
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, str):
        return ""
    visible = "".join(char for char in message if char.isprintable())[:200].strip()
    return f" GitHub said: {visible.rstrip('.')}." if visible else ""


def _warn_comment(reason: str, where: str = "the workflow run Summary") -> None:
    message = (
        f"Could not post the pull request comment. {reason} "
        f"The review is still in {where}."
    )
    escaped = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::warning title=Git Whatelse::{escaped}")


def publish_comment(
    markdown: str,
    review: Review,
    candidates: tuple[CandidateReview, ...],
    options: ReviewMarkdownOptions | None,
    *,
    relay: bool = False,
) -> None:
    """Create or refresh this job's comment without failing a finished review."""
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    if event not in COMMENT_EVENTS:
        print(
            "git whatelse action: pr-comment applies to pull_request events. "
            f"Skipped the comment for {event or 'this run'}.",
            file=sys.stderr,
        )
        return
    from_fork = False
    try:
        pull_request = pull_request_event()
        number, from_fork = pull_request.number, pull_request.from_fork
        if event == "pull_request" and from_fork and relay:
            if candidates or options is None:
                print(
                    "git whatelse action: The comment workflow posts reviews, not "
                    "policy comparisons. The comparison is in the workflow run Summary.",
                    file=sys.stderr,
                )
                return
            save_relay(number, review, options)
            return
        if event == "pull_request" and from_fork and pull_request.public:
            print(
                "git whatelse action: Skipped the pull request comment. In a public "
                "repository, GitHub gives pull_request runs from forks a read-only "
                "token. The review is in the workflow run Summary. To post it from "
                "a workflow_run workflow, set pr-comment to relay.",
                file=sys.stderr,
            )
            return
        api = CommentApi(
            os.environ.get("GITHUB_API_URL") or "https://api.github.com",
            os.environ.get("GITHUB_REPOSITORY", ""),
            os.environ.get("WHATELSE_GITHUB_TOKEN", ""),
        )
        marker = comment_marker()
        update_comment(
            api,
            number,
            marker,
            comment_body(marker, markdown, review, candidates, workflow_run_url()),
            report=bool(
                review.suggestions
                or any(
                    item.added or item.removed or item.rank_changes
                    for item in candidates
                )
            ),
            head=pull_request.head_sha,
        )
    except urllib.error.HTTPError as error:
        hint = ""
        if error.code in (401, 403, 404) and from_fork and event == "pull_request":
            hint = (
                " This pull request comes from a fork. Its pull_request runs receive "
                "a read-only token unless the repository's Actions settings send "
                "write tokens to workflows from fork pull requests."
            )
        elif error.code in (401, 403, 404):
            hint = (
                " Grant pull-requests: write in the workflow permissions. "
                "Pull requests from forks receive a read-only token."
            )
        detail = _http_error_detail(error)
        _warn_comment(f"GitHub returned HTTP {error.code}.{detail}{hint}")
    except (OSError, ValueError) as error:
        _warn_comment(str(error))


def update_comment(
    api: CommentApi,
    number: int,
    marker: str,
    body: str,
    *,
    report: bool,
    head: str | None,
) -> None:
    """Create the marked comment when there is news, or bring it up to date."""
    existing = api.find(number, marker)
    if existing is not None and existing.body.replace("\r\n", "\n") == body:
        return
    if existing is None and not report:
        print(
            "git whatelse action: No suggestions to report. "
            "Skipped creating a pull request comment.",
            file=sys.stderr,
        )
        return
    # Runs can finish out of order. Leave the comment to the run for the
    # current head, and skip the write when the run is already outdated.
    if head is not None and api.pull_request_head(number).sha != head:
        print(
            f"git whatelse action: The head of pull request #{number} changed "
            "after this run started. Skipped the comment so the run for the "
            "current head can post it.",
            file=sys.stderr,
        )
        return
    if existing is None:
        api.create(number, body)
        print(
            f"git whatelse action: Commented on pull request #{number}.",
            file=sys.stderr,
        )
    else:
        api.update(existing.id, body)
        print(
            f"git whatelse action: Updated the comment on pull request #{number}.",
            file=sys.stderr,
        )


class RelayError(ValueError):
    """A saved review is not one that this version of the Action wrote."""


@dataclass(frozen=True, slots=True)
class RelayArtifact:
    id: int
    comment: str
    size: int


@dataclass(frozen=True, slots=True)
class RelayedReview:
    """What a fork's pull_request run saved for the comment workflow to post."""

    comment: str
    number: int
    review: Review
    options: ReviewMarkdownOptions


def relay_document(
    key: str, number: int, review: Review, options: ReviewMarkdownOptions
) -> bytes:
    """Encode the data a comment renders, for a later run to render again."""
    saved_review = asdict(review)
    if review.empty_reason is None:
        del saved_review["empty_reason"]
    document = {
        "version": RELAY_VERSION,
        "comment": key,
        "pull_request": number,
        "review": saved_review,
        "markdown": asdict(options),
    }
    return json.dumps(
        document, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode("ascii")


def save_relay(number: int, review: Review, options: ReviewMarkdownOptions) -> None:
    """Leave a fork pull request's review for the comment workflow to post."""
    key = comment_key()
    data = relay_document(key, number, review, options)
    if len(data) > MAX_RELAY_BYTES:
        print(
            "git whatelse action: The review is too large for the comment "
            "workflow. It is in the workflow run Summary.",
            file=sys.stderr,
        )
        return
    temporary = os.environ.get("RUNNER_TEMP", "")
    output = os.environ.get("GITHUB_OUTPUT", "")
    if not temporary or not output:
        message = (
            "Saving the review for the comment workflow needs "
            "RUNNER_TEMP and GITHUB_OUTPUT."
        )
        raise ValueError(message)
    path = Path(temporary, "git-whatelse", key, RELAY_FILE)
    if "\n" in str(path) or "\r" in str(path):
        message = "RUNNER_TEMP must not contain line breaks."
        raise ValueError(message)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    lines = (
        f"relay-file={path}{os.linesep}"
        f"relay-name=git-whatelse-pr-comment-{key}{os.linesep}"
    )
    with Path(output).open("a+b") as stream:
        stream.write(_line_separator(stream) + lines.encode("utf-8"))
    print(
        f"git whatelse action: Saved the review of pull request #{number} "
        "for the comment workflow.",
        file=sys.stderr,
    )


def _relay_artifact(item: object) -> RelayArtifact | None:
    """Keep the artifacts that pr-comment: relay saves, by their exact names."""
    if not isinstance(item, dict) or item.get("expired") is True:
        return None
    name, size = item.get("name"), item.get("size_in_bytes")
    matched = RELAY_ARTIFACT.fullmatch(name) if isinstance(name, str) else None
    artifact_id = _positive(item.get("id"))
    if (
        matched is None
        or artifact_id is None
        or not isinstance(size, int)
        or isinstance(size, bool)
    ):
        return None
    return RelayArtifact(artifact_id, matched[1], size)


def relay_file(archive: bytes) -> bytes:
    """Read the saved review from an artifact archive within the size limit."""
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            entries = bundle.infolist()
            if len(entries) != 1 or entries[0].filename != RELAY_FILE:
                message = f"The artifact must hold {RELAY_FILE} alone."
                raise RelayError(message)
            if entries[0].file_size > MAX_RELAY_BYTES:
                raise RelayError(RELAY_TOO_LARGE)
            with bundle.open(entries[0]) as stream:
                data = stream.read(MAX_RELAY_BYTES + 1)
    except RelayError:
        raise
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
        NotImplementedError,
        RuntimeError,
        EOFError,
        OSError,
        ValueError,
    ) as error:
        message = "The artifact is not a readable ZIP archive."
        raise RelayError(message) from error
    if len(data) > MAX_RELAY_BYTES:
        raise RelayError(RELAY_TOO_LARGE)
    return data


def parse_relay(data: bytes) -> RelayedReview:
    """Accept only the review fields a comment renders, each with its exact type."""
    try:
        document = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_unique_keys,
            parse_constant=_no_constant,
        )
    except RelayError:
        raise
    except (ValueError, RecursionError) as error:
        message = "The saved review is not UTF-8 JSON."
        raise RelayError(message) from error
    version = document.get("version") if isinstance(document, dict) else None
    if (
        not isinstance(version, int)
        or isinstance(version, bool)
        or version != RELAY_VERSION
    ):
        message = (
            "The saved review has another format. Use the same Git Whatelse "
            "release in the review and comment workflows."
        )
        raise RelayError(message)
    fields = _object(
        document,
        ("version", "comment", "pull_request", "review", "markdown"),
        "layout",
    )
    comment = fields["comment"]
    if not isinstance(comment, str) or not COMMENT_KEY.fullmatch(comment):
        raise _invalid("comment key")
    return RelayedReview(
        comment,
        _count(fields["pull_request"], "pull request number", minimum=1),
        _review(fields["review"]),
        _markdown_options(fields["markdown"]),
    )


def _invalid(name: str) -> RelayError:
    return RelayError(f"The saved review has an invalid {name}.")


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    document = dict(pairs)
    if len(document) != len(pairs):
        message = "The saved review repeats a key."
        raise RelayError(message)
    return document


def _no_constant(name: str) -> object:
    message = "The saved review has a number that is not finite."
    raise RelayError(message)


def _object(value: object, keys: tuple[str, ...], name: str) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != set(keys):
        raise _invalid(name)
    return value


def _count(value: object, name: str, *, minimum: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise _invalid(name)
    return value


def _ratio(value: object, name: str, *, maximum: float) -> float:
    if (
        not isinstance(value, float)
        or not math.isfinite(value)
        or not 0 <= value <= maximum
    ):
        raise _invalid(name)
    return value


def _flag(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise _invalid(name)
    return value


def _text(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise _invalid(name)
    return value


def _texts(value: object, name: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _invalid(name)
    return value


def _commit(value: object, name: str) -> str:
    if not isinstance(value, str) or not COMMIT_ID.fullmatch(value):
        raise _invalid(name)
    return value


def _optional_commit(value: object, name: str) -> str | None:
    return None if value is None else _commit(value, name)


def _suggestion(value: object) -> Suggestion:
    item = _object(value, SUGGESTION_KEYS, "suggestion")
    evidence = item["evidence"]
    if not isinstance(evidence, list):
        raise _invalid("evidence list")
    return Suggestion(
        path=_text(item["path"], "suggested path"),
        trigger=_text(item["trigger"], "trigger path"),
        together=_count(item["together"], "commit count"),
        trigger_commits=_count(item["trigger_commits"], "commit count"),
        candidate_commits=_count(item["candidate_commits"], "commit count"),
        eligible_commits=_count(item["eligible_commits"], "commit count"),
        confidence=_ratio(item["confidence"], "confidence", maximum=1.0),
        lift=_ratio(item["lift"], "lift", maximum=math.inf),
        evidence=tuple(_commit(oid, "evidence commit") for oid in evidence),
        broader=_flag(item["broader"], "broader flag"),
    )


def _review(value: object) -> Review:
    keys: tuple[str, ...] = REVIEW_KEYS
    empty_reason = None
    if isinstance(value, dict) and "empty_reason" in value:
        keys = (*keys, "empty_reason")
        reason = _text(value["empty_reason"], "empty reason")
        empty_reason = next((key for key in EMPTY_NOTICES if key == reason), None)
        if empty_reason is None:
            raise _invalid("empty reason")
    review = _object(value, keys, "review")
    scope, suggestions = review["scope"], review["suggestions"]
    previous, focus_paths = review["previous_paths"], review["focus_paths"]
    if not isinstance(scope, str) or scope not in REVIEW_SCOPES:
        raise _invalid("review scope")
    if not isinstance(suggestions, list):
        raise _invalid("suggestion list")
    if previous is not None and not isinstance(previous, dict):
        raise _invalid("earlier path list")
    return Review(
        scope=scope,
        history_tip=_optional_commit(review["history_tip"], "history tip"),
        eligible_commits=_count(review["eligible_commits"], "commit count"),
        shallow=_flag(review["shallow"], "shallow flag"),
        changed=_texts(review["changed"], "changed path list"),
        suggestions=[_suggestion(item) for item in suggestions],
        previous_paths=(
            None
            if previous is None
            else {
                path: _texts(names, "earlier path list")
                for path, names in previous.items()
            }
        ),
        focus_patterns=tuple(_texts(review["focus_patterns"], "focus pattern list")),
        focus_paths=(
            None if focus_paths is None else _texts(focus_paths, "focus path list")
        ),
        reviewed_head=_optional_commit(review["reviewed_head"], "reviewed head"),
        review_base=_optional_commit(review["review_base"], "comparison base"),
        empty_reason=empty_reason,
    )


def _markdown_options(value: object) -> ReviewMarkdownOptions:
    options = _object(value, MARKDOWN_KEYS, "report settings")
    source, ranking = options["policy_source"], options["broader_ranking"]
    if source is not None and not isinstance(source, str):
        raise _invalid("policy source")
    if ranking is not None and (
        not isinstance(ranking, str) or ranking not in BROADER_RANKINGS
    ):
        raise _invalid("broader ranking")
    return ReviewMarkdownOptions(
        policy_source=source,
        exclude_suggestions=tuple(
            _texts(options["exclude_suggestions"], "exclusion pattern list")
        ),
        include_suggestions=tuple(
            _texts(options["include_suggestions"], "inclusion pattern list")
        ),
        broader_ranking=ranking,
    )


def _warn_relay(error: urllib.error.HTTPError, where: str) -> None:
    hint = (
        " Grant actions: read and pull-requests: write in the comment workflow's "
        "permissions."
        if error.code in (401, 403)
        else ""
    )
    detail = _http_error_detail(error)
    _warn_comment(f"GitHub returned HTTP {error.code}.{detail}{hint}", where)


def relay_comments() -> int:
    """Post the reviews that a fork's pull_request run saved for this workflow_run run."""
    where = "the Summary of the pull_request workflow run"
    try:
        run = triggering_run()
        if run is None:
            print(
                "git whatelse action: The workflow run that triggered this one did "
                "not run for a pull_request event, so there is no review to post.",
                file=sys.stderr,
            )
            return 0
        where = f"the Summary of workflow run {run.id}"
        api = CommentApi(
            os.environ.get("GITHUB_API_URL") or "https://api.github.com",
            os.environ.get("GITHUB_REPOSITORY", ""),
            os.environ.get("WHATELSE_GITHUB_TOKEN", ""),
        )
        artifacts = api.relay_artifacts(run.id)
    except urllib.error.HTTPError as error:
        _warn_relay(error, where)
        return 0
    except (OSError, ValueError) as error:
        _warn_comment(str(error), where)
        return 0
    if not artifacts:
        print(
            f"git whatelse action: Workflow run {run.id} saved no review to post.",
            file=sys.stderr,
        )
        return 0
    if len(artifacts) > MAX_RELAY_ARTIFACTS:
        _warn_comment(
            f"Workflow run {run.id} saved {len(artifacts)} reviews. "
            f"The comment workflow posts up to {MAX_RELAY_ARTIFACTS}.",
            where,
        )
    for artifact in artifacts[:MAX_RELAY_ARTIFACTS]:
        relay_comment(api, run, artifact, where)
    return 0


def relay_comment(
    api: CommentApi, run: TriggeringRun, artifact: RelayArtifact, where: str
) -> None:
    """Post one saved review, only on the pull request that the run reviewed."""
    try:
        if artifact.size > MAX_RELAY_BYTES:
            raise RelayError(RELAY_TOO_LARGE)
        relayed = parse_relay(relay_file(api.download_artifact(artifact.id)))
        if relayed.comment != artifact.comment:
            message = "The saved review does not match its artifact name."
            raise RelayError(message)
        number = relayed.number
        # The artifact comes from code the pull request controls. Post only on
        # a pull request whose head is still the run's commit in the run's
        # head repository, which a fork cannot claim for another fork.
        head = api.pull_request_head(number)
        if head.repository is None or head.repository != run.head_repository:
            _warn_comment(
                f"Workflow run {run.id} saved a review for pull request #{number}, "
                "which does not come from the run's head repository.",
                where,
            )
            return
        if head.sha != run.head_sha:
            print(
                f"git whatelse action: Pull request #{number} has commits newer "
                f"than workflow run {run.id}. Skipped the comment so the run for "
                "the current head can post it.",
                file=sys.stderr,
            )
            return
        markdown = render_review_markdown(
            relayed.review, evidence_url(), **asdict(relayed.options)
        )
        marker = comment_marker(relayed.comment)
        update_comment(
            api,
            number,
            marker,
            comment_body(
                marker,
                markdown,
                relayed.review,
                (),
                run_url(run.id, run.attempt),
            ),
            report=bool(relayed.review.suggestions),
            head=None,
        )
    except urllib.error.HTTPError as error:
        _warn_relay(error, where)
    except (OSError, ValueError) as error:
        _warn_comment(str(error), where)


def annotate_suggestions(review: Review, *, summary_notice: bool) -> None:
    """Show each suggestion as a notice on the changed file it came from.

    GitHub shows the notices on the commit that the run reports on: the pull
    request head, or GITHUB_SHA for other events.
    """
    if not review.suggestions or review.review_base is None:
        return
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    try:
        commit = (
            pull_request_event().head_sha
            if event in ("pull_request", "pull_request_target")
            else os.environ.get("GITHUB_SHA", "")
        )
        if not commit or not COMMIT_ID.fullmatch(commit):
            message = "The run has no commit to annotate."
            raise ValueError(message)
        repo = Repository.discover()
        try:
            start = repo.merge_base(review.review_base, head_oid=commit)
        except GitError as error:
            message = (
                f"Commit {commit[:12]} is not in the checkout. "
                "Set fetch-depth: 0 on actions/checkout."
            )
            raise ValueError(message) from error
        run_merge_review = (
            event == "pull_request"
            and review.reviewed_head is not None
            and review.reviewed_head == os.environ.get("GITHUB_SHA", "")
        )
        if review.reviewed_head != commit and not run_merge_review:
            message = (
                "The reviewed head differs from the commit this run annotates. "
                "Review the commit that this run displays to show suggestion annotations."
            )
            raise ValueError(message)
        notices, notes = suggestion_notices(
            review.suggestions,
            lambda path: repo.first_changed_line(start, path, head_oid=commit),
            commit=commit,
            limit=MAX_NOTICES - (1 if summary_notice else 0),
        )
    except (OSError, ValueError, GitError) as error:
        print(
            f"git whatelse action: Skipped suggestion annotations. {str(error)!a}",
            file=sys.stderr,
        )
        return
    for notice in notices:
        print(notice)
    for note in notes:
        print(f"git whatelse action: {note}", file=sys.stderr)


def review_action() -> int:
    try:
        summary_notice = os.environ.get("WHATELSE_SUMMARY_NOTICE", "")
        if summary_notice not in ("", "true", "false"):
            message = "The summary-notice input must be true or false."
            raise ValueError(message)
        annotations = os.environ.get("WHATELSE_SUGGESTION_ANNOTATIONS", "")
        if annotations not in ("", "true", "false"):
            message = "The suggestion-annotations input must be true or false."
            raise ValueError(message)
        pr_comment = os.environ.get("WHATELSE_PR_COMMENT", "")
        if pr_comment not in ("", "true", "false", "relay"):
            message = "The pr-comment input must be true, false or relay."
            raise ValueError(message)
        base = os.environ.get("WHATELSE_BASE", "")
        if not base:
            message = "Supply the base input when the event has no pull request or merge group base."
            annotate_setup_error(message)
            raise ValueError(message)
        url = evidence_url()
        command = [
            "--markdown",
            f"--repository-url={url}",
            f"--base={base}",
        ]
        head = review_head(os.environ.get("GITHUB_EVENT_NAME", ""))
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
        published: list[
            tuple[
                str,
                Review,
                tuple[CandidateReview, ...],
                ReviewMarkdownOptions | None,
            ]
        ] = []

        def write_review(
            markdown: str, review: Review, options: ReviewMarkdownOptions
        ) -> None:
            append_review(markdown, review)
            published.append((markdown, review, (), options))

        def write_comparison(markdown: str, comparison: ReviewComparison) -> None:
            append_comparison(markdown, comparison)
            published.append(
                (markdown, comparison.baseline, comparison.candidates, None)
            )

        status = cli_main(
            command,
            markdown_writer=write_review,
            comparison_writer=write_comparison,
            comparison_policy_root=comparison_policy_root,
        )
        if status == 0 and annotations == "true" and published:
            annotate_suggestions(
                published[-1][1], summary_notice=summary_notice == "true"
            )
        if status == 2:
            explain_incomplete_checkout(
                base, head=head, use_config=use_config != "false"
            )
        elif status == 0 and pr_comment in ("true", "relay") and published:
            publish_comment(*published[-1], relay=pr_comment == "relay")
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
