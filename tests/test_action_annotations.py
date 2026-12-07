import json
import os
import re
import subprocess
import sys
import unittest
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.action_summary import annotate_suggestions
from whatelse.action_annotations import (
    MAX_NOTICES,
    suggestion_notice,
    suggestion_notices,
)
from whatelse.analysis import Suggestion
from whatelse.demo import demo_environment, demo_repository
from whatelse.repository import GitError, Repository
from whatelse.review import Review

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "action_summary.py"


def suggestion(
    path: str, trigger: str = "src/parser.py", *, broader: bool = False
) -> Suggestion:
    return Suggestion(
        path=path,
        trigger=trigger,
        together=4,
        trigger_commits=5,
        candidate_commits=5,
        eligible_commits=10,
        confidence=0.8,
        lift=2.0,
        evidence=("a" * 40,),
        broader=broader,
    )


def local_environment() -> dict[str, str]:
    """Isolate Git and drop the variables of a CI run that runs these tests."""
    return {
        name: value
        for name, value in demo_environment().items()
        if not name.startswith("GITHUB_")
    }


def git(root: Path, env: dict[str, str], *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


@contextmanager
def working_directory(path: Path) -> Iterator[None]:
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


class SuggestionNoticeTests(unittest.TestCase):
    def test_notice_places_the_suggestion_on_its_trigger_line(self) -> None:
        # Given the demo suggestion and the first changed line of its trigger.
        notice = suggestion_notice(suggestion("tests/test_parser.py"), 3)
        # Then the notice names the file, the line and the evidence in one command.
        self.assertEqual(
            notice,
            "::notice file=src/parser.py,line=3,title=Git Whatelse::"
            "tests/test_parser.py changed with src/parser.py in 4/5 commits "
            "(80%25), 2.00x baseline. Check whether this change missed it.",
        )

    def test_reserved_characters_stay_inside_their_fields(self) -> None:
        # Given paths that contain the runner's separators and escape character.
        notice = suggestion_notice(
            suggestion("docs/50%, a:b.md", "src/x,line=9:y%.py"), 4
        )
        # Then no path can add a property or end the property list early.
        self.assertEqual(
            notice,
            "::notice file=src/x%2Cline=9%3Ay%25.py,line=4,title=Git Whatelse::"
            "docs/50%25, a:b.md changed with src/x,line=9:y%25.py in 4/5 commits "
            "(80%25), 2.00x baseline. Check whether this change missed it.",
        )
        # And a line break cannot start a second workflow command.
        notice = suggestion_notice(suggestion("a.md", "src/a\r\n::error::b.py"), 1)
        self.assertNotIn("\n", notice)
        self.assertNotIn("\r", notice)
        self.assertTrue(
            notice.startswith("::notice file=src/a%0D%0A%3A%3Aerror%3A%3Ab.py,")
        )

    def test_file_notice_without_a_line_marks_broader_suggestions(self) -> None:
        # Given a broader suggestion whose trigger has no line in the head.
        notice = suggestion_notice(
            suggestion("docs/tool.md", "bin/tool", broader=True), 0
        )
        # Then the notice annotates the file and keeps the broader label.
        self.assertEqual(
            notice,
            "::notice file=bin/tool,title=Git Whatelse::docs/tool.md changed with "
            "bin/tool in 4/5 commits (80%25), 2.00x baseline. Broader suggestion. "
            "Check whether this change missed it.",
        )


class SuggestionNoticesTests(unittest.TestCase):
    def test_each_trigger_is_located_once_in_rank_order(self) -> None:
        # Given two suggestions from one trigger and one from another.
        calls: list[str] = []

        def locate(path: str) -> int:
            calls.append(path)
            return {"src/a.py": 2, "src/b.py": 0}[path]

        ranked = [
            suggestion("tests/test_a.py", "src/a.py"),
            suggestion("docs/a.md", "src/a.py"),
            suggestion("tests/test_b.py", "src/b.py"),
        ]
        # When the Action renders the notices.
        notices, notes = suggestion_notices(ranked, locate, commit="c" * 40, limit=10)
        # Then Git runs once per trigger and the notices keep the ranking.
        self.assertEqual(calls, ["src/a.py", "src/b.py"])
        self.assertEqual(
            [
                re.match(r"::notice file=([^,]+)(?:,line=(\d+))?", n).groups()
                for n in notices
            ],
            [("src/a.py", "2"), ("src/a.py", "2"), ("src/b.py", None)],
        )
        self.assertEqual(
            [notice.split("::")[2].split(" ")[0] for notice in notices],
            ["tests/test_a.py", "docs/a.md", "tests/test_b.py"],
        )
        self.assertEqual(notes, [])

    def test_unannotatable_suggestions_are_counted_without_their_paths(self) -> None:
        # Given unprintable paths and a trigger that the annotated commit keeps.
        ranked = [
            suggestion("docs/\x1b[31mred.md"),
            suggestion("docs/a.md", "src/ line.py"),
            suggestion("docs/b.md", "src/kept.py"),
            suggestion("docs/c.md", "src/parser.py"),
        ]

        def locate(path: str) -> int | None:
            return None if path == "src/kept.py" else 3

        # When the Action renders the notices.
        notices, notes = suggestion_notices(ranked, locate, commit="c" * 40, limit=10)
        # Then only the annotatable suggestion remains, and the notes name no path.
        self.assertEqual(len(notices), 1)
        self.assertIn("docs/c.md changed with src/parser.py", notices[0])
        self.assertEqual(
            notes,
            [
                (
                    "Skipped annotating 2 suggestions whose paths have unprintable "
                    "characters."
                ),
                (
                    "Skipped annotating 1 suggestion: commit cccccccccccc does not "
                    "change the file it came from."
                ),
            ],
        )

    def test_limit_keeps_the_top_ranked_notices(self) -> None:
        # Given more suggestions than GitHub keeps notices for one step.
        ranked = [suggestion(f"docs/{rank:02d}.md") for rank in range(12)]
        # When the Action reserves one notice for the summary notice.
        notices, notes = suggestion_notices(
            ranked, lambda path: 3, commit="c" * 40, limit=MAX_NOTICES - 1
        )
        # Then the first nine suggestions keep their notices.
        self.assertEqual(
            [notice.split("::")[2].split(" ")[0] for notice in notices],
            [f"docs/{rank:02d}.md" for rank in range(9)],
        )
        self.assertEqual(
            notes,
            [
                (
                    "Annotated the first 9 of 12 suggestions. "
                    "GitHub keeps 10 notices from one step."
                )
            ],
        )
        # And skipped suggestions do not use up the limit.
        ranked = [suggestion("docs/\x00.md")] + ranked[:10]
        notices, notes = suggestion_notices(
            ranked, lambda path: 3, commit="c" * 40, limit=MAX_NOTICES
        )
        self.assertEqual(len(notices), 10)
        self.assertEqual(
            notes,
            ["Skipped annotating 1 suggestion whose path has unprintable characters."],
        )


class FirstChangedLineTests(unittest.TestCase):
    def test_lines_follow_the_head_side_of_each_change(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            env = demo_environment()
            git(root, env, "init", "-q", "--template=", "--initial-branch=main")
            lines = "".join(f"line {number}\n" for number in range(1, 11))
            files = {
                "b1.py": lines,
                "b[1].py": lines,
                "gone.txt": "one\ntwo\nthree\n",
                "top.txt": lines,
                "tail.txt": lines,
                "same.txt": "same\n",
                "header.txt": "first\n",
            }
            for name, text in files.items():
                (root / name).write_bytes(text.encode())
            (root / "data.bin").write_bytes(b"\x00\x01binary")
            git(root, env, "add", "--", ".")
            git(root, env, "commit", "-qm", "Base")
            base = git(root, env, "rev-parse", "HEAD")
            (root / "b1.py").write_bytes(lines.replace("line 7\n", "seven\n").encode())
            (root / "b[1].py").write_bytes(lines.replace("line 5\n", "five\n").encode())
            (root / "gone.txt").unlink()
            (root / "top.txt").write_bytes(lines.split("\n", 2)[2].encode())
            (root / "tail.txt").write_bytes(
                "".join(f"line {number}\n" for number in range(1, 9)).encode()
            )
            # The added line reads "+++ /dev/null" in the patch.
            (root / "header.txt").write_bytes(b"first\n++ /dev/null\n")
            (root / "data.bin").write_bytes(b"\x00\x02binary")
            (root / "new.txt").write_bytes(b"a\nb\n")
            (root / "empty.txt").write_bytes(b"")
            git(root, env, "add", "--all", "--", ".")
            git(root, env, "commit", "-qm", "Head")
            head = git(root, env, "rev-parse", "HEAD")
            repo = Repository.discover(root, env=env)
            expected = {
                "b1.py": 7,
                # As a glob, b[1].py would also match b1.py, whose patch comes first.
                "b[1].py": 5,
                "gone.txt": 0,
                "top.txt": 1,
                "tail.txt": 8,
                "same.txt": None,
                "header.txt": 2,
                "data.bin": 0,
                "new.txt": 1,
                "empty.txt": 0,
                "missing.txt": None,
            }
            for name, line in expected.items():
                with self.subTest(name=name):
                    self.assertEqual(
                        repo.first_changed_line(base, name, head_oid=head), line
                    )
            # The head must be a pinned commit, as for other committed reads.
            with self.assertRaises(GitError):
                repo.first_changed_line(base, "b1.py", head_oid="HEAD")


class AnnotateSuggestionsTests(unittest.TestCase):
    @contextmanager
    def merged_pull_request(
        self,
    ) -> Iterator[tuple[Path, dict[str, str], str, str, str]]:
        """Yield a test merge whose base moved the parser change down two lines."""
        with demo_repository() as root:
            env = demo_environment()
            git(root, env, "switch", "-q", "-c", "feature")
            git(root, env, "commit", "-qm", "Edit parser")
            head = git(root, env, "rev-parse", "HEAD")
            git(root, env, "switch", "-q", "main")
            source = root / "src" / "parser.py"
            source.write_bytes(
                b"# Parse flags.\n# Keep it small.\n" + source.read_bytes()
            )
            git(root, env, "commit", "-qam", "Add a header")
            base = git(root, env, "rev-parse", "HEAD")
            git(root, env, "merge", "-q", "--no-ff", "--no-edit", "feature")
            merge = git(root, env, "rev-parse", "HEAD")
            yield root, env, base, head, merge

    def annotate(
        self,
        root: Path,
        env: dict[str, str],
        review: Review,
        *,
        summary_notice: bool = False,
        **variables: str,
    ) -> tuple[list[str], list[str]]:
        stdout, stderr = StringIO(), StringIO()
        with (
            patch.dict(os.environ, {**local_environment(), **variables}, clear=True),
            working_directory(root),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            annotate_suggestions(review, summary_notice=summary_notice)
        return stdout.getvalue().splitlines(), stderr.getvalue().splitlines()

    def review(self, base: str, *paths: str, head: str | None = None) -> Review:
        return Review(
            scope="branch",
            history_tip=base,
            eligible_commits=10,
            shallow=False,
            changed=["src/parser.py"],
            suggestions=[suggestion(path) for path in paths],
            review_base=base,
            reviewed_head=head,
        )

    def test_pull_request_runs_annotate_the_pull_request_head(self) -> None:
        with (
            self.merged_pull_request() as (root, env, base, head, merge),
            TemporaryDirectory() as temporary,
        ):
            event = Path(temporary) / "event.json"
            event.write_text(
                json.dumps({"pull_request": {"number": 7, "head": {"sha": head}}}),
                encoding="utf-8",
            )
            review = self.review(base, "tests/test_parser.py", head=head)
            for name, reviewed in (
                ("pull_request", head),
                ("pull_request", merge),
                ("pull_request_target", head),
            ):
                with self.subTest(event=name, reviewed=reviewed):
                    # When a pull request run checked out GitHub's test merge.
                    stdout, stderr = self.annotate(
                        root,
                        env,
                        replace(review, reviewed_head=reviewed),
                        GITHUB_EVENT_NAME=name,
                        GITHUB_EVENT_PATH=str(event),
                        GITHUB_SHA=merge,
                    )
                    # Then the line is the one the pull request head changed.
                    self.assertEqual(len(stdout), 1)
                    self.assertTrue(
                        stdout[0].startswith("::notice file=src/parser.py,line=3,")
                    )
                    self.assertEqual(stderr, [])
            # And other events annotate GITHUB_SHA, where the base moved the line.
            stdout, stderr = self.annotate(
                root,
                env,
                replace(review, reviewed_head=merge),
                GITHUB_EVENT_NAME="push",
                GITHUB_SHA=merge,
            )
            self.assertTrue(stdout[0].startswith("::notice file=src/parser.py,line=5,"))
            self.assertEqual(stderr, [])

    def test_the_summary_notice_keeps_its_place_in_the_step_budget(self) -> None:
        with self.merged_pull_request() as (root, env, base, _head, merge):
            review = self.review(
                base, *(f"docs/{rank:02d}.md" for rank in range(12)), head=merge
            )
            for summary_notice, kept in ((False, 10), (True, 9)):
                with self.subTest(summary_notice=summary_notice):
                    stdout, stderr = self.annotate(
                        root,
                        env,
                        review,
                        summary_notice=summary_notice,
                        GITHUB_EVENT_NAME="push",
                        GITHUB_SHA=merge,
                    )
                    self.assertEqual(len(stdout), kept)
                    self.assertEqual(
                        stderr,
                        [
                            (
                                f"git whatelse action: Annotated the first {kept} "
                                "of 12 suggestions. GitHub keeps 10 notices from one "
                                "step."
                            )
                        ],
                    )

    def test_a_missing_commit_skips_annotations_with_one_note(self) -> None:
        with (
            self.merged_pull_request() as (root, env, base, _head, merge),
            TemporaryDirectory() as temporary,
        ):
            review = self.review(base, "tests/test_parser.py")
            event = Path(temporary) / "event.json"
            event.write_text(
                json.dumps({"pull_request": {"number": 7}}), encoding="utf-8"
            )
            cases = (
                (
                    {"GITHUB_EVENT_NAME": "push", "GITHUB_SHA": "0" * 40},
                    "Commit 000000000000 is not in the checkout. Set fetch-depth: 0 on actions/checkout.",
                ),
                ({"GITHUB_EVENT_NAME": "push"}, "The run has no commit to annotate."),
                (
                    {"GITHUB_EVENT_NAME": "push", "GITHUB_SHA": "HEAD"},
                    "The run has no commit to annotate.",
                ),
                (
                    {
                        "GITHUB_EVENT_NAME": "pull_request",
                        "GITHUB_EVENT_PATH": str(event),
                    },
                    "The run has no commit to annotate.",
                ),
            )
            for variables, reason in cases:
                with self.subTest(**variables):
                    stdout, stderr = self.annotate(root, env, review, **variables)
                    self.assertEqual(stdout, [])
                    self.assertEqual(
                        stderr,
                        [
                            f"git whatelse action: Skipped suggestion annotations. {reason!a}"
                        ],
                    )
            # A review without suggestions has nothing to annotate or explain.
            stdout, stderr = self.annotate(
                root, env, self.review(base), GITHUB_EVENT_NAME="push", GITHUB_SHA=merge
            )
            self.assertEqual((stdout, stderr), ([], []))


class ActionEntryPointTests(unittest.TestCase):
    def test_annotations_are_opt_in_and_follow_the_baseline_review(self) -> None:
        # Given the committed demo change and a policy candidate without tests.
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = demo_environment()
            git(root, env, "commit", "-qm", "Edit parser")
            env = local_environment()
            (root / "candidate.json").write_text(
                '{"exclude-suggestions":["tests/**"]}', encoding="utf-8"
            )
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            env.update(
                WHATELSE_BASE="HEAD~1",
                GITHUB_SHA=git(root, env, "rev-parse", "HEAD"),
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            notice = (
                "::notice file=src/parser.py,line=3,title=Git Whatelse::"
                "tests/test_parser.py changed with src/parser.py in 4/5 commits "
                "(80%25), 2.00x baseline. Check whether this change missed it."
            )
            for value, comparison, expected in (
                (None, "", []),
                ("", "", []),
                ("false", "", []),
                ("true", "", [notice]),
                ("true", '["candidate.json"]', [notice]),
            ):
                with self.subTest(value=value, comparison=comparison):
                    summary.write_bytes(b"")
                    output.write_bytes(b"")
                    active = {**env, "WHATELSE_COMPARE_POLICIES": comparison}
                    if value is not None:
                        active["WHATELSE_SUGGESTION_ANNOTATIONS"] = value
                    # When the actual Action entry point completes.
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=root,
                        env=active,
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    # Then only explicit true annotates the baseline suggestion.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.splitlines(), expected)
                    self.assertEqual(result.stderr, "")
                    self.assertIn("suggestion-count=1", output.read_text("utf-8"))

    def test_custom_head_keeps_the_review_without_misattributed_notices(self) -> None:
        # Given two parser changes, with the run reporting the earlier commit.
        with demo_repository() as root, TemporaryDirectory() as temporary:
            env = local_environment()
            base = git(root, env, "rev-parse", "HEAD")
            git(root, env, "commit", "-qm", "First parser change")
            event_head = git(root, env, "rev-parse", "HEAD")
            with (root / "src/parser.py").open("a", encoding="utf-8") as source:
                source.write("\n# Additional parser change\n")
            git(root, env, "commit", "-qam", "Later parser change")
            custom_head = git(root, env, "rev-parse", "HEAD")
            event = Path(temporary) / "event.json"
            event.write_text(
                json.dumps(
                    {"pull_request": {"number": 7, "head": {"sha": event_head}}}
                ),
                encoding="utf-8",
            )
            env.update(
                WHATELSE_BASE=base,
                WHATELSE_HEAD=custom_head,
                WHATELSE_SUGGESTION_ANNOTATIONS="true",
                GITHUB_SHA=event_head,
                GITHUB_EVENT_PATH=str(event),
                GITHUB_SERVER_URL="https://github.com",
                GITHUB_REPOSITORY="example/project",
            )
            for name in ("pull_request", "pull_request_target", "push"):
                with self.subTest(event=name):
                    summary = Path(temporary) / f"{name}.md"
                    output = Path(temporary) / f"{name}.txt"
                    # When the real Action reviews the explicit later commit.
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=root,
                        env={
                            **env,
                            "GITHUB_EVENT_NAME": name,
                            "GITHUB_STEP_SUMMARY": str(summary),
                            "GITHUB_OUTPUT": str(output),
                        },
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    # Then its review survives while no notice targets the other head.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "")
                    values = dict(
                        line.split("=", 1) for line in output.read_text().splitlines()
                    )
                    self.assertEqual(values["suggestion-count"], "1")
                    provenance = json.loads(values["review-provenance"])
                    self.assertEqual(provenance["reviewed_head"], custom_head)
                    self.assertEqual(
                        json.loads(values["suggested-paths"]), ["tests/test_parser.py"]
                    )
                    self.assertIn(custom_head, summary.read_text())
                    self.assertTrue(result.stderr)

    def test_invalid_input_preserves_existing_action_files(self) -> None:
        # Given existing Action files and malformed boolean input.
        with TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            output = Path(temporary) / "output.txt"
            summary.write_bytes(b"existing summary\n")
            output.write_bytes(b"existing=output\n")
            env = local_environment()
            env.update(
                WHATELSE_BASE="HEAD",
                GITHUB_STEP_SUMMARY=str(summary),
                GITHUB_OUTPUT=str(output),
            )
            for value in ("True", "1", " true", "true\n::error::injected"):
                with self.subTest(value=value):
                    # When the Action parses the input before any review writes.
                    result = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", str(SCRIPT)],
                        cwd=temporary,
                        env={**env, "WHATELSE_SUGGESTION_ANNOTATIONS": value},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    # Then validation fails without notices or file changes.
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(
                        "suggestion-annotations input must be true or false",
                        result.stderr,
                    )
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(summary.read_bytes(), b"existing summary\n")
                    self.assertEqual(output.read_bytes(), b"existing=output\n")


class ActionMetadataTests(unittest.TestCase):
    def test_the_input_is_off_by_default_and_reaches_the_script(self) -> None:
        text = (ROOT / "action.yml").read_text("utf-8")
        self.assertRegex(
            text,
            r"\n  suggestion-annotations:\n    description: [^\n]+\n"
            r"    required: false\n    default: 'false'\n",
        )
        self.assertIn(
            "WHATELSE_SUGGESTION_ANNOTATIONS: ${{ inputs.suggestion-annotations }}\n",
            text,
        )


if __name__ == "__main__":
    unittest.main()
