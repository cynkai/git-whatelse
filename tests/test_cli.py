import errno
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from whatelse import __version__
from whatelse.cli import main
from whatelse.demo import demo_environment, demo_repository

LAUNCHER = Path(__file__).resolve().parents[1] / "git-whatelse"


def cli(
    root: Path,
    *args: str,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = demo_environment()
    env["GIT_CEILING_DIRECTORIES"] = str(root.parent.resolve())
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-I", str(LAUNCHER), *args],
        cwd=root,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8" if "--markdown" in args else None,
    )


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=root,
        env=demo_environment(),
        text=True,
    ).strip()


class CliTests(unittest.TestCase):
    def test_help_groups_options_outside_a_repository(self) -> None:
        with TemporaryDirectory() as temporary:
            result = cli(Path(temporary), "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        sections = {}
        heading = ""
        for line in result.stdout.splitlines():
            if line and not line.startswith(" ") and line.endswith(":"):
                heading = line[:-1]
                sections[heading] = []
            elif line.startswith("  --"):
                sections[heading].append(line.split()[0])
        expected = {
            "Review scope": "--base",
            "Path filters": "--focus",
            "Ranking": "--min-support",
            "Replay": "--lookback",
            "Comparison": "--compare-policy",
            "Output": "--json",
        }
        for group, option in expected.items():
            with self.subTest(group=group):
                self.assertIn(option, sections.get(group, []))

    def test_closed_output_pipe_returns_one_without_a_traceback(self) -> None:
        commands = (
            ((), ("--help",)),
            ((), ("demo",)),
            ((), ("demo", "--json")),
            (("-u",), ("demo", "--markdown")),
        )
        for python_flags, args in commands:
            with self.subTest(args=args):
                reader, writer = os.pipe()
                os.close(reader)
                try:
                    result = subprocess.run(
                        [sys.executable, "-I", *python_flags, str(LAUNCHER), *args],
                        env=demo_environment(),
                        stdout=writer,
                        stderr=subprocess.PIPE,
                        check=False,
                    )
                finally:
                    os.close(writer)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stderr, b"")

    def test_invalid_argument_io_error_with_file_output_propagates(self) -> None:
        invalid = OSError(errno.EINVAL, "invalid write")
        with TemporaryDirectory() as temporary:
            report = Path(temporary) / "report.txt"
            with (
                report.open("w", encoding="utf-8") as output,
                redirect_stdout(output),
                patch("whatelse.cli._run", side_effect=invalid),
                self.assertRaises(OSError) as error,
            ):
                main()
        self.assertIs(error.exception, invalid)

    def test_utf8_bom_policy_files_work_in_review_config_and_pinned_replay(
        self,
    ) -> None:
        with demo_repository() as root:
            policy = root / ".whatelse.json"
            candidate = root / "candidate.json"
            policy.write_bytes(b'{"top":1}')
            candidate.write_bytes(b'{"min-support":1,"broader":true}')
            commands = (
                ("config", "--json"),
                ("review", "--json"),
                (
                    "replay",
                    "--trials",
                    "4",
                    "--compare-policy",
                    "candidate.json",
                    "--json",
                ),
            )
            ordinary = [cli(root, *args) for args in commands]
            policy.write_bytes(b"\xef\xbb\xbf" + policy.read_bytes())
            candidate.write_bytes(b"\xef\xbb\xbf" + candidate.read_bytes())
            marked = [cli(root, *args) for args in commands]
            git(root, "add", ".whatelse.json")
            git(root, "commit", "-qm", "Save UTF-8 policy with BOM")
            pinned = cli(root, "replay", "--revision", "HEAD", "--json")
        for before, after in zip(ordinary, marked, strict=True):
            self.assertEqual(before.returncode, 0, before.stderr)
            self.assertEqual(after.returncode, 0, after.stderr)
            self.assertEqual(after.stdout, before.stdout)
            self.assertEqual(after.stderr, "")
        self.assertEqual(json.loads(marked[0].stdout)["settings"]["top"], 1)
        self.assertEqual(pinned.returncode, 0, pinned.stderr)
        report = json.loads(pinned.stdout)
        self.assertEqual(report["top"], 1)
        self.assertTrue(report["policy_source"].endswith(":.whatelse.json"))

    def test_demo_from_outside_a_repository(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = cli(
                root, "demo", "--json", extra_env={"GIT_DIR": str(root / "foreign.git")}
            )
            self.assertEqual(list(Path(temporary).iterdir()), [])
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["changed"], ["src/parser.py"])
        self.assertEqual(report["history_limit"], 500)
        self.assertFalse(report["follow_renames"])
        self.assertEqual(report["settings"]["top"], 3)
        self.assertEqual(report["eligible_commits"], 10)
        self.assertEqual(
            [s["path"] for s in report["suggestions"]], ["tests/test_parser.py"]
        )
        suggestion = report["suggestions"][0]
        self.assertEqual(
            (suggestion["together"], suggestion["trigger_commits"]), (4, 5)
        )
        self.assertEqual((suggestion["confidence"], suggestion["lift"]), (0.8, 2.0))

    def test_markdown_shares_review_evidence_with_optional_commit_links(self) -> None:
        with demo_repository() as root:
            (root / ".whatelse.json").write_text(
                '{"exclude-suggestions":["docs/**"]}', encoding="utf-8"
            )
            machine = cli(root, "--json")
            markdown = cli(root, "--markdown")
            url = "https://git.example.test:8443/team/project"
            linked = cli(root, "--markdown", "--repository-url", url + "/")
        for result in (machine, markdown, linked):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
        (suggestion,) = json.loads(machine.stdout)["suggestions"]
        self.assertTrue(markdown.stdout.startswith("### Git Whatelse\n"))
        self.assertIn("1 staged path", markdown.stdout)
        self.assertIn("Settings from ", markdown.stdout)
        self.assertIn("Excluding suggestions matching 1 pattern.", markdown.stdout)
        self.assertIn("4/5 commits (80%)", markdown.stdout)
        for oid in suggestion["evidence"]:
            self.assertIn(f"<code>{oid}</code>", markdown.stdout)
            self.assertIn(f"[{oid[:12]}]({url}/commit/{oid})", linked.stdout)
        self.assertNotIn("](", markdown.stdout)

    def test_empty_staged_review_points_to_unstaged_worktree_changes(self) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "src/parser.py")

            result = cli(root)
            worktree = cli(root, "--worktree", "--json")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--worktree", result.stdout)
            self.assertEqual(worktree.returncode, 0, worktree.stderr)
            report = json.loads(worktree.stdout)
            self.assertEqual(report["changed"], ["src/parser.py"])
            self.assertEqual(
                [item["path"] for item in report["suggestions"]],
                ["tests/test_parser.py"],
            )
            self.assertEqual(git(root, "diff", "--cached", "--name-only"), "")

    def test_markdown_demo_and_empty_review(self) -> None:
        with TemporaryDirectory() as temporary, demo_repository() as root:
            demo = cli(Path(temporary), "demo", "--markdown")
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            worktree = cli(root, "--worktree", "--markdown")
        self.assertEqual(demo.returncode, 0, demo.stderr)
        self.assertTrue(demo.stdout.startswith("### Git Whatelse\n"))
        self.assertIn("4/5 commits (80%)", demo.stdout)
        self.assertEqual(worktree.returncode, 0, worktree.stderr)
        self.assertIn("No changes in the working tree.", worktree.stdout)

    def test_empty_worktree_guidance_reviews_committed_changes(self) -> None:
        with demo_repository() as root:
            target = "release/stable"
            git(root, "branch", target)
            git(root, "commit", "-qm", "Add one untested parser alias")

            for output in ((), ("--markdown",)):
                with self.subTest(output=output):
                    result = cli(root, "--worktree", *output)

                    self.assertEqual(result.returncode, 0, result.stderr)
                    rendered = html.unescape(result.stdout)
                    self.assertIn("--base REF", rendered)
                    command = rendered.partition("--base REF")[1].split()
                    command[1] = target
                    branch = cli(root, *command, "--json")
                    self.assertEqual(branch.returncode, 0, branch.stderr)
                    report = json.loads(branch.stdout)
                    self.assertEqual(report["changed"], ["src/parser.py"])
                    self.assertEqual(
                        [item["path"] for item in report["suggestions"]],
                        ["tests/test_parser.py"],
                    )

    def test_empty_branch_hint_reproduces_the_comparison_base_policy(self) -> None:
        # Given divergent base and head, with stricter policy only on the base.
        with demo_repository() as root:
            history_tip = git(root, "rev-parse", "HEAD")
            git(root, "switch", "--quiet", "-c", "topic")
            git(root, "commit", "-qm", "Add one untested parser alias")
            head = git(root, "rev-parse", "HEAD")
            git(root, "switch", "--quiet", "main")
            (root / ".whatelse.json").write_text(
                '{"min-confidence":0.9}', encoding="utf-8"
            )
            git(root, "add", ".whatelse.json")
            git(root, "commit", "-qm", "Raise confidence on the base")
            base = git(root, "rev-parse", "HEAD")
            for output in ((), ("--markdown",)):
                with self.subTest(output=output):
                    # When the empty review provides a path explanation command.
                    result = cli(root, "--base", "main", "--head", "topic", *output)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    command = re.search(
                        r"git whatelse explain --base [0-9a-f]{40} "
                        r"--head [0-9a-f]{40} -- PATH",
                        html.unescape(result.stdout),
                    )
                    self.assertIsNotNone(command)
                    args = command.group().split()[2:]
                    explanation = cli(
                        root, *args[:-2], "--json", "--", "tests/test_parser.py"
                    )
                    # Then the command uses the reviewed base and its policy.
                    self.assertEqual(explanation.returncode, 0, explanation.stderr)
                    report = json.loads(explanation.stdout)
                    self.assertEqual(report["status"], "below_threshold")
                    self.assertEqual(report["review_base"], base)
                    self.assertEqual(report["reviewed_head"], head)
                    self.assertEqual(report["history_tip"], history_tip)
                    self.assertEqual(report["settings"]["min_confidence"], 0.9)

    def test_branch_uses_merge_base_evidence_and_committed_files(self) -> None:
        with demo_repository() as root:
            base = git(root, "rev-parse", "HEAD")
            git(root, "switch", "--quiet", "-c", "topic")
            git(root, "commit", "-qm", "Add one untested parser alias")
            reviewed_head = git(root, "rev-parse", "HEAD")
            git(root, "switch", "--quiet", "main")
            (root / "README.md").write_text("New documentation\n", encoding="utf-8")
            git(root, "commit", "-qam", "Rewrite documentation")
            review_base = git(root, "rev-parse", "HEAD")
            git(root, "switch", "--quiet", "topic")
            git(root, "rm", "--quiet", "tests/test_parser.py")

            result = cli(root, "--base", "main", "--min-confidence", ".79", "--json")
            explained = cli(
                root,
                "explain",
                "tests/test_parser.py",
                "--base",
                "main",
                "--min-confidence",
                ".79",
                "--json",
            )
            (root / "candidate.json").write_text("{}", encoding="utf-8")
            url = "https://github.com/example/project"
            text = cli(root, "--base", "main")
            explanation_text = cli(
                root, "explain", "tests/test_parser.py", "--base", "main"
            )
            compared = cli(root, "--base", "main", "--compare-policy", "candidate.json")
            compared_json = cli(
                root, "--base", "main", "--compare-policy", "candidate.json", "--json"
            )
            markdown = cli(root, "--base", "main", "--markdown")
            comparison_markdown = cli(
                root,
                "--base",
                "main",
                "--compare-policy",
                "candidate.json",
                "--markdown",
                "--repository-url",
                url,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["scope"], report["history_tip"]), ("branch", base))
        self.assertEqual(
            (report["review_base"], report["reviewed_head"]),
            (review_base, reviewed_head),
        )
        self.assertEqual(report["changed"], ["src/parser.py"])
        self.assertEqual(
            [s["path"] for s in report["suggestions"]], ["tests/test_parser.py"]
        )
        self.assertEqual(report["suggestions"][0]["trigger_commits"], 5)
        self.assertEqual(explained.returncode, 0, explained.stderr)
        explanation = json.loads(explained.stdout)
        self.assertEqual(explanation["status"], "recommended")
        self.assertEqual(explanation["history_tip"], base)
        self.assertEqual(explanation["review_base"], review_base)
        self.assertEqual(explanation["reviewed_head"], reviewed_head)
        self.assertEqual(explanation["suggestion"], report["suggestions"][0])
        for human in (text, explanation_text, compared, markdown, comparison_markdown):
            self.assertEqual(human.returncode, 0, human.stderr)
        for human in (text, explanation_text, compared):
            self.assertEqual(human.stdout.count(f"History tip (merge base) {base}."), 1)
            self.assertIn(f"Comparison base {review_base}.", human.stdout)
            self.assertIn(f"Reviewed head {reviewed_head}.", human.stdout)
        self.assertEqual(compared_json.returncode, 0, compared_json.stderr)
        compared_report = json.loads(compared_json.stdout)
        self.assertEqual(compared_report["review_base"], review_base)
        self.assertEqual(compared_report["reviewed_head"], reviewed_head)
        self.assertIn(f"History tip (merge base) <code>{base}</code>.", markdown.stdout)
        self.assertIn(
            f"History tip (merge base) [{base[:12]}]({url}/commit/{base}).",
            comparison_markdown.stdout,
        )
        self.assertIn(
            f"[{review_base[:12]}]({url}/commit/{review_base})",
            comparison_markdown.stdout,
        )
        self.assertIn(
            f"[{reviewed_head[:12]}]({url}/commit/{reviewed_head})",
            comparison_markdown.stdout,
        )

    def test_shallow_branch_review_points_to_the_history_it_needs(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            git(root, "switch", "-qc", "topic")
            git(root, "commit", "-qm", "Add one parser alias")
            git(root, "switch", "-q", "main")
            (root / "README.md").write_text("New documentation\n", encoding="utf-8")
            git(root, "commit", "-qam", "Update documentation")
            clone = Path(temporary) / "shallow"
            git(
                root,
                "clone",
                "-q",
                "--depth=1",
                "--no-single-branch",
                "--branch=topic",
                root.as_uri(),
                str(clone),
            )
            args = ("--base", "origin/main", "--json")

            result = cli(clone, *args)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertIn("git fetch --unshallow", result.stderr)

            git(clone, "fetch", "-q", "--unshallow")
            repaired = cli(clone, *args)

        self.assertEqual(repaired.returncode, 0, repaired.stderr)
        self.assertEqual(repaired.stderr, "")
        report = json.loads(repaired.stdout)
        self.assertFalse(report["shallow"])
        self.assertEqual(report["changed"], ["src/parser.py"])
        self.assertEqual(
            [suggestion["path"] for suggestion in report["suggestions"]],
            ["tests/test_parser.py"],
        )

    def test_complete_branch_review_does_not_offer_unshallow_for_unrelated_history(
        self,
    ) -> None:
        with demo_repository() as root:
            git(root, "commit", "-qm", "Finish example parser edit")
            git(root, "switch", "-q", "--orphan", "unrelated")
            (root / "unrelated.txt").write_text("Separate history\n", encoding="utf-8")
            git(root, "add", "unrelated.txt")
            git(root, "commit", "-qm", "Start unrelated history")

            result = cli(root, "--base", "main", "--json")

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("no common ancestor", result.stderr)
        self.assertNotIn("--unshallow", result.stderr)

    def test_review_json_modes_record_the_effective_history_settings(self) -> None:
        with demo_repository() as root:
            (root / ".whatelse.json").write_text(
                '{"history":17,"follow-renames":true}', encoding="utf-8"
            )
            (root / "candidate.json").write_text('{"top":2}', encoding="utf-8")
            commands = (
                (),
                ("explain", "tests/test_parser.py"),
                ("--compare-policy", "candidate.json"),
            )

            for command in commands:
                with self.subTest(command=command):
                    result = cli(root, *command, "--history", "23", "--json")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual(report["history_limit"], 23)
                    self.assertTrue(report["follow_renames"])
                    self.assertEqual(report["tool_version"], __version__)

    def test_explain_reports_thresholds_and_matches_review(self) -> None:
        with demo_repository() as root:
            review = cli(root, "--json")
            included = cli(root, "explain", "tests/test_parser.py", "--json")
            rejected = cli(
                root / "src",
                "explain",
                "--min-confidence",
                "0.9",
                "--json",
                "./tests/test_parser.py",
                extra_env={"GIT_CEILING_DIRECTORIES": str(root.parent.resolve())},
            )
        for result in (review, included, rejected):
            self.assertEqual(result.returncode, 0, result.stderr)
        available = json.loads(included.stdout)
        unavailable = json.loads(rejected.stdout)
        self.assertEqual(available["rank"], 1)
        self.assertEqual(available["status"], "recommended")
        self.assertEqual(
            available["suggestion"], json.loads(review.stdout)["suggestions"][0]
        )
        self.assertNotIn("candidate_commits", available)
        self.assertEqual(unavailable["status"], "below_threshold")
        self.assertEqual(unavailable["path"], "tests/test_parser.py")
        self.assertEqual(unavailable["failed_thresholds"], ["min-confidence"])
        self.assertEqual(
            unavailable["suggestion"]["evidence"], available["suggestion"]["evidence"]
        )
        self.assertEqual(unavailable["settings"]["min_confidence"], 0.9)
        self.assertNotIn("qualified_rank", unavailable)

    def test_branch_review_can_pin_another_head_without_changing_the_checkout(
        self,
    ) -> None:
        with demo_repository() as root:
            merge_base = git(root, "rev-parse", "HEAD")
            git(root, "switch", "-qc", "topic")
            git(root, "commit", "-qm", "Edit parser")
            reviewed = git(root, "rev-parse", "HEAD")
            git(root, "tag", "-am", "Review snapshot", "review-snapshot")
            git(root, "switch", "-q", "main")
            (root / ".whatelse.json").write_text('{"top": 1}', encoding="utf-8")
            git(root, "add", ".whatelse.json")
            git(root, "commit", "-qm", "Set target policy")
            base_tip = git(root, "rev-parse", "HEAD")
            git(root, "switch", "-q", "topic")
            expected = cli(root, "--base", "main", "--json")
            git(root, "switch", "-q", "main")
            (root / "README.md").write_text("Pending work\n", encoding="utf-8")
            git(root, "add", "README.md")
            index = root / ".git" / "index"
            starting_index = index.read_bytes()
            (root / "candidate.json").write_text("{}", encoding="utf-8")
            args = ("--base", "main", "--head", "review-snapshot")
            url = "https://github.com/example/project"
            review = cli(
                root / "src",
                *args,
                "--json",
                extra_env={"GIT_CEILING_DIRECTORIES": str(root.parent.resolve())},
            )
            explanation = cli(root, "explain", "tests/test_parser.py", *args, "--json")
            comparison = cli(
                root, *args, "--compare-policy", "candidate.json", "--json"
            )
            markdown = cli(root, *args, "--markdown", "--repository-url", url)
            invalid = cli(root, "--base", "main", "--head", "missing-head", "--json")
            self.assertEqual(index.read_bytes(), starting_index)
            self.assertEqual(git(root, "rev-parse", "HEAD"), base_tip)
            self.assertEqual(
                (root / "README.md").read_text(encoding="utf-8"), "Pending work\n"
            )

        for result in (expected, review, explanation, comparison, markdown):
            self.assertEqual(result.returncode, 0, result.stderr)
        expected_report = json.loads(expected.stdout)
        report = json.loads(review.stdout)
        self.assertEqual(report["reviewed_head"], reviewed)
        self.assertEqual(report["review_base"], base_tip)
        self.assertEqual(report, expected_report)
        self.assertEqual(report["changed"], ["src/parser.py"])
        self.assertEqual(report["history_tip"], merge_base)
        self.assertEqual(report["policy_source"], f"{base_tip}:.whatelse.json")
        self.assertEqual(json.loads(explanation.stdout)["reviewed_head"], reviewed)
        self.assertEqual(json.loads(comparison.stdout)["reviewed_head"], reviewed)
        self.assertIn(
            f"Reviewed head [{reviewed[:12]}]({url}/commit/{reviewed}).",
            markdown.stdout,
        )
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(invalid.stdout, "")
        self.assertIn("missing-head", invalid.stderr)

    def test_explain_distinguishes_close_numeric_thresholds_in_text(self) -> None:
        with demo_repository() as root:
            result = cli(
                root,
                "explain",
                "tests/test_parser.py",
                "--min-confidence",
                "0.8001",
                "--min-lift",
                "2.0001",
                "--all-triggers",
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no changed path meets all enabled thresholds", result.stdout)
        self.assertIn("80.01% confidence, 2.0001x lift", result.stdout)
        self.assertEqual(result.stdout.count("(80%), 2.0x baseline"), 2)

    def test_committed_reports_match_in_a_bare_clone(self) -> None:
        with demo_repository() as root, TemporaryDirectory() as temporary:
            git(root, "switch", "-qc", "topic")
            git(root, "commit", "-qm", "Parser edit")
            target = git(root, "rev-parse", "HEAD")
            git(root, "switch", "-q", "main")
            (root / ".whatelse.json").write_text('{"top":1}', encoding="utf-8")
            git(root, "add", ".whatelse.json")
            git(root, "commit", "-qm", "Commit review policy")
            bare = Path(temporary) / "history.git"
            git(root, "clone", "--quiet", "--bare", str(root), str(bare))
            candidate = Path(temporary) / "candidate.json"
            candidate.write_text("{}", encoding="utf-8")
            comparison = ("--base", "main", "--head", "topic", "--json")
            for flags in (
                comparison,
                (*comparison, "--follow-renames"),
                ("explain", "tests/test_parser.py", *comparison),
                (*comparison, "--compare-policy", str(candidate)),
                ("config", "--base", "main", "--json"),
                (
                    "replay",
                    "--revision",
                    "main",
                    "--trials",
                    "2",
                    "--tracked-only",
                    "--json",
                ),
            ):
                with self.subTest(flags=flags):
                    checked_out = cli(root, *flags)
                    committed_only = cli(bare, *flags)
                    self.assertEqual(checked_out.returncode, 0, checked_out.stderr)
                    self.assertEqual(
                        committed_only.returncode, 0, committed_only.stderr
                    )
                    self.assertEqual(committed_only.stdout, checked_out.stdout)
            reviewed = json.loads(cli(bare, *comparison).stdout)
            self.assertEqual(reviewed["reviewed_head"], target)
            self.assertEqual(
                [item["path"] for item in reviewed["suggestions"]],
                ["tests/test_parser.py"],
            )
            for flags in ((), ("--worktree",), ("replay",)):
                blocked = cli(bare, *flags)
                self.assertEqual(blocked.returncode, 2)
                self.assertEqual(blocked.stdout, "")
            self.assertFalse((bare / "index").exists())

    def test_explain_markdown_shares_verdict_history_and_trigger_evidence(self) -> None:
        with demo_repository() as root:
            candidate = "tests/test_parser.py"
            url = "https://github.com/example/project"
            options = (
                "explain",
                candidate,
                "--min-confidence",
                "0.8001",
                "--min-lift",
                "2.0001",
                "--all-triggers",
                "--focus",
                "src/**",
            )
            machine = cli(root, *options, "--json")
            markdown = cli(root, *options, "--markdown", "--repository-url", url)
            offline = cli(root, "explain", "missing[example]<name>.txt", "--markdown")

        for result in (machine, markdown, offline):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(machine.stdout)
        rendered = markdown.stdout
        self.assertEqual(report["status"], "below_threshold")
        self.assertTrue(rendered.startswith("### Git Whatelse explanation\n\n"))
        self.assertIn("<code>tests/test_parser.py</code>", html.unescape(rendered))
        self.assertIn("80.01% confidence, 2.0001x lift", rendered)
        self.assertIn("#### Evidence by changed path", rendered)
        self.assertIn(
            "Focus patterns <code>src/**</code> matched 1 of 1", html.unescape(rendered)
        )
        for oid in (report["history_tip"], *report["suggestion"]["evidence"]):
            self.assertIn(f"[{oid[:12]}]({url}/commit/{oid})", rendered)
        self.assertIn(
            "<code>missing[example]<name>.txt</code>", html.unescape(offline.stdout)
        )
        self.assertNotIn("<name>", offline.stdout)
        self.assertIn("outside the tracked files", offline.stdout)
        self.assertIn(f"<code>{report['history_tip']}</code>", offline.stdout)

    def test_explain_distinguishes_an_unseen_candidate_from_a_separate_edit(
        self,
    ) -> None:
        with demo_repository() as root:
            for path, count in (("tests/test_parser.py", 0), ("README.md", 1)):
                with self.subTest(path=path):
                    flags = ("explain", path, "--history", "1", "--no-config")
                    result = cli(root, *flags, "--json")
                    text = cli(root, *flags)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(text.returncode, 0, text.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual(report["status"], "no_cochanges")
                    self.assertEqual(report["eligible_commits"], 1)
                    self.assertEqual(report["candidate_commits"], count)
                    self.assertIn(
                        f"Candidate appears in {count}/1 eligible historical commits.",
                        text.stdout,
                    )

    def test_explain_shows_the_rank_of_a_candidate_beyond_the_result_limit(
        self,
    ) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            git(root, "init", "-q", "--template=")
            for revision in ("initial", "first joint edit", "second joint edit"):
                for path in ("source.txt", "first.txt", "second.txt"):
                    (root / path).write_text(revision, encoding="utf-8")
                git(root, "add", "--", ".")
                git(root, "commit", "-qm", revision)
            (root / "source.txt").write_text("staged edit", encoding="utf-8")
            git(root, "add", "--", "source.txt")
            flags = ("--min-support", "2", "--min-lift", "1")
            review = cli(root, *flags, "--top", "2", "--json")
            excluded = cli(
                root, "explain", "second.txt", *flags, "--top", "1", "--json"
            )
            included = cli(
                root, "explain", "second.txt", *flags, "--top", "2", "--json"
            )
            terminal = cli(root, "explain", "second.txt", *flags, "--top", "1")

        for result in (review, excluded, included, terminal):
            self.assertEqual(result.returncode, 0, result.stderr)
        suggestions = json.loads(review.stdout)["suggestions"]
        outside = json.loads(excluded.stdout)
        inside = json.loads(included.stdout)
        self.assertEqual(outside["status"], "outside_top")
        self.assertIsNone(outside["rank"])
        self.assertEqual(outside["qualified_rank"], 2)
        self.assertEqual(outside["suggestion"], suggestions[1])
        self.assertEqual(inside["rank"], 2)
        self.assertNotIn("qualified_rank", inside)
        self.assertIn("ranks 2 among qualified candidates", terminal.stdout)

    def test_explain_excluded_current_name_retains_rename_provenance(self) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            git(root, "mv", "tests/test_parser.py", "tests/test_flags.py")
            git(root, "commit", "-qm", "Move tests")
            with (root / "src/parser.py").open("a", encoding="utf-8") as source:
                source.write("\n# Edit only in the worktree\n")
            (root / ".whatelse.json").write_text(
                '{"exclude-suggestions": ["tests/**"], "follow-renames": true}',
                encoding="utf-8",
            )
            result = cli(root, "explain", "--worktree", "tests/test_flags.py", "--json")

        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "excluded")
        self.assertEqual(report["policy_source"], ".whatelse.json")
        self.assertEqual(report["matched_patterns"], ["tests/**"])
        self.assertEqual(
            report["previous_paths"], {"tests/test_flags.py": ["tests/test_parser.py"]}
        )

    def test_explain_all_triggers_reports_each_pair_under_the_existing_verdict(
        self,
    ) -> None:
        with demo_repository() as root:
            (root / "README.md").write_bytes(b"update the documentation\n")
            git(root, "add", "--", "README.md")
            options = (
                "explain",
                "tests/test_parser.py",
                "--broader",
                "--min-confidence",
                ".9",
            )
            original = cli(root, *options, "--json")
            detailed = cli(root, *options, "--all-triggers", "--json")
            focused = cli(
                root, *options, "--all-triggers", "--json", "--focus", "src/**"
            )
            human = cli(root, *options, "--all-triggers")
            blocked = cli(root, "explain", "README.md", "--all-triggers", "--json")

        for result in (original, detailed, focused, human, blocked):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(detailed.stdout)
        docs, parser = report.pop("trigger_details")
        self.assertEqual(report, json.loads(original.stdout))
        self.assertEqual(report["status"], "recommended")
        self.assertEqual(
            docs,
            {
                "trigger": "README.md",
                "status": "no_cochanges",
                "trigger_commits": 5,
                "suggestion": None,
                "failed_thresholds": [],
            },
        )
        self.assertEqual(parser["trigger"], "src/parser.py")
        self.assertEqual(parser["status"], "broader")
        self.assertEqual(parser["trigger_commits"], 5)
        self.assertEqual(parser["suggestion"], report["suggestion"])
        self.assertEqual(parser["failed_thresholds"], ["min-confidence"])
        self.assertEqual(json.loads(focused.stdout)["trigger_details"], [parser])
        self.assertIn("Evidence by changed path", human.stdout)
        self.assertIn("README.md", human.stdout)
        self.assertIn("min-confidence", human.stdout)
        self.assertEqual(json.loads(blocked.stdout)["status"], "already_changed")
        self.assertEqual(json.loads(blocked.stdout)["trigger_details"], [])

    def test_explain_all_triggers_includes_aliases_for_nonwinning_paths(self) -> None:
        with demo_repository() as root:
            git(root, "mv", "README.md", "notes.md")
            flags = ("explain", "tests/test_parser.py", "--follow-renames", "--json")
            original = cli(root, *flags)
            detailed = cli(root, *flags, "--all-triggers")

        for result in (original, detailed):
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(original.stdout)["previous_paths"], {})
        report = json.loads(detailed.stdout)
        self.assertEqual(report["previous_paths"], {"notes.md": ["README.md"]})
        rows = {row["trigger"]: row for row in report["trigger_details"]}
        self.assertEqual(rows["notes.md"]["status"], "no_cochanges")
        self.assertEqual(rows["notes.md"]["trigger_commits"], 5)
        self.assertEqual(rows["src/parser.py"]["status"], "primary")

    def test_explain_all_triggers_reports_broader_gates_for_a_nonwinning_pair(
        self,
    ) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            git(root, "init", "--template=", "--initial-branch=main")
            for paths in (
                ("README",),
                *(("strong", "companion"),) * 3,
                ("weak", "companion"),
                *(("noise",),) * 4,
            ):
                for path in paths:
                    with (root / path).open("ab") as stream:
                        stream.write(b"edit\n")
                git(root, "add", "--", *paths)
                git(root, "commit", "-qm", "Record edits")
            for path in ("strong", "weak"):
                (root / path).write_bytes(b"staged change\n")
            git(root, "add", "--", "strong", "weak")
            options = ("explain", "companion", "--no-config", "--all-triggers")
            broader = cli(root, *options, "--broader", "--json")
            strict = cli(root, *options, "--json")
            text = cli(root, *options, "--broader")

        for result in (broader, strict, text):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(broader.stdout)
        self.assertEqual(report["status"], "recommended")
        self.assertEqual(report["suggestion"]["trigger"], "strong")
        self.assertNotIn("failed_broader_thresholds", report)
        strong, weak = report["trigger_details"]
        self.assertNotIn("failed_broader_thresholds", strong)
        self.assertEqual(weak["trigger"], "weak")
        self.assertEqual(weak["status"], "below_threshold")
        self.assertEqual(weak["failed_broader_thresholds"], ["min-support"])
        self.assertNotIn(
            "failed_broader_thresholds", json.loads(strict.stdout)["trigger_details"][1]
        )
        weak_text = text.stdout.split("weak [below threshold]", 1)[1]
        self.assertIn("Broader thresholds missed  min-support", weak_text)

    def test_explain_literal_path_and_inactive_scope(self) -> None:
        with demo_repository() as root:
            strange_path = "-note[1]"
            (root / strange_path).write_text("literal", encoding="utf-8")
            untracked = cli(root, "explain", "--json", "--", strange_path)
            changed = cli(root, "explain", "src/parser.py", "--json")
            git(root, "restore", "--staged", "src/parser.py")
            empty = cli(root, "explain", "tests/test_parser.py", "--json")

        for result in (untracked, changed, empty):
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(untracked.stdout)["path"], strange_path)
        self.assertEqual(json.loads(untracked.stdout)["status"], "untracked")
        self.assertEqual(json.loads(changed.stdout)["status"], "already_changed")
        self.assertEqual(json.loads(empty.stdout)["status"], "no_changes")

    def test_explain_text_works_with_legacy_korean_stdout_encoding(self) -> None:
        with demo_repository() as root:
            env = demo_environment()
            env["PYTHONIOENCODING"] = "cp949"
            result = subprocess.run(
                [sys.executable, str(LAUNCHER), "explain", "tests/test_parser.py"],
                cwd=root,
                env=env,
                capture_output=True,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"recommended at position 1", result.stdout)

    def test_replay_counts_silence_in_the_denominator(self) -> None:
        with demo_repository() as root:
            result = cli(root, "replay", "--trials", "4", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        score = json.loads(result.stdout)
        self.assertEqual((score["trials"], score["covered"], score["hits"]), (4, 1, 1))
        self.assertNotIn("details", score)

    def test_single_replay_minimum_checks_the_sample_after_skipping(self) -> None:
        with demo_repository() as root:
            args = ("replay", "--skip-trials", "3", "--details", "--json")
            ordinary = cli(root, *args)
            passed = cli(root, *args, "--min-trials", "1")
            insufficient = cli(root, *args, "--min-trials", "2")

        self.assertEqual(ordinary.returncode, 0, ordinary.stderr)
        expected = json.loads(ordinary.stdout)
        self.assertNotIn("criteria", expected)
        self.assertEqual(expected["trials"], 1)
        for result, minimum, status in ((passed, 1, 0), (insufficient, 2, 1)):
            with self.subTest(minimum=minimum):
                self.assertEqual(result.returncode, status, result.stderr)
                report = json.loads(result.stdout)
                criteria = report.pop("criteria")
                self.assertEqual(report, expected)
                self.assertEqual(criteria["min_trials"], minimum)
                self.assertIsNone(criteria["min_net_hits"])
                self.assertIsNone(criteria["max_lost_hits"])
                self.assertIs(criteria["evaluated"], status == 0)
                self.assertIs(criteria["passed"], status == 0)
                self.assertEqual(criteria["failures"], result.stderr.splitlines())

    def test_single_replay_minimum_keeps_markdown_when_no_trials_match(self) -> None:
        with demo_repository() as root:
            result = cli(
                root,
                "replay",
                "--hidden-path",
                "unmatched/**",
                "--min-trials",
                "1",
                "--markdown",
            )

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("0 of 30 requested trials", result.stdout)
        self.assertIn("#### Acceptance criteria", result.stdout)
        self.assertIn("Minimum trials 1", result.stdout)
        self.assertIn("no trials selected", result.stderr)
        self.assertIn(result.stderr.strip(), html.unescape(result.stdout))

    def test_replay_markdown_shares_pinned_single_and_policy_reports(self) -> None:
        with demo_repository() as root:
            anchor = git(root, "rev-parse", "HEAD")
            (root / "policy [alt].json").write_text('{"top":1}', encoding="utf-8")
            args = (
                "replay",
                "--revision",
                anchor,
                "--lookback",
                "2",
                "--trials",
                "2",
                "--hidden-path",
                "**",
                "--diagnose",
                "--top-curve",
                "1",
                "--markdown",
            )
            single = cli(root, *args)
            detailed = cli(root, *args, "--details")
            json_details = cli(root, *args[:-1], "--json", "--details")
            linked = cli(
                root,
                *args,
                "--repository-url",
                "https://github.com/example/project/",
                "--compare-policy",
                "policy [alt].json",
                "--details",
            )
            pair = cli(root, *args, "--compare", "broader")

        for result in (single, detailed, linked, pair):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("hidden-file outcomes", result.stdout.lower())
            self.assertIn("recovery by recommendation limit", result.stdout.lower())
        self.assertTrue(single.stdout.startswith("### Git Whatelse replay\n"))
        self.assertIn(f"<code>{anchor}</code>", single.stdout)
        self.assertNotIn("<details>", single.stdout)
        self.assertEqual(json_details.returncode, 0, json_details.stderr)
        trial = json.loads(json_details.stdout)["details"][0]["oid"]
        self.assertTrue(detailed.stdout.startswith(single.stdout))
        self.assertIn("<summary>Trial details (2)</summary>", detailed.stdout)
        self.assertIn(f"| <code>{trial}</code> |", detailed.stdout)
        self.assertTrue(
            linked.stdout.startswith("### Git Whatelse replay comparison\n")
        )
        self.assertIn(
            f"[{anchor[:12]}](https://github.com/example/project/commit/{anchor})",
            linked.stdout,
        )
        self.assertIn(
            f"| [{trial[:12]}](https://github.com/example/project/commit/{trial}) |",
            linked.stdout,
        )
        self.assertIn("<summary>Trial details (2)</summary>", linked.stdout)
        self.assertIn("<code>policy &#91;alt&#93;&#46;json</code>", linked.stdout)
        self.assertIn("Gained", pair.stdout)

    def test_replay_detail_outcome_implies_details_and_keeps_full_sample(self) -> None:
        with demo_repository() as root:
            (root / "same-policy.json").write_text("{}", encoding="utf-8")
            args = (
                "replay",
                "--no-config",
                "--compare-policy",
                "same-policy.json",
                "--trials",
                "2",
                "--markdown",
            )
            full = cli(root, *args, "--details")
            filters = (
                ("gained or lost", cli(root, *args, "--detail-outcome", "changed")),
                ("reranked", cli(root, *args, "--detail-outcome", "reranked")),
            )

        self.assertEqual(full.returncode, 0, full.stderr)
        self.assertIn("<summary>Trial details (2)</summary>", full.stdout)
        for label, filtered in filters:
            with self.subTest(label=label):
                self.assertEqual(filtered.returncode, 0, filtered.stderr)
                summary, _, details = filtered.stdout.partition("<details>")
                self.assertEqual(summary, full.stdout.split("<details>", 1)[0])
                self.assertIn(
                    f"<summary>Trial details (0 of 2, {label})</summary>", details
                )
                self.assertIn("No trials match this outcome filter.", details)
                self.assertNotIn("| Commit |", details)

    def test_review_compares_independent_policies_on_the_same_focused_diff(
        self,
    ) -> None:
        with demo_repository() as root:
            git(root, "commit", "-qm", "Record the staged parser edit")
            for path in ("src/parser.py", "README.md"):
                with (root / path).open("a", encoding="utf-8") as file:
                    file.write("\n# Document the parser settings\n")
            git(root, "commit", "-qam", "Update parser and documentation together")
            with (root / "src/parser.py").open("a", encoding="utf-8") as source:
                source.write("\n# Edit for this review\n")
            git(root, "add", "src/parser.py")
            (root / "no-tests.json").write_text(
                '{"exclude-suggestions":["tests/**"]}', encoding="utf-8"
            )
            (root / "tests-only.json").write_text(
                '{"include-suggestions":["tests/**"]}', encoding="utf-8"
            )
            args = (
                "--no-config",
                "--min-support",
                "1",
                "--min-confidence",
                "0",
                "--min-lift",
                "0.01",
                "--focus",
                "src/**",
            )
            policies = (
                "--compare-policy",
                "no-tests.json",
                "--compare-policy",
                "tests-only.json",
            )
            baseline = cli(root, *args, "--json")
            after = cli(root, *args, "--exclude-suggestion", "tests/**", "--json")
            kept = cli(root, *args, "--include-suggestion", "tests/**", "--json")
            compared = cli(root, *args, *policies, "--json")
            human = cli(root, *args, *policies)
            markdown = cli(
                root,
                *args,
                *policies,
                "--markdown",
                "--repository-url",
                "https://github.com/acme/project",
            )
            invalid = cli(root, *args, *policies, "--compare-policy", "missing.json")

        for result in (baseline, after, kept, compared, human, markdown):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(compared.stdout)
        original = json.loads(baseline.stdout)
        self.assertEqual(report["scope"], "staged")
        for key in (
            "changed",
            "focus_paths",
            "focus_patterns",
            "history_tip",
            "eligible_commits",
        ):
            self.assertEqual(report[key], original[key])
        self.assertEqual(report["baseline"]["suggestions"], original["suggestions"])
        without_tests, tests_only = report["candidates"]
        self.assertEqual(without_tests["comparison_policy"], "no-tests.json")
        self.assertEqual(
            without_tests["suggestions"], json.loads(after.stdout)["suggestions"]
        )
        self.assertEqual(without_tests["added"], [])
        self.assertEqual(without_tests["removed"], ["tests/test_parser.py"])
        self.assertEqual(
            without_tests["rank_changes"],
            [{"path": "README.md", "before": 2, "after": 1}],
        )
        self.assertEqual(tests_only["comparison_policy"], "tests-only.json")
        self.assertEqual(
            tests_only["suggestions"], json.loads(kept.stdout)["suggestions"]
        )
        self.assertEqual(tests_only["removed"], ["README.md"])
        self.assertEqual(tests_only["rank_changes"], [])
        self.assertIn("no-tests.json", human.stdout)
        self.assertIn("README.md", human.stdout)
        self.assertIn("https://github.com/acme/project/commit/", markdown.stdout)
        self.assertEqual(invalid.returncode, 2)
        self.assertIn("missing.json", invalid.stderr)
        self.assertEqual(invalid.stdout, "")

    def test_replay_top_curve_matches_separate_limits_on_the_same_trials(self) -> None:
        with demo_repository() as root:
            args = ("replay", "--no-config", "--lookback", "3", "--broader")
            curve_args = ("--top-curve", "5", "--top-curve", "1", "--top-curve", "5")
            detail_args = ("--diagnose", "--details", "--json")
            original = cli(root, *args, "--top", "2", *detail_args)
            sweep = cli(root, *args, "--top", "2", *curve_args, *detail_args)
            levels = [
                cli(root, *args, "--top", str(top), *detail_args) for top in (1, 5)
            ]
            human = cli(root, *args, *curve_args)

        for result in (original, sweep, *levels, human):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(sweep.stdout)
        curve = report.pop("top_curve")
        self.assertEqual(report, json.loads(original.stdout))
        self.assertEqual([point["top"] for point in curve], [1, 5])
        for point, run in zip(curve, levels, strict=True):
            separate = json.loads(run.stdout)
            for key in (
                "top",
                "hits",
                "covered",
                "frequency_hits",
                "frequency_covered",
            ):
                self.assertEqual(point[key], separate[key])
            for metric, detail_key in (
                ("suggestions", "suggestions"),
                ("frequency_suggestions", "frequency"),
            ):
                self.assertEqual(
                    point[metric],
                    sum(len(row[detail_key]) for row in separate["details"]),
                )
        self.assertIn("Recovery by recommendation limit", human.stdout)
        self.assertIn("Frequency shown", human.stdout)

    def test_replay_diagnostics_count_outcomes_without_changing_predictions(
        self,
    ) -> None:
        with demo_repository() as root:
            args = ("replay", "--lookback", "3")
            normal = cli(root, *args, "--json", "--details")
            diagnosed = cli(root, *args, "--diagnose", "--json", "--details")
            human = cli(root, *args, "--diagnose", "--hidden-path", "unmatched/**")

        for result in (normal, diagnosed, human):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(diagnosed.stdout)
        counts = report.pop("diagnostics")
        statuses: Counter[str] = Counter()
        for row in report["details"]:
            status = row.pop("hidden_status")
            statuses[status] += 1
            if status == "below_threshold":
                evidence = row.pop("hidden_evidence")
                pair = evidence["suggestion"]
                self.assertIsNone(evidence["rank"])
                self.assertIn("min-support", evidence["failed_primary_thresholds"])
                self.assertEqual(pair["path"], row["hidden"])
                self.assertIn(pair["trigger"], row["visible"])
                self.assertGreater(pair["together"], 0)
                self.assertNotIn(row["oid"], pair["evidence"])
            elif status == "recommended":
                evidence = row.pop("hidden_evidence")
                self.assertEqual(
                    evidence["rank"], 1 + row["suggestions"].index(row["hidden"])
                )
            else:
                self.assertNotIn("hidden_evidence", row)
        self.assertEqual(counts["recommended"], report["hits"])
        self.assertGreater(counts["below_threshold"], 0)
        self.assertEqual(Counter(counts), statuses)
        self.assertEqual(sum(counts.values()), report["trials"])
        self.assertEqual(report, json.loads(normal.stdout))
        self.assertIn("Hidden-file outcomes\nNo trials.", human.stdout)

    def test_replay_focus_filters_visible_paths_before_the_trial_offset(self) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            for index, directory in enumerate(
                ("api", "web", "api", "web", "api", "web")
            ):
                for name in (f"{directory}/first", f"{directory}/second", "shared"):
                    path = root / name
                    path.parent.mkdir(exist_ok=True)
                    path.write_text(f"{index}\n", encoding="utf-8")
                    git(root, "add", name)
                git(root, "commit", "-qm", f"Change {directory} paths")
            anchor = git(root, "rev-parse", "HEAD")
            args = ("replay", "--revision", anchor, "--lookback", "2", "--broader")
            detail_args = ("--json", "--details")
            focus_args = ("--focus", "api/**", "--focus", "src/**", "--focus", "api/**")
            whole = cli(root, *args, *detail_args)
            focused = cli(
                root,
                *args,
                *detail_args,
                *focus_args,
                "--skip-trials",
                "1",
                "--trials",
                "2",
            )
            compare = cli(
                root,
                *args,
                *detail_args,
                *focus_args,
                "--skip-trials",
                "1",
                "--trials",
                "2",
                "--compare",
                "broader",
            )
            empty = cli(root, "replay", "--focus", "unmatched/**", *detail_args)
            human = cli(root, "replay", "--focus", "unmatched/**")

        for result in (whole, focused, compare, empty, human):
            self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(whole.stdout)["details"]
        expected = [
            row
            for row in rows
            if any(path.startswith(("api/", "src/")) for path in row["visible"])
        ][1:3]
        self.assertEqual(len(expected), 2)
        self.assertNotEqual(expected, rows[1:3])
        report = json.loads(focused.stdout)
        self.assertEqual(report["focus_patterns"], ["api/**", "src/**"])
        self.assertEqual(report["details"], expected)
        paired = json.loads(compare.stdout)
        self.assertEqual(paired["focus_patterns"], report["focus_patterns"])
        self.assertEqual(paired["trials"], 2)
        for candidate, reference in zip(paired["details"], expected, strict=True):
            for key in ("oid", "hidden", "visible", "training_commits"):
                self.assertEqual(candidate[key], reference[key])
            self.assertEqual(candidate["variant_suggestions"], reference["suggestions"])
        empty_report = json.loads(empty.stdout)
        self.assertEqual(empty_report["trials"], 0)
        self.assertEqual(empty_report["details"], [])
        self.assertEqual(empty_report["requested_trials"], 30)
        self.assertIn("'unmatched/**'", human.stdout)
        self.assertIn("Ran 0 of 30 requested trials", human.stdout)

    def test_replay_focused_triggers_match_rename_aware_review(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            old, focused = "legacy/parser.py", "src/parser.py"
            outside, hidden = "docs/guide.md", "tests/hidden.py"
            companion = "tests/companion.py"
            visible = (outside, focused)

            def stage(*paths: str) -> None:
                for name in paths:
                    path = root / name
                    path.parent.mkdir(exist_ok=True)
                    with path.open("a", encoding="utf-8") as stream:
                        stream.write(f"change {name}\n")
                git(root, "add", "-A")

            def commit(*paths: str) -> None:
                stage(*paths)
                git(root, "commit", "-qm", "Record edits")

            git(root, "init", "-q", "-b", "main", "--template=")
            commit(old, outside, hidden, companion)
            for _ in range(3):
                commit(outside, hidden)
                commit(old, companion)
                commit(old, outside)
            commit(old, hidden)
            (root / "src").mkdir()
            git(root, "mv", old, focused)
            commit()
            commit(*visible, hidden)
            paths = sorted((*visible, hidden))
            for attempt in range(32):
                oid = git(root, "rev-parse", "HEAD")
                digest = hashlib.sha256(oid.encode("ascii")).digest()
                if paths[int.from_bytes(digest, "big") % len(paths)] == hidden:
                    break
                git(root, "commit", "--amend", "-qm", f"Held-out edit {attempt}")
            else:
                self.fail("Could not build a held-out commit selecting the test file.")

            settings = ("--focus", "src/**", "--min-confidence", "0.4", "--json")
            args = ("replay", "--trials", "1", "--details", "--diagnose", *settings)
            sampled = cli(root, *args, "--follow-renames")
            scoped = cli(root, *args, "--follow-renames", "--focus-triggers")
            paired = cli(root, *args, "--compare", "follow-renames", "--focus-triggers")
            axis_args = (*args, "--follow-renames", "--compare", "focus-triggers")
            focus_pair = cli(root, *axis_args)
            focus_gate = cli(root, *axis_args, "--max-lost-hits", "0")
            git(root, "switch", "--detach", "--quiet", "HEAD^1")
            stage(*visible)
            review = cli(root, "review", "--follow-renames", *settings)

        for result in (sampled, scoped, paired, focus_pair, review):
            self.assertEqual(result.returncode, 0, result.stderr)
        before = json.loads(sampled.stdout)
        after = json.loads(scoped.stdout)
        comparison = json.loads(paired.stdout)
        scope_comparison = json.loads(focus_pair.stdout)
        self.assertNotIn("focus_triggers", before)
        self.assertTrue(after["focus_triggers"])
        self.assertTrue(comparison["focus_triggers"])
        self.assertNotIn("focus_triggers", comparison["baseline_profile"])
        self.assertNotIn("focus_triggers", scope_comparison)
        self.assertEqual(scope_comparison["compare"], "focus-triggers")
        self.assertFalse(scope_comparison["baseline_profile"]["focus_triggers"])
        self.assertTrue(scope_comparison["variant_profile"]["focus_triggers"])
        ordinary, focused_trial, pair, scope_trial = (
            report["details"][0]
            for report in (before, after, comparison, scope_comparison)
        )
        for key in ("oid", "hidden", "visible", "training_commits"):
            self.assertEqual(ordinary[key], focused_trial[key])
            self.assertEqual(focused_trial[key], pair[key])
            self.assertEqual(focused_trial[key], scope_trial[key])
        self.assertEqual(ordinary["suggestions"], [hidden, companion])
        self.assertEqual(focused_trial["suggestions"], [companion])
        self.assertEqual(focused_trial["frequency"], ordinary["frequency"])
        self.assertEqual(focused_trial["hidden_status"], "below_threshold")
        self.assertEqual(
            focused_trial["hidden_evidence"]["suggestion"]["trigger"], focused
        )
        self.assertEqual(pair["baseline_hidden_status"], "no_cochanges")
        self.assertEqual(pair["baseline_suggestions"], [])
        self.assertEqual(pair["variant_suggestions"], [companion])
        self.assertEqual(
            pair["variant_hidden_evidence"], focused_trial["hidden_evidence"]
        )
        self.assertEqual(
            [item["path"] for item in json.loads(review.stdout)["suggestions"]],
            focused_trial["suggestions"],
        )
        self.assertEqual(scope_trial["baseline_suggestions"], ordinary["suggestions"])
        self.assertEqual(
            scope_trial["variant_suggestions"], focused_trial["suggestions"]
        )
        self.assertEqual(scope_trial["baseline_frequency"], ordinary["frequency"])
        self.assertEqual(scope_trial["variant_frequency"], ordinary["frequency"])
        self.assertEqual(scope_trial["outcome"], "lost")
        self.assertEqual(scope_comparison["lost"], 1)
        self.assertEqual(
            scope_trial["variant_hidden_evidence"], focused_trial["hidden_evidence"]
        )
        self.assertEqual(focus_gate.returncode, 1, focus_gate.stderr)
        self.assert_replay_metrics_equal(focus_gate, focus_pair)

    def test_replay_compare_focus_triggers_requires_only_the_focus_patterns(
        self,
    ) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            args = ("replay", "--compare", "focus-triggers", "--json")
            missing = cli(root, *args)
            conflicting = cli(root, *args, "--focus", "src/**", "--focus-triggers")

        for result in (missing, conflicting):
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("--compare focus-triggers", result.stderr)
        self.assertIn("requires --focus", missing.stderr)
        self.assertIn("omit --focus-triggers", conflicting.stderr)

    def test_replay_hidden_path_selects_holdouts_and_reports_the_sample(self) -> None:
        with demo_repository() as root:
            data = ("--json", "--details", "--lookback", "1")
            whole = cli(root, "replay", *data)
            patterns = ("--hidden-path", "tests/**", "--hidden-path", "tests/**")
            filtered = cli(root, "replay", *data, *patterns)
            human = cli(root, "replay", *patterns)
            empty = cli(
                root, "replay", "--hidden-path", "unmatched/**", "--json", "--details"
            )

        for result in (whole, filtered, human, empty):
            self.assertEqual(result.returncode, 0, result.stderr)
        unfiltered = json.loads(whole.stdout)
        self.assertNotIn("hidden_path_patterns", unfiltered)
        expected = [
            row for row in unfiltered["details"] if row["hidden"].startswith("tests/")
        ]
        self.assertTrue(expected)
        self.assertLess(len(expected), len(unfiltered["details"]))
        report = json.loads(filtered.stdout)
        self.assertEqual(report["hidden_path_patterns"], ["tests/**"])
        self.assertEqual(report["details"], expected)
        self.assertIn("matching hidden paths against 'tests/**'", human.stdout)
        no_matches = json.loads(empty.stdout)
        self.assertEqual(no_matches["trials"], 0)
        self.assertEqual(no_matches["requested_trials"], 30)
        self.assertIsNone(no_matches["lookback"])
        self.assertEqual(no_matches["details"], [])

    def test_replay_compare_broader_pairs_trials_even_when_policy_enables_broader(
        self,
    ) -> None:
        with demo_repository() as root:
            (root / ".whatelse.json").write_text(
                '{"broader": true, "min-support": 5}', encoding="utf-8"
            )
            args = ("replay", "--trials", "4", "--json")
            paired = cli(root, *args, "--compare", "broader", "--details")
            summary = cli(root, *args, "--compare", "broader")
            plain = cli(root, *args, "--no-broader", "--details")
            broader = cli(root, *args, "--broader", "--details")

        for result in (paired, summary, plain, broader):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(paired.stdout)
        baseline = json.loads(plain.stdout)
        variant = json.loads(broader.stdout)
        self.assertEqual(report["compare"], "broader")
        self.assertFalse(report["baseline_profile"]["broader"])
        self.assertTrue(report["variant_profile"]["broader"])
        self.assertEqual(report["policy_source"], ".whatelse.json")
        self.assertEqual(report["trials"], 4)
        self.assertEqual(report["baseline"]["hits"], baseline["hits"])
        self.assertEqual(report["variant"]["hits"], variant["hits"])
        self.assertEqual(report["gained"], variant["hits"] - baseline["hits"])
        self.assertGreater(report["gained"], 0)
        self.assertEqual(report["lost"], 0)
        for pair, before, after in zip(
            report["details"], baseline["details"], variant["details"], strict=True
        ):
            self.assertEqual(pair["oid"], before["oid"])
            self.assertEqual(pair["hidden"], after["hidden"])
            self.assertEqual(pair["baseline_suggestions"], before["suggestions"])
            self.assertEqual(pair["variant_suggestions"], after["suggestions"])
        del report["details"]
        self.assertEqual(json.loads(summary.stdout), report)

    def assert_replay_metrics_equal(
        self,
        guarded: subprocess.CompletedProcess[str],
        ordinary: subprocess.CompletedProcess[str],
    ) -> None:
        if guarded.stdout.startswith("{"):
            payload = json.loads(guarded.stdout)
            criteria = payload.pop("criteria")
            self.assertEqual(criteria["passed"], guarded.returncode == 0)
            self.assertEqual(criteria["failures"], guarded.stderr.splitlines())
            self.assertEqual(
                criteria["evaluated"], "could not be evaluated" not in guarded.stderr
            )
            self.assertEqual(payload, json.loads(ordinary.stdout))
        elif guarded.stdout.startswith("###"):
            report, criteria = guarded.stdout.split("\n#### Acceptance criteria\n", 1)
            self.assertEqual(report.rstrip(), ordinary.stdout.rstrip())
            expected = "Passed" if guarded.returncode == 0 else "Failed"
            if "could not be evaluated" in guarded.stderr:
                expected = "Not evaluated (insufficient sample)"
            self.assertIn(expected, criteria)
        else:
            self.assertEqual(guarded.stdout, ordinary.stdout)

    def test_replay_criteria_preserve_builtin_reports_in_each_format(self) -> None:
        with demo_repository() as root:
            args = ("replay", "--trials", "4", "--compare", "broader")
            for output in ((), ("--json",), ("--markdown",)):
                with self.subTest(output=output):
                    ordinary = cli(root, *args, *output)
                    passing = cli(
                        root,
                        *args,
                        *output,
                        "--min-net-hits",
                        "0",
                        "--max-lost-hits",
                        "4",
                    )
                    failing = cli(root, *args, *output, "--min-net-hits", "99")
                    self.assertEqual(ordinary.returncode, 0, ordinary.stderr)
                    self.assertEqual(passing.returncode, 0, passing.stderr)
                    self.assertEqual(passing.stderr, "")
                    self.assertEqual(failing.returncode, 1, failing.stderr)
                    self.assert_replay_metrics_equal(passing, ordinary)
                    self.assert_replay_metrics_equal(failing, ordinary)
                    self.assertIn(
                        "git whatelse: replay criteria failed for", failing.stderr
                    )
                    self.assertIn("below minimum 99", failing.stderr)
                    self.assertEqual(len(failing.stderr.splitlines()), 1)
                    if output == ("--json",):
                        self.assertEqual(json.loads(failing.stdout)["trials"], 4)
                    elif output == ("--markdown",):
                        self.assertTrue(
                            failing.stdout.startswith(
                                "### Git Whatelse replay comparison\n"
                            )
                        )

    def test_replay_criteria_check_each_candidate_and_inclusive_signed_limits(
        self,
    ) -> None:
        with demo_repository() as root:
            candidates = {
                "same.json": "{}",
                "empty.json": '{"min-support":999}',
                "gain.json": '{"min-support":1,"broader":true}',
            }
            flags: list[str] = []
            for name, contents in candidates.items():
                (root / name).write_text(contents, encoding="utf-8")
                flags.extend(("--compare-policy", name))
            args = ("replay", "--trials", "4", "--json", *flags)
            ordinary = cli(root, *args)
            passing = cli(root, *args, "--min-net-hits", "-1", "--max-lost-hits", "1")
            combined = cli(root, *args, "--min-net-hits", "0", "--max-lost-hits", "0")
            lost_only = cli(root, *args, "--max-lost-hits", "0")
            net_only = cli(root, *args, "--min-net-hits", "1")
            single = cli(
                root,
                "replay",
                "--trials",
                "4",
                "--json",
                "--compare-policy",
                "gain.json",
                "--min-net-hits",
                "2",
                "--max-lost-hits",
                "0",
            )
        self.assertEqual(ordinary.returncode, 0, ordinary.stderr)
        report = json.loads(ordinary.stdout)
        self.assertEqual(
            [
                (row["comparison_policy"], row["gained"], row["lost"])
                for row in report["candidates"]
            ],
            [("same.json", 0, 0), ("empty.json", 0, 1), ("gain.json", 2, 0)],
        )
        for result in (passing, single):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
        for result in (passing, combined, lost_only, net_only):
            self.assert_replay_metrics_equal(result, ordinary)
        for result in (combined, lost_only, net_only):
            self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(
            combined.stderr,
            "git whatelse: replay criteria failed for 'empty.json' (net hits -1 below minimum 0, lost hits 1 above maximum 0).\n",
        )
        self.assertEqual(
            lost_only.stderr,
            "git whatelse: replay criteria failed for 'empty.json' (lost hits 1 above maximum 0).\n",
        )
        self.assertEqual(
            net_only.stderr,
            "git whatelse: replay criteria failed for 'same.json' (net hits 0 below minimum 1).\ngit whatelse: replay criteria failed for 'empty.json' (net hits -1 below minimum 1).\n",
        )

    def test_replay_criteria_fail_empty_samples_without_changing_reports(self) -> None:
        with demo_repository() as root:
            args = ("replay", "--compare", "broader", "--hidden-path", "unmatched/**")
            for output in ((), ("--json",), ("--markdown",)):
                with self.subTest(output=output):
                    ordinary = cli(root, *args, *output)
                    guarded = cli(
                        root,
                        *args,
                        *output,
                        "--min-net-hits",
                        "-1",
                        "--max-lost-hits",
                        "0",
                    )
                    self.assertEqual(ordinary.returncode, 0, ordinary.stderr)
                    self.assertEqual(guarded.returncode, 1, guarded.stderr)
                    self.assert_replay_metrics_equal(guarded, ordinary)
                    self.assertIn("no trials selected", guarded.stderr)
                    if output == ("--json",):
                        self.assertEqual(json.loads(guarded.stdout)["trials"], 0)

    def test_replay_criteria_reject_a_partial_sample_below_the_floor(self) -> None:
        with demo_repository() as root:
            args = (
                "replay",
                "--compare",
                "broader",
                "--trials",
                "30",
                "--skip-trials",
                "3",
                "--json",
            )
            ordinary = cli(root, *args)
            passing = cli(root, *args, "--min-trials", "1")
            insufficient = cli(root, *args, "--min-trials", "2", "--min-net-hits", "99")

        self.assertEqual(ordinary.returncode, 0, ordinary.stderr)
        self.assertEqual(json.loads(ordinary.stdout)["trials"], 1)
        self.assertEqual(passing.returncode, 0, passing.stderr)
        self.assert_replay_metrics_equal(passing, ordinary)
        self.assertEqual(insufficient.returncode, 1, insufficient.stderr)
        self.assert_replay_metrics_equal(insufficient, ordinary)
        self.assertIn("selected 1 trial, below minimum 2", insufficient.stderr)
        self.assertNotIn("below minimum 99", insufficient.stderr)

    def test_replay_compare_policy_overlays_pinned_config_and_flags(self) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            policy = root / ".whatelse.json"
            policy.write_text(
                '{"top": 2, "history": 15, "min-support": 5, "broader": true,'
                ' "exclude-suggestions": ["tests/**"]}',
                encoding="utf-8",
            )
            git(root, "add", ".whatelse.json")
            git(root, "commit", "-qm", "Freeze replay policy")
            anchor = git(root, "rev-parse", "HEAD")
            policy.write_text("malformed current settings", encoding="utf-8")
            candidate = root / "src" / "candidate policy.json"
            candidate.write_text(
                '{"top": 1, "broader": false, "exclude-suggestions": [], "min-support": 1}',
                encoding="utf-8",
            )
            args = (
                "replay",
                "--revision",
                anchor,
                "--lookback",
                "3",
                "--trials",
                "4",
                "--skip-trials",
                "1",
                "--min-lift",
                "1.1",
                "--tracked-only",
            )
            json_args = ("--json", "--details")
            paired = cli(
                candidate.parent,
                *args,
                "--top",
                "4",
                *json_args,
                "--compare-policy",
                candidate.name,
                extra_env={"GIT_CEILING_DIRECTORIES": str(root.parent.resolve())},
            )
            baseline = cli(root, *args, "--top", "4", *json_args)
            variant = cli(
                root,
                *args,
                *json_args,
                "--top",
                "1",
                "--min-support",
                "1",
                "--no-broader",
                "--clear-exclusions",
            )
            human = cli(
                root,
                *args,
                "--top",
                "4",
                "--compare-policy",
                str(candidate),
            )
            self.assertEqual(git(root, "rev-parse", "HEAD"), anchor)
            self.assertEqual(
                policy.read_text(encoding="utf-8"), "malformed current settings"
            )

        for result in (paired, baseline, variant, human):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(paired.stdout)
        before, after = (json.loads(result.stdout) for result in (baseline, variant))
        self.assertEqual(report["compare"], "policy")
        self.assertEqual(report["comparison_policy"], "candidate policy.json")
        self.assertEqual(report["policy_source"], f"{anchor}:.whatelse.json")
        self.assertEqual(report["history_tip"], anchor)
        self.assertEqual((report["history_limit"], report["skip_trials"]), (15, 1))
        self.assertEqual((report["trials"], report["requested_trials"]), (2, 4))
        for side, single in (("baseline", before), ("variant", after)):
            settings = report[f"{side}_settings"]
            self.assertEqual(
                (settings["top"], settings["min_lift"]), (single["top"], 1.1)
            )
            self.assertEqual(
                settings["exclude_suggestions"], single.get("exclude_suggestions", [])
            )
            self.assertEqual(settings["broader"], single.get("broader", False))
            self.assertTrue(report[f"{side}_profile"]["tracked_only"])
            self.assertEqual(report[side]["hits"], single["hits"])
            self.assertEqual(
                report[side]["suggestions"],
                sum(len(row["suggestions"]) for row in single["details"]),
            )
        self.assertEqual(report["baseline_settings"]["min_support"], 5)
        self.assertEqual(report["variant_settings"]["min_support"], 1)
        self.assertGreater(report["variant"]["hits"], report["baseline"]["hits"])
        for paired_trial, left, right in zip(
            report["details"], before["details"], after["details"], strict=True
        ):
            for key in ("oid", "hidden", "visible", "training_commits"):
                self.assertEqual(paired_trial[key], left[key])
                self.assertEqual(paired_trial[key], right[key])
            self.assertEqual(paired_trial["baseline_suggestions"], left["suggestions"])
            self.assertEqual(paired_trial["variant_suggestions"], right["suggestions"])
        self.assertIn("Baseline (K=4)", human.stdout)
        self.assertIn("Variant (K=1)", human.stdout)

    def test_replay_compare_policy_requires_valid_explicit_file_even_without_config(
        self,
    ) -> None:
        with demo_repository() as root:
            (root / ".whatelse.json").write_text("malformed", encoding="utf-8")
            (root / "empty.json").write_text("{}", encoding="utf-8")
            (root / "bad.json").write_text('{"history":20}', encoding="utf-8")
            (root / "large.json").write_bytes(b" " * 65537)
            args = ("replay", "--no-config", "--json", "--compare-policy")
            empty = cli(root, *args, "empty.json")
            for candidate, message in (
                ("missing.json", "does not exist"),
                ("bad.json", "history"),
                ("large.json", "exceeds the 65536-byte size limit"),
                ("src", "must be a regular file"),
            ):
                with self.subTest(candidate=candidate):
                    result = cli(root, *args, candidate)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(candidate, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertEqual(result.stdout, "")
        self.assertEqual(empty.returncode, 0, empty.stderr)
        report = json.loads(empty.stdout)
        self.assertNotIn("policy_source", report)
        self.assertNotIn("details", report)
        self.assertEqual(report["baseline"], report["variant"])
        self.assertEqual(report["baseline_settings"], report["variant_settings"])
        self.assertEqual((report["gained"], report["lost"]), (0, 0))

    def test_replay_compares_multiple_policies_against_one_baseline(self) -> None:
        with demo_repository() as root:
            (root / ".whatelse.json").write_text('{"min-support":5}', encoding="utf-8")
            candidates = {
                "z budget.json": '{"top":1}',
                "a threshold.json": '{"min-support":1,"broader":false,"exclude-suggestions":["docs/**"]}',
                "same.json": "{}",
            }
            flags: list[str] = []
            for name, settings in candidates.items():
                (root / name).write_text(settings, encoding="utf-8")
                flags.extend(("--compare-policy", name))
            args = (
                "replay",
                "--broader",
                "--tracked-only",
                "--lookback",
                "3",
                "--diagnose",
                "--top-curve",
                "4",
                "--top-curve",
                "1",
            )
            batch = cli(root, *args, *flags, "--json", "--details")
            summary = cli(root, *args, *flags, "--json")
            human = cli(root, *args, *flags)
            markdown = cli(root, *args, *flags, "--markdown")
            grouped = cli(root, *args, *flags, "--json", "--group-trials", "2")
            singles = [
                cli(root, *args, "--compare-policy", name, "--json", "--details")
                for name in candidates
            ]

        for result in (batch, summary, human, markdown, grouped, *singles):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(batch.stdout)
        self.assertEqual(report["compare"], "policies")
        self.assertEqual(report["policy_source"], ".whatelse.json")
        self.assertGreater(report["trials"], 0)
        self.assertEqual(
            [row["comparison_policy"] for row in report["candidates"]], list(candidates)
        )
        for row, single in zip(report["candidates"], singles, strict=True):
            pair = json.loads(single.stdout)
            for key, value in row.items():
                self.assertEqual(value, pair[key], key)
            for key in (
                "trials",
                "baseline",
                "baseline_diagnostics",
                "baseline_top_curve",
                "baseline_settings",
                "baseline_profile",
                "history_tip",
            ):
                self.assertEqual(report[key], pair[key], key)
            self.assertEqual(len(row["details"]), report["trials"])
            for side, counts in (
                ("baseline", report["baseline_diagnostics"]),
                ("variant", row["variant_diagnostics"]),
            ):
                points = (
                    report["baseline_top_curve"]
                    if side == "baseline"
                    else row["variant_top_curve"]
                )
                self.assertEqual([point["top"] for point in points], [1, 4])
                self.assertEqual(
                    Counter(counts),
                    Counter(trial[f"{side}_hidden_status"] for trial in row["details"]),
                )
                for trial in row["details"]:
                    status = trial[f"{side}_hidden_status"]
                    key = f"{side}_hidden_evidence"
                    if status in ("recommended", "below_threshold", "outside_top"):
                        self.assertEqual(
                            trial[key]["suggestion"]["path"], trial["hidden"]
                        )
                    else:
                        self.assertNotIn(key, trial)
            del row["details"]
        self.assertNotIn("details", report)
        self.assertEqual(report, json.loads(summary.stdout))
        grouped_report = json.loads(grouped.stdout)
        self.assertEqual(grouped_report.pop("group_trials"), 2)
        for candidate in grouped_report["candidates"]:
            groups = candidate.pop("trial_groups")
            self.assertEqual(
                [(row["first_trial"], row["last_trial"]) for row in groups],
                [(1, 2), (3, 3)],
            )
            self.assertEqual(
                sum(row["variant_hits"] for row in groups), candidate["variant"]["hits"]
            )
        self.assertEqual(grouped_report, report)
        positions = [human.stdout.index(name) for name in candidates]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Baseline", human.stdout)
        _, overview_heading, overview = markdown.stdout.partition(
            "\n#### Policy overview\n"
        )
        self.assertTrue(overview_heading)
        overview, baseline, _ = overview.partition("\n#### Baseline\n")
        self.assertTrue(baseline)
        positions = [overview.index(name.removesuffix(".json")) for name in candidates]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(overview.count("| On frontier |"), 1 + len(candidates))

    def test_replay_reports_the_first_invalid_policy_in_a_batch(self) -> None:
        with demo_repository() as root:
            (root / "valid.json").write_text('{"top":5}', encoding="utf-8")
            (root / "bad.json").write_text('{"max-files":10}', encoding="utf-8")
            result = cli(
                root,
                "replay",
                "--json",
                "--compare-policy",
                "valid.json",
                "--compare-policy",
                "bad.json",
                "--compare-policy",
                "valid.json",
            )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("bad.json", result.stderr)
        self.assertIn("max-files", result.stderr)

    def test_rolling_replay_pins_policy_and_history_without_checkout(self) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            policy = root / ".whatelse.json"
            policy.write_text('{"top": 2, "history": 20}', encoding="utf-8")
            git(root, "add", ".whatelse.json")
            git(root, "commit", "-qm", "Freeze replay settings")
            anchor = git(root, "rev-parse", "HEAD")
            git(root, "tag", "-a", "replay-anchor", "-m", "Pin replay")
            policy.write_text("malformed current settings", encoding="utf-8")
            git(root, "commit", "-qam", "Change current settings")
            live_head = git(root, "rev-parse", "HEAD")

            args = (
                "replay",
                "--revision",
                "replay-anchor",
                "--lookback",
                "3",
                "--details",
                "--json",
            )
            first = cli(root, *args, "--trials", "2")
            skipped = cli(root, *args, "--skip-trials", "1", "--trials", "1")
            bypass = cli(root, *args, "--trials", "1", "--no-config")
            markdown_args = (*args[:-1], "--markdown", "--trials", "1")
            markdown = cli(root, *markdown_args)
            markdown_bypass = cli(root, *markdown_args, "--no-config")
            self.assertEqual(git(root, "rev-parse", "HEAD"), live_head)
            self.assertEqual(
                policy.read_text(encoding="utf-8"), "malformed current settings"
            )

        for result in (first, skipped, bypass, markdown, markdown_bypass):
            self.assertEqual(result.returncode, 0, result.stderr)
        for result in (markdown, markdown_bypass):
            self.assertIn(
                "- Requested revision <code>replay&#45;anchor</code>.", result.stdout
            )
            self.assertIn(f"- History tip <code>{anchor}</code>.", result.stdout)
        report = json.loads(first.stdout)
        self.assertEqual(report["history_tip"], anchor)
        self.assertEqual(report["policy_source"], f"{anchor}:.whatelse.json")
        self.assertEqual(report["top"], 2)
        self.assertEqual(report["lookback"], 3)
        self.assertEqual(report["requested_trials"], 2)
        self.assertEqual(report["history_commits"], 11)
        self.assertEqual(report["trials"], 2)
        for trial in report["details"]:
            self.assertEqual(trial["training_commits"], 3)
            self.assertEqual(trial["eligible_training_commits"], 3)
        skipped_report = json.loads(skipped.stdout)
        self.assertEqual(skipped_report["skip_trials"], 1)
        self.assertEqual(skipped_report["details"], report["details"][1:])
        bypass_report = json.loads(bypass.stdout)
        self.assertEqual(bypass_report["history_tip"], anchor)
        self.assertEqual(bypass_report["top"], 3)
        self.assertNotIn("policy_source", bypass_report)

    def test_rolling_replay_reports_when_the_history_budget_cannot_train(self) -> None:
        with demo_repository() as root:
            result = cli(
                root, "replay", "--history", "4", "--lookback", "4", "--trials", "3"
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "Ran 0 of 3 requested trials from 4 history commits.", result.stdout
        )

    def test_tracked_replay_uses_each_pinned_parent_instead_of_current_head(
        self,
    ) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            retired = "tests/test_parser.py"
            git(root, "mv", retired, "tests/test_flags.py")
            git(root, "commit", "-qm", "Move the parser tests")
            for path in ("src/parser.py", "README.md"):
                with (root / path).open("a", encoding="utf-8") as file:
                    file.write("\n# Review the parser and its docs\n")
            git(root, "commit", "-qam", "Review the parser and its docs")
            pinned = git(root, "rev-parse", "HEAD")
            (root / retired).write_text(
                "# Later file at the old path\n", encoding="utf-8"
            )
            git(root, "add", retired)
            git(root, "commit", "-qm", "Reuse an old path after the replay pin")

            args = (
                "replay",
                "--revision",
                pinned,
                "--history",
                "30",
                "--lookback",
                "5",
                "--trials",
                "3",
                "--top",
                "20",
                "--details",
                "--json",
            )
            baseline = cli(root, *args)
            filtered = cli(root, *args, "--tracked-only")
            paired = cli(root, *args, "--compare", "tracked-only")
            self.assertEqual(baseline.returncode, 0, baseline.stderr)
            self.assertEqual(filtered.returncode, 0, filtered.stderr)
            self.assertEqual(paired.returncode, 0, paired.stderr)
            first = json.loads(baseline.stdout)
            report = json.loads(filtered.stdout)
            tracked_counts = []
            for trial in report["details"]:
                parent_paths = set(
                    git(
                        root, "ls-tree", "-r", "--name-only", "-z", trial["oid"] + "^1"
                    ).split("\0")
                )
                self.assertLessEqual(
                    set(trial["suggestions"]) | set(trial["frequency"]), parent_paths
                )
                tracked_counts.append(trial["hidden"] in parent_paths)

        self.assertTrue(report["tracked_only"])
        self.assertEqual(report["history_tip"], pinned)
        self.assertEqual(first["trials"], report["trials"])
        self.assertEqual(
            [(row["oid"], row["hidden"]) for row in first["details"]],
            [(row["oid"], row["hidden"]) for row in report["details"]],
        )
        self.assertIn(retired, first["details"][0]["frequency"])
        self.assertNotIn(retired, report["details"][0]["frequency"])
        self.assertTrue(report["details"][0]["hidden_tracked"])
        self.assertEqual(
            [row["hidden_tracked"] for row in report["details"]], tracked_counts
        )
        self.assertEqual(report["untracked_hidden"], tracked_counts.count(False))
        self.assertNotIn("untracked_hidden", first)
        self.assertNotIn("hidden_tracked", first["details"][0])
        comparison = json.loads(paired.stdout)
        self.assertFalse(comparison["baseline_profile"]["tracked_only"])
        self.assertTrue(comparison["variant_profile"]["tracked_only"])
        self.assertIn(retired, comparison["details"][0]["baseline_frequency"])
        self.assertNotIn(retired, comparison["details"][0]["variant_frequency"])

    def test_rename_replay_is_explicit_and_keeps_later_moves_out(self) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            git(root, "mv", "tests/test_parser.py", "tests/test_flags.py")
            git(root, "commit", "-qm", "Move tests without editing them")
            (root / ".whatelse.json").write_text(
                '{"follow-renames": true}', encoding="utf-8"
            )
            git(root, "add", ".whatelse.json")
            git(root, "commit", "-qm", "Enable rename following in reviews")
            for path in ("src/parser.py", "tests/test_flags.py"):
                with (root / path).open("a", encoding="utf-8") as file:
                    file.write("\n# Change parser and test\n")
            git(root, "commit", "-qam", "Edit both files after move")
            pinned = git(root, "rev-parse", "HEAD")
            git(root, "mv", "tests/test_flags.py", "tests/test_after_trial.py")
            git(root, "commit", "-qm", "Rename again after the trial")

            args = (
                "replay",
                "--lookback",
                "10",
                "--trials",
                "1",
                "--details",
                "--json",
            )
            plain = cli(root, *args, "--tracked-only", "--revision", pinned)
            followed = cli(root, *args, "--follow-renames", "--revision", pinned)
            after = cli(root, *args, "--follow-renames", "--skip-trials", "1")
            compared = cli(
                root, *args, "--compare", "follow-renames", "--revision", pinned
            )

        for result in (plain, followed, after, compared):
            self.assertEqual(result.returncode, 0, result.stderr)
        original = json.loads(plain.stdout)
        report = json.loads(followed.stdout)
        latest = json.loads(after.stdout)
        self.assertEqual(original["hits"], 0)
        self.assertNotIn("follow_renames", original)
        self.assertTrue(report["follow_renames"])
        self.assertTrue(report["tracked_only"])
        self.assertEqual(report["hits"], 1)
        self.assertEqual(report["history_tip"], pinned)
        self.assertEqual(latest["details"], report["details"])
        trial = report["details"][0]
        self.assertEqual(trial["hidden"], original["details"][0]["hidden"])
        self.assertIn(trial["hidden"], trial["suggestions"])
        self.assertEqual(trial["training_commits"], 10)
        self.assertEqual(trial["eligible_training_commits"], 9)
        paired_rename = json.loads(compared.stdout)
        self.assertTrue(paired_rename["baseline_profile"]["tracked_only"])
        self.assertFalse(paired_rename["baseline_profile"]["follow_renames"])
        self.assertTrue(paired_rename["variant_profile"]["follow_renames"])
        self.assertEqual((paired_rename["gained"], paired_rename["lost"]), (1, 0))

    def test_policy_exclusions_can_be_replaced_or_cleared(self) -> None:
        with demo_repository() as root:
            (root / ".whatelse.json").write_text(
                '{"exclude-suggestions": ["tests/**"]}', encoding="utf-8"
            )
            filtered = cli(root, "--json")
            overridden = cli(root, "--exclude-suggestion", "*.md", "--json")
            cleared = cli(root, "--clear-exclusions", "--json")

        for result in (filtered, overridden, cleared):
            self.assertEqual(result.returncode, 0, result.stderr)
        hidden = json.loads(filtered.stdout)
        self.assertEqual(hidden["exclude_suggestions"], ["tests/**"])
        self.assertEqual(hidden["suggestions"], [])
        self.assertEqual(hidden["changed"], ["src/parser.py"])
        self.assertEqual(hidden["eligible_commits"], 10)
        override = json.loads(overridden.stdout)
        self.assertEqual(override["exclude_suggestions"], ["*.md"])
        self.assertEqual(override["suggestions"][0]["path"], "tests/test_parser.py")
        no_exclusions = json.loads(cleared.stdout)
        self.assertNotIn("exclude_suggestions", no_exclusions)
        self.assertEqual(no_exclusions["suggestions"], override["suggestions"])

    def test_replay_keeps_its_hidden_sample_after_suggestion_exclusion(self) -> None:
        with demo_repository() as root:
            args = ("replay", "--trials", "4", "--details", "--json")
            before = cli(root, *args)
            after = cli(root, *args, "--exclude-suggestion", "**")

        self.assertEqual(before.returncode, 0, before.stderr)
        self.assertEqual(after.returncode, 0, after.stderr)
        baseline = json.loads(before.stdout)
        report = json.loads(after.stdout)
        self.assertEqual(report["trials"], 4)
        self.assertEqual(report["excluded_hidden"], 4)
        self.assertEqual(report["hits"], 0)
        self.assertEqual(report["frequency_hits"], 0)
        self.assertNotIn("excluded_hidden", baseline)
        for trial, original in zip(report["details"], baseline["details"], strict=True):
            self.assertEqual(
                (trial["oid"], trial["hidden"]), (original["oid"], original["hidden"])
            )
            self.assertTrue(trial["hidden_excluded"])
            self.assertEqual(trial["suggestions"], [])
            self.assertEqual(trial["frequency"], [])
            self.assertNotIn("hidden_excluded", original)

    def test_policy_from_repository_root_and_explicit_flags_take_precedence(
        self,
    ) -> None:
        with demo_repository() as root:
            (root / ".whatelse.json").write_text(
                '{"history": 12, "min-support": 5, "broader": true, "top": 2}',
                encoding="utf-8",
            )
            ceiling = {"GIT_CEILING_DIRECTORIES": str(root.parent.resolve())}
            inherited = cli(root / "src", "--json", extra_env=ceiling)
            overridden = cli(root, "--no-broader", "--min-support", "3", "--json")
            replayed = cli(root, "replay", "--json")
            show = cli(root, "config", "--no-broader", "--json")

        for result in (inherited, overridden, replayed, show):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(inherited.stdout)
        self.assertEqual(report["policy_source"], ".whatelse.json")
        self.assertEqual(report["history_limit"], 12)
        self.assertEqual(report["settings"]["min_support"], 5)
        self.assertTrue(report["suggestions"][0]["broader"])
        override = json.loads(overridden.stdout)
        self.assertEqual(override["settings"]["min_support"], 3)
        self.assertFalse(override["settings"]["broader"])
        self.assertFalse(override["suggestions"][0]["broader"])
        replay_report = json.loads(replayed.stdout)
        self.assertEqual(replay_report["top"], 2)
        self.assertTrue(replay_report["broader"])
        effective = json.loads(show.stdout)
        self.assertEqual(effective["source"], ".whatelse.json")
        self.assertEqual(effective["settings"]["min-support"], 5)
        self.assertFalse(effective["settings"]["broader"])

    def test_branch_policy_uses_target_tip_even_when_topic_and_merge_base_differ(
        self,
    ) -> None:
        with demo_repository() as root:
            base = git(root, "rev-parse", "HEAD")
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            git(root, "switch", "--quiet", "-c", "topic")
            git(root, "mv", "src/parser.py", "src/flags.py")
            (root / ".whatelse.json").write_text(
                "invalid topic policy", encoding="utf-8"
            )
            git(root, "add", ".whatelse.json")
            git(root, "commit", "-qm", "Move parser and propose a policy change")
            git(root, "switch", "--quiet", "main")
            (root / ".whatelse.json").write_text(
                '{"follow-renames": true, "min-support": 5, "broader": true}',
                encoding="utf-8",
            )
            git(root, "add", ".whatelse.json")
            git(root, "commit", "-qm", "Set policy on main")
            target = git(root, "rev-parse", "HEAD")
            git(root, "switch", "--quiet", "topic")

            inherited = cli(root, "--base", "main", "--json")
            bypassed = cli(root, "--base", "main", "--no-config", "--json")

        self.assertEqual(inherited.returncode, 0, inherited.stderr)
        self.assertEqual(bypassed.returncode, 0, bypassed.stderr)
        report = json.loads(inherited.stdout)
        self.assertEqual(report["history_tip"], base)
        self.assertEqual(report["policy_source"], f"{target}:.whatelse.json")
        self.assertTrue(report["follow_renames"])
        self.assertFalse(json.loads(bypassed.stdout)["follow_renames"])
        suggestion = report["suggestions"][0]
        self.assertEqual(suggestion["path"], "tests/test_parser.py")
        self.assertTrue(suggestion["broader"])
        self.assertNotIn("policy_source", json.loads(bypassed.stdout))

    def test_invalid_policy_has_named_diagnostic_and_can_be_bypassed(self) -> None:
        with demo_repository() as root:
            (root / ".whatelse.json").write_text('{"min-suport": 5}', encoding="utf-8")
            rejected = cli(root, "--json")
            bypassed = cli(root, "--no-config", "--json")
            demo = cli(root, "demo", "--json")

        self.assertEqual(rejected.returncode, 2)
        self.assertIn(".whatelse.json", rejected.stderr)
        self.assertIn("min-suport", rejected.stderr)
        self.assertEqual(rejected.stdout, "")
        for result in (bypassed, demo):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("policy_source", json.loads(result.stdout))

    def test_review_inclusions_inherit_replace_and_clear(self) -> None:
        with demo_repository() as root:
            (root / ".whatelse.json").write_text(
                '{"include-suggestions":["docs/**"]}', encoding="utf-8"
            )
            flags = ("--include-suggestion", "tests/**")
            inherited = cli(root, "--json")
            overridden = cli(root, *flags, "--json")
            cleared = cli(root, "--clear-inclusions", "--json")
            config = cli(root, "config", "--json")
            markdown = cli(root, *flags, "--markdown")
            outside = cli(
                root, "explain", "tests/test_parser.py", "--all-triggers", "--json"
            )
            excluded = cli(
                root,
                "explain",
                "tests/test_parser.py",
                "--exclude-suggestion",
                "tests/**",
                "--json",
            )
        for result in (
            inherited,
            overridden,
            cleared,
            config,
            markdown,
            outside,
            excluded,
        ):
            self.assertEqual(result.returncode, 0, result.stderr)
        initial = json.loads(inherited.stdout)
        self.assertEqual(initial["include_suggestions"], ["docs/**"])
        self.assertEqual(initial["suggestions"], [])
        self.assertEqual(
            json.loads(config.stdout)["settings"]["include-suggestions"], ["docs/**"]
        )
        focused = json.loads(overridden.stdout)
        unscoped = json.loads(cleared.stdout)
        self.assertNotIn("include_suggestions", unscoped)
        self.assertEqual(focused["include_suggestions"], ["tests/**"])
        self.assertEqual(focused["suggestions"], unscoped["suggestions"])
        self.assertEqual(focused["suggestions"][0]["path"], "tests/test_parser.py")
        self.assertIn("Including suggestions matching 1 pattern.", markdown.stdout)
        blocked = json.loads(outside.stdout)
        self.assertEqual(blocked["status"], "outside_inclusions")
        self.assertEqual(blocked["settings"]["include_suggestions"], ["docs/**"])
        self.assertEqual(blocked["trigger_details"], [])
        self.assertEqual(json.loads(excluded.stdout)["status"], "excluded")

    def test_replay_inclusions_preserve_sample_and_show_effective_comparisons(
        self,
    ) -> None:
        with demo_repository() as root:
            (root / "add.json").write_text(
                '{"include-suggestions":["tests/**"]}', encoding="utf-8"
            )
            (root / "clear.json").write_text(
                '{"include-suggestions":[]}', encoding="utf-8"
            )
            (root / "keep.json").write_text('{"top":1}', encoding="utf-8")
            args = ("replay", "--no-config", "--broader", "--json", "--details")
            use_tests = ("--include-suggestion", "tests/**")
            baseline = cli(root, *args)
            allowed = cli(root, *args, *use_tests)
            builtin = cli(root, *args, *use_tests, "--compare", "broader")
            paired = cli(root, *args, "--compare-policy", "add.json")
            matrix = cli(
                root,
                *args,
                *use_tests,
                "--compare-policy",
                "clear.json",
                "--compare-policy",
                "keep.json",
            )
        for result in (baseline, allowed, builtin, paired, matrix):
            self.assertEqual(result.returncode, 0, result.stderr)
        before, scoped, feature, comparison, batch = [
            json.loads(result.stdout)
            for result in (baseline, allowed, builtin, paired, matrix)
        ]
        self.assertEqual(before["trials"], scoped["trials"])
        self.assertNotIn("outside_inclusions_hidden", before)
        self.assertEqual(
            scoped["outside_inclusions_hidden"],
            sum(not row["hidden"].startswith("tests/") for row in before["details"]),
        )
        self.assertEqual(feature["include_suggestions"], ["tests/**"])
        self.assertEqual(comparison["baseline_settings"]["include_suggestions"], [])
        self.assertEqual(
            comparison["variant_settings"]["include_suggestions"], ["tests/**"]
        )
        for old, new, pair in zip(
            before["details"], scoped["details"], comparison["details"], strict=True
        ):
            self.assertEqual(old["oid"], new["oid"])
            self.assertEqual(old["hidden"], new["hidden"])
            self.assertNotIn("hidden_outside_inclusions", old)
            self.assertEqual(
                new["hidden_outside_inclusions"], not new["hidden"].startswith("tests/")
            )
            for mode in ("suggestions", "frequency"):
                self.assertTrue(all(path.startswith("tests/") for path in new[mode]))
                self.assertEqual(pair[f"variant_{mode}"], new[mode])
        self.assertEqual(
            batch["baseline_settings"]["include_suggestions"], ["tests/**"]
        )
        self.assertEqual(
            [
                entry["variant_settings"]["include_suggestions"]
                for entry in batch["candidates"]
            ],
            [[], ["tests/**"]],
        )

    def test_review_follows_committed_moves_of_trigger_and_companion(self) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            git(root, "mv", "src/parser.py", "src/flags.py")
            git(root, "mv", "tests/test_parser.py", "tests/test_flags.py")
            git(root, "commit", "-qm", "Move the parser and tests")
            moved = git(root, "rev-parse", "HEAD")
            git(root, "mv", "src/flags.py", "src/feature_flags.py")
            git(root, "commit", "-qm", "Clarify the name")
            with (root / "src/feature_flags.py").open("a", encoding="utf-8") as source:
                source.write("\n# A new parser edit\n")

            baseline = cli(root, "--worktree", "--json")
            followed = cli(
                root / "src",
                "--worktree",
                "--follow-renames",
                "--json",
                extra_env={"GIT_CEILING_DIRECTORIES": str(root.parent.resolve())},
            )
            old_path = cli(
                root,
                "--worktree",
                "--follow-renames",
                "--exclude-suggestion",
                "tests/test_parser.py",
                "--json",
            )
            current_path = cli(
                root,
                "--worktree",
                "--follow-renames",
                "--exclude-suggestion",
                "tests/test_flags.py",
                "--json",
            )

        self.assertEqual(baseline.returncode, 0, baseline.stderr)
        self.assertEqual(followed.returncode, 0, followed.stderr)
        self.assertEqual(json.loads(baseline.stdout)["suggestions"], [])
        self.assertNotIn("previous_paths", json.loads(baseline.stdout))
        report = json.loads(followed.stdout)
        self.assertEqual(report["eligible_commits"], 10)
        self.assertEqual(
            report["previous_paths"],
            {
                "src/feature_flags.py": ["src/flags.py", "src/parser.py"],
                "tests/test_flags.py": ["tests/test_parser.py"],
            },
        )
        suggestion = report["suggestions"][0]
        self.assertEqual(suggestion["path"], "tests/test_flags.py")
        self.assertEqual(suggestion["trigger"], "src/feature_flags.py")
        self.assertEqual(
            (suggestion["together"], suggestion["trigger_commits"]), (4, 5)
        )
        self.assertNotIn(moved, suggestion["evidence"])
        self.assertEqual(old_path.returncode, 0, old_path.stderr)
        self.assertEqual(current_path.returncode, 0, current_path.stderr)
        self.assertEqual(json.loads(old_path.stdout)["suggestions"], [suggestion])
        self.assertEqual(json.loads(current_path.stdout)["suggestions"], [])

    def test_staged_move_keeps_history_without_including_moved_companion(self) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            git(root, "mv", "src/parser.py", "src/flags.py")
            first = cli(root, "--follow-renames", "--json")
            git(root, "mv", "tests/test_parser.py", "tests/test_flags.py")
            second = cli(root, "--follow-renames", "--json")

        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        suggestion = json.loads(first.stdout)["suggestions"][0]
        self.assertEqual(
            (suggestion["path"], suggestion["trigger"]),
            ("tests/test_parser.py", "src/flags.py"),
        )
        self.assertEqual(json.loads(second.stdout)["suggestions"], [])

    def test_branch_move_then_edit_uses_current_name_and_base_history(self) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            base = git(root, "rev-parse", "HEAD")
            git(root, "switch", "--quiet", "-c", "topic")
            git(root, "mv", "src/parser.py", "src/flags.py")
            git(root, "commit", "-qm", "Move parser")
            with (root / "src/flags.py").open("a", encoding="utf-8") as source:
                source.write(
                    "\n# A completely different change follows the move.\n" * 10
                )
            git(root, "commit", "-qam", "Edit the moved parser")
            result = cli(root, "--base", "main", "--follow-renames", "--json")

        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["history_tip"], base)
        self.assertEqual(report["previous_paths"], {"src/flags.py": ["src/parser.py"]})
        suggestion = report["suggestions"][0]
        self.assertEqual(
            (suggestion["path"], suggestion["trigger"]),
            ("tests/test_parser.py", "src/flags.py"),
        )
        self.assertEqual(
            (suggestion["together"], suggestion["trigger_commits"]), (4, 5)
        )

    def test_replay_details_match_the_reported_hits(self) -> None:
        with demo_repository() as root:
            result = cli(
                root, "replay", "--broader", "--details", "--trials", "4", "--json"
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        score = json.loads(result.stdout)
        self.assertTrue(score["broader"])
        self.assertEqual(len(score["details"]), score["trials"])
        self.assertEqual(
            sum(row["hidden"] in row["suggestions"] for row in score["details"]),
            score["hits"],
        )
        self.assertEqual(
            sum(row["hidden"] in row["frequency"] for row in score["details"]),
            score["frequency_hits"],
        )

    def test_explain_reports_the_broader_gate_missed_by_the_shown_pair(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            git(root, "init", "-q", "-b", "main", "--template=")
            for paths in (
                ("README",),
                *(("source", "candidate"),) * 2,
                *(("source",),) * 9,
                *(("noise",),) * 3,
            ):
                for name in paths:
                    with (root / name).open("a", encoding="utf-8") as stream:
                        stream.write("edit\n")
                git(root, "add", "--", ".")
                git(root, "commit", "-qm", "Record edits")
            (root / "source").write_text("staged change\n", encoding="utf-8")
            git(root, "add", "--", "source")
            args = ("explain", "candidate", "--no-config")
            pair = cli(
                root,
                *args,
                "--broader",
                "--broader-ranking",
                "pair-confidence",
                "--json",
            )
            text = cli(root, *args, "--broader", "--broader-ranking", "pair-confidence")
            similar = cli(
                root,
                *args,
                "--broader",
                "--broader-ranking",
                "similar-commits",
                "--json",
            )
            primary = cli(root, *args, "--no-broader", "--json")

        for result in (pair, text, similar, primary):
            self.assertEqual(result.returncode, 0, result.stderr)
        rejected = json.loads(pair.stdout)
        self.assertEqual(rejected["status"], "below_threshold")
        self.assertEqual(
            rejected["failed_thresholds"], ["min-support", "min-confidence"]
        )
        self.assertEqual(rejected["failed_broader_thresholds"], ["min-confidence"])
        self.assertIn("min-confidence (20% confidence)", text.stdout)
        accepted = json.loads(similar.stdout)
        self.assertEqual(accepted["status"], "recommended")
        self.assertTrue(accepted["suggestion"]["broader"])
        self.assertNotIn("failed_broader_thresholds", accepted)
        self.assertNotIn("failed_broader_thresholds", json.loads(primary.stdout))

    def test_broader_ranking_orders_and_reports_review_explain_and_replay(
        self,
    ) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)

            def stage(*paths: str) -> None:
                for name in paths:
                    with (root / name).open("a", encoding="utf-8") as stream:
                        stream.write(f"change {name}\n")
                git(root, "add", "-A")

            git(root, "init", "-q", "-b", "main", "--template=")
            # The root commit is not eligible history, so it stays neutral.
            for paths in (
                ("README",),
                ("a", "pairwise"),
                ("a", "pairwise"),
                ("a", "b", "shared"),
                ("a", "b", "shared"),
                *(("b",),) * 3,
                *(("noise",),) * 4,
            ):
                stage(*paths)
                git(root, "commit", "-qm", "Record edits")
            stage("a", "b")
            similar_args = ("--broader", "--top", "2")
            pair_flag = ("--broader-ranking", "pair-confidence")
            pair_args = (*similar_args, *pair_flag)
            explain_args = ("explain", "shared", "--broader")
            replay_args = ("replay", "--broader", "--json")
            compare_args = ("replay", "--compare", "broader", *pair_flag)
            pair = cli(root, *pair_args, "--json")
            similar = cli(root, *similar_args, "--json")
            pair_text = cli(root, *pair_args)
            similar_text = cli(root, *similar_args)
            similar_review_markdown = cli(root, *similar_args, "--markdown")
            pair_explained = cli(root, *explain_args, *pair_flag, "--json")
            similar_explained = cli(root, *explain_args, "--json")
            explained_text = cli(root, *explain_args)
            pair_replay = cli(root, *replay_args, *pair_flag)
            similar_replay = cli(root, *replay_args)
            compared = cli(root, *compare_args, "--json")
            compared_text = cli(root, *compare_args)
            invalid = cli(root, "--broader-ranking", "lift")
            (root / "pair.json").write_text(
                '{"broader-ranking": "pair-confidence"}', encoding="utf-8"
            )
            reviewed_policy = cli(root, *similar_args, "--compare-policy", "pair.json")
            replay_markdown = cli(root, "replay", "--broader", *pair_flag, "--markdown")
            compared_markdown = cli(root, *compare_args, "--markdown")

        results = (
            pair,
            similar,
            pair_text,
            similar_text,
            similar_review_markdown,
            pair_explained,
            similar_explained,
            explained_text,
            pair_replay,
            similar_replay,
            compared,
            compared_text,
            reviewed_policy,
            replay_markdown,
            compared_markdown,
        )
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
        pair_report = json.loads(pair.stdout)
        similar_report = json.loads(similar.stdout)
        self.assertEqual(
            [row["path"] for row in pair_report["suggestions"]],
            ["pairwise", "shared"],
        )
        self.assertEqual(
            [row["path"] for row in similar_report["suggestions"]],
            ["shared", "pairwise"],
        )
        self.assertTrue(all(row["broader"] for row in similar_report["suggestions"]))
        self.assertEqual(similar_report["broader_ranking"], "similar-commits")
        self.assertEqual(pair_report["broader_ranking"], "pair-confidence")
        note = "Broader suggestions are ranked by pair confidence."
        similar_note = "Broader suggestions are ranked by similar earlier commits."
        self.assertIn(note, pair_text.stdout)
        self.assertIn(similar_note, similar_text.stdout)
        self.assertIn(similar_note, similar_review_markdown.stdout)
        self.assertLess(
            similar_text.stdout.index("  shared [broader]"),
            similar_text.stdout.index("  pairwise [broader]"),
        )

        pair_explanation = json.loads(pair_explained.stdout)
        explanation = json.loads(similar_explained.stdout)
        self.assertNotIn("similarity", pair_explanation)
        self.assertNotIn("broader_min_similarity", pair_explanation)
        self.assertEqual(
            pair_explanation["settings"]["broader_ranking"], "pair-confidence"
        )
        self.assertEqual(explanation["settings"]["broader_ranking"], "similar-commits")
        self.assertEqual(explanation["status"], "recommended")
        self.assertEqual(explanation["broader_min_similarity"], 0.075)
        self.assertGreaterEqual(explanation["similarity"], 0.075)
        self.assertIn(
            f"Similar-commit score {explanation['similarity']}. "
            "Broader suggestions need at least 0.075.",
            explained_text.stdout,
        )
        self.assertIn(similar_note, explained_text.stdout)

        self.assertEqual(
            json.loads(similar_replay.stdout)["broader_ranking"], "similar-commits"
        )
        self.assertEqual(
            json.loads(pair_replay.stdout)["broader_ranking"], "pair-confidence"
        )
        comparison = json.loads(compared.stdout)
        self.assertEqual(comparison["broader_ranking"], "pair-confidence")
        self.assertTrue(comparison["variant_profile"]["broader"])
        self.assertIn(note, compared_text.stdout)
        self.assertEqual(invalid.returncode, 2)
        self.assertIn("invalid choice: 'lift'", invalid.stderr)
        self.assertIn(
            "Broader suggestions on, ranked by similar earlier commits.",
            reviewed_policy.stdout,
        )
        self.assertIn(
            "Broader suggestions on, ranked by pair confidence.",
            reviewed_policy.stdout,
        )
        self.assertIn(
            "Broader suggestions enabled, ranked by pair confidence.",
            replay_markdown.stdout,
        )
        self.assertIn(
            "Broader suggestions on (ranked by pair confidence)",
            compared_markdown.stdout,
        )

    def test_replay_diagnosis_explains_the_similarity_gate(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            git(root, "init", "-q", "-b", "main", "--template=")

            def commit(*paths: str) -> None:
                for name in paths:
                    with (root / name).open("a", encoding="utf-8") as stream:
                        stream.write("edit\n")
                git(root, "add", "-A")
                git(root, "commit", "-qm", "Record edits")

            commit("README")
            for paths in (
                *(("a", "b", "shared"),) * 2,
                *(("a", "noisy", "p1", "p2", "p3", "p4", "p5", "p6"),) * 2,
                *(("a",),) * 10,
                *(("b",),) * 9,
                *(("noise",),) * 2,
            ):
                commit(*paths)
            parent = git(root, "rev-parse", "HEAD")

            # Each trial hides the same intended path against the same training rows.
            for hidden, status, weight, rank in (
                ("shared", "recommended", 8 / 3, 1),
                ("noisy", "below_threshold", 1 / 4, None),
            ):
                with self.subTest(hidden=hidden):
                    git(root, "switch", "--quiet", "--detach", parent)
                    commit("a", "b", hidden)
                    for attempt in range(32):
                        oid = git(root, "rev-parse", "HEAD")
                        digest = hashlib.sha256(oid.encode("ascii")).digest()
                        if int.from_bytes(digest, "big") % 3 == 2:
                            break
                        git(
                            root, "commit", "--amend", "-qm", f"Held-out edit {attempt}"
                        )
                    else:
                        self.fail("Could not select the held-out file")
                    common = (
                        "replay",
                        "--no-config",
                        "--history",
                        "26",
                        "--lookback",
                        "25",
                        "--trials",
                        "1",
                        "--diagnose",
                        "--details",
                    )
                    similar = ("--broader-ranking", "similar-commits")
                    pair_rule = ("--broader-ranking", "pair-confidence")
                    single = cli(root, *common, "--broader", *similar, "--json")
                    pair = cli(
                        root, *common, "--compare", "broader", *similar, "--json"
                    )
                    markdown = cli(
                        root, *common, "--compare", "broader", *similar, "--markdown"
                    )
                    pair_confidence = cli(
                        root, *common, "--broader", *pair_rule, "--json"
                    )
                    for report in (single, pair, markdown, pair_confidence):
                        self.assertEqual(report.returncode, 0, report.stderr)
                    (single_trial,) = json.loads(single.stdout)["details"]
                    (paired_trial,) = json.loads(pair.stdout)["details"]
                    (ordinary_trial,) = json.loads(pair_confidence.stdout)["details"]
                    self.assertEqual(single_trial["hidden"], hidden)
                    self.assertEqual(single_trial["hidden_status"], status)
                    evidence = single_trial["hidden_evidence"]
                    # Total weight is 8/3 + 1/4 + 19. Both candidates occur twice.
                    expected = (weight + 2 / 25) / (8 / 3 + 1 / 4 + 19 + 1)
                    self.assertAlmostEqual(evidence["similarity"], expected)
                    self.assertEqual(evidence["broader_min_similarity"], 0.075)
                    self.assertEqual(evidence["rank"], rank)
                    self.assertEqual(paired_trial["variant_hidden_evidence"], evidence)
                    self.assertNotIn(
                        "similarity", paired_trial["baseline_hidden_evidence"]
                    )
                    self.assertNotIn("similarity", ordinary_trial["hidden_evidence"])
                    self.assertIn(
                        f"Similar-commit score {evidence['similarity']} (broader minimum 0.075)",
                        markdown.stdout,
                    )

    def test_broader_ranking_policy_reaches_config_and_flags_override_it(
        self,
    ) -> None:
        with demo_repository() as root:
            default = cli(root, "config", "--json")
            default_text = cli(root, "config")
            (root / ".whatelse.json").write_text(
                '{"broader": true, "broader-ranking": "pair-confidence"}',
                encoding="utf-8",
            )
            configured = cli(root, "config", "--json")
            overridden = cli(
                root, "config", "--broader-ranking", "similar-commits", "--json"
            )
            review = cli(root, "--json")
            (root / ".whatelse.json").write_text(
                '{"broader-ranking": "lift"}', encoding="utf-8"
            )
            invalid = cli(root, "config")

        for result in (default, default_text, configured, overridden, review):
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("broader-ranking", json.loads(default.stdout)["settings"])
        self.assertNotIn("broader-ranking", default_text.stdout)
        self.assertEqual(
            json.loads(configured.stdout)["settings"]["broader-ranking"],
            "pair-confidence",
        )
        self.assertEqual(
            json.loads(overridden.stdout)["settings"]["broader-ranking"],
            "similar-commits",
        )
        self.assertEqual(
            json.loads(review.stdout)["broader_ranking"], "pair-confidence"
        )
        self.assertEqual(invalid.returncode, 2)
        self.assertIn(
            "broader-ranking must be 'pair-confidence' or 'similar-commits'.",
            invalid.stderr,
        )

    def test_broader_suggestion_is_labelled(self) -> None:
        with TemporaryDirectory() as temporary:
            result = cli(Path(temporary), "demo", "--broader", "--min-support", "5")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tests/test_parser.py [broader]", result.stdout)

    def test_staged_file_before_first_commit(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            git(root, "init", "-q", "--template=", "-b", "main")
            (root / "first").write_bytes(b"hello")
            git(root, "add", "--force", "first")
            result = cli(root, "--json")
            text = cli(root)
            markdown = cli(root, "--markdown")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertIsNone(report["history_tip"])
        self.assertEqual((report["changed"], report["suggestions"]), (["first"], []))
        for human in (text, markdown):
            self.assertEqual(human.returncode, 0, human.stderr)
            self.assertIn("History tip unavailable.", human.stdout)
            self.assertIn("No commits yet.", human.stdout)

    def test_empty_eligible_history_is_distinct_from_unmatched_companions(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            git(root, "init", "-q", "--template=", "-b", "main")
            (root / "parser.py").write_bytes(b"parser\n")
            (root / "test_parser.py").write_bytes(b"test\n")
            git(root, "add", "--", "parser.py", "test_parser.py")
            git(root, "commit", "-qm", "Initial import")
            (root / "parser.py").write_bytes(b"parser revision\n")
            (root / "test_parser.py").write_bytes(b"test revision\n")
            git(root, "commit", "-qam", "Update parser and test")
            (root / "parser.py").write_bytes(b"updated parser\n")
            (root / ".git" / "candidate.json").write_text("{}", encoding="utf-8")

            for output in ((), ("--markdown",)):
                for comparison in ((), ("--compare-policy", ".git/candidate.json")):
                    with self.subTest(output=output, comparison=comparison):
                        result = cli(
                            root, "--worktree", "--max-files", "1", *output, *comparison
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn("qualified as historical evidence", result.stdout)
                        self.assertNotIn("No companion files matched", result.stdout)
            ordinary = cli(root, "--worktree")

        self.assertEqual(ordinary.returncode, 0, ordinary.stderr)
        self.assertIn("No companion files matched", ordinary.stdout)

    def test_errors_and_version_from_outside_a_repository(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for args, diagnostic in (
                ((), "git whatelse:"),
                (("--head", "topic"), "--head requires --base"),
                (("--worktree", "--head", "topic"), "--head requires --base"),
                (
                    ("config", "--base", "main", "--head", "topic"),
                    "--head requires --base",
                ),
                (("replay", "--min-trials", "1"), "git whatelse:"),
                (("review", "--min-trials", "1"), "--min-trials"),
                (
                    ("replay", "--compare", "broader", "--min-trials", "0"),
                    "--min-trials requires a positive integer",
                ),
                (("replay", "--min-net-hits", "0"), "--min-net-hits"),
                (("replay", "--max-lost-hits", "0"), "--max-lost-hits"),
                (("review", "--min-net-hits", "0"), "--min-net-hits"),
                (("review", "--max-lost-hits", "0"), "--max-lost-hits"),
                (
                    ("replay", "--compare", "broader", "--max-lost-hits", "-1"),
                    "--max-lost-hits",
                ),
                (
                    ("replay", "--compare", "broader", "--min-net-hits"),
                    "--min-net-hits",
                ),
                (
                    ("replay", "--compare", "broader", "--max-lost-hits"),
                    "--max-lost-hits",
                ),
                (("replay", "--base", "main"), "--base applies"),
                (("--trials", "1"), "--trials requires"),
                (("config", "--markdown"), "--markdown applies"),
                (("review", "--markdown", "--details"), "--details requires"),
                (
                    ("replay", "--compare", "broader", "--group-trials", "0", "--json"),
                    "--group-trials requires",
                ),
                (
                    ("replay", "--group-trials", "2", "--json"),
                    "--group-trials requires",
                ),
                (
                    ("replay", "--compare", "broader", "--group-trials", "2"),
                    "--group-trials requires",
                ),
                (
                    ("replay", "--markdown", "--detail-outcome", "changed"),
                    "--detail-outcome requires",
                ),
                (
                    (
                        "replay",
                        "--compare",
                        "broader",
                        "--json",
                        "--detail-outcome",
                        "lost",
                    ),
                    "--detail-outcome requires",
                ),
                (("--markdown", "--json"), "not allowed with argument"),
                (
                    ("--repository-url", "https://github.com/owner/repo"),
                    "--repository-url requires --markdown",
                ),
                (
                    (
                        "--markdown",
                        "--repository-url",
                        "https://user@github.com/owner/repo",
                    ),
                    "--repository-url Expected an HTTPS",
                ),
                (("replay", "--details"), "--details requires"),
                (("review", "--diagnose"), "--diagnose applies"),
                (("review", "--top-curve", "3"), "--top-curve requires replay"),
                (("replay", "--top-curve", "0"), "--top-curve requires"),
                (("replay", "--top-curve", "-2"), "--top-curve requires"),
                (("explain",), "explain requires"),
                (("review", "--all-triggers"), "--all-triggers applies"),
                (("replay", "--all-triggers"), "--all-triggers applies"),
                (("explain", "../file"), "literal repository-relative"),
                (("review", "--revision", "HEAD"), "--revision applies"),
                (("config", "--focus", "src/**"), "--focus applies"),
                (("review", "--focus", "../src"), "--focus Path pattern"),
                (("replay", "--focus", "../src"), "--focus Path pattern"),
                (("replay", "--focus", ""), "--focus Path patterns must not be empty"),
                (("replay", "--focus-triggers"), "--focus-triggers requires"),
                (
                    ("review", "--focus", "src/**", "--focus-triggers"),
                    "--focus-triggers requires replay",
                ),
                (("review", "--hidden-path", "tests/**"), "--hidden-path applies"),
                (("replay", "--hidden-path", "../test"), "--hidden-path Path pattern"),
                (("replay", "--hidden-path", ""), "--hidden-path Path patterns"),
                (("replay", "--lookback", "0"), "--lookback requires"),
                (("review", "--tracked-only"), "--tracked-only applies"),
                (("review", "--compare", "broader"), "--compare applies"),
                (("config", "--compare-policy", "policy"), "--compare-policy applies"),
                (
                    ("replay", "--compare-policy", "policy", "--compare", "broader"),
                    "not allowed with argument",
                ),
                (
                    ("replay", "--compare", "tracked-only", "--follow-renames"),
                    "--compare tracked-only requires",
                ),
                (("replay", "--skip-trials", "-1"), "--skip-trials requires"),
                (("--exclude-suggestion", "../*"), "--exclude-suggestion"),
                (("--include-suggestion", "../*"), "--include-suggestion"),
                (
                    ("--include-suggestion", "tests/**", "--clear-inclusions"),
                    "not allowed with argument",
                ),
                (("demo", "--follow-renames"), "--follow-renames applies"),
                (("--top", "0"), "must be positive"),
                (("--min-lift", "inf"), "finite"),
                (("--min-confidence", "nan"), "between 0 and 1"),
            ):
                with self.subTest(args=args):
                    result = cli(root, *args)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(diagnostic, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
            result = cli(root, "--version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), f"git whatelse {__version__}")

    @unittest.skipIf(
        os.name == "nt", "Windows forbids control characters in file names"
    )
    def test_terminal_escapes_controls_but_json_round_trips_the_name(self) -> None:
        candidate = "suite\nwith\x1bcontrol"
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            git(root, "init", "-q", "--template=", "-b", "main")
            git(root, "commit", "-qm", "Initial", "--allow-empty")
            for path in ("parser", candidate):
                (root / path).write_bytes(b"initial")
            git(root, "add", "--force", ".")
            git(root, "commit", "-qm", "Add parser and suite")
            (root / "parser").write_bytes(b"changed")
            git(root, "add", "parser")
            options = ("--min-support", "1", "--min-lift", "1")
            terminal = cli(root, *options)
            machine = cli(root, "--json", *options)
            markdown = cli(root, "--markdown", *options)
        self.assertEqual(terminal.returncode, 0, terminal.stderr)
        self.assertEqual(machine.returncode, 0, machine.stderr)
        self.assertEqual(markdown.returncode, 0, markdown.stderr)
        self.assertIn(r"suite\nwith\x1bcontrol", terminal.stdout)
        self.assertNotIn("\x1b", terminal.stdout)
        self.assertEqual(
            json.loads(machine.stdout)["suggestions"][0]["path"], candidate
        )
        self.assertIn("suite&#92;nwith&#92;x1bcontrol", markdown.stdout)
        self.assertNotIn("\x1b", markdown.stdout)

    def test_text_reports_escape_names_the_output_encoding_cannot_show(self) -> None:
        source, companion = "파서.py", "테스트.py"
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            git(root, "init", "-q", "--template=", "-b", "main")
            git(root, "commit", "-qm", "Initial", "--allow-empty")
            for path in (source, companion):
                (root / path).write_bytes(b"initial")
            git(root, "add", "--force", ".")
            git(root, "commit", "-qm", "Add a source and its test")
            (root / source).write_bytes(b"changed")
            git(root, "add", "--", source)
            env = demo_environment()
            env.update(
                GIT_CEILING_DIRECTORIES=str(root.parent.resolve()),
                PYTHONIOENCODING="cp1252",
            )
            options = ("--min-support", "1", "--min-lift", "1")
            review, explanation = [
                subprocess.run(
                    [sys.executable, str(LAUNCHER), *args, *options],
                    cwd=root,
                    env=env,
                    capture_output=True,
                    check=False,
                )
                for args in ((), ("explain", companion))
            ]

        def escaped(text: str) -> bytes:
            return text.encode("cp1252", errors="backslashreplace")

        for result in (review, explanation):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual(escaped(companion), rb"\ud14c\uc2a4\ud2b8.py")
        self.assertIn(b"  " + escaped(companion), review.stdout)
        self.assertIn(escaped(f"changed with {source} in 1/1 commits"), review.stdout)
        self.assertIn(
            escaped(f"{companion} | the path is recommended at position 1"),
            explanation.stdout,
        )

    def test_unresolved_references_name_the_reference(self) -> None:
        with demo_repository() as root:
            results = [
                cli(root, *args)
                for args in (
                    ("--base", "origin/missing"),
                    ("--base", "origin/missing", "--no-config"),
                    ("explain", "tests/test_parser.py", "--base", "origin/missing"),
                    ("config", "--base", "origin/missing"),
                    ("replay", "--revision", "origin/missing"),
                )
            ]
        for result in results:
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(
                "Could not resolve 'origin/missing' to a commit.", result.stderr
            )
            self.assertIn("fetch it if it exists only on a remote", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_worktree_finds_unstaged_parser_and_excludes_touched_test(self) -> None:
        with demo_repository() as root:
            git(root, "reset", "--quiet", "HEAD", "--", "src/parser.py")
            staged = cli(root, "--json")
            worktree = cli(
                root / "src",
                "--worktree",
                "--json",
                extra_env={"GIT_CEILING_DIRECTORIES": str(root.parent.resolve())},
            )
            (root / "tests" / "test_parser.py").write_bytes(b"updated test")
            touched = cli(root, "--worktree", "--json")
        self.assertEqual(staged.returncode, 0, staged.stderr)
        self.assertEqual(json.loads(staged.stdout)["changed"], [])
        self.assertEqual(worktree.returncode, 0, worktree.stderr)
        report = json.loads(worktree.stdout)
        self.assertEqual(report["scope"], "worktree")
        self.assertEqual(report["changed"], ["src/parser.py"])
        self.assertEqual(
            [s["path"] for s in report["suggestions"]], ["tests/test_parser.py"]
        )
        self.assertEqual(touched.returncode, 0, touched.stderr)
        self.assertEqual(json.loads(touched.stdout)["suggestions"], [])

    def test_focused_review_ranks_selected_triggers_and_shields_all_changes(
        self,
    ) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            (root / "docs").mkdir()
            for index in range(3):
                for path in ("docs/source.md", "docs/companion.md"):
                    (root / path).write_text(f"{index}\n", encoding="utf-8")
                git(root, "add", "--", "docs")
                git(root, "commit", "-qm", "Change documentation together")
            for path in ("src/parser.py", "docs/source.md"):
                with (root / path).open("a", encoding="utf-8") as stream:
                    stream.write("\nChanged for review\n")
            options = ("--worktree", "--top", "1")
            scope = ("--focus", "src/**", "--focus", "extra/**", "--focus", "src/**")
            ordinary = cli(root, *options, "--json")
            focused = cli(root, *options, *scope, "--json")
            explained = cli(
                root, "explain", "tests/test_parser.py", *options, *scope, "--json"
            )
            empty = cli(root, *options, "--focus", "missing/**")
            empty_explanation = cli(
                root,
                "explain",
                "tests/test_parser.py",
                *options,
                "--focus",
                "missing/**",
                "--json",
            )
            (root / "tests/test_parser.py").write_bytes(b"updated test")
            shielded = cli(root, *options, *scope, "--json")
            explained_shield = cli(
                root,
                "explain",
                "tests/test_parser.py",
                *options,
                *scope,
                "--json",
            )

        for result in (
            ordinary,
            focused,
            explained,
            empty,
            empty_explanation,
            shielded,
            explained_shield,
        ):
            self.assertEqual(result.returncode, 0, result.stderr)
        unscoped = json.loads(ordinary.stdout)
        self.assertNotIn("focus_patterns", unscoped)
        self.assertNotIn("focus_paths", unscoped)
        self.assertEqual(unscoped["suggestions"][0]["path"], "docs/companion.md")
        report = json.loads(focused.stdout)
        self.assertEqual(report["changed"], unscoped["changed"])
        self.assertEqual(report["focus_patterns"], ["src/**", "extra/**"])
        self.assertEqual(report["focus_paths"], ["src/parser.py"])
        (item,) = report["suggestions"]
        self.assertEqual(
            (item["path"], item["trigger"]), ("tests/test_parser.py", "src/parser.py")
        )
        reason = json.loads(explained.stdout)
        self.assertEqual(reason["status"], "recommended")
        self.assertEqual(reason["focus_paths"], report["focus_paths"])
        self.assertEqual(reason["suggestion"], item)
        self.assertIn("matched 0 of 2 changed paths", empty.stdout)
        self.assertIn("No changed paths match the focus patterns.", empty.stdout)
        self.assertEqual(
            json.loads(empty_explanation.stdout)["status"], "no_matching_changes"
        )
        shielded_report = json.loads(shielded.stdout)
        self.assertIn("tests/test_parser.py", shielded_report["changed"])
        self.assertEqual(shielded_report["suggestions"], [])
        self.assertEqual(
            json.loads(explained_shield.stdout)["status"], "already_changed"
        )

    def test_worktree_follows_an_exact_unstaged_move_in_review_and_explain(
        self,
    ) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            (root / "src/parser.py").rename(root / "src/flags.py")
            status = git(root, "status", "--porcelain", "-z")
            index = root / ".git/index"
            before = index.read_bytes(), index.stat().st_mtime_ns
            flags = ("--worktree", "--follow-renames")
            review = cli(root, *flags, "--json")
            explained = cli(root, "explain", "tests/test_parser.py", *flags, "--json")
            markdown = cli(root, *flags, "--markdown")
            staged = cli(root, "--follow-renames", "--json")
            self.assertEqual((index.read_bytes(), index.stat().st_mtime_ns), before)
            self.assertEqual(git(root, "status", "--porcelain", "-z"), status)

        for result in (review, explained, markdown, staged):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(review.stdout)
        self.assertEqual(report["changed"], ["src/flags.py", "src/parser.py"])
        self.assertEqual(report["previous_paths"], {"src/flags.py": ["src/parser.py"]})
        (suggestion,) = report["suggestions"]
        self.assertEqual(
            (suggestion["path"], suggestion["trigger"], suggestion["together"]),
            ("tests/test_parser.py", "src/flags.py", 4),
        )
        reason = json.loads(explained.stdout)
        self.assertEqual(reason["status"], "recommended")
        self.assertEqual(reason["suggestion"], suggestion)
        self.assertEqual(reason["previous_paths"], report["previous_paths"])
        self.assertIn(
            "Earlier paths for <code>src&#47;flags&#46;py</code> included "
            "<code>src&#47;parser&#46;py</code>.",
            markdown.stdout,
        )
        self.assertEqual(json.loads(staged.stdout)["changed"], [])

    def test_worktree_follows_staged_and_unstaged_moves_in_order(self) -> None:
        with demo_repository() as root:
            git(root, "restore", "--staged", "--worktree", "src/parser.py")
            git(root, "mv", "src/parser.py", "src/flags.py")
            (root / "src/flags.py").rename(root / "src/options.py")
            review = cli(root, "--worktree", "--follow-renames", "--json")
            staged = cli(root, "--follow-renames", "--json")
        for result in (review, staged):
            self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(review.stdout)
        self.assertEqual(
            report["previous_paths"],
            {"src/options.py": ["src/flags.py", "src/parser.py"]},
        )
        self.assertEqual(report["suggestions"][0]["trigger"], "src/options.py")
        self.assertEqual(
            json.loads(staged.stdout)["suggestions"][0]["trigger"], "src/flags.py"
        )

    def test_worktree_mode_validates_incompatible_options(self) -> None:
        with TemporaryDirectory() as temporary:
            for args in (
                ("--worktree", "--base", "main"),
                ("demo", "--worktree"),
                ("replay", "--worktree"),
            ):
                with self.subTest(args=args):
                    result = cli(Path(temporary), *args)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("--worktree", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
