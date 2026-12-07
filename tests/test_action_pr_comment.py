import io
import json
import math
import os
import re
import subprocess
import sys
import threading
import unittest
import urllib.error
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, suppress
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from scripts.action_summary import (
    MAX_COMMENT_LENGTH,
    MAX_RELAY_BYTES,
    RELAY_FILE,
    CommentApi,
    PullRequestEvent,
    RelayedReview,
    RelayError,
    TriggeringRun,
    comment_body,
    comment_marker,
    parse_relay,
    pull_request_event,
    relay_document,
    relay_file,
    save_relay,
    triggering_run,
    workflow_run_url,
)
from whatelse.analysis import Suggestion
from whatelse.demo import demo_environment, demo_repository
from whatelse.review import Review
from whatelse.review_markdown import ReviewMarkdownOptions, code

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "action_summary.py"
REPOSITORY = "example/project"
NUMBER = 7
TOKEN = "test-token"
BOT = {"login": "github-actions[bot]", "type": "Bot"}
# The pull_request run that saved a review for the comment workflow.
TRIGGERING_RUN = 42
FORK_REPOSITORY = 2


class FakeGitHub:
    """Serve the issue comment endpoints and record each request."""

    def __init__(
        self,
        comments: list[dict[str, Any]] | None = None,
        *,
        page_size: int = 100,
        failures: dict[str, int] | None = None,
        next_page_url: str | None = None,
        pull_head: object = None,
        pull_head_repo: object = None,
        artifacts: list[dict[str, Any]] | None = None,
        archive_url: str | None = None,
    ) -> None:
        self.comments = list(comments or [])
        self.pull_head = pull_head
        self.pull_head_repo = pull_head_repo
        self.artifacts = list(artifacts or [])
        # Artifact downloads redirect here, as GitHub redirects to storage.
        self.archive_url = archive_url
        self.page_size = page_size
        self.failures = failures or {}
        self.next_page_url = next_page_url
        self.requests: list[dict[str, Any]] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "FakeGitHub":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()

    def methods(self) -> list[str]:
        return [request["method"] for request in self.requests]

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def _reply(
                self, status: int, payload: object, headers: dict[str, str] | None = None
            ) -> None:
                content = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(content)

            def _record(self) -> dict[str, Any] | None:
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length)) if length else None
                fake.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "authorization": self.headers.get("Authorization"),
                        "payload": payload,
                    }
                )
                status = fake.failures.get(
                    self.command, fake.failures.get(urlsplit(self.path).path)
                )
                if status is not None:
                    self._reply(status, {"message": "Resource not accessible"})
                    return None
                return payload or {}

            def do_GET(self) -> None:
                if self._record() is None:
                    return
                parts = urlsplit(self.path)
                if parts.path == f"/repos/{REPOSITORY}/pulls/{NUMBER}":
                    head: dict[str, Any] = {"sha": fake.pull_head}
                    if fake.pull_head_repo is not None:
                        head["repo"] = {"id": fake.pull_head_repo}
                    self._reply(200, {"number": NUMBER, "head": head})
                    return
                runs = f"/repos/{REPOSITORY}/actions/runs/{TRIGGERING_RUN}"
                if parts.path == f"{runs}/artifacts":
                    listing = {
                        "total_count": len(fake.artifacts),
                        "artifacts": fake.artifacts,
                    }
                    self._reply(200, listing)
                    return
                archive = re.fullmatch(
                    rf"/repos/{REPOSITORY}/actions/artifacts/(\d+)/zip", parts.path
                )
                if archive and fake.archive_url is not None:
                    self.send_response(302)
                    self.send_header("Location", f"{fake.archive_url}/{archive[1]}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                expected = f"/repos/{REPOSITORY}/issues/{NUMBER}/comments"
                if parts.path != expected:
                    self._reply(404, {"message": "Not Found"})
                    return
                page = int(parse_qs(parts.query).get("page", ["1"])[0])
                start = (page - 1) * fake.page_size
                headers = {}
                if fake.next_page_url is not None:
                    headers["Link"] = f'<{fake.next_page_url}>; rel="next"'
                elif start + fake.page_size < len(fake.comments):
                    following = f"{fake.url}{expected}?per_page=100&page={page + 1}"
                    headers["Link"] = f'<{following}>; rel="next", <x>; rel="last"'
                self._reply(
                    200, fake.comments[start : start + fake.page_size], headers
                )

            def do_POST(self) -> None:
                payload = self._record()
                if payload is None:
                    return
                comment = {
                    "id": 1000 + len(fake.comments),
                    "body": payload["body"],
                    "user": BOT,
                }
                fake.comments.append(comment)
                self._reply(201, comment)

            def do_PATCH(self) -> None:
                payload = self._record()
                if payload is None:
                    return
                matched = re.fullmatch(
                    rf"/repos/{REPOSITORY}/issues/comments/(\d+)", self.path
                )
                for comment in fake.comments:
                    if matched and comment["id"] == int(matched[1]):
                        comment["body"] = payload["body"]
                        self._reply(200, comment)
                        return
                self._reply(404, {"message": "Not Found"})

        return Handler


class FakeStorage:
    """Serve artifact archives the way GitHub's signed storage URLs do."""

    def __init__(
        self, archives: dict[str, bytes], *, length: str | None = "actual"
    ) -> None:
        self.archives = archives
        self.length = length
        self.requests: list[dict[str, Any]] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/blob"

    def __enter__(self) -> "FakeStorage":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                fake.requests.append(
                    {
                        "path": self.path,
                        "authorization": self.headers.get("Authorization"),
                    }
                )
                content = fake.archives.get(self.path.removeprefix("/blob/"))
                if content is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                if fake.length == "actual":
                    self.send_header("Content-Length", str(len(content)))
                elif fake.length is not None:
                    self.send_header("Content-Length", fake.length)
                self.end_headers()
                with suppress(OSError):
                    self.wfile.write(content)

        return Handler


def relay_archive(document: bytes, name: str = RELAY_FILE) -> bytes:
    """Pack a saved review the way actions/upload-artifact archives one file."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(name, document)
    return buffer.getvalue()


def relay_artifact(
    artifact_id: int, key: str, *, size: int = 1000, expired: bool = False
) -> dict[str, Any]:
    return {
        "id": artifact_id,
        "name": f"git-whatelse-pr-comment-{key}",
        "size_in_bytes": size,
        "expired": expired,
    }


def workflow_run_event(
    directory: Path,
    head: str,
    *,
    head_repo: int | None = FORK_REPOSITORY,
    event: str = "pull_request",
    attempt: int = 1,
) -> Path:
    """Describe the finished pull_request run that started a workflow_run run."""
    run = {
        "id": TRIGGERING_RUN,
        "run_attempt": attempt,
        "event": event,
        "head_sha": head,
        "head_repository": None if head_repo is None else {"id": head_repo},
        "pull_requests": [],
    }
    path = directory / "workflow-run-event.json"
    path.write_text(json.dumps({"action": "completed", "workflow_run": run}), "utf-8")
    return path


@contextmanager
def committed_demo() -> Iterator[Path]:
    """Yield a demo checkout whose last commit edits the parser alone."""
    with demo_repository() as root:
        subprocess.run(
            ["git", "commit", "-qm", "Edit parser"],
            cwd=root,
            env=demo_environment(),
            check=True,
        )
        yield root


def action_environment(
    directory: Path, api_url: str, **overrides: str
) -> dict[str, str]:
    event = directory / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": NUMBER}}), "utf-8")
    env = {
        key: value
        for key, value in demo_environment().items()
        if not key.lower().endswith("_proxy") and not key.startswith("WHATELSE_")
    }
    env.update(
        no_proxy="*",
        WHATELSE_BASE="HEAD~1",
        WHATELSE_PR_COMMENT="true",
        WHATELSE_GITHUB_TOKEN=TOKEN,
        GITHUB_ACTIONS="true",
        GITHUB_API_URL=api_url,
        GITHUB_EVENT_NAME="pull_request",
        GITHUB_EVENT_PATH=str(event),
        GITHUB_JOB="review",
        GITHUB_OUTPUT=str(directory / "output.txt"),
        GITHUB_REPOSITORY=REPOSITORY,
        GITHUB_RUN_ATTEMPT="1",
        GITHUB_RUN_ID="42",
        GITHUB_SERVER_URL="https://github.com",
        GITHUB_STEP_SUMMARY=str(directory / "summary.md"),
        GITHUB_WORKFLOW="Check companion files",
    )
    env.update(overrides)
    return env


def write_event(directory: Path, pull_request: dict[str, Any]) -> Path:
    """Save a pull request event payload apart from the default one."""
    event = directory / "pull-request-event.json"
    event.write_text(json.dumps({"pull_request": pull_request}), "utf-8")
    return event


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args], cwd=root, env=demo_environment(), text=True
    ).strip()


def step_outputs(directory: Path) -> dict[str, str]:
    lines = (directory / "output.txt").read_text("utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines)


def run_action(root: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
        cwd=root,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )


def marker_for(env: dict[str, str]) -> str:
    names = ("GITHUB_WORKFLOW", "GITHUB_JOB", "WHATELSE_WORKING_DIRECTORY")
    saved = {name: os.environ.get(name) for name in names}
    try:
        for name in names:
            if name in env:
                os.environ[name] = env[name]
            else:
                os.environ.pop(name, None)
        return comment_marker()
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class PullRequestCommentTests(unittest.TestCase):
    def test_creates_one_comment_and_updates_it_on_later_runs(self) -> None:
        # Given a pull request without a Git Whatelse comment.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            with FakeGitHub() as github:
                env = action_environment(Path(temporary), github.url)
                # When the Action reviews the same pull request twice.
                first = run_action(root, env)
                second = run_action(root, {**env, "GITHUB_RUN_ID": "43"})
            # Then the first run creates the comment and the second edits it.
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(github.methods(), ["GET", "POST", "GET", "PATCH"])
            self.assertEqual(
                {request["authorization"] for request in github.requests},
                {f"Bearer {TOKEN}"},
            )
            self.assertEqual(
                github.requests[3]["path"], f"/repos/{REPOSITORY}/issues/comments/1000"
            )
            (comment,) = github.comments
            body = comment["body"]
            self.assertTrue(body.startswith(marker_for(env) + "\n### Git Whatelse\n"))
            self.assertIn(code("tests/test_parser.py"), body)
            self.assertIn(
                "https://github.com/example/project/actions/runs/43/attempts/1", body
            )
            self.assertNotIn(TOKEN, body)
            self.assertIn("Commented on pull request #7", first.stderr)
            self.assertIn("Updated the comment on pull request #7", second.stderr)
            # And the job summary and step outputs are unchanged by commenting.
            summary = (Path(temporary) / "summary.md").read_text("utf-8")
            self.assertIn(code("tests/test_parser.py"), summary)
            self.assertNotIn("git-whatelse:pr-comment", summary)
            outputs = (Path(temporary) / "output.txt").read_text("utf-8")
            self.assertIn("suggestion-count=1", outputs)
            self.assertEqual(first.stdout, "")

    def test_skips_people_and_other_jobs_when_finding_its_comment(self) -> None:
        # Given marker comments from a person and from another workflow job.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            env = action_environment(Path(temporary), "http://unused.invalid")
            marker = marker_for(env)
            other = marker_for({**env, "GITHUB_JOB": "docs"})
            self.assertNotEqual(marker, other)
            person = {"login": "someone", "type": "User"}
            comments = [
                {"id": 1, "body": f"{marker}\nQuoted by a person", "user": person},
                {"id": 2, "body": f"{other}\nAnother job", "user": BOT},
                {"id": 3, "body": f"> {marker}\nA quote", "user": BOT},
            ]
            with FakeGitHub(comments) as github:
                env["GITHUB_API_URL"] = github.url
                # When the Action looks for its own comment.
                result = run_action(root, env)
            # Then it leaves those comments alone and creates its own.
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(github.methods(), ["GET", "POST"])
            self.assertEqual(
                [comment["body"] for comment in github.comments[:3]],
                [comment["body"] for comment in comments],
            )
            self.assertTrue(github.comments[3]["body"].startswith(marker))

    def test_follows_comment_pages_to_update_an_older_comment(self) -> None:
        # Given the job's comment on the second page of pull request comments.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            env = action_environment(Path(temporary), "http://unused.invalid")
            marker = marker_for(env)
            person = {"login": "someone", "type": "User"}
            comments = [
                {"id": index, "body": f"Comment {index}", "user": person}
                for index in range(1, 4)
            ]
            comments.append({"id": 4, "body": f"{marker}\nOld review", "user": BOT})
            with FakeGitHub(comments, page_size=3) as github:
                env["GITHUB_API_URL"] = github.url
                # When the Action searches the conversation.
                result = run_action(root, env)
            # Then it reads the next page and edits the matching comment.
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(github.methods(), ["GET", "GET", "PATCH"])
            self.assertIn("page=2", github.requests[1]["path"])
            self.assertEqual(
                github.requests[2]["path"], f"/repos/{REPOSITORY}/issues/comments/4"
            )
            self.assertIn(code("tests/test_parser.py"), github.comments[3]["body"])

    def test_updates_but_does_not_create_a_comment_without_suggestions(self) -> None:
        # Given reviews that rank no companion files.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            env = action_environment(
                Path(temporary), "http://unused.invalid", WHATELSE_MIN_SUPPORT="99"
            )
            marker = marker_for(env)
            for existing in (False, True):
                with self.subTest(existing=existing):
                    old = {"id": 9, "body": f"{marker}\nOld review", "user": BOT}
                    with FakeGitHub([old] if existing else []) as github:
                        env["GITHUB_API_URL"] = github.url
                        # When the Action finishes its review.
                        result = run_action(root, env)
                    # Then only an earlier comment is refreshed with the result.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    if existing:
                        self.assertEqual(github.methods(), ["GET", "PATCH"])
                        body = github.comments[0]["body"]
                        self.assertIn("No companion files matched", body)
                        self.assertNotIn("Old review", body)
                    else:
                        self.assertEqual(github.methods(), ["GET"])
                        self.assertIn("Skipped creating", result.stderr)

    def test_warns_and_keeps_the_review_when_github_refuses(self) -> None:
        # Given a token that cannot write pull request comments.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            for failures in ({"POST": 403}, {"GET": 500}):
                with self.subTest(failures=failures):
                    with FakeGitHub(failures=failures) as github:
                        env = action_environment(Path(temporary), github.url)
                        # When the Action tries to comment.
                        result = run_action(root, env)
                    # Then the job succeeds with one warning and its outputs.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    (warning,) = result.stdout.splitlines()
                    self.assertTrue(warning.startswith("::warning title=Git Whatelse::"))
                    status = next(iter(failures.values()))
                    self.assertIn(
                        f"HTTP {status}. GitHub said: Resource not accessible.", warning
                    )
                    self.assertEqual(
                        "pull-requests: write" in warning, status == 403, warning
                    )
                    self.assertNotIn(TOKEN, result.stdout + result.stderr)
                    outputs = (Path(temporary) / "output.txt").read_text("utf-8")
                    self.assertIn("suggestion-count=1", outputs)

    def test_does_not_send_the_token_to_another_host(self) -> None:
        # Given a comment page that links its next page on another host.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            with FakeGitHub() as other:
                with FakeGitHub(next_page_url=f"{other.url}/stolen") as github:
                    env = action_environment(Path(temporary), github.url)
                    # When the Action follows the pagination link.
                    result = run_action(root, env)
            # Then it stops with a warning instead of creating a duplicate.
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(github.methods(), ["GET"])
            self.assertEqual(other.requests, [])
            self.assertIn("another host", result.stdout)

    def test_comments_only_when_enabled_for_a_pull_request_event(self) -> None:
        # Given runs that disable commenting or come from other events.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            with FakeGitHub() as github:
                env = action_environment(Path(temporary), github.url)
                cases = (
                    {"WHATELSE_PR_COMMENT": ""},
                    {"WHATELSE_PR_COMMENT": "false"},
                    {"GITHUB_EVENT_NAME": "merge_group"},
                    {"GITHUB_EVENT_NAME": "workflow_dispatch"},
                )
                for overrides in cases:
                    with self.subTest(overrides=overrides):
                        # When the Action completes the review.
                        result = run_action(root, {**env, **overrides})
                        # Then it makes no API request and still succeeds.
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, "")
                        skipped = "applies to pull_request events" in result.stderr
                        self.assertEqual(skipped, "GITHUB_EVENT_NAME" in overrides)
            self.assertEqual(github.requests, [])

    def test_rejects_an_invalid_input_before_the_review(self) -> None:
        # Given a pr-comment value other than true, false or relay.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            with FakeGitHub() as github:
                env = action_environment(
                    Path(temporary), github.url, WHATELSE_PR_COMMENT="yes"
                )
                # When the Action starts.
                result = run_action(root, env)
            # Then it fails without a summary or an API request.
            self.assertEqual(result.returncode, 2)
            self.assertIn(
                "pr-comment input must be true, false or relay", result.stderr
            )
            self.assertFalse((Path(temporary) / "summary.md").exists())
            self.assertEqual(github.requests, [])


def fork_event(
    directory: Path, head: str, *, head_repo: object, private: bool | None
) -> Path:
    """Describe a pull request whose head may live in another repository."""
    base: dict[str, Any] = {"sha": "b" * 40, "repo": {"id": 1}}
    if private is not None:
        base["repo"]["private"] = private
    return write_event(
        directory,
        {"number": NUMBER, "head": {"sha": head, "repo": head_repo}, "base": base},
    )


class PullRequestTargetTests(unittest.TestCase):
    def test_reviews_the_pull_request_head_instead_of_the_base_checkout(self) -> None:
        # Given a base branch checkout that also has the pull request head commit.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            head = git(root, "rev-parse", "HEAD")
            base = git(root, "rev-parse", "HEAD~1")
            git(root, "checkout", "-q", "--detach", base)
            with FakeGitHub(pull_head=head) as github:
                env = action_environment(
                    directory,
                    github.url,
                    GITHUB_EVENT_NAME="pull_request_target",
                    WHATELSE_BASE=base,
                )
                env["GITHUB_EVENT_PATH"] = str(
                    fork_event(directory, head, head_repo={"id": 2}, private=False)
                )
                # When the Action runs without a head input.
                result = run_action(root, env)
            # Then it reviews and comments on the head, leaving the checkout alone.
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(github.methods(), ["GET", "GET", "POST"])
            self.assertIn(code("tests/test_parser.py"), github.comments[0]["body"])
            outputs = step_outputs(directory)
            self.assertEqual(outputs["suggestion-count"], "1")
            provenance = json.loads(outputs["review-provenance"])
            self.assertEqual(provenance["reviewed_head"], head)
            self.assertEqual(provenance["review_base"], base)
            self.assertEqual(git(root, "rev-parse", "HEAD"), base)

    def test_points_to_a_pull_request_workflow_when_the_head_is_missing(self) -> None:
        # Given complete and shallow base checkouts without the pull request head.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            shallow = directory / "shallow"
            subprocess.run(
                ["git", "clone", "-q", "--depth=1", root.as_uri(), str(shallow)],
                env=demo_environment(),
                check=True,
            )
            for checkout in (root, shallow):
                with self.subTest(shallow=checkout == shallow):
                    with FakeGitHub() as github:
                        env = action_environment(
                            directory,
                            github.url,
                            GITHUB_EVENT_NAME="pull_request_target",
                            WHATELSE_BASE="HEAD",
                        )
                        env["GITHUB_EVENT_PATH"] = str(
                            write_event(
                                directory, {"number": NUMBER, "head": {"sha": "1" * 40}}
                            )
                        )
                        # When the Action starts the review.
                        result = run_action(checkout, env)
                    # Then it points to the safer setup and publishes nothing.
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(
                        "pull_request_target runs check out the default", result.stderr
                    )
                    self.assertIn("in a pull_request workflow", result.stderr)
                    (annotation,) = result.stdout.splitlines()
                    self.assertTrue(
                        annotation.startswith("::error title=Git Whatelse::")
                    )
                    self.assertIn("in a pull_request workflow", annotation)
                    for output in (result.stderr, result.stdout):
                        self.assertNotIn("git fetch", output)
                        self.assertNotIn("fetch-depth", output)
                    self.assertFalse((directory / "summary.md").exists())
                    self.assertFalse((directory / "output.txt").exists())
                    self.assertEqual(github.requests, [])

    def test_needs_a_head_commit_from_the_event_or_the_input(self) -> None:
        # Given pull_request_target payloads without a usable head commit.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            head = git(root, "rev-parse", "HEAD")
            env = action_environment(
                directory,
                "http://unused.invalid",
                GITHUB_EVENT_NAME="pull_request_target",
                WHATELSE_PR_COMMENT="false",
            )
            for payload in (
                {},
                {"head": None},
                {"head": {"sha": "HEAD"}},
                {"head": {"sha": head[:39]}},
                {"head": {"sha": f"{head}\n"}},
                {"head": {"sha": f"--output={head}"}},
            ):
                with self.subTest(payload=payload):
                    env["GITHUB_EVENT_PATH"] = str(
                        write_event(directory, {"number": NUMBER, **payload})
                    )
                    # When the Action runs with and without a head input.
                    missing = run_action(root, env)
                    explicit = run_action(root, {**env, "WHATELSE_HEAD": head})
                    # Then only the explicit head input lets the review run.
                    self.assertEqual(missing.returncode, 2)
                    self.assertIn("no pull request head commit", missing.stderr)
                    self.assertEqual(explicit.returncode, 0, explicit.stderr)
                    self.assertEqual(
                        json.loads(step_outputs(directory)["review-provenance"])[
                            "reviewed_head"
                        ],
                        head,
                    )

    def test_explains_how_to_fetch_a_missing_explicit_head(self) -> None:
        # Given a pull_request run whose explicit head was never fetched.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            env = action_environment(
                directory, "http://unused.invalid", WHATELSE_HEAD="2" * 40
            )
            # When the Action starts the review.
            result = run_action(root, env)
            # Then the log names that commit and the annotation stays static.
            self.assertEqual(result.returncode, 2)
            self.assertIn(f"git fetch --no-tags origin {'2' * 40}", result.stderr)
            self.assertEqual(
                result.stdout.splitlines(),
                [
                    "::error title=Git Whatelse::If the head commit exists only on "
                    "the remote, fetch it in an earlier step without checking it "
                    "out: git fetch --no-tags origin <commit>"
                ],
            )
            self.assertFalse((directory / "summary.md").exists())


class ForkPullRequestTests(unittest.TestCase):
    def test_skips_comments_that_a_public_fork_token_cannot_write(self) -> None:
        # Given fork, deleted fork and same-repository pull requests.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            head = git(root, "rev-parse", "HEAD")
            cases = (
                ("pull_request", {"id": 2}, False, True),
                ("pull_request", None, False, True),
                ("pull_request", {"id": 1}, False, False),
                ("pull_request", {"id": 2}, None, False),
                ("pull_request_target", {"id": 2}, False, False),
            )
            for event, head_repo, private, skipped in cases:
                with self.subTest(event=event, head_repo=head_repo, private=private):
                    with FakeGitHub(pull_head=head) as github:
                        env = action_environment(
                            directory, github.url, GITHUB_EVENT_NAME=event
                        )
                        env["GITHUB_EVENT_PATH"] = str(
                            fork_event(
                                directory, head, head_repo=head_repo, private=private
                            )
                        )
                        # When the Action finishes a review with suggestions.
                        result = run_action(root, env)
                    # Then only public fork runs skip the API without a warning.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(
                        github.methods(), [] if skipped else ["GET", "GET", "POST"]
                    )
                    self.assertEqual(
                        "read-only token" in result.stderr, skipped, result.stderr
                    )
                    self.assertEqual(
                        "set pr-comment to relay" in result.stderr, skipped
                    )
                    self.assertIn(
                        "suggestion-count=1", (directory / "output.txt").read_text()
                    )

    def test_refused_private_fork_comments_name_the_write_token_setting(self) -> None:
        # Given refused comments for private fork and same-repository heads.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            head = git(root, "rev-parse", "HEAD")
            for head_repo, fork in (({"id": 2}, True), ({"id": 1}, False)):
                with self.subTest(fork=fork):
                    with FakeGitHub(failures={"POST": 403}, pull_head=head) as github:
                        env = action_environment(directory, github.url)
                        env["GITHUB_EVENT_PATH"] = str(
                            fork_event(
                                directory, head, head_repo=head_repo, private=True
                            )
                        )
                        # When the Action tries to comment.
                        result = run_action(root, env)
                    # Then forks get the settings hint instead of a permission fix.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(github.methods(), ["GET", "GET", "POST"])
                    (warning,) = result.stdout.splitlines()
                    self.assertTrue(
                        warning.startswith("::warning title=Git Whatelse::")
                    )
                    self.assertEqual("comes from a fork" in warning, fork)
                    self.assertEqual(
                        "send write tokens to workflows from fork" in warning, fork
                    )
                    self.assertEqual("pull-requests: write" in warning, not fork)

    def test_reads_the_head_commit_and_repositories_from_the_event(self) -> None:
        head = "c" * 40
        cases = (
            ({"head": {"sha": head}}, PullRequestEvent(NUMBER, head, False, False)),
            (
                {"head": {"sha": "d" * 64}},
                PullRequestEvent(NUMBER, "d" * 64, False, False),
            ),
            (
                {"head": {"sha": head.upper()}},
                PullRequestEvent(NUMBER, None, False, False),
            ),
            (
                {"head": {"repo": {"id": 5}}, "base": {"repo": {"id": 5}}},
                PullRequestEvent(NUMBER, None, False, False),
            ),
            (
                {
                    "head": {"repo": {"id": 6}},
                    "base": {"repo": {"id": 5, "private": False}},
                },
                PullRequestEvent(NUMBER, None, True, True),
            ),
            (
                {"head": {"repo": None}, "base": {"repo": {"id": 5, "private": True}}},
                PullRequestEvent(NUMBER, None, True, False),
            ),
            (
                {"head": {"repo": {"id": 6}}, "base": {"repo": {"id": True}}},
                PullRequestEvent(NUMBER, None, False, False),
            ),
            (
                {"base": {"repo": {"private": 0}}},
                PullRequestEvent(NUMBER, None, False, False),
            ),
            (
                {"head": {"repo": {"id": 6}}},
                PullRequestEvent(NUMBER, None, False, False),
            ),
        )
        with TemporaryDirectory() as temporary:
            for fields, expected in cases:
                with self.subTest(fields=fields):
                    event = write_event(Path(temporary), {"number": NUMBER, **fields})
                    with patch.dict(os.environ, {"GITHUB_EVENT_PATH": str(event)}):
                        self.assertEqual(pull_request_event(), expected)


class OutdatedRunTests(unittest.TestCase):
    def run_for_head(
        self,
        root: Path,
        directory: Path,
        github: FakeGitHub,
        head: str,
        **overrides: str,
    ) -> subprocess.CompletedProcess[str]:
        env = action_environment(directory, github.url, **overrides)
        env["GITHUB_EVENT_PATH"] = str(
            write_event(directory, {"number": NUMBER, "head": {"sha": head}})
        )
        return run_action(root, env)

    def test_leaves_the_comment_to_the_run_for_a_newer_head(self) -> None:
        # Given a pull request that received a commit after this run started.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            head = git(root, "rev-parse", "HEAD")
            marker = marker_for(action_environment(directory, "http://unused"))
            newer = {"id": 5, "body": f"{marker}\nNewer review", "user": BOT}
            for existing in ([], [newer]):
                with self.subTest(existing=bool(existing)):
                    with FakeGitHub(existing, pull_head="f" * 40) as github:
                        # When the slower run for the older commit finishes.
                        result = self.run_for_head(root, directory, github, head)
                    # Then it neither creates nor replaces the comment.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(github.methods(), ["GET", "GET"])
                    self.assertIn(f"/pulls/{NUMBER}", github.requests[1]["path"])
                    self.assertEqual(github.comments, existing)
                    self.assertIn("changed after this run started", result.stderr)
                    self.assertEqual(result.stdout, "")
                    outputs = step_outputs(directory)
                    self.assertEqual(outputs["suggestion-count"], "1")

    def test_writes_only_when_the_head_still_matches_the_run(self) -> None:
        # Given a pull request whose head is the commit this run reviewed.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            head = git(root, "rev-parse", "HEAD")
            with FakeGitHub(pull_head=head) as github:
                # When the run comments, repeats itself, then reports a new run.
                created = self.run_for_head(root, directory, github, head)
                repeated = self.run_for_head(root, directory, github, head)
                updated = self.run_for_head(
                    root, directory, github, head, GITHUB_RUN_ID="43"
                )
            # Then it checks the head before each write and skips no-op updates.
            for result in (created, repeated, updated):
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "")
            self.assertEqual(
                github.methods(), ["GET", "GET", "POST", "GET", "GET", "GET", "PATCH"]
            )
            (comment,) = github.comments
            self.assertIn("/actions/runs/43/", comment["body"])

    def test_warns_when_github_omits_the_pull_request_head(self) -> None:
        # Given a pull request response without a valid head commit.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            head = git(root, "rev-parse", "HEAD")
            for pull_head in (None, "HEAD", ["f" * 40]):
                with self.subTest(pull_head=pull_head):
                    with FakeGitHub(pull_head=pull_head) as github:
                        # When the Action checks the head before commenting.
                        result = self.run_for_head(root, directory, github, head)
                    # Then it warns once and writes nothing.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(github.methods(), ["GET", "GET"])
                    (warning,) = result.stdout.splitlines()
                    self.assertIn("without a head commit", warning)


class CommentApiTests(unittest.TestCase):
    def test_reads_every_page_up_to_the_page_limit(self) -> None:
        person = {"login": "someone", "type": "User"}
        comments = [
            {"id": index, "body": f"Comment {index}", "user": person}
            for index in range(1, 5)
        ]
        with (
            patch.dict(os.environ, {"no_proxy": "*"}),
            patch("scripts.action_summary.COMMENT_PAGE_LIMIT", 3),
        ):
            # Given exactly as many pages as the limit, without the marker.
            with FakeGitHub(comments[:3], page_size=1) as github:
                api = CommentApi(github.url, REPOSITORY, TOKEN)
                # Then the last page ends the search without a match.
                self.assertIsNone(api.find(NUMBER, "<!-- marker -->"))
                self.assertEqual(github.methods(), ["GET"] * 3)
            # Given one more page than the limit.
            with FakeGitHub(comments, page_size=1) as github:
                api = CommentApi(github.url, REPOSITORY, TOKEN)
                # Then the search stops instead of reading without bound.
                with self.assertRaisesRegex(ValueError, "Stopped after 3 pages"):
                    api.find(NUMBER, "<!-- marker -->")
                self.assertEqual(github.methods(), ["GET"] * 3)


class CommentBodyTests(unittest.TestCase):
    def setUp(self) -> None:
        suggestion = Suggestion(
            path="tests/test_parser.py",
            trigger="src/parser.py",
            together=4,
            trigger_commits=5,
            candidate_commits=4,
            eligible_commits=10,
            confidence=0.8,
            lift=2.0,
            evidence=("a" * 40,),
        )
        self.review = Review(
            scope="branch",
            history_tip="b" * 40,
            eligible_commits=10,
            shallow=False,
            changed=["src/parser.py"],
            suggestions=[suggestion],
        )

    def test_falls_back_to_ranked_paths_within_the_comment_limit(self) -> None:
        marker = "<!-- git-whatelse:pr-comment:0123456789abcdef -->"
        run = "https://github.com/example/project/actions/runs/42"
        full = comment_body(marker, "### Git Whatelse\n\nShort.\n", self.review, (), run)
        self.assertEqual(
            full,
            f"{marker}\n### Git Whatelse\n\nShort.\n\n"
            f"<sub>Posted by [Git Whatelse](https://github.com/cynkai/git-whatelse) "
            f"from [this workflow run]({run}).</sub>\n",
        )
        # A report over the limit keeps the ranked paths.
        preview = comment_body(marker, "x" * MAX_COMMENT_LENGTH, self.review, (), run)
        self.assertIn("too long for a pull request comment", preview)
        self.assertIn(f"1. {code('tests/test_parser.py')}", preview)
        self.assertLessEqual(len(preview), MAX_COMMENT_LENGTH)
        # Astral characters count twice, as in GitHub's UTF-16 limit.
        astral = comment_body(marker, "😀" * 40000, self.review, (), run)
        self.assertIn("too long", astral)
        # Paths too long to preview still leave a bounded comment.
        huge = replace(
            self.review,
            suggestions=[
                replace(self.review.suggestions[0], path="-" * 4000 + str(index))
                for index in range(5)
            ],
        )
        minimal = comment_body(marker, "x" * MAX_COMMENT_LENGTH, huge, (), None)
        self.assertIn("Baseline ranked 5 suggestions.", minimal)
        self.assertNotIn("&#45;", minimal)
        self.assertLessEqual(len(minimal), 1000)
        self.assertTrue(
            minimal.endswith(
                "Posted by [Git Whatelse](https://github.com/cynkai/git-whatelse).</sub>\n"
            )
        )

    def test_links_only_a_well_formed_workflow_run(self) -> None:
        base = {
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": REPOSITORY,
            "GITHUB_RUN_ID": "42",
        }
        cases = (
            ({}, "https://github.com/example/project/actions/runs/42"),
            (
                {"GITHUB_RUN_ATTEMPT": "2"},
                "https://github.com/example/project/actions/runs/42/attempts/2",
            ),
            (
                {"GITHUB_RUN_ATTEMPT": "0"},
                "https://github.com/example/project/actions/runs/42",
            ),
            ({"GITHUB_RUN_ID": "42/../../x"}, None),
            ({"GITHUB_SERVER_URL": "javascript:alert(1)"}, None),
            ({"GITHUB_REPOSITORY": "example/../project"}, None),
        )
        names = (
            "GITHUB_SERVER_URL",
            "GITHUB_REPOSITORY",
            "GITHUB_RUN_ID",
            "GITHUB_RUN_ATTEMPT",
        )
        saved = {name: os.environ.get(name) for name in names}
        try:
            for overrides, expected in cases:
                with self.subTest(overrides=overrides):
                    for name in names:
                        os.environ.pop(name, None)
                    os.environ.update({**base, **overrides})
                    self.assertEqual(workflow_run_url(), expected)
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


KEY = "0123456789abcdef"


def key_for(env: dict[str, str]) -> str:
    matched = re.search(r"pr-comment:([0-9a-f]{16})", marker_for(env))
    assert matched is not None
    return matched[1]


def fork_relay_environment(
    directory: Path, api_url: str, head: str, **overrides: str
) -> dict[str, str]:
    """Run the review workflow for a pull request from a fork, set to relay."""
    env = action_environment(
        directory,
        api_url,
        WHATELSE_PR_COMMENT="relay",
        RUNNER_TEMP=str(directory / "runner"),
        **overrides,
    )
    env["GITHUB_EVENT_PATH"] = str(
        fork_event(directory, head, head_repo={"id": FORK_REPOSITORY}, private=False)
    )
    return env


def comment_environment(
    directory: Path, api_url: str, head: str, **event: Any
) -> dict[str, str]:
    """Run the comment workflow after the pull_request run that saved a review."""
    return action_environment(
        directory,
        api_url,
        GITHUB_EVENT_NAME="workflow_run",
        GITHUB_EVENT_PATH=str(workflow_run_event(directory, head, **event)),
        GITHUB_WORKFLOW="Comment companion files",
        GITHUB_JOB="comment",
        GITHUB_RUN_ID="99",
        WHATELSE_PR_COMMENT="relay",
    )


def workflow_directories(root: Path) -> tuple[Path, Path]:
    review, comment = root / "review", root / "comment"
    review.mkdir()
    comment.mkdir()
    return review, comment


class RelaySaveTests(unittest.TestCase):
    def test_saves_a_fork_review_for_the_comment_workflow(self) -> None:
        # Given a pull_request run for a fork with pr-comment: relay.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            head = git(root, "rev-parse", "HEAD")
            with FakeGitHub() as github:
                env = fork_relay_environment(directory, github.url, head)
                # When the review finishes.
                result = run_action(root, env)
            # Then it saves the review for the upload step and calls no API.
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(github.requests, [])
            self.assertEqual(result.stdout, "")
            self.assertIn("Saved the review of pull request #7", result.stderr)
            outputs = step_outputs(directory)
            key = key_for(env)
            self.assertEqual(outputs["relay-name"], f"git-whatelse-pr-comment-{key}")
            saved = Path(outputs["relay-file"])
            self.assertEqual(
                saved, directory / "runner" / "git-whatelse" / key / RELAY_FILE
            )
            relayed = parse_relay(saved.read_bytes())
            self.assertEqual((relayed.comment, relayed.number), (key, NUMBER))
            self.assertEqual(relayed.review.reviewed_head, head)
            self.assertEqual(
                [item.path for item in relayed.review.suggestions],
                ["tests/test_parser.py"],
            )
            # And the summary and step outputs stay those of the review.
            self.assertEqual(outputs["suggestion-count"], "1")
            summary = (directory / "summary.md").read_text("utf-8")
            self.assertIn(code("tests/test_parser.py"), summary)

    def test_comments_directly_on_pull_requests_from_the_repository(self) -> None:
        # Given a pull request whose branch lives in the base repository.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            head = git(root, "rev-parse", "HEAD")
            with FakeGitHub(pull_head=head) as github:
                env = fork_relay_environment(directory, github.url, head)
                env["GITHUB_EVENT_PATH"] = str(
                    fork_event(directory, head, head_repo={"id": 1}, private=False)
                )
                # When the review with pr-comment: relay finishes.
                result = run_action(root, env)
            # Then it comments like pr-comment: true and saves nothing.
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual(github.methods(), ["GET", "GET", "POST"])
            self.assertNotIn("relay-file", step_outputs(directory))
            self.assertFalse((directory / "runner").exists())

    def test_leaves_policy_comparisons_from_forks_in_the_summary(self) -> None:
        # Given a fork pull request whose workflow compares a candidate policy.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            head = git(root, "rev-parse", "HEAD")
            (root / "candidate.json").write_text('{"min-support": 99}', "utf-8")
            with FakeGitHub() as github:
                env = fork_relay_environment(
                    directory,
                    github.url,
                    head,
                    WHATELSE_COMPARE_POLICIES='["candidate.json"]',
                )
                # When the review finishes.
                result = run_action(root, env)
            # Then the comparison stays in the summary and nothing is saved.
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual(github.requests, [])
            self.assertIn("posts reviews, not policy comparisons", result.stderr)
            self.assertNotIn("relay-file", step_outputs(directory))
            summary = (directory / "summary.md").read_text("utf-8")
            self.assertIn("policy comparison", summary)

    def test_keeps_a_review_too_large_to_save_in_the_summary(self) -> None:
        # Given a review whose saved form would exceed the relay limit.
        changed = [f"src/{index:07d}/{'x' * 40}.py" for index in range(180000)]
        review = Review("branch", None, 0, False, changed, [])
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            environment = {
                "RUNNER_TEMP": str(directory / "runner"),
                "GITHUB_OUTPUT": str(directory / "output.txt"),
            }
            stderr = io.StringIO()
            with patch.dict(os.environ, environment), redirect_stderr(stderr):
                # When the review workflow would save it.
                save_relay(NUMBER, review, ReviewMarkdownOptions())
            # Then it says why and saves nothing for the upload step.
            self.assertIn("too large for the comment workflow", stderr.getvalue())
            self.assertFalse((directory / "runner").exists())
            self.assertFalse((directory / "output.txt").exists())


class RelayCommentTests(unittest.TestCase):
    def saved_review(
        self, root: Path, directory: Path, **overrides: str
    ) -> tuple[bytes, str]:
        """Run the review workflow for a fork and return what it saved."""
        head = git(root, "rev-parse", "HEAD")
        env = fork_relay_environment(
            directory, "http://unused.invalid", head, **overrides
        )
        result = run_action(root, env)
        self.assertEqual(result.returncode, 0, result.stderr)
        outputs = step_outputs(directory)
        key = outputs["relay-name"].removeprefix("git-whatelse-pr-comment-")
        return Path(outputs["relay-file"]).read_bytes(), key

    def test_posts_the_comment_that_a_direct_run_posts(self) -> None:
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            review_directory, comment_directory = workflow_directories(directory)
            head = git(root, "rev-parse", "HEAD")
            # Given the comment a run with a write token posts for this review,
            # with settings that the report states.
            settings = {
                "WHATELSE_EXCLUDE_SUGGESTIONS": '["vendor/**"]',
                "WHATELSE_BROADER": "true",
            }
            with FakeGitHub(pull_head=head) as direct:
                env = action_environment(directory, direct.url, **settings)
                env["GITHUB_EVENT_PATH"] = str(
                    fork_event(directory, head, head_repo={"id": 1}, private=False)
                )
                self.assertEqual(run_action(root, env).returncode, 0)
            (expected,) = direct.comments
            self.assertIn("Excluding suggestions matching 1 pattern", expected["body"])
            # And the review that the same job saved for a fork pull request.
            document, key = self.saved_review(root, review_directory, **settings)
            artifacts = [
                {"id": 4, "name": "coverage", "size_in_bytes": 10, "expired": False},
                relay_artifact(5, key, size=len(document)),
            ]
            with FakeStorage({"5": relay_archive(document)}) as storage:
                with FakeGitHub(
                    pull_head=head,
                    pull_head_repo=FORK_REPOSITORY,
                    artifacts=artifacts,
                    archive_url=storage.url,
                ) as github:
                    # When the comment workflow runs without a checkout.
                    result = run_action(
                        comment_directory,
                        comment_environment(comment_directory, github.url, head),
                    )
            # Then it posts the same comment on the pull request.
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertIn("Commented on pull request #7", result.stderr)
            (comment,) = github.comments
            self.assertEqual(comment["body"], expected["body"])
            self.assertEqual(
                [
                    (request["method"], urlsplit(request["path"]).path)
                    for request in github.requests
                ],
                [
                    ("GET", f"/repos/{REPOSITORY}/actions/runs/42/artifacts"),
                    ("GET", f"/repos/{REPOSITORY}/actions/artifacts/5/zip"),
                    ("GET", f"/repos/{REPOSITORY}/pulls/{NUMBER}"),
                    ("GET", f"/repos/{REPOSITORY}/issues/{NUMBER}/comments"),
                    ("POST", f"/repos/{REPOSITORY}/issues/{NUMBER}/comments"),
                ],
            )
            # And the token stays on the API host.
            self.assertEqual(
                {request["authorization"] for request in github.requests},
                {f"Bearer {TOKEN}"},
            )
            self.assertEqual(
                storage.requests, [{"path": "/blob/5", "authorization": None}]
            )

    def test_updates_its_comment_and_skips_an_unchanged_one(self) -> None:
        # Given a saved review and an earlier comment from the same job.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            directory = Path(temporary)
            review_directory, comment_directory = workflow_directories(directory)
            head = git(root, "rev-parse", "HEAD")
            document, key = self.saved_review(root, review_directory)
            earlier = {"id": 5, "body": f"{comment_marker(key)}\nEarlier", "user": BOT}
            with FakeStorage({"5": relay_archive(document)}) as storage:
                with FakeGitHub(
                    [earlier],
                    pull_head=head,
                    pull_head_repo=FORK_REPOSITORY,
                    artifacts=[relay_artifact(5, key)],
                    archive_url=storage.url,
                ) as github:
                    env = comment_environment(comment_directory, github.url, head)
                    # When the comment workflow runs twice for the same run.
                    updated = run_action(comment_directory, env)
                    repeated = run_action(comment_directory, env)
            # Then it edits the comment once.
            for result in (updated, repeated):
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "")
            self.assertEqual(github.methods(), ["GET"] * 4 + ["PATCH"] + ["GET"] * 4)
            self.assertIn("Updated the comment on pull request #7", updated.stderr)
            (comment,) = github.comments
            self.assertIn(code("tests/test_parser.py"), comment["body"])

    def test_posts_saved_paths_as_code_without_mentions_or_links(self) -> None:
        # Given a fork that saved a review with a hostile path.
        hostile = "@maintainers [merge](https://example.com) <img src=x> ![x](y)"
        review = Review(
            "branch",
            "a" * 40,
            9,
            False,
            ["src/parser.py"],
            [Suggestion(hostile, "src/parser.py", 3, 3, 4, 9, 1.0, 2.25, ("b" * 40,))],
        )
        document = relay_document(KEY, NUMBER, review, ReviewMarkdownOptions())
        head = "c" * 40
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with FakeStorage({"5": relay_archive(document)}) as storage:
                with FakeGitHub(
                    pull_head=head,
                    pull_head_repo=FORK_REPOSITORY,
                    artifacts=[relay_artifact(5, KEY)],
                    archive_url=storage.url,
                ) as github:
                    # When the comment workflow posts it.
                    result = run_action(
                        directory, comment_environment(directory, github.url, head)
                    )
            # Then the path appears only as escaped code.
            self.assertEqual(result.returncode, 0, result.stderr)
            (comment,) = github.comments
            self.assertIn(code(hostile), comment["body"])
            for fragment in ("@maintainers", "](https://example.com)", "<img", "!["):
                self.assertNotIn(fragment, comment["body"])

    def test_posts_nothing_when_the_run_saved_no_review(self) -> None:
        # Given runs that saved other or expired artifacts, or no pull request run.
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            artifacts = [
                {"id": 4, "name": "coverage", "size_in_bytes": 10, "expired": False},
                {"id": 6, "name": "git-whatelse-pr-comment-ABC", "size_in_bytes": 1},
                relay_artifact(7, KEY, expired=True),
            ]
            cases = (
                ({}, ["GET"], "saved no review to post"),
                ({"event": "push"}, [], "did not run for a pull_request event"),
            )
            for event, methods, message in cases:
                with self.subTest(event=event):
                    with FakeGitHub(artifacts=artifacts) as github:
                        # When the comment workflow runs.
                        result = run_action(
                            directory,
                            comment_environment(
                                directory, github.url, "c" * 40, **event
                            ),
                        )
                    # Then it says so and does not touch the pull request.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(github.methods(), methods)
                    self.assertIn(message, result.stderr)

    def test_posts_only_on_the_pull_request_that_the_run_reviewed(self) -> None:
        # Given a saved review and pull requests that do not match the run.
        head = "c" * 40
        document = relay_document(
            KEY,
            NUMBER,
            Review("branch", None, 0, False, [], []),
            ReviewMarkdownOptions(),
        )
        cases = (
            # Another fork, a deleted fork, and a run without a head repository.
            ({"pull_head_repo": 99}, {}, "does not come from the run's head"),
            ({}, {}, "does not come from the run's head"),
            (
                {"pull_head_repo": FORK_REPOSITORY},
                {"head_repo": None},
                "does not come from the run's head",
            ),
            # The pull request received newer commits after the run.
            ({"pull_head_repo": FORK_REPOSITORY, "pull_head": "f" * 40}, {}, None),
        )
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for pull, event, warning in cases:
                with self.subTest(pull=pull, event=event):
                    with FakeStorage({"5": relay_archive(document)}) as storage:
                        with FakeGitHub(
                            **{"pull_head": head, **pull},
                            artifacts=[relay_artifact(5, KEY)],
                            archive_url=storage.url,
                        ) as github:
                            # When the comment workflow checks the pull request.
                            result = run_action(
                                directory,
                                comment_environment(
                                    directory, github.url, head, **event
                                ),
                            )
                    # Then it reads no comments and writes none.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(github.methods(), ["GET", "GET", "GET"])
                    self.assertEqual(github.comments, [])
                    if warning is None:
                        self.assertEqual(result.stdout, "")
                        self.assertIn(
                            "has commits newer than workflow run 42", result.stderr
                        )
                    else:
                        (line,) = result.stdout.splitlines()
                        self.assertIn(warning, line)

    def test_warns_about_artifacts_it_cannot_trust(self) -> None:
        valid = relay_document(
            KEY,
            NUMBER,
            Review("branch", None, 0, False, [], []),
            ReviewMarkdownOptions(),
        )
        cases = (
            (
                relay_artifact(5, "f" * 16),
                relay_archive(valid),
                "does not match its artifact name",
            ),
            (
                relay_artifact(5, KEY),
                relay_archive(b'{"version": 2}'),
                "has another format",
            ),
            (
                relay_artifact(5, KEY),
                b"not a zip archive",
                "not a readable ZIP archive",
            ),
            (relay_artifact(5, KEY, size=MAX_RELAY_BYTES + 1), b"", "exceeds 8 MiB"),
        )
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for artifact, archive, message in cases:
                with self.subTest(message=message):
                    with FakeStorage({"5": archive}) as storage:
                        with FakeGitHub(
                            pull_head="c" * 40,
                            pull_head_repo=FORK_REPOSITORY,
                            artifacts=[artifact],
                            archive_url=storage.url,
                        ) as github:
                            # When the comment workflow reads the artifact.
                            result = run_action(
                                directory,
                                comment_environment(directory, github.url, "c" * 40),
                            )
                    # Then it warns once, before reading the pull request.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    (warning,) = result.stdout.splitlines()
                    self.assertIn(message, warning)
                    self.assertIn("the Summary of workflow run 42", warning)
                    self.assertNotIn(f"/pulls/{NUMBER}", str(github.requests))
                    self.assertEqual(github.comments, [])

    def test_names_the_permissions_and_limits_the_reviews_it_posts(self) -> None:
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            # Given a token without actions: read.
            path = f"/repos/{REPOSITORY}/actions/runs/{TRIGGERING_RUN}/artifacts"
            with FakeGitHub(failures={path: 403}) as github:
                refused = run_action(
                    directory, comment_environment(directory, github.url, "c" * 40)
                )
            # Then the warning names the permissions the comment workflow needs.
            (warning,) = refused.stdout.splitlines()
            self.assertIn("HTTP 403", warning)
            self.assertIn("Grant actions: read and pull-requests: write", warning)
            # Given more saved reviews than one job could have saved.
            artifacts = [
                relay_artifact(5 + index, f"{index:016x}") for index in range(11)
            ]
            with FakeGitHub(artifacts=artifacts) as github:
                crowded = run_action(
                    directory, comment_environment(directory, github.url, "c" * 40)
                )
            # Then it tries only the first ten.
            self.assertEqual(crowded.returncode, 0, crowded.stderr)
            self.assertEqual(github.methods(), ["GET"] * 11)
            self.assertIn("saved 11 reviews", crowded.stdout.splitlines()[0])


class TriggeringRunTests(unittest.TestCase):
    def test_reads_the_run_that_saved_reviews_from_the_event(self) -> None:
        run = {
            "id": 42,
            "run_attempt": 2,
            "event": "pull_request",
            "head_sha": "c" * 40,
            "head_repository": {"id": FORK_REPOSITORY},
        }
        cases = (
            (run, TriggeringRun(42, 2, "c" * 40, FORK_REPOSITORY)),
            (
                {**run, "run_attempt": 0},
                TriggeringRun(42, None, "c" * 40, FORK_REPOSITORY),
            ),
            ({**run, "head_repository": None}, TriggeringRun(42, 2, "c" * 40, None)),
            (
                {**run, "head_repository": {"id": True}},
                TriggeringRun(42, 2, "c" * 40, None),
            ),
            ({**run, "event": "pull_request_target"}, None),
            ({**run, "id": True}, ValueError),
            ({**run, "id": "42"}, ValueError),
            ({**run, "head_sha": "HEAD"}, ValueError),
            (None, ValueError),
        )
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "event.json"
            for payload, expected in cases:
                with self.subTest(payload=payload):
                    path.write_text(json.dumps({"workflow_run": payload}), "utf-8")
                    with patch.dict(os.environ, {"GITHUB_EVENT_PATH": str(path)}):
                        if expected is ValueError:
                            with self.assertRaises(ValueError):
                                triggering_run()
                        else:
                            self.assertEqual(triggering_run(), expected)


class RelayFormatTests(unittest.TestCase):
    review = Review(
        "branch",
        "a" * 40,
        12,
        True,
        ["src/parser.py", "docs/\udcff.md"],
        [
            Suggestion(
                "tests/test_parser.py",
                "src/parser.py",
                3,
                4,
                5,
                12,
                0.75,
                2.4000000000000004,
                ("b" * 40, "c" * 64),
            ),
            Suggestion(
                "docs/parser.md",
                "src/parser.py",
                2,
                4,
                2,
                12,
                0.5,
                3.0,
                ("d" * 40,),
                True,
            ),
        ],
        {"tests/test_parser.py": ["tests/old_parser.py"], "src/parser.py": []},
        ("src/**",),
        ["src/parser.py"],
        "e" * 40,
        "f" * 40,
    )
    options = ReviewMarkdownOptions(
        ".whatelse.json", ("vendor/**",), ("tests/**", "docs/**"), "pair-confidence"
    )

    def changed(self, edit: Any) -> bytes:
        document = json.loads(relay_document(KEY, NUMBER, self.review, self.options))
        edit(document)
        return json.dumps(document).encode("utf-8")

    def test_reads_back_every_field_that_the_comment_renders(self) -> None:
        data = relay_document(KEY, NUMBER, self.review, self.options)
        self.assertTrue(data.isascii())
        self.assertEqual(
            parse_relay(data), RelayedReview(KEY, NUMBER, self.review, self.options)
        )

    def test_rejects_anything_the_review_workflow_does_not_save(self) -> None:
        def suggestion(**values: Any) -> Any:
            return lambda document: document["review"]["suggestions"][0].update(values)

        def review(**values: Any) -> Any:
            return lambda document: document["review"].update(values)

        cases = {
            "not JSON": b"{",
            "not UTF-8": b'{"version": 1, "comment": "\xff"}',
            "deeply nested": b"[" * 100000,
            "repeated key": b'{"pull_request": 8, '
            + relay_document(KEY, NUMBER, self.review, self.options)[1:],
            "newer format": self.changed(lambda d: d.update(version=2)),
            "format as text": self.changed(lambda d: d.update(version="1")),
            "format as boolean": self.changed(lambda d: d.update(version=True)),
            "format as float": self.changed(lambda d: d.update(version=1.0)),
            "extra field": self.changed(lambda d: d.update(url="https://example.com")),
            "missing field": self.changed(lambda d: d.pop("review")),
            "uppercase comment key": self.changed(
                lambda d: d.update(comment=KEY.upper())
            ),
            "short comment key": self.changed(lambda d: d.update(comment=KEY[:8])),
            "pull request zero": self.changed(lambda d: d.update(pull_request=0)),
            "pull request boolean": self.changed(lambda d: d.update(pull_request=True)),
            "pull request text": self.changed(lambda d: d.update(pull_request="7")),
            "unknown scope": self.changed(review(scope="everything")),
            "negative count": self.changed(review(eligible_commits=-1)),
            "fractional count": self.changed(review(eligible_commits=1.5)),
            "changed path number": self.changed(review(changed=[1])),
            "short history tip": self.changed(review(history_tip="abc1234")),
            "symbolic head": self.changed(review(reviewed_head="HEAD")),
            "earlier paths list": self.changed(review(previous_paths=[])),
            "earlier path number": self.changed(review(previous_paths={"a": [1]})),
            "focus patterns text": self.changed(review(focus_patterns="src/**")),
            "suggestions object": self.changed(review(suggestions={})),
            "extra suggestion field": self.changed(suggestion(url="x")),
            "confidence above one": self.changed(suggestion(confidence=1.5)),
            "integer confidence": self.changed(suggestion(confidence=1)),
            "NaN confidence": self.changed(suggestion(confidence=math.nan)),
            "infinite lift": self.changed(suggestion(lift=math.inf)),
            "negative lift": self.changed(suggestion(lift=-0.5)),
            "uppercase evidence": self.changed(suggestion(evidence=["A" * 40])),
            "evidence text": self.changed(suggestion(evidence="b" * 40)),
            "broader as text": self.changed(suggestion(broader="false")),
            "unknown ranking": self.changed(
                lambda d: d["markdown"].update(broader_ranking="newest")
            ),
            "policy source number": self.changed(
                lambda d: d["markdown"].update(policy_source=1)
            ),
            "patterns text": self.changed(
                lambda d: d["markdown"].update(exclude_suggestions="vendor/**")
            ),
        }
        for name, data in cases.items():
            with self.subTest(name):
                with self.assertRaises(RelayError):
                    parse_relay(data)

    def test_reads_only_the_one_file_that_upload_artifact_archives(self) -> None:
        self.assertEqual(relay_file(relay_archive(b"{}")), b"{}")
        extra = io.BytesIO()
        with zipfile.ZipFile(extra, "w") as bundle:
            bundle.writestr(RELAY_FILE, "{}")
            bundle.writestr("other.json", "{}")
        cases = {
            "not an archive": b"not a zip archive",
            "empty": b"",
            "another file name": relay_archive(b"{}", "review.json"),
            "another file": extra.getvalue(),
            "too large unpacked": relay_archive(b" " * (MAX_RELAY_BYTES + 1)),
        }
        for name, archive in cases.items():
            with self.subTest(name):
                with self.assertRaises(RelayError):
                    relay_file(archive)


class ArtifactDownloadTests(unittest.TestCase):
    def test_follows_the_storage_redirect_without_the_token(self) -> None:
        with FakeStorage({"5": b"archive"}) as storage:
            with FakeGitHub(archive_url=storage.url) as github:
                data = CommentApi(github.url, REPOSITORY, TOKEN).download_artifact(5)
        self.assertEqual(data, b"archive")
        (request,) = github.requests
        self.assertEqual(request["authorization"], f"Bearer {TOKEN}")
        self.assertEqual(storage.requests, [{"path": "/blob/5", "authorization": None}])

    def test_refuses_oversized_archives_and_unexpected_redirects(self) -> None:
        large = b"x" * (MAX_RELAY_BYTES + 1)
        for archives, length in (
            ({"5": b"archive"}, str(MAX_RELAY_BYTES + 1)),
            ({"5": large}, None),
        ):
            with self.subTest(length=length):
                with FakeStorage(archives, length=length) as storage:
                    with FakeGitHub(archive_url=storage.url) as github:
                        api = CommentApi(github.url, REPOSITORY, TOKEN)
                        with self.assertRaises(RelayError):
                            api.download_artifact(5)
        # Storage errors need no permission, so they do not name one.
        with FakeStorage({}) as storage:
            with FakeGitHub(archive_url=storage.url) as github:
                api = CommentApi(github.url, REPOSITORY, TOKEN)
                with self.assertRaisesRegex(ValueError, "storage returned HTTP 404"):
                    api.download_artifact(5)
        api = CommentApi("https://api.github.test", REPOSITORY, TOKEN)
        for location in ("", "http://storage.test/blob/5", "file:///etc/passwd"):
            with self.subTest(location=location):
                redirect = urllib.error.HTTPError(
                    "https://api.github.test",
                    302,
                    "Found",
                    {"Location": location},
                    None,
                )
                with patch.object(
                    api, "_download", side_effect=[redirect, b"x"]
                ) as fetch:
                    with self.assertRaises(ValueError):
                        api.download_artifact(5)
                self.assertEqual(fetch.call_count, 1)


class ActionMetadataTests(unittest.TestCase):
    def test_uploads_the_file_that_the_review_step_names(self) -> None:
        text = (ROOT / "action.yml").read_text("utf-8")
        self.assertIn("if: steps.review.outputs.relay-file != ''", text)
        self.assertIn("name: ${{ steps.review.outputs.relay-name }}", text)
        self.assertIn("path: ${{ steps.review.outputs.relay-file }}", text)
        self.assertRegex(text, r"uses: actions/upload-artifact@[0-9a-f]{40} # v")
        # The README promises a one-day artifact. A failed upload must not fail
        # the finished review.
        self.assertIn("retention-days: 1\n", text)
        self.assertIn("continue-on-error: true\n", text)
        self.assertIn("overwrite: true\n", text)
        self.assertIn("inputs.pr-comment == 'relay'", text)


if __name__ == "__main__":
    unittest.main()
