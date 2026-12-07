import html
import json
import os
import re
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.action_summary import (
    annotate_setup_error,
    append_comparison,
    append_review,
    checkout_directory,
    repository_url,
)
from whatelse.analysis import Suggestion
from whatelse.demo import demo_environment, demo_repository
from whatelse.policy import Policy
from whatelse.review import Review
from whatelse.review_comparison import (
    CandidateReview,
    RankChange,
    ReviewComparison,
    TierChange,
    TriggerChange,
)
from whatelse.review_markdown import code, render_review_markdown

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "action_summary.py"


class ActionSummaryTests(unittest.TestCase):
    def test_setup_annotation_escapes_workflow_command_data(self) -> None:
        # Given message data containing the runner's reserved escape sequences.
        result = StringIO()
        with (
            patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}),
            redirect_stdout(result),
        ):
            # When the Action emits the diagnostic.
            annotate_setup_error("100%\r\n::notice::data%0A")
        # Then the runner receives one error command with escaped message data.
        self.assertEqual(
            result.getvalue(),
            "::error title=Git Whatelse::100%25%0D%0A::notice::data%250A\n",
        )

    def test_missing_base_annotates_only_on_github_actions(self) -> None:
        # Given a missing event base and existing Action output files.
        with TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            summary = workspace / "summary.md"
            output = workspace / "output.txt"
            summary.write_bytes(b"existing summary\n")
            output.write_bytes(b"existing=output\n")
            env = demo_environment()
            env.update(
                WHATELSE_BASE="",
                WHATELSE_SUMMARY_NOTICE="true",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for runner in ("", "false", "true"):
                with self.subTest(runner=runner):
                    # When the real entry point rejects the missing base.
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=workspace,
                        env={**env, "GITHUB_ACTIONS": runner},
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    # Then GitHub receives one actionable error and no review.
                    message = "Supply the base input when the event has no pull request or merge group base."
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(message, result.stderr)
                    self.assertEqual(
                        result.stdout,
                        f"::error title=Git Whatelse::{message}\n"
                        if runner == "true"
                        else "",
                    )
                    self.assertEqual(summary.read_bytes(), b"existing summary\n")
                    self.assertEqual(output.read_bytes(), b"existing=output\n")

    def test_unavailable_full_checkout_refs_annotate_without_echoing_input(
        self,
    ) -> None:
        # Given full history with unavailable base or explicitly requested head.
        with demo_repository() as root, TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            summary.write_bytes(b"existing summary\n")
            output.write_bytes(b"existing=output\n")
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                WHATELSE_HEAD="HEAD",
                GITHUB_EVENT_NAME="pull_request",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for field in ("WHATELSE_BASE", "WHATELSE_HEAD"):
                for value in ("missing-private-ref", "x%0A\r\n::notice::injected"):
                    for runner in ("false", "true"):
                        with self.subTest(field=field, value=value, runner=runner):
                            # When review cannot resolve the requested commit.
                            result = subprocess.run(
                                [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                                cwd=root,
                                env={**env, field: value, "GITHUB_ACTIONS": runner},
                                capture_output=True,
                                text=True,
                                check=False,
                            )
                            # Then only Actions receives one safe error annotation.
                            self.assertEqual(result.returncode, 2)
                            self.assertEqual(
                                len(result.stdout.splitlines()),
                                1 if runner == "true" else 0,
                            )
                            if runner == "true":
                                self.assertTrue(
                                    result.stdout.startswith(
                                        "::error title=Git Whatelse::"
                                    )
                                )
                                self.assertIn(
                                    "The base input does not resolve"
                                    if field == "WHATELSE_BASE"
                                    else "If the head commit exists only on the remote",
                                    result.stdout,
                                )
                            self.assertNotIn(value, result.stdout)
                            self.assertNotIn("::notice", result.stdout)
                            self.assertLess(len(result.stdout), 500)
                            self.assertEqual(
                                summary.read_bytes(), b"existing summary\n"
                            )
                            self.assertEqual(output.read_bytes(), b"existing=output\n")

    def test_invalid_policy_with_available_refs_does_not_annotate_checkout(
        self,
    ) -> None:
        # Given valid local revisions with an invalid committed base policy.
        with demo_repository() as root:
            env = demo_environment()
            (root / ".whatelse.json").write_text("{invalid", encoding="utf-8")
            subprocess.run(
                ["git", "add", ".whatelse.json"], cwd=root, env=env, check=True
            )
            subprocess.run(
                ["git", "commit", "-qm", "Invalid policy"],
                cwd=root,
                env=env,
                check=True,
            )
            env.update(
                WHATELSE_BASE="HEAD",
                WHATELSE_HEAD="HEAD",
                GITHUB_ACTIONS="true",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
            )
            # When review fails for policy parsing instead of missing Git data.
            result = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            # Then the policy error remains free of a misleading checkout annotation.
            self.assertEqual(result.returncode, 2)
            self.assertIn(".whatelse.json", result.stderr)
            self.assertEqual(result.stdout, "")

    def test_checkout_selection_error_annotation_omits_untrusted_input(self) -> None:
        # Given invalid checkout paths, including workflow-command-shaped input.
        with TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            summary = workspace / "summary.md"
            output = workspace / "output.txt"
            summary.write_bytes(b"existing summary\n")
            output.write_bytes(b"existing=output\n")
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                GITHUB_ACTIONS="true",
                GITHUB_WORKSPACE=str(workspace),
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for directory in (
                "missing-private-directory",
                "../outside",
                "x%0A\r\n::notice::injected",
            ):
                with self.subTest(directory=directory):
                    # When checkout selection fails before review.
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=workspace,
                        env={**env, "WHATELSE_WORKING_DIRECTORY": directory},
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    # Then a bounded static instruction reaches the annotation.
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(len(result.stdout.splitlines()), 1)
                    self.assertTrue(
                        result.stdout.startswith("::error title=Git Whatelse::")
                    )
                    self.assertIn("working-directory", result.stdout)
                    self.assertIn("actions/checkout", result.stdout)
                    self.assertNotIn(directory, result.stdout)
                    self.assertNotIn("injected", result.stdout)
                    self.assertNotIn("::notice", result.stdout)
                    self.assertEqual(summary.read_bytes(), b"existing summary\n")
                    self.assertEqual(output.read_bytes(), b"existing=output\n")

    def test_summary_notice_is_opt_in_and_counts_baseline_suggestions(self) -> None:
        # Given a real checkout and a candidate that removes all suggestions.
        with demo_repository() as root, TemporaryDirectory() as temporary:
            subprocess.run(
                ["git", "commit", "-qm", "Edit parser"],
                cwd=root,
                env=demo_environment(),
                check=True,
            )
            (root / "candidate.json").write_text(
                '{"exclude-suggestions":["tests/**"]}', encoding="utf-8"
            )
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env = demo_environment()
            env.pop("WHATELSE_SUMMARY_NOTICE", None)
            env.update(
                WHATELSE_BASE="HEAD~1",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for value, support, comparison in (
                (None, "3", ""),
                ("", "3", ""),
                ("false", "3", ""),
                ("true", "3", ""),
                ("true", "99", ""),
                ("true", "3", '["candidate.json"]'),
            ):
                with self.subTest(value=value, support=support, comparison=comparison):
                    summary.write_bytes(b"")
                    output.write_bytes(b"")
                    active_env = {
                        **env,
                        "WHATELSE_MIN_SUPPORT": support,
                        "WHATELSE_COMPARE_POLICIES": comparison,
                    }
                    if value is not None:
                        active_env["WHATELSE_SUMMARY_NOTICE"] = value
                    # When the actual Action entry point completes.
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=root,
                        env=active_env,
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    # Then only explicit true emits one bounded baseline count.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    records = dict(
                        line.split("=", 1) for line in output.read_text().splitlines()
                    )
                    expected_count = 0 if support == "99" else 1
                    self.assertEqual(int(records["suggestion-count"]), expected_count)
                    notices = result.stdout.splitlines()
                    self.assertEqual(len(notices), int(value == "true"))
                    if notices:
                        self.assertTrue(
                            notices[0].startswith("::notice title=Git Whatelse::")
                        )
                        self.assertEqual(
                            re.findall(r"\d+", notices[0]), [str(expected_count)]
                        )
                        self.assertLess(len(notices[0]), 200)
                        self.assertNotIn("example/project", notices[0])
                        for path in json.loads(records["suggested-paths"]):
                            self.assertNotIn(path, notices[0])
                    if comparison:
                        candidates = json.loads(records["policy-comparison"])[
                            "candidates"
                        ]
                        self.assertEqual(candidates[0]["suggested_paths"], [])
                    self.assertTrue(summary.read_bytes())

    def test_summary_notice_skips_a_full_summary_budget(self) -> None:
        # Given a summary with either enough room for a fallback or no room.
        with demo_repository() as root, TemporaryDirectory() as temporary:
            subprocess.run(
                ["git", "commit", "-qm", "Edit parser"],
                cwd=root,
                env=demo_environment(),
                check=True,
            )
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD~1",
                WHATELSE_SUMMARY_NOTICE="true",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for available in (512, 0):
                with self.subTest(available=available):
                    prefix = b"x" * (1024 * 1024 - available)
                    summary.write_bytes(prefix)
                    output.write_bytes(b"")
                    # When the actual Action attempts to publish its review.
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=root,
                        env=env,
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    # Then a notice exists only if review content was written.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        len(result.stdout.splitlines()), int(bool(available))
                    )
                    self.assertEqual(
                        summary.stat().st_size > len(prefix), bool(available)
                    )
                    self.assertLessEqual(summary.stat().st_size, 1024 * 1024)
                    self.assertIn("suggestion-count=1", output.read_text())

    def test_invalid_summary_notice_preserves_existing_action_files(self) -> None:
        # Given existing Action files and malformed boolean input.
        with TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            summary.write_bytes(b"existing summary\n")
            output.write_bytes(b"existing=output\n")
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for value in ("True", "1", " true", "false ", "true\n::error::injected"):
                with self.subTest(value=value):
                    # When the Action parses the input before any review writes.
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=temporary,
                        env={**env, "WHATELSE_SUMMARY_NOTICE": value},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    # Then validation fails without notices or file changes.
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(
                        "summary-notice input must be true or false", result.stderr
                    )
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(summary.read_bytes(), b"existing summary\n")
                    self.assertEqual(output.read_bytes(), b"existing=output\n")

    def test_missing_checkout_preserves_action_files_and_explains_setup(self) -> None:
        with TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            summary = workspace / "summary.md"
            output = workspace / "output.txt"
            summary.write_text("existing summary\n", encoding="utf-8")
            output.write_text("existing output\n", encoding="utf-8")
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                WHATELSE_SUMMARY_NOTICE="true",
                WHATELSE_WORKING_DIRECTORY="",
                GITHUB_ACTIONS="true",
                GITHUB_WORKSPACE=str(workspace),
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
                # Git localizes its messages, and macOS can pick the language
                # from system settings even when no locale variable is set.
                LC_ALL="C",
            )

            for overrides in (
                {},
                {"WHATELSE_REQUIRE_FULL_HISTORY": "true"},
                {"WHATELSE_COMPARE_POLICIES": '["policy.json"]'},
            ):
                with self.subTest(overrides=overrides):
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=workspace,
                        env={**env, **overrides},
                        check=False,
                        capture_output=True,
                        text=True,
                    )

                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(len(result.stdout.splitlines()), 1)
                    self.assertTrue(
                        result.stdout.startswith("::error title=Git Whatelse::")
                    )
                    self.assertIn("actions/checkout", result.stdout)
                    self.assertIn("fetch-depth: 0", result.stdout)
                    self.assertIn("working-directory", result.stdout)
                    self.assertIn("not a git repository", result.stderr)
                    self.assertIn("actions/checkout", result.stderr)
                    self.assertIn("fetch-depth: 0", result.stderr)
                    self.assertIn("working-directory", result.stderr)
                    self.assertEqual(summary.read_text(), "existing summary\n")
                    self.assertEqual(output.read_text(), "existing output\n")

    def test_nested_checkout_requires_working_directory_from_workspace(self) -> None:
        with demo_repository() as original, TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            env = demo_environment()
            subprocess.run(
                ["git", "clone", original.as_uri(), str(workspace / "app source")],
                env=env,
                check=True,
                capture_output=True,
            )
            summary = workspace / "summary.md"
            output = workspace / "output.txt"
            env.update(
                WHATELSE_BASE="HEAD~1",
                GITHUB_WORKSPACE=str(workspace),
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for directory in ("", "app source"):
                with self.subTest(working_directory=directory):
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=workspace,
                        env={**env, "WHATELSE_WORKING_DIRECTORY": directory},
                        check=False,
                        capture_output=True,
                        text=True,
                    )

                    self.assertEqual(result.returncode, 0 if directory else 2)
                    if directory:
                        records = dict(
                            line.split("=", 1)
                            for line in output.read_text().splitlines()
                        )
                        self.assertFalse(
                            json.loads(records["review-provenance"])["shallow"]
                        )
                        self.assertIn("### Git Whatelse", summary.read_text())
                        self.assertNotIn("working-directory", result.stderr)
                    else:
                        self.assertIn("working-directory", result.stderr)
                        self.assertFalse(summary.exists())
                        self.assertFalse(output.exists())

    def test_missing_head_in_shallow_checkout_explains_full_history_fix(self) -> None:
        with demo_repository() as original, TemporaryDirectory() as temporary:
            env = demo_environment()
            head = subprocess.check_output(
                ["git", "rev-parse", "HEAD~1"], cwd=original, env=env, text=True
            ).strip()
            shallow = Path(temporary) / "shallow"
            subprocess.run(
                ["git", "clone", "--depth=1", original.as_uri(), str(shallow)],
                env=env,
                check=True,
                capture_output=True,
            )
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            summary.write_text("existing summary\n", encoding="utf-8")
            output.write_text("existing output\n", encoding="utf-8")
            env.update(
                WHATELSE_BASE="HEAD",
                WHATELSE_HEAD=head,
                GITHUB_ACTIONS="true",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )

            result = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                cwd=shallow,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 2)
            self.assertIn("fetch-depth: 0", result.stderr)
            self.assertEqual(len(result.stdout.splitlines()), 1)
            self.assertIn("::error title=Git Whatelse::", result.stdout)
            self.assertIn("fetch-depth: 0", result.stdout)
            self.assertNotIn(head, result.stdout)
            self.assertEqual(summary.read_text(), "existing summary\n")
            self.assertEqual(output.read_text(), "existing output\n")

    def test_explicit_head_reviews_another_commit_without_changing_checkout(
        self,
    ) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()

            def git(*args: str) -> str:
                return subprocess.check_output(
                    ["git", *args], cwd=root, env=env, text=True
                ).strip()

            history_tip = git("rev-parse", "HEAD")
            git("switch", "-qc", "topic")
            git("commit", "-qm", "Edit parser")
            reviewed = git("rev-parse", "HEAD")
            git("tag", "-am", "Review snapshot", "review-snapshot")
            git("switch", "-q", "main")
            git("commit", "-qm", "Advance the base", "--allow-empty")
            base = git("rev-parse", "HEAD")
            (root / "README.md").write_text("Pending work\n", encoding="utf-8")
            git("add", "README.md")
            index = root / ".git" / "index"
            starting_index = index.read_bytes()
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env.update(
                WHATELSE_BASE=base,
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for head, expected in (
                ("review-snapshot", ["tests/test_parser.py"]),
                (reviewed, ["tests/test_parser.py"]),
                ("", []),
                ("missing-head", None),
                ("--help", None),
            ):
                with self.subTest(head=head):
                    summary.write_text("existing summary\n", encoding="utf-8")
                    output.write_text("existing=output\n", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=root,
                        env={**env, "WHATELSE_HEAD": head},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 2 if expected is None else 0)
                    if expected is None:
                        self.assertNotIn("fetch-depth", result.stderr)
                        self.assertEqual(summary.read_text(), "existing summary\n")
                        self.assertEqual(output.read_text(), "existing=output\n")
                    else:
                        records = dict(
                            line.split("=", 1)
                            for line in output.read_text().splitlines()
                        )
                        self.assertEqual(
                            json.loads(records["suggested-paths"]), expected
                        )
                        self.assertEqual(
                            records["suggestion-count"], str(len(expected))
                        )
                        self.assertEqual(
                            json.loads(records["review-provenance"]),
                            {
                                "review_base": base,
                                "reviewed_head": reviewed if head else base,
                                "history_tip": history_tip if head else base,
                                "shallow": False,
                            },
                        )
                        self.assertEqual(reviewed in summary.read_text(), bool(head))
                    self.assertEqual(git("rev-parse", "HEAD"), base)
                    self.assertEqual(index.read_bytes(), starting_index)
                    self.assertEqual((root / "README.md").read_text(), "Pending work\n")

    def test_explicit_head_reviews_topic_from_a_synthetic_merge_checkout(self) -> None:
        # Given diverged base/topic commits and a detached synthetic merge checkout.
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()

            def git(*args: str) -> str:
                return subprocess.check_output(
                    ["git", *args], cwd=root, env=env, text=True
                ).strip()

            history_tip = git("rev-parse", "HEAD")
            evidence = git("log", "-1", "--format=%H", "--", "tests/test_parser.py")
            git("switch", "-qc", "topic")
            git("commit", "-qm", "Edit parser")
            topic = git("rev-parse", "HEAD")
            git("switch", "-q", "main")
            (root / "README.md").write_text("Advance base documentation\n")
            git("commit", "-qam", "Advance base documentation")
            base = git("rev-parse", "HEAD")
            git("merge", "--no-ff", "-qm", "Synthetic pull request merge", topic)
            merge = git("rev-parse", "HEAD")
            git("checkout", "--detach", "-q", merge)
            (root / "README.md").write_text("Staged documentation\n")
            git("add", "README.md")
            (root / "README.md").write_text("Unstaged documentation\n")
            index = root / ".git" / "index"
            starting_index = index.read_bytes()
            starting_worktree = git("diff", "--binary")
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env.update(
                WHATELSE_BASE=base,
                WHATELSE_HEAD=topic,
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )

            # When the actual Action reviews the exact pull request revisions.
            result = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )

            # Then it uses shared history while preserving the existing checkout.
            self.assertEqual(result.returncode, 0, result.stderr)
            records = dict(
                line.split("=", 1) for line in output.read_text().splitlines()
            )
            self.assertEqual(
                json.loads(records["review-provenance"]),
                {
                    "review_base": base,
                    "reviewed_head": topic,
                    "history_tip": history_tip,
                    "shallow": False,
                },
            )
            self.assertEqual(
                json.loads(records["suggested-paths"]), ["tests/test_parser.py"]
            )
            self.assertEqual(records["suggestion-count"], "1")
            self.assertIn("4/5 commits (80%)", summary.read_text())
            self.assertIn(
                f"https://github.com/example/project/commit/{evidence}",
                summary.read_text(),
            )
            self.assertEqual(git("rev-parse", "HEAD"), merge)
            self.assertEqual(index.read_bytes(), starting_index)
            self.assertEqual(git("diff", "--binary"), starting_worktree)

    def test_shallow_checkout_failure_explains_full_history_fix(self) -> None:
        with demo_repository() as original, TemporaryDirectory() as temporary:
            env = demo_environment()
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=original, env=env, text=True
            ).strip()
            subprocess.run(
                ["git", "commit", "-qm", "Parser edit"],
                cwd=original,
                env=env,
                check=True,
            )
            workspace = Path(temporary)
            shallow = workspace / "shallow"
            full = workspace / "full"
            for destination, options in ((shallow, ["--depth=1"]), (full, [])):
                subprocess.run(
                    ["git", "clone", *options, original.as_uri(), str(destination)],
                    env=env,
                    check=True,
                    capture_output=True,
                )
            summary = workspace / "summary.md"
            output = workspace / "output.txt"
            env.update(
                WHATELSE_BASE=base,
                WHATELSE_HEAD=subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=original, env=env, text=True
                ).strip(),
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
                GITHUB_WORKSPACE=str(workspace),
                WHATELSE_WORKING_DIRECTORY="shallow",
            )
            for fetched_base in (False, True):
                with self.subTest(fetched_base=fetched_base):
                    if fetched_base:
                        subprocess.run(
                            ["git", "fetch", "--depth=1", "origin", base],
                            cwd=shallow,
                            env=env,
                            check=True,
                            capture_output=True,
                        )
                        subprocess.run(
                            ["git", "cat-file", "-e", base],
                            cwd=shallow,
                            env=env,
                            check=True,
                        )
                        subprocess.run(
                            ["git", "checkout", "--detach", base],
                            cwd=shallow,
                            env=env,
                            check=True,
                            capture_output=True,
                        )
                    summary.write_text("existing summary", encoding="utf-8")
                    output.write_text("existing output", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=workspace,
                        env=env,
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("git whatelse:", result.stderr)
                    self.assertIn(
                        "Set fetch-depth: 0 on actions/checkout", result.stderr
                    )
                    self.assertIn(
                        "verify base names an available commit or ref", result.stderr
                    )
                    self.assertEqual(summary.read_text(), "existing summary")
                    self.assertEqual(output.read_text(), "existing output")
            summary.write_text("", encoding="utf-8")
            output.write_text("", encoding="utf-8")
            repaired = subprocess.run(
                [sys.executable, "-I", str(SCRIPT)],
                cwd=workspace,
                env={**env, "WHATELSE_WORKING_DIRECTORY": "full"},
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(repaired.returncode, 0, repaired.stderr)
            self.assertNotIn("fetch-depth", repaired.stderr)
            self.assertIn("4/5 commits (80%)", summary.read_text(encoding="utf-8"))
            self.assertIn("suggestion-count=1", output.read_text())

    def test_require_full_history_rejects_shallow_checkout_with_a_known_base(
        self,
    ) -> None:
        with demo_repository() as original, TemporaryDirectory() as temporary:
            env = demo_environment()
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=original, env=env, text=True
            ).strip()
            subprocess.run(
                ["git", "commit", "-qm", "Parser edit"],
                cwd=original,
                env=env,
                check=True,
            )
            head = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=original, env=env, text=True
            ).strip()
            workspace = Path(temporary)
            shallow = workspace / "shallow"
            subprocess.run(
                ["git", "clone", "--depth=2", original.as_uri(), str(shallow)],
                env=env,
                check=True,
                capture_output=True,
            )
            merge_base = subprocess.check_output(
                ["git", "merge-base", "HEAD", base], cwd=shallow, env=env, text=True
            ).strip()
            self.assertEqual(merge_base, base)
            summary = workspace / "summary.md"
            output = workspace / "output.txt"
            env.update(
                WHATELSE_BASE=base,
                GITHUB_ACTIONS="true",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for checkout, require_full, count, error in (
                (shallow, "", 0, ""),
                (shallow, "false", 0, ""),
                (shallow, "true", 0, "Set fetch-depth: 0 on actions/checkout"),
                (original, "true", 1, ""),
                (
                    original,
                    "yes",
                    0,
                    "The require-full-history input must be true or false.",
                ),
            ):
                with self.subTest(checkout=checkout.name, require_full=require_full):
                    summary.write_text("existing summary\n", encoding="utf-8")
                    output.write_text("existing-output=unchanged\n", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=checkout,
                        env={**env, "WHATELSE_REQUIRE_FULL_HISTORY": require_full},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    if error:
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertIn(error, result.stderr)
                        self.assertEqual(
                            summary.read_text(encoding="utf-8"), "existing summary\n"
                        )
                        self.assertEqual(
                            output.read_text(encoding="utf-8"),
                            "existing-output=unchanged\n",
                        )
                        self.assertEqual(
                            result.stdout,
                            "::error title=Git Whatelse::This checkout is shallow. "
                            "Set fetch-depth: 0 on actions/checkout "
                            "to use require-full-history.\n"
                            if require_full == "true"
                            else "",
                        )
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertNotIn("::error", result.stdout)
                        records = dict(
                            line.split("=", 1)
                            for line in output.read_text(encoding="utf-8").splitlines()
                        )
                        self.assertEqual(records["suggestion-count"], str(count))
                        self.assertEqual(
                            json.loads(records["review-provenance"]),
                            {
                                "review_base": base,
                                "reviewed_head": head,
                                "history_tip": merge_base,
                                "shallow": checkout == shallow,
                            },
                        )
                        self.assertEqual(
                            "Shallow clone." in summary.read_text(encoding="utf-8"),
                            checkout == shallow,
                        )

    def test_checkout_hint_is_absent_for_unrelated_input_errors(self) -> None:
        with demo_repository() as original, TemporaryDirectory() as temporary:
            env = demo_environment()
            shallow = Path(temporary) / "shallow"
            subprocess.run(
                ["git", "clone", "--depth=1", original.as_uri(), str(shallow)],
                env=env,
                check=True,
                capture_output=True,
            )
            env.update(
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
            )
            for cwd, overrides in (
                (shallow, {"WHATELSE_BASE": "HEAD", "WHATELSE_TOP": "0"}),
                (original, {"WHATELSE_BASE": "missing-ref"}),
            ):
                with self.subTest(cwd=cwd):
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=cwd,
                        env={**env, **overrides},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertNotIn("fetch-depth", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)

    def test_filtered_checkouts_explain_missing_policy_or_review_trees(self) -> None:
        with demo_repository() as original, TemporaryDirectory() as temporary:
            env = demo_environment()
            env["GITHUB_ACTIONS"] = "true"
            workspace = Path(temporary)
            summary = workspace / "summary.md"
            output = workspace / "output.txt"

            def git_at(checkout: Path, *args: str) -> str:
                return subprocess.check_output(
                    ["git", *args], cwd=checkout, env=env, text=True
                ).strip()

            policy = original / ".whatelse.json"
            policy.write_text('{"min-support": 1}', encoding="utf-8")
            git_at(original, "add", ".whatelse.json")
            git_at(original, "commit", "-qm", "Record the base policy")
            base = git_at(original, "rev-parse", "HEAD")
            blob = git_at(original, "rev-parse", f"{base}:.whatelse.json")
            policy.write_text('{"top": 5}', encoding="utf-8")
            (original / "src" / "parser.py").write_text(
                "parser edit\n", encoding="utf-8"
            )
            git_at(original, "commit", "-qam", "Edit parser and policy")
            git_at(original, "config", "uploadpack.allowFilter", "true")
            git_at(original, "config", "uploadpack.allowAnySHA1InWant", "true")
            partial = workspace / "partial"
            git_at(
                workspace,
                "clone",
                "--quiet",
                "--filter=blob:none",
                original.as_uri(),
                str(partial),
            )
            self.assertEqual(
                git_at(partial, "rev-parse", "--is-shallow-repository"), "false"
            )

            def run_action(
                checkout: Path, **overrides: str
            ) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                    cwd=checkout,
                    env={
                        **env,
                        "WHATELSE_BASE": base,
                        "GITHUB_SERVER_URL": "https://github.com",
                        "GITHUB_REPOSITORY": "example/project",
                        "GITHUB_STEP_SUMMARY": str(summary),
                        "GITHUB_OUTPUT": str(output),
                        **overrides,
                    },
                    check=False,
                    capture_output=True,
                    text=True,
                )

            rejected = run_action(partial)
            self.assertEqual(rejected.returncode, 2)
            self.assertIn(f".whatelse.json at {base}", rejected.stderr)
            self.assertIn("without filter or sparse-checkout", rejected.stderr)
            self.assertIn("use-config: 'false'", rejected.stderr)
            self.assertEqual(len(rejected.stdout.splitlines()), 1)
            self.assertIn("::error title=Git Whatelse::", rejected.stdout)
            self.assertIn("without filter or sparse-checkout", rejected.stdout)
            self.assertNotIn(base, rejected.stdout)
            self.assertNotIn("fetch-depth", rejected.stderr)
            self.assertFalse(summary.exists())
            self.assertFalse(output.exists())

            unknown_base = run_action(partial, WHATELSE_BASE="missing-ref")
            self.assertEqual(unknown_base.returncode, 2)
            self.assertNotIn("without filter or sparse-checkout", unknown_base.stderr)

            treeless = workspace / "treeless"
            git_at(
                workspace,
                "clone",
                "--quiet",
                "--filter=tree:0",
                original.as_uri(),
                str(treeless),
            )
            self.assertEqual(
                git_at(treeless, "rev-parse", "--is-shallow-repository"), "false"
            )
            self.assertEqual(git_at(treeless, "merge-base", base, "HEAD"), base)
            summary.write_text("existing summary\n", encoding="utf-8")
            output.write_text("existing output\n", encoding="utf-8")
            for use_config in ("true", "false"):
                with self.subTest(use_config=use_config):
                    missing_trees = run_action(treeless, WHATELSE_USE_CONFIG=use_config)
                    self.assertEqual(missing_trees.returncode, 2)
                    self.assertIn(
                        "partial checkout could not read", missing_trees.stderr
                    )
                    self.assertIn(
                        "without filter or sparse-checkout", missing_trees.stderr
                    )
                    self.assertIn("fetch-depth: 0", missing_trees.stderr)
                    self.assertNotIn("use-config: 'false'", missing_trees.stderr)
                    self.assertEqual(len(missing_trees.stdout.splitlines()), 1)
                    self.assertIn("::error title=Git Whatelse::", missing_trees.stdout)
                    self.assertIn("fetch-depth: 0", missing_trees.stdout)
                    self.assertNotIn(base, missing_trees.stdout)
                    self.assertEqual(
                        summary.read_text(encoding="utf-8"), "existing summary\n"
                    )
                    self.assertEqual(
                        output.read_text(encoding="utf-8"), "existing output\n"
                    )

            unknown_base = run_action(treeless, WHATELSE_BASE="missing-ref")
            self.assertEqual(unknown_base.returncode, 2)
            self.assertNotIn("partial checkout could not read", unknown_base.stderr)
            disabled = run_action(partial, WHATELSE_USE_CONFIG="false")
            self.assertEqual(disabled.returncode, 0, disabled.stderr)
            complete = run_action(original)
            self.assertEqual(complete.returncode, 0, complete.stderr)

            # Removing the loose object here simulates a damaged ordinary
            # checkout without changing the filtered clone's configuration.
            policy_object = original / ".git" / "objects" / blob[:2] / blob[2:]
            policy_object.chmod(0o600)
            policy_object.unlink()
            damaged = run_action(original)
            self.assertEqual(damaged.returncode, 2)
            self.assertIn("Policy blob is missing", damaged.stderr)
            self.assertNotIn("without filter or sparse-checkout", damaged.stderr)
            self.assertNotIn("partial clone", damaged.stderr)

    def test_nested_checkout_reads_its_policy_and_returns_action_outputs(self) -> None:
        with demo_repository() as original, TemporaryDirectory() as temporary:
            env = demo_environment()
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=original, env=env, text=True
            ).strip()
            subprocess.run(
                ["git", "commit", "-qm", "Parser edit"],
                cwd=original,
                env=env,
                check=True,
            )
            workspace = Path(temporary)
            checkout = workspace / "app source"
            subprocess.run(
                ["git", "clone", "--no-local", original.as_uri(), str(checkout)],
                env=env,
                check=True,
                capture_output=True,
            )
            (checkout / "candidate.json").write_text(
                '{"min-support": 99}', encoding="utf-8"
            )
            # A different policy with the same label exposes wrong-directory reads.
            (workspace / "candidate.json").write_text("{}", encoding="utf-8")
            (checkout / "src" / "candidate.json").write_text("{}", encoding="utf-8")
            summary = workspace / "summary.md"
            output = workspace / "output.txt"
            env.update(
                WHATELSE_BASE=base,
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
                WHATELSE_COMPARE_POLICIES='["candidate.json"]',
            )
            for working_directory, github_workspace, cwd, git_env in (
                ("app source", workspace, workspace, {}),
                (".", checkout, workspace, {}),
                ("", workspace, checkout, {}),
                ("", workspace, checkout / "src", {}),
                (
                    "",
                    workspace,
                    checkout / "src",
                    {"GIT_DIR": "../.git", "GIT_WORK_TREE": ".."},
                ),
            ):
                with self.subTest(
                    working_directory=working_directory, cwd=cwd, git_env=git_env
                ):
                    summary.write_text("", encoding="utf-8")
                    output.write_text("", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=cwd,
                        env={
                            **env,
                            **git_env,
                            "WHATELSE_WORKING_DIRECTORY": working_directory,
                            "GITHUB_WORKSPACE": str(github_workspace),
                        },
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    records = dict(
                        line.split("=", 1) for line in output.read_text().splitlines()
                    )
                    self.assertEqual(records["suggestion-count"], "1")
                    self.assertEqual(
                        json.loads(records["suggested-paths"]), ["tests/test_parser.py"]
                    )
                    comparison = json.loads(records["policy-comparison"])
                    self.assertTrue(comparison["changed"])
                    self.assertEqual(
                        comparison["candidates"][0]["comparison_policy"],
                        "candidate.json",
                    )
                    self.assertEqual(
                        comparison["candidates"][0]["removed"], ["tests/test_parser.py"]
                    )
                    self.assertIn(
                        "4/5 commits (80%)", summary.read_text(encoding="utf-8")
                    )

    def test_explicit_checkout_rejects_parent_discovery_but_accepts_linked_worktree(
        self,
    ) -> None:
        with demo_repository() as original, TemporaryDirectory() as temporary:
            env = demo_environment()
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=original, env=env, text=True
            ).strip()
            subprocess.run(
                ["git", "commit", "-qm", "Parser edit"],
                cwd=original,
                env=env,
                check=True,
            )
            workspace = Path(temporary)
            linked = workspace / "linked"
            subprocess.run(
                ["git", "worktree", "add", "--detach", str(linked), "HEAD"],
                cwd=original,
                env=env,
                check=True,
                capture_output=True,
            )
            (linked / "ordinary").mkdir()
            summary = workspace / "summary.md"
            output = workspace / "output.txt"
            env.update(
                WHATELSE_BASE=base,
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_WORKSPACE=str(workspace),
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for selection, expected_code in (
                ("linked/ordinary", 2),
                ("linked", 0),
                ("", 0),
            ):
                with self.subTest(selection=selection):
                    summary.write_text("existing summary", encoding="utf-8")
                    output.write_text("existing output", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=linked / "ordinary",
                        env={**env, "WHATELSE_WORKING_DIRECTORY": selection},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, expected_code, result.stderr)
                    if expected_code:
                        self.assertIn("Git worktree root", result.stderr)
                        self.assertEqual(summary.read_text(), "existing summary")
                        self.assertEqual(output.read_text(), "existing output")
                    else:
                        self.assertIn(
                            "4/5 commits (80%)", summary.read_text(encoding="utf-8")
                        )

    def test_explicit_repository_url_links_to_selected_repo_and_rejects_unsafe_values(
        self,
    ) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, env=env, text=True
            ).strip()
            subprocess.run(
                ["git", "commit", "-qm", "Parser edit"], cwd=root, env=env, check=True
            )
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env.update(
                WHATELSE_BASE=base,
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="workflow/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for url, accepted in (
                ("https://git.example.test:8443/other/project/", True),
                ("javascript:alert(1)", False),
                ("https://github.com/owner/repo)\n[link]", False),
                ("https://github.com/owner/repo?token=secret", False),
            ):
                with self.subTest(url=url):
                    summary.write_text("existing summary", encoding="utf-8")
                    output.write_text("existing output", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, "WHATELSE_REPOSITORY_URL": url},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(
                        result.returncode, 0 if accepted else 2, result.stderr
                    )
                    if accepted:
                        content = summary.read_text(encoding="utf-8")
                        self.assertIn(
                            "https://git.example.test:8443/other/project/commit/",
                            content,
                        )
                        self.assertNotIn(
                            "https://github.com/workflow/project/commit/", content
                        )
                    else:
                        self.assertNotIn("Traceback", result.stderr)
                        self.assertEqual(summary.read_text(), "existing summary")
                        self.assertEqual(output.read_text(), "existing output")

    def test_invalid_checkout_preserves_existing_action_files(self) -> None:
        with TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            summary = workspace / "summary.md"
            output = workspace / "output.txt"
            env = demo_environment()
            env.update(
                GITHUB_WORKSPACE=str(workspace),
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for value in (
                str(workspace),
                "../outside",
                "C:/checkout",
                "app\\source",
                "app\nsource",
                "missing",
                "summary.md",
            ):
                with self.subTest(value=value):
                    summary.write_text("existing summary", encoding="utf-8")
                    output.write_text("existing output", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=workspace,
                        env={**env, "WHATELSE_WORKING_DIRECTORY": value},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("working-directory", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertEqual(summary.read_text(), "existing summary")
                    self.assertEqual(output.read_text(), "existing output")
            with (
                patch.dict(
                    os.environ,
                    {"WHATELSE_WORKING_DIRECTORY": ".", "GITHUB_WORKSPACE": ""},
                ),
                self.assertRaisesRegex(ValueError, "GITHUB_WORKSPACE is required"),
                checkout_directory(),
            ):
                self.fail("must reject the missing workspace")

    @unittest.skipIf(os.name == "nt", "Creating symlinks requires a Windows privilege")
    def test_checkout_symlink_cannot_escape_workspace(self) -> None:
        with TemporaryDirectory() as temporary, TemporaryDirectory() as outside:
            workspace = Path(temporary)
            (workspace / "escape").symlink_to(outside, target_is_directory=True)
            with (
                patch.dict(
                    os.environ,
                    {
                        "WHATELSE_WORKING_DIRECTORY": "escape",
                        "GITHUB_WORKSPACE": str(workspace),
                    },
                ),
                self.assertRaisesRegex(ValueError, "inside GITHUB_WORKSPACE"),
                checkout_directory(),
            ):
                self.fail("must reject escaped symlink")

    def test_checkout_context_restores_directory_after_failure(self) -> None:
        before = Path.cwd()
        with (
            demo_repository() as temporary,
            patch.dict(
                os.environ,
                {"WHATELSE_WORKING_DIRECTORY": ".", "GITHUB_WORKSPACE": str(temporary)},
            ),
        ):
            with (
                self.assertRaisesRegex(RuntimeError, "review failed"),
                checkout_directory(),
            ):
                self.assertEqual(Path.cwd(), Path(temporary).resolve())
                raise RuntimeError("review failed")
            self.assertEqual(Path.cwd(), before)

    def test_comparison_output_tracks_rank_changes_but_not_evidence_only_changes(
        self,
    ) -> None:
        first = Suggestion(
            "first.py", "trigger.py", 3, 4, 3, 10, 0.75, 2.5, ("a" * 40,)
        )
        second = replace(first, path="second.py")
        baseline = Review(
            "branch", "b" * 40, 10, False, ["trigger.py"], [first, second]
        )
        same = CandidateReview(
            Path("policies") / "same.json",
            Policy(),
            replace(
                baseline, suggestions=[replace(first, evidence=("c" * 40,)), second]
            ),
            (),
            (),
            (),
        )
        reordered = CandidateReview(
            Path("policies") / "reordered.json",
            Policy(),
            replace(baseline, suggestions=[second, first]),
            (),
            (),
            (RankChange("second.py", 2, 1), RankChange("first.py", 1, 2)),
        )
        with TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            for candidates in ((same,), (same, reordered)):
                with (
                    self.subTest(count=len(candidates)),
                    patch.dict(
                        os.environ,
                        {
                            "GITHUB_STEP_SUMMARY": str(summary),
                            "GITHUB_OUTPUT": str(output),
                        },
                    ),
                ):
                    summary.write_text("", encoding="utf-8")
                    output.write_text("", encoding="utf-8")

                    append_comparison(
                        "Rendered comparison\n",
                        ReviewComparison(Policy(), baseline, candidates),
                    )

                    self.assertEqual(
                        summary.read_text(encoding="utf-8"), "Rendered comparison\n"
                    )
                    records = output.read_text(encoding="ascii").splitlines()
                    self.assertEqual(len(records), 4)
                    self.assertEqual(
                        records[:2],
                        [
                            "suggestion-count=2",
                            'suggested-paths=["first.py","second.py"]',
                        ],
                    )
                    payload = json.loads(records[2].removeprefix("policy-comparison="))
                    expected = [
                        {
                            "comparison_policy": "policies/same.json",
                            "suggested_paths": ["first.py", "second.py"],
                            "added": [],
                            "removed": [],
                            "rank_changes": [],
                        }
                    ]
                    if len(candidates) == 2:
                        expected.append(
                            {
                                "comparison_policy": "policies/reordered.json",
                                "suggested_paths": ["second.py", "first.py"],
                                "added": [],
                                "removed": [],
                                "rank_changes": [
                                    {"path": "second.py", "before": 2, "after": 1},
                                    {"path": "first.py", "before": 1, "after": 2},
                                ],
                            }
                        )
                    self.assertEqual(
                        payload,
                        {"changed": len(candidates) == 2, "candidates": expected},
                    )

    def test_trigger_and_tier_comparisons_preserve_shortlist_changed_flag(
        self,
    ) -> None:
        suggestion = Suggestion(
            "tests/검사.py", "first\nsource.py", 3, 4, 3, 10, 0.75, 2.5, ("a" * 40,)
        )
        baseline = Review(
            "branch",
            "b" * 40,
            10,
            False,
            [suggestion.trigger, "second.py"],
            [suggestion],
        )
        candidate = CandidateReview(
            Path("policy.json"),
            Policy(),
            replace(baseline, suggestions=[replace(suggestion, trigger="second.py")]),
            (),
            (),
            (),
            (TriggerChange(suggestion.path, suggestion.trigger, "second.py"),),
        )
        tier_candidate = replace(
            candidate,
            comparison_policy=Path("broader.json"),
            review=replace(baseline, suggestions=[replace(suggestion, broader=True)]),
            trigger_changes=(),
            tier_changes=(TierChange(suggestion.path, "primary", "broader"),),
        )
        comparison = ReviewComparison(Policy(), baseline, (candidate, tier_candidate))
        for oversized in (False, True):
            with self.subTest(oversized=oversized), TemporaryDirectory() as temporary:
                summary = Path(temporary) / "summary.md"
                output = Path(temporary) / "output.txt"
                with (
                    patch.dict(
                        os.environ,
                        {
                            "GITHUB_STEP_SUMMARY": str(summary),
                            "GITHUB_OUTPUT": str(output),
                        },
                    ),
                    redirect_stderr(StringIO()),
                ):
                    append_comparison(
                        "x" * (1024 * 1024 + 1) if oversized else "Full report\n",
                        comparison,
                    )

                records = output.read_text(encoding="ascii").splitlines()
                self.assertEqual(len(records), 4)
                self.assertEqual(records[0], "suggestion-count=1")
                self.assertEqual(
                    json.loads(records[1].removeprefix("suggested-paths=")),
                    [suggestion.path],
                )
                payload = json.loads(records[2].removeprefix("policy-comparison="))
                self.assertFalse(payload["changed"])
                self.assertEqual(
                    payload["candidates"],
                    [
                        {
                            "comparison_policy": "policy.json",
                            "suggested_paths": [suggestion.path],
                            "added": [],
                            "removed": [],
                            "rank_changes": [],
                            "trigger_changes": [
                                {
                                    "path": suggestion.path,
                                    "before": suggestion.trigger,
                                    "after": "second.py",
                                }
                            ],
                        },
                        {
                            "comparison_policy": "broader.json",
                            "suggested_paths": [suggestion.path],
                            "added": [],
                            "removed": [],
                            "rank_changes": [],
                            "tier_changes": [
                                {
                                    "path": suggestion.path,
                                    "before": "primary",
                                    "after": "broader",
                                }
                            ],
                        },
                    ],
                )
                if oversized:
                    self.assertIn("changed triggers: 1", summary.read_text())
                    self.assertIn("tier changes 1", summary.read_text())
                    self.assertLessEqual(summary.stat().st_size, 1024 * 1024)
                else:
                    self.assertEqual(summary.read_text(), "Full report\n")

    def test_oversized_utf8_summary_keeps_ranked_paths_and_policy_outputs(self) -> None:
        suggestion = Suggestion(
            "tests/검사.py", "parser.py", 3, 4, 3, 10, 0.75, 2.5, ("a" * 40,)
        )
        review = Review(
            "branch",
            "b" * 40,
            10,
            True,
            ["parser.py"],
            [suggestion],
            reviewed_head="c" * 40,
            review_base="d" * 40,
        )
        candidate = CandidateReview(
            Path("policies") / "exclude.json",
            Policy(),
            replace(review, suggestions=[]),
            (),
            (suggestion.path,),
            (),
        )
        comparison = ReviewComparison(Policy(), review, (candidate,))
        markdown = "한" * 400_000
        with TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            with patch.dict(
                os.environ,
                {"GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(output)},
            ):
                append_comparison("Small reference summary\n", comparison)
                expected_outputs = output.read_bytes()
                output.unlink()
                summary.write_bytes(b"Existing summary\n")

                with redirect_stderr(StringIO()) as stderr:
                    append_comparison(markdown, comparison)

            self.assertLessEqual(summary.stat().st_size, 1024 * 1024)
            preview = summary.read_text(encoding="utf-8")
            self.assertTrue(preview.startswith("Existing summary\n"))
            self.assertIn("1 MiB", preview)
            self.assertIn("Shallow clone.", preview)
            self.assertIn(review.history_tip, preview)
            self.assertIn(review.reviewed_head, preview)
            self.assertIn(review.review_base, preview)
            self.assertIn(code(suggestion.path), preview)
            self.assertIn(code(candidate.comparison_policy.as_posix()), preview)
            self.assertIn("0 added, 1 removed, 0 reordered", preview)
            self.assertIn("1 MiB", stderr.getvalue())
            self.assertIn(review.history_tip, stderr.getvalue())
            self.assertIn(review.reviewed_head, stderr.getvalue())
            self.assertIn(review.review_base, stderr.getvalue())
            self.assertEqual(output.read_bytes(), expected_outputs)
            records = dict(
                line.split("=", 1) for line in output.read_text().splitlines()
            )
            self.assertEqual(
                json.loads(records["review-provenance"]),
                {
                    "review_base": review.review_base,
                    "reviewed_head": review.reviewed_head,
                    "history_tip": review.history_tip,
                    "shallow": True,
                },
            )

    def test_notice_only_summary_preserves_history_tip(self) -> None:
        # Given a long suggestion that cannot fit beside the truncation notice.
        suggestion = Suggestion(
            "tests/" + "x" * 400 + ".py",
            "parser.py",
            3,
            4,
            3,
            10,
            0.75,
            2.5,
            ("a" * 40,),
        )
        tip = "b" * 64
        head = "c" * 64
        review = Review(
            "branch", tip, 10, False, ["parser.py"], [suggestion], reviewed_head=head
        )
        with TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            prefix = b"x" * (1024 * 1024 - 512)
            summary.write_bytes(prefix)
            with (
                patch.dict(
                    os.environ,
                    {"GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(output)},
                ),
                redirect_stderr(StringIO()),
            ):
                # When the full report exceeds the remaining byte budget.
                append_review("x" * 1000, review)

            # Then the notice keeps the full history anchor within the budget.
            content = summary.read_bytes()
            self.assertTrue(content.startswith(prefix))
            self.assertLessEqual(len(content), 1024 * 1024)
            notice = content[len(prefix) :].decode("utf-8")
            self.assertIn(tip, notice)
            self.assertIn(head, notice)
            self.assertNotIn(suggestion.path, notice)

            summary.write_bytes(b"x" * (1024 * 1024))
            with (
                patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}),
                redirect_stderr(StringIO()) as stderr,
            ):
                append_review("x" * 1000, review)
            self.assertEqual(summary.stat().st_size, 1024 * 1024)
            self.assertIn(tip, stderr.getvalue())
            self.assertIn(head, stderr.getvalue())

    def test_summary_accepts_exact_byte_limit_and_keeps_existing_content(self) -> None:
        review = Review("branch", "b" * 40, 10, True, [], [])
        header = "기존".encode()
        markdown = "x" * (1024 * 1024 - len(header) - 1)
        expected = header + b"\n" + markdown.encode("utf-8")
        with TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            summary.write_bytes(header)
            with patch.dict(
                os.environ,
                {"GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(output)},
            ):
                append_review(markdown, review)
                self.assertEqual(summary.read_bytes(), expected)
                first_outputs = output.read_bytes()

                with redirect_stderr(StringIO()) as stderr:
                    append_review("Review over the limit", review)

            self.assertEqual(summary.read_bytes(), expected)
            self.assertEqual(output.read_bytes(), first_outputs * 2)
            self.assertIn("1 MiB", stderr.getvalue())
            self.assertIn("Shallow clone.", stderr.getvalue())
            self.assertIn(review.history_tip, stderr.getvalue())

    def test_action_output_budget_counts_utf16_and_preserves_existing_files(
        self,
    ) -> None:
        sample = Suggestion("", "parser.py", 3, 4, 3, 10, 0.75, 2.5, ("a" * 40,))
        paths = [f"tests/{'검' * 70}_{index:04}.py" for index in range(1199)]
        empty_comparison = '{"changed":false,"candidates":[]}'
        tip = "b" * 40
        provenance = (
            f'{{"review_base":null,"reviewed_head":null,"history_tip":"{tip}",'
            '"shallow":false}'
        )
        paths_json = json.dumps(paths, ensure_ascii=True, separators=(",", ":"))
        spare = (
            (512 * 1024)
            - len(str(len(paths)))
            - len(paths_json)
            - len(empty_comparison)
            - len(provenance)
        )
        paths[0] = f"{'a' * 100}/{'b' * (spare - 102)}/{paths[0]}"
        review = Review(
            "branch",
            tip,
            10,
            False,
            ["parser.py"],
            [replace(sample, path=path) for path in paths],
        )

        with TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            with patch.dict(
                os.environ,
                {"GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(output)},
            ):
                append_review("Rendered review\n", review)
                original_summary = summary.read_bytes()
                original_output = output.read_bytes()
                values = [
                    line.split("=", 1)[1]
                    for line in original_output.decode("ascii").splitlines()
                ]
                self.assertEqual(
                    sum(len(value.encode("utf-16-le")) for value in values), 1024 * 1024
                )

                oversized = replace(
                    review,
                    suggestions=[
                        replace(sample, path=paths[0] + "x"),
                        *review.suggestions[1:],
                    ],
                )
                with self.assertRaises(ValueError):
                    append_review("Oversized review\n", oversized)

            self.assertEqual(summary.read_bytes(), original_summary)
            self.assertEqual(output.read_bytes(), original_output)

    def test_action_compares_policies_in_order_and_keeps_baseline_outputs(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, env=env, text=True
            ).strip()
            subprocess.run(
                ["git", "commit", "-qm", "Edit parser"], cwd=root, env=env, check=True
            )
            (root / "policies").mkdir()
            names = ["policies/keep spaced.json", "-remove"]
            (root / names[0]).write_text("{}", encoding="utf-8")
            (root / names[1]).write_text(
                '{"exclude-suggestions":["tests/**"]}', encoding="utf-8"
            )
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env.update(
                WHATELSE_BASE=base,
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            launcher = [sys.executable, "-I", str(SCRIPT.parents[1] / "git-whatelse")]
            baseline = subprocess.run(
                [*launcher, "--json", f"--base={base}"],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(baseline.returncode, 0, baseline.stderr)
            baseline_report = json.loads(baseline.stdout)
            paths = [item["path"] for item in baseline_report["suggestions"]]
            provenance = {
                field: baseline_report[field]
                for field in ("review_base", "reviewed_head", "history_tip", "shallow")
            }
            self.assertEqual(paths, ["tests/test_parser.py"])
            for value in (None, "", "[]", json.dumps(names[:1]), json.dumps(names)):
                with self.subTest(value=value):
                    summary.write_text("", encoding="utf-8")
                    output.write_text("", encoding="utf-8")
                    active_env = {**env}
                    if value is not None:
                        active_env["WHATELSE_COMPARE_POLICIES"] = value
                    args = [
                        *launcher,
                        "--markdown",
                        "--repository-url=https://github.com/example/project",
                        f"--base={base}",
                    ]
                    selected = json.loads(value) if value else []
                    args.extend(f"--compare-policy={name}" for name in selected)

                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env=active_env,
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    direct = subprocess.run(
                        args,
                        cwd=root,
                        env=env,
                        check=False,
                        capture_output=True,
                        encoding="utf-8",
                    )

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(direct.returncode, 0, direct.stderr)
                    content = summary.read_text(encoding="utf-8")
                    self.assertEqual(content, direct.stdout)
                    payload = {
                        "changed": names[1] in selected,
                        "candidates": [
                            {
                                "comparison_policy": name,
                                "suggested_paths": paths if name == names[0] else [],
                                "added": [],
                                "removed": [] if name == names[0] else paths,
                                "rank_changes": [],
                            }
                            for name in selected
                        ],
                    }
                    self.assertEqual(
                        output.read_text(encoding="utf-8"),
                        f"suggestion-count={len(paths)}\nsuggested-paths={json.dumps(paths, separators=(',', ':'))}\n"
                        f"policy-comparison={json.dumps(payload, separators=(',', ':'))}\n"
                        f"review-provenance={json.dumps(provenance, separators=(',', ':'))}\n",
                    )
                    if value == json.dumps(names):
                        titles = [
                            f"#### Policy {code(str(Path(name)))}" for name in names
                        ]
                        self.assertLess(
                            content.index(titles[0]), content.index(titles[1])
                        )
                        self.assertIn(f"Removed {code(paths[0])}", content)

    def test_invalid_comparison_inputs_preserve_both_output_files(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            (root / "valid.json").write_text("{}", encoding="utf-8")
            (root / "bad.json").write_text('{"top":0}', encoding="utf-8")
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            invalid = [
                "[",
                '"valid.json"',
                "null",
                "{}",
                "[1]",
                "[true]",
                "[null]",
                "[" * 10000 + "]" * 10000,
            ]
            invalid.extend(
                json.dumps(["valid.json", name])
                for name in (
                    "",
                    ".",
                    "..",
                    "../valid.json",
                    "sub/../valid.json",
                    "./valid.json",
                    "sub//valid.json",
                    "sub/",
                    "C:valid.json",
                    "C:/valid.json",
                    "sub\\valid.json",
                    "bad\nname",
                    "bad\x00name",
                    "bad\x7fname",
                    str(root / "valid.json"),
                    "missing.json",
                    "bad.json",
                )
            )
            for value in invalid:
                with self.subTest(value=value):
                    summary.write_text("existing summary\n", encoding="utf-8")
                    output.write_text("existing=value\n", encoding="utf-8")

                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, "WHATELSE_COMPARE_POLICIES": value},
                        check=False,
                        capture_output=True,
                        text=True,
                    )

                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertTrue(result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertEqual(
                        summary.read_text(encoding="utf-8"), "existing summary\n"
                    )
                    self.assertEqual(
                        output.read_text(encoding="utf-8"), "existing=value\n"
                    )

    def test_tracked_comparison_symlinks_and_loops_preserve_output_files(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            outside = Path(temporary)
            (outside / "external.json").write_text("{}", encoding="utf-8")
            (root / "valid.json").write_text("{}", encoding="utf-8")
            try:
                (root / "escape.json").symlink_to(outside / "external.json")
                (root / "escape-dir").symlink_to(outside, target_is_directory=True)
                (root / "leaf.json").symlink_to("valid.json")
                (root / "loop.json").symlink_to("loop.json")
            except OSError as error:
                self.skipTest(f"Symlinks unavailable: {error!a}")
            env = demo_environment()
            for args in (
                ("add", "escape.json", "escape-dir", "leaf.json", "loop.json"),
                ("commit", "-qm", "Track policy symlinks"),
            ):
                subprocess.run(["git", *args], cwd=root, env=env, check=True)
            summary = outside / "summary.md"
            output = outside / "output.txt"
            env.update(
                WHATELSE_BASE="HEAD",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for name in (
                "escape.json",
                "escape-dir/external.json",
                "leaf.json",
                "loop.json",
            ):
                with self.subTest(name=name):
                    summary.write_text("existing summary\n", encoding="utf-8")
                    output.write_text("existing=value\n", encoding="utf-8")

                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, "WHATELSE_COMPARE_POLICIES": json.dumps([name])},
                        check=False,
                        capture_output=True,
                        text=True,
                    )

                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertTrue(result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertEqual(
                        summary.read_text(encoding="utf-8"), "existing summary\n"
                    )
                    self.assertEqual(
                        output.read_text(encoding="utf-8"), "existing=value\n"
                    )

    def test_action_outputs_preserve_ranking_and_append_empty_results(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            (root / "tests/secondary.py").write_text(
                "# Another companion\n", encoding="utf-8"
            )
            for args in (
                ("add", "tests/secondary.py"),
                ("commit", "-qm", "Learn another companion"),
            ):
                subprocess.run(["git", *args], cwd=root, env=env, check=True)
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, env=env, text=True
            ).strip()
            with (root / "src/parser.py").open("a", encoding="utf-8") as source:
                source.write("\n# Review another parser change\n")
            subprocess.run(
                ["git", "commit", "-qam", "Edit parser"], cwd=root, env=env, check=True
            )
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env.update(
                WHATELSE_BASE=base,
                WHATELSE_MIN_SUPPORT="1",
                WHATELSE_MIN_CONFIDENCE="0",
                WHATELSE_MIN_LIFT="0.01",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for overrides, paths, newline in (
                ({}, ["tests/test_parser.py", "tests/secondary.py"], "\n"),
                ({"WHATELSE_TOP": "1"}, ["tests/test_parser.py"], "\n"),
                ({"WHATELSE_MIN_SUPPORT": "99"}, [], ""),
            ):
                with self.subTest(overrides=overrides):
                    summary.write_text("Existing summary" + newline, encoding="utf-8")
                    output.write_text("existing=value" + newline, encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, **overrides},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertTrue(
                        summary.read_text(encoding="utf-8").startswith(
                            "Existing summary\n### Git Whatelse\n"
                        )
                    )
                    *records, provenance = output.read_text(
                        encoding="utf-8"
                    ).splitlines(keepends=True)
                    self.assertTrue(provenance.startswith("review-provenance="))
                    self.assertEqual(
                        "".join(records),
                        "existing=value\n"
                        f"suggestion-count={len(paths)}\n"
                        f"suggested-paths={json.dumps(paths, separators=(',', ':'))}\n"
                        'policy-comparison={"changed":false,"candidates":[]}\n',
                    )

    @unittest.skipUnless(
        os.name == "posix", "Control characters in filenames require Unix"
    )
    def test_action_outputs_escape_control_and_unicode_filename_as_one_json_record(
        self,
    ) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            subprocess.run(
                ["git", "restore", "--staged", "--worktree", "src/parser.py"],
                cwd=root,
                env=env,
                check=True,
            )
            name = 'tests/검사\nsuggestion-count=99\r\t"\\\x1b\u2028.py'
            (root / "same.json").write_text("{}", encoding="utf-8")
            try:
                (root / "tests/test_parser.py").rename(root / name)
            except OSError as error:
                self.skipTest(f"Filesystem does not support filename: {error!a}")
            for args in (("add", "-A"), ("commit", "-qm", "Rename companion")):
                subprocess.run(["git", *args], cwd=root, env=env, check=True)
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, env=env, text=True
            ).strip()
            with (root / "src/parser.py").open("a", encoding="utf-8") as source:
                source.write("\n# Another parser change\n")
            subprocess.run(
                ["git", "commit", "-qam", "Edit parser"], cwd=root, env=env, check=True
            )
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env.update(
                WHATELSE_BASE=base,
                WHATELSE_FOLLOW_RENAMES="true",
                WHATELSE_COMPARE_POLICIES='["same.json"]',
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )

            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT)],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            content = output.read_text(encoding="ascii")
            *records, provenance = content.splitlines(keepends=True)
            self.assertTrue(provenance.startswith("review-provenance="))
            payload = {
                "changed": False,
                "candidates": [
                    {
                        "comparison_policy": "same.json",
                        "suggested_paths": [name],
                        "added": [],
                        "removed": [],
                        "rank_changes": [],
                    }
                ],
            }
            self.assertEqual(
                "".join(records),
                f"suggestion-count=1\nsuggested-paths={json.dumps([name], ensure_ascii=True, separators=(',', ':'))}\n"
                f"policy-comparison={json.dumps(payload, ensure_ascii=True, separators=(',', ':'))}\n",
            )
            self.assertEqual(
                json.loads(content.splitlines()[1].split("=", 1)[1]), [name]
            )
            self.assertIn(code(name), summary.read_text(encoding="utf-8"))

    def test_output_open_failure_preserves_existing_summary(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            summary.write_text("existing\n", encoding="utf-8")
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                WHATELSE_SUMMARY_NOTICE="true",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(Path(temporary) / "missing" / "output"),
            )

            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT)],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr)
            self.assertEqual(summary.read_text(encoding="utf-8"), "existing\n")

    @unittest.skipIf(os.name == "nt", "POSIX file-size limits are required")
    def test_summary_flush_failure_preserves_existing_action_outputs(self) -> None:
        import resource
        import signal

        def limit_file_size() -> None:
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))

        with demo_repository() as root, TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            summary.write_bytes(b"." * 4096)
            output.write_bytes(b"existing=value\n")
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                WHATELSE_SUMMARY_NOTICE="true",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )

            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT)],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
                preexec_fn=limit_file_size,
            )

            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr)
            self.assertEqual(output.read_bytes(), b"existing=value\n")
            self.assertEqual(summary.read_bytes(), b"." * 4096)

    @unittest.skipIf(os.name == "nt", "POSIX file-size limits are required")
    def test_output_flush_failure_emits_no_success_notice(self) -> None:
        import resource
        import signal

        def limit_file_size() -> None:
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))

        # Given an output file already at the process write limit.
        with demo_repository() as root, TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            output.write_bytes(b"x" * 4096)
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                WHATELSE_SUMMARY_NOTICE="true",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            # When the Action writes its summary but cannot flush its outputs.
            result = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
                preexec_fn=limit_file_size,
            )
            # Then the failed Action emits no successful completion annotation.
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertTrue(summary.read_bytes())
            self.assertEqual(output.read_bytes(), b"x" * 4096)

    def test_action_inherits_clears_and_overrides_inclusions(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            subprocess.run(
                ["git", "restore", "--staged", "--worktree", "src/parser.py"],
                cwd=root,
                env=env,
                check=True,
            )
            policy = root / ".whatelse.json"
            policy.write_text(
                '{"include-suggestions": ["docs with spaces/**"]}\n',
                encoding="utf-8",
            )
            for args in (
                ("add", ".whatelse.json"),
                ("commit", "-qm", "Include documentation recommendations"),
                ("branch", "inclusion-base"),
            ):
                subprocess.run(["git", *args], cwd=root, env=env, check=True)
            policy.write_text(
                '{"include-suggestions": ["tests/**"]}\n', encoding="utf-8"
            )
            with (root / "src/parser.py").open("a", encoding="utf-8") as source:
                source.write("\n# A new parser edit\n")
            subprocess.run(
                ["git", "commit", "-qam", "Change parser and PR policy"],
                cwd=root,
                env=env,
                check=True,
            )
            summary = Path(temporary) / "summary.md"
            env.update(
                WHATELSE_BASE="inclusion-base",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
            )
            cases = (
                ({}, False, True),
                ({"WHATELSE_INCLUDE_SUGGESTIONS": ""}, False, True),
                ({"WHATELSE_INCLUDE_SUGGESTIONS": "[]"}, True, False),
                ({"WHATELSE_INCLUDE_SUGGESTIONS": '["tests/**"]'}, True, True),
                (
                    {"WHATELSE_INCLUDE_SUGGESTIONS": '["docs/**", "tests/**"]'},
                    True,
                    True,
                ),
                ({"WHATELSE_INCLUDE_SUGGESTIONS": '["--no-config"]'}, False, True),
                (
                    {
                        "WHATELSE_INCLUDE_SUGGESTIONS": '["tests/**"]',
                        "WHATELSE_EXCLUDE_SUGGESTIONS": '["tests/**"]',
                    },
                    False,
                    True,
                ),
            )
            for overrides, recommends, has_patterns in cases:
                with self.subTest(overrides=overrides):
                    summary.write_text("", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, **overrides},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    content = summary.read_text(encoding="utf-8")
                    self.assertEqual(
                        code("tests/test_parser.py") in content, recommends
                    )
                    self.assertEqual("Including suggestions" in content, has_patterns)

    def test_invalid_inclusions_preserve_existing_summary(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for value in (
                '["unterminated',
                '"tests/**"',
                '{"pattern":"tests/**"}',
                "null",
                "[1]",
                "[true]",
                '["tests/**", null]',
                '[""]',
                '["!tests/**"]',
                '["/absolute/**"]',
                '["../outside/**"]',
                "[" * 10000 + "]" * 10000,
            ):
                with self.subTest(value=value):
                    summary.write_text("existing\n", encoding="utf-8")
                    output.write_text("existing=value\n", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, "WHATELSE_INCLUDE_SUGGESTIONS": value},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertTrue(result.stderr)
                    self.assertEqual(summary.read_text(encoding="utf-8"), "existing\n")
                    self.assertEqual(
                        output.read_text(encoding="utf-8"), "existing=value\n"
                    )

    def test_action_focus_scopes_changes_and_preserves_summary_on_error(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, env=env, text=True
            ).strip()
            (root / "unrelated.txt").write_text("Another changed file\n")
            for args in (
                ("add", "unrelated.txt"),
                ("commit", "-qm", "Change parser and unrelated file"),
            ):
                subprocess.run(["git", *args], cwd=root, env=env, check=True)
            summary = Path(temporary) / "summary.md"
            env.update(
                WHATELSE_BASE=base,
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
            )
            unscoped = ""
            for value, scoped, matches in (
                ("", False, True),
                ("[]", False, True),
                ('["src/**"]', True, True),
                ('["unmatched/**", "src/**"]', True, True),
                ('["tests/**"]', True, False),
                ('["--no-config"]', True, False),
            ):
                with self.subTest(focus=value):
                    summary.write_text("", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, "WHATELSE_FOCUS": value},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    content = summary.read_text(encoding="utf-8")
                    self.assertEqual("4/5 commits (80%)" in content, matches)
                    if not scoped:
                        if value == "":
                            unscoped = content
                        self.assertEqual(content, unscoped)
                    elif matches:
                        self.assertIn("2 changed paths", content)
                        self.assertIn("1 matching changed path.", content)
                        self.assertIn(code("tests/test_parser.py"), content)
                    else:
                        self.assertIn(
                            "No changed paths match the focus patterns.", content
                        )

            for value in (
                '["unterminated',
                '"src/**"',
                '{"pattern":"src/**"}',
                "null",
                "[1]",
                "[true]",
                '["src/**", null]',
                '[""]',
                '["!src/**"]',
                '["/absolute/**"]',
                '["../outside/**"]',
                "[" * 10000 + "]" * 10000,
            ):
                with self.subTest(invalid_focus=value):
                    summary.write_text("existing\n", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, "WHATELSE_FOCUS": value},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertTrue(result.stderr)
                    self.assertEqual(summary.read_text(encoding="utf-8"), "existing\n")

    def test_exclusion_count_is_optional_in_summary(self) -> None:
        base = Review("branch", None, 0, False, [], [])
        self.assertNotIn(
            "Excluding", render_review_markdown(base, "https://github.com/owner/repo")
        )
        content = render_review_markdown(
            base,
            "https://github.com/owner/repo",
            exclude_suggestions=("tests/*.py", "docs with spaces/**"),
        )
        self.assertIn("Excluding suggestions matching 2 patterns.", content)

    def test_action_inherits_clears_and_overrides_exclusions(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            for args in (
                ("restore", "--staged", "--worktree", "src/parser.py"),
                ("mv", "tests/test_parser.py", "tests/test parser.py"),
                ("commit", "-qm", "Move companion to a path with spaces"),
            ):
                subprocess.run(["git", *args], cwd=root, env=env, check=True)
            (root / ".whatelse.json").write_text(
                '{"follow-renames": true, "exclude-suggestions": ["tests/**"]}\n',
                encoding="utf-8",
            )
            for args in (
                ("add", ".whatelse.json"),
                ("commit", "-qm", "Exclude test recommendations"),
                ("branch", "exclusion-base"),
            ):
                subprocess.run(["git", *args], cwd=root, env=env, check=True)
            with (root / "src/parser.py").open("a", encoding="utf-8") as source:
                source.write("\n# A new parser edit\n")
            subprocess.run(
                ["git", "commit", "-qam", "Change parser"],
                cwd=root,
                env=env,
                check=True,
            )
            summary = Path(temporary) / "summary.md"
            env.update(
                WHATELSE_BASE="exclusion-base",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
            )
            cases = (
                ({}, False, True),
                ({"WHATELSE_EXCLUDE_SUGGESTIONS": ""}, False, True),
                ({"WHATELSE_EXCLUDE_SUGGESTIONS": "[]"}, True, False),
                (
                    {
                        "WHATELSE_EXCLUDE_SUGGESTIONS": json.dumps(
                            ["docs with spaces/**"]
                        )
                    },
                    True,
                    True,
                ),
                (
                    {
                        "WHATELSE_EXCLUDE_SUGGESTIONS": json.dumps(
                            ["tests/test parser.py"]
                        )
                    },
                    False,
                    True,
                ),
            )
            for overrides, recommends, has_patterns in cases:
                with self.subTest(overrides=overrides):
                    summary.write_text("", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, **overrides},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    content = summary.read_text(encoding="utf-8")
                    self.assertEqual("4/5 commits (80%)" in content, recommends)
                    self.assertEqual("Excluding suggestions" in content, has_patterns)
                    if recommends:
                        self.assertIn(code("tests/test parser.py"), content)

            for value in (
                '["unterminated',
                '"tests/**"',
                '{"pattern":"tests/**"}',
                "[1]",
                "[true]",
                "[" * 10000 + "]" * 10000,
            ):
                with self.subTest(value=value):
                    summary.write_text("existing\n", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, "WHATELSE_EXCLUDE_SUGGESTIONS": value},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertTrue(result.stderr)
                    self.assertEqual(summary.read_text(encoding="utf-8"), "existing\n")

    def test_file_name_cannot_escape_inline_code(self) -> None:
        name = "</code>[click](https://other.invalid)\n<script>&\x1b"
        result = code(name)
        self.assertEqual(html.unescape(result[6:-7]), ascii(name))
        self.assertNotIn("<script>", result)
        self.assertNotIn("[click]", result)
        self.assertNotIn("\n", result)
        self.assertEqual(result.count("</code>"), 1)

    def test_urls_and_hashes_are_validated(self) -> None:
        self.assertEqual(
            repository_url("https://git.example.test/", "owner/repo"),
            "https://git.example.test/owner/repo",
        )
        self.assertEqual(
            repository_url("https://git.example.test\n/", "owner/repo"),
            "https://git.example.test/owner/repo",
        )
        for server, repo in (
            ("javascript:alert(1)", "owner/repo"),
            ("https://github.com/](evil)", "owner/repo"),
            ("https://github.com", "../repo"),
            ("https://github.com", "owner/repo)\n["),
        ):
            with self.subTest(server=server, repo=repo), self.assertRaises(ValueError):
                repository_url(server, repo)
        report = Review(
            "branch",
            None,
            5,
            False,
            ["source"],
            [
                Suggestion(
                    path="tests",
                    trigger="source",
                    together=3,
                    trigger_commits=4,
                    candidate_commits=3,
                    eligible_commits=5,
                    confidence=0.75,
                    lift=1.25,
                    evidence=("bad)\n[link]",),
                )
            ],
        )
        with self.assertRaises(ValueError):
            render_review_markdown(report, "https://github.com/owner/repo")

    def test_action_runs_actual_cli_and_forwards_inputs(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, env=env, text=True
            ).strip()
            subprocess.run(
                ["git", "commit", "-qm", "Add parser alias"],
                cwd=root,
                env=env,
                check=True,
            )
            summary = Path(temporary) / "summary.md"
            env.update(
                WHATELSE_BASE=base,
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
            )
            # Isolated Python must import its libraries from the Action checkout.
            (root / "json.py").write_text("raise RuntimeError('unexpected import')")
            (root / "whatelse").mkdir()
            (root / "whatelse" / "__init__.py").write_text(
                "raise RuntimeError('unexpected package import')"
            )
            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT)],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            content = summary.read_text(encoding="utf-8")
            self.assertIn("4/5 commits (80%)", content)
            self.assertIn(
                "https://github.com/example/project/commit/"
                "8daa4b3ff7bf8cda17a0d4e63dab8d157cab7a01",
                content,
            )
            self.assertIn("tests&#47;test&#95;parser&#46;py", content)
            direct = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-X",
                    "utf8",
                    str(SCRIPT.parents[1] / "git-whatelse"),
                    "--markdown",
                    "--repository-url=https://github.com/example/project",
                    f"--base={base}",
                ],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                encoding="utf-8",
            )
            self.assertEqual(direct.returncode, 0, direct.stderr)
            self.assertEqual(content, direct.stdout)

            for variable, value in (
                ("WHATELSE_MIN_SUPPORT", "5"),
                ("WHATELSE_MIN_CONFIDENCE", "0.9"),
                ("WHATELSE_MIN_LIFT", "3"),
                ("WHATELSE_HISTORY", "1"),
                ("WHATELSE_MAX_FILES", "1"),
            ):
                with self.subTest(variable=variable):
                    summary.write_text("")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, variable: value},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(
                        "No companion files", summary.read_text(encoding="utf-8")
                    )

            summary.write_text("")
            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT)],
                cwd=root,
                env={**env, "WHATELSE_BROADER": "true", "WHATELSE_MIN_SUPPORT": "5"},
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            content = summary.read_text(encoding="utf-8")
            self.assertIn("Broader suggestion.", content)
            note = "Broader suggestions are ranked by pair confidence."
            self.assertNotIn(note, content)

            broader = {"WHATELSE_BROADER": "true", "WHATELSE_MIN_SUPPORT": "5"}
            for ranking, noted in (
                ("pair-confidence", True),
                ("similar-commits", False),
                ("", False),
            ):
                with self.subTest(ranking=ranking):
                    summary.write_text("")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, **broader, "WHATELSE_BROADER_RANKING": ranking},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    content = summary.read_text(encoding="utf-8")
                    self.assertIn("Broader suggestion.", content)
                    self.assertEqual(note in content, noted)

            summary.write_text("existing\n")
            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT)],
                cwd=root,
                env={**env, "WHATELSE_TOP": "0"},
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("must be positive", result.stderr)
            self.assertEqual(summary.read_text(encoding="utf-8"), "existing\n")

    def test_broader_suggestions_have_a_visible_label(self) -> None:
        content = render_review_markdown(
            Review(
                "branch",
                None,
                10,
                False,
                ["source"],
                [
                    Suggestion(
                        path="suite",
                        trigger="source",
                        together=2,
                        trigger_commits=5,
                        candidate_commits=2,
                        eligible_commits=10,
                        confidence=0.4,
                        lift=2.0,
                        evidence=("a" * 40,),
                        broader=True,
                    )
                ],
            ),
            "https://github.com/owner/repo",
        )
        self.assertIn("Broader suggestion.", content)

    def test_empty_and_shallow_results_are_explained(self) -> None:
        content = render_review_markdown(
            Review("branch", None, 0, True, [], []),
            "https://github.com/owner/repo",
        )
        self.assertIn("No changes since the merge base.", content)
        self.assertIn("Shallow clone.", content)

    def test_previous_paths_are_escaped_and_optional(self) -> None:
        old = "</code>[old](https://other.invalid)\n<script>"
        content = render_review_markdown(
            Review("branch", None, 10, False, ["new.py"], [], {"new.py": [old]}),
            "https://github.com/owner/repo",
        )
        self.assertIn(
            f"Earlier paths for {code('new.py')} included {code(old)}.", content
        )
        self.assertNotIn("<script>", content)
        self.assertNotIn("[old]", content)

    def test_follow_renames_input_is_boolean(self) -> None:
        with TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            summary.write_text("existing\n")
            env = demo_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                WHATELSE_FOLLOW_RENAMES="true --top=99",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
            )
            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT)],
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("follow-renames input must be true or false", result.stderr)
            self.assertEqual(summary.read_text(encoding="utf-8"), "existing\n")

    def test_broader_ranking_input_accepts_only_named_rankings(self) -> None:
        for value in ("similar-commits --top=99", "Similar-Commits", "lift"):
            with self.subTest(value=value), TemporaryDirectory() as temporary:
                summary = Path(temporary) / "summary.md"
                summary.write_text("existing\n")
                env = demo_environment()
                env.update(
                    WHATELSE_BASE="HEAD",
                    WHATELSE_BROADER_RANKING=value,
                    GITHUB_SERVER_URL="https://github.com",
                    GITHUB_REPOSITORY="example/project",
                    GITHUB_STEP_SUMMARY=str(summary),
                )
                result = subprocess.run(
                    [sys.executable, "-I", str(SCRIPT)],
                    env=env,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(
                    "broader-ranking input must be pair-confidence or similar-commits",
                    result.stderr,
                )
                self.assertEqual(summary.read_text(encoding="utf-8"), "existing\n")

    def test_policy_source_is_escaped_and_optional(self) -> None:
        source = "base:</code>[policy](https://other.invalid)\n<script>"
        content = render_review_markdown(
            Review("branch", None, 0, False, [], []),
            "https://github.com/owner/repo",
            policy_source=source,
        )
        self.assertIn(f"Settings from {code(source)}.", content)
        self.assertNotIn("<script>", content)
        self.assertNotIn("[policy]", content)

    def test_action_uses_base_policy_and_explicit_overrides(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            subprocess.run(
                ["git", "restore", "--staged", "--worktree", "src/parser.py"],
                cwd=root,
                env=env,
                check=True,
            )
            policy = root / ".whatelse.json"
            policy.write_text(
                '{"min-support": 5, "broader": true, "follow-renames": true}\n',
                encoding="utf-8",
            )
            for args in (
                ("add", ".whatelse.json"),
                ("commit", "-qm", "Share review settings"),
                ("branch", "policy-base"),
                ("mv", "src/parser.py", "src/flags.py"),
                ("commit", "-qm", "Move parser"),
            ):
                subprocess.run(["git", *args], cwd=root, env=env, check=True)
            policy.write_text('{"min-support": 999}\n', encoding="utf-8")
            subprocess.run(
                ["git", "commit", "-qam", "Change PR settings"],
                cwd=root,
                env=env,
                check=True,
            )
            summary = Path(temporary) / "summary.md"
            env.update(
                WHATELSE_BASE="policy-base",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
            )
            cases = (
                ({}, True, True),
                ({"WHATELSE_USE_CONFIG": "true"}, True, True),
                (
                    {
                        "WHATELSE_BROADER": "",
                        "WHATELSE_FOLLOW_RENAMES": "",
                        "WHATELSE_USE_CONFIG": "",
                    },
                    True,
                    True,
                ),
                ({"WHATELSE_BROADER": "false"}, False, True),
                ({"WHATELSE_FOLLOW_RENAMES": "false"}, True, True),
                (
                    {"WHATELSE_USE_CONFIG": "false", "WHATELSE_FOLLOW_RENAMES": "true"},
                    True,
                    False,
                ),
            )
            for overrides, recommends, has_policy in cases:
                with self.subTest(overrides=overrides):
                    summary.write_text("", encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-I", str(SCRIPT)],
                        cwd=root,
                        env={**env, **overrides},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    content = summary.read_text(encoding="utf-8")
                    self.assertEqual("4/5 commits (80%)" in content, recommends)
                    self.assertEqual("Settings from " in content, has_policy)
                    self.assertEqual(
                        "Earlier paths for " in content,
                        overrides.get("WHATELSE_FOLLOW_RENAMES") != "false",
                    )
                    if recommends:
                        self.assertIn(code("tests/test_parser.py"), content)
            summary.write_text("existing\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT)],
                cwd=root,
                env={**env, "WHATELSE_USE_CONFIG": "false --top=5"},
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("use-config input must be true or false", result.stderr)
            self.assertEqual(summary.read_text(encoding="utf-8"), "existing\n")

    def test_action_recovers_evidence_after_a_branch_rename(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, env=env, text=True
            ).strip()
            for args in (
                ("restore", "--staged", "--worktree", "src/parser.py"),
                ("mv", "src/parser.py", "src/flags.py"),
                ("commit", "-qm", "Move parser"),
            ):
                subprocess.run(["git", *args], cwd=root, env=env, check=True)
            summary = Path(temporary) / "summary.md"
            env.update(
                WHATELSE_BASE=base,
                WHATELSE_FOLLOW_RENAMES="true",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
            )
            result = subprocess.run(
                [sys.executable, "-I", str(SCRIPT)],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            content = summary.read_text(encoding="utf-8")
            self.assertIn("4/5 commits (80%)", content)
            self.assertIn(code("src/flags.py"), content)
            self.assertIn(code("src/parser.py"), content)
            self.assertIn(code("tests/test_parser.py"), content)

    def test_action_appends_utf8_markdown_from_a_unicode_path(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            for args in (
                ("restore", "--staged", "--worktree", "src/parser.py"),
                ("mv", "tests/test_parser.py", "tests/검사.py"),
                ("commit", "-qm", "Rename test path"),
            ):
                subprocess.run(["git", *args], cwd=root, env=env, check=True)
            base = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, env=env, text=True
            ).strip()
            with (root / "src/parser.py").open("a", encoding="utf-8") as source:
                source.write("\n# New parser edit\n")
            subprocess.run(
                ["git", "commit", "-qam", "Change parser"],
                cwd=root,
                env=env,
                check=True,
            )
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            summary.write_text("Existing section\n", encoding="utf-8")
            env.update(
                WHATELSE_BASE=base,
                WHATELSE_FOLLOW_RENAMES="true",
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
                PYTHONIOENCODING="ascii",
                LC_ALL="C",
            )
            result = subprocess.run(
                [sys.executable, "-I", "-X", "utf8=0", str(SCRIPT)],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            content = summary.read_text(encoding="utf-8")
            self.assertTrue(content.startswith("Existing section\n### Git Whatelse\n"))
            self.assertIn(code("tests/검사.py"), content)
            self.assertIn("4/5 commits (80%)", content)
            count, paths, comparison, provenance = output.read_text(
                encoding="ascii"
            ).splitlines()
            self.assertTrue(provenance.startswith("review-provenance="))
            self.assertEqual(count, "suggestion-count=1")
            self.assertEqual(
                json.loads(paths.removeprefix("suggested-paths=")), ["tests/검사.py"]
            )
            self.assertEqual(
                json.loads(comparison.removeprefix("policy-comparison=")),
                {"changed": False, "candidates": []},
            )
