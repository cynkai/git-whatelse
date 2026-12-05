"""Benchmark output preserves the exact history and selected sample."""

import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from whatelse import __version__
from whatelse.demo import _git, demo_environment


class BenchmarkTests(unittest.TestCase):
    def test_report_identifies_resolved_history_and_each_sample(self) -> None:
        # Given: enough paired changes for both fixed benchmark windows.
        with TemporaryDirectory(prefix="whatelse-benchmark-") as temporary:
            root = Path(temporary)
            env = demo_environment()
            _git(root, env, "init", "--template=", "--initial-branch=main")
            commits = []
            for number in range(280):
                content = str(number)
                commits.append(
                    "commit refs/heads/main\n"
                    f"committer Benchmark <benchmark@example.invalid> {1700000000 + number} +0000\n"
                    f"data {len(content)}\n{content}\n"
                    f"M 100644 inline a.py\ndata {len(content)}\n{content}\n"
                    f"M 100644 inline b.py\ndata {len(content)}\n{content}\n\n"
                )
            subprocess.run(
                ["git", "fast-import", "--quiet"],
                cwd=root,
                env=env,
                input="".join(commits).encode("ascii"),
                check=True,
                capture_output=True,
            )
            tip = subprocess.check_output(
                ["git", "rev-parse", "HEAD~2"], cwd=root, env=env, text=True
            ).strip()
            for arguments, sample, offset in (
                ((), "evaluation", 0),
                (("--development",), "development", 60),
            ):
                with self.subTest(sample=sample):
                    # When: a symbolic revision selects an older pinned sample.
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "scripts.benchmark",
                            str(root),
                            "HEAD~2",
                            *arguments,
                        ],
                        cwd=Path(__file__).resolve().parents[1],
                        env=env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    # Then: the archived output identifies that exact sample.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(
                        f"git-whatelse {__version__} benchmark", result.stdout
                    )
                    self.assertIn(
                        f"History tip {tip} (277 historical commits; limit 1200; shallow no).",
                        result.stdout,
                    )
                    self.assertIn(
                        f"Sample {sample}: 60 trials; 150 earlier first-parent commits "
                        f"per trial; eligible-trial offset {offset}.",
                        result.stdout,
                    )
