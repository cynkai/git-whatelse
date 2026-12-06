import json
import os
import re
import subprocess
import sys
import threading
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from scripts.action_summary import (
    MAX_COMMENT_LENGTH,
    CommentApi,
    PullRequestEvent,
    comment_body,
    comment_marker,
    pull_request_event,
    workflow_run_url,
)
from whatelse.analysis import Suggestion
from whatelse.demo import demo_environment, demo_repository
from whatelse.review import Review
from whatelse.review_markdown import code

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "action_summary.py"
REPOSITORY = "example/project"
NUMBER = 7
TOKEN = "test-token"
BOT = {"login": "github-actions[bot]", "type": "Bot"}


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
    ) -> None:
        self.comments = list(comments or [])
        self.pull_head = pull_head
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
                status = fake.failures.get(self.command)
                if status is not None:
                    self._reply(status, {"message": "Resource not accessible"})
                    return None
                return payload or {}

            def do_GET(self) -> None:
                if self._record() is None:
                    return
                parts = urlsplit(self.path)
                if parts.path == f"/repos/{REPOSITORY}/pulls/{NUMBER}":
                    pull = {"number": NUMBER, "head": {"sha": fake.pull_head}}
                    self._reply(200, pull)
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
        # Given a pr-comment value other than true or false.
        with committed_demo() as root, TemporaryDirectory() as temporary:
            with FakeGitHub() as github:
                env = action_environment(
                    Path(temporary), github.url, WHATELSE_PR_COMMENT="yes"
                )
                # When the Action starts.
                result = run_action(root, env)
            # Then it fails without a summary or an API request.
            self.assertEqual(result.returncode, 2)
            self.assertIn("pr-comment input must be true or false", result.stderr)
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


if __name__ == "__main__":
    unittest.main()
