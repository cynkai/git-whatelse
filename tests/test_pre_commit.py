import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from whatelse.demo import demo_environment

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "git-whatelse"
# Keys accepted in a pre-commit hook manifest.
MANIFEST_KEYS = {
    "id",
    "name",
    "entry",
    "language",
    "alias",
    "files",
    "exclude",
    "types",
    "types_or",
    "exclude_types",
    "additional_dependencies",
    "args",
    "always_run",
    "fail_fast",
    "pass_filenames",
    "description",
    "language_version",
    "log_file",
    "minimum_pre_commit_version",
    "require_serial",
    "stages",
    "verbose",
}


def manifest() -> list[dict[str, str]]:
    """Read the flat hook manifest without a YAML dependency."""
    hooks: list[dict[str, str]] = []
    text = (ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    for line in text.splitlines():
        match = re.fullmatch(r"(- |  )([a-z_]+): (\S.*)", line)
        if match is None:
            raise AssertionError(f"Unexpected manifest line {line!r}")
        marker, key, value = match.groups()
        if marker == "- ":
            hooks.append({})
        hooks[-1][key] = value
    return hooks


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        env=demo_environment(),
        check=False,
        capture_output=True,
        text=True,
    )


class PreCommitTests(unittest.TestCase):
    def test_manifest_runs_the_packaged_cli_once_per_commit(self) -> None:
        (hook,) = manifest()
        self.assertLessEqual(hook.keys(), MANIFEST_KEYS)
        scripts = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'\n{hook["entry"]} = "whatelse.cli:main"\n', scripts)
        self.assertEqual(
            {key: hook[key] for key in ("id", "language", "stages")},
            {"id": "git-whatelse", "language": "python", "stages": "[pre-commit]"},
        )
        # Report every commit, without file names as extra arguments.
        for key in ("always_run", "verbose"):
            self.assertEqual(hook[key], "true")
        self.assertEqual(hook["pass_filenames"], "false")
        # Stage names such as pre-commit need pre-commit 3.2.0 or later.
        self.assertEqual(hook["minimum_pre_commit_version"], "'3.2.0'")

    def test_git_hook_reviews_the_paths_each_commit_records(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)

            def edit(*paths: str) -> None:
                for name in paths:
                    path = root / name
                    path.parent.mkdir(exist_ok=True)
                    with path.open("a", encoding="utf-8") as stream:
                        stream.write(f"change {name}\n")

            def commit(*args: str) -> subprocess.CompletedProcess[str]:
                return git(root, "commit", "-q", "-m", "Record edits", *args)

            git(root, "init", "-q", "-b", "main", "--template=")
            for paths in (
                ("README",),
                *(("src/parser.py", "tests/test_parser.py"),) * 3,
                *(("NEWS",),) * 2,
            ):
                edit(*paths)
                git(root, "add", "-A")
                commit()
            hook = root / ".git" / "hooks" / "pre-commit"
            hook.parent.mkdir()
            python = Path(sys.executable).as_posix()
            hook.write_text(
                f'#!/bin/sh\nexec "{python}" "{LAUNCHER.as_posix()}" --json\n',
                encoding="utf-8",
            )
            hook.chmod(0o755)

            edit("src/parser.py", "docs/notes.md")
            git(root, "add", "docs/notes.md")
            partial = commit("--", "src/parser.py")
            left_staged = git(root, "diff", "--cached", "--name-only").stdout
            all_tracked = commit("-a")
            (root / ".whatelse.json").write_text('{"top": 0}', encoding="utf-8")
            edit("README")
            invalid = commit("-a")
            head = git(root, "log", "-1", "--format=%s", "--name-only").stdout

        for result in (partial, all_tracked):
            self.assertEqual(result.returncode, 0, result.stderr)
        # Git sends hook output to standard error.
        first = json.loads(partial.stderr)
        second = json.loads(all_tracked.stderr)
        self.assertEqual(first["changed"], ["src/parser.py"])
        self.assertEqual(
            [row["path"] for row in first["suggestions"]], ["tests/test_parser.py"]
        )
        self.assertEqual(left_staged, "docs/notes.md\n")
        self.assertEqual(second["changed"], ["docs/notes.md"])
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("top must be positive", invalid.stderr)
        self.assertEqual(head, "Record edits\n\ndocs/notes.md\n")


if __name__ == "__main__":
    unittest.main()
