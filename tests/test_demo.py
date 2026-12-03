import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from whatelse.demo import demo_environment, demo_repository


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=root,
        env=demo_environment(),
        text=True,
    ).strip()


class DemoTests(unittest.TestCase):
    def test_history_and_staged_edit(self) -> None:
        with demo_repository() as root:
            self.assertEqual(git(root, "status", "--porcelain"), "M  src/parser.py")
            ids = git(root, "rev-list", "--min-parents=1", "HEAD").splitlines()
            changes = [
                set(git(root, "diff", "--name-only", oid + "^", oid).splitlines())
                for oid in ids
            ]
            parser = "src/parser.py"
            tests = "tests/test_parser.py"
            self.assertEqual(len(ids), 10)
            self.assertEqual(sum(parser in files for files in changes), 5)
            self.assertEqual(sum(tests in files for files in changes), 4)
            self.assertEqual(sum({parser, tests} <= files for files in changes), 4)
        self.assertFalse(root.exists())

    def test_keeps_caller_git_environment_outside_fixture(self) -> None:
        with demo_repository() as normal:
            expected = git(normal, "rev-parse", "HEAD")

        with TemporaryDirectory() as temporary:
            scratch = Path(temporary)
            outside = scratch / "outside.git"
            config = scratch / "gitconfig"
            config.write_bytes(
                b"[commit]\n    gpgSign = true\n[core]\n    autocrlf = true\n"
            )
            variables = {
                "GIT_DIR": str(outside),
                "GIT_CONFIG_GLOBAL": str(config),
                "GIT_INDEX_FILE": str(scratch / "index"),
                "GIT_AUTHOR_NAME": "Other Author",
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "init.defaultObjectFormat",
                "GIT_CONFIG_VALUE_0": "sha256",
            }
            with patch.dict(os.environ, variables), demo_repository() as isolated:
                self.assertEqual(git(isolated, "rev-parse", "HEAD"), expected)
            self.assertEqual(list(scratch.iterdir()), [config])
