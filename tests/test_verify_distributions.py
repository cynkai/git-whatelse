import subprocess
import sys
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from scripts.verify_distributions import DistributionVerificationError, verify

VERIFIER = Path(__file__).resolve().parents[1] / "scripts" / "verify_distributions.py"


def _write_wheel_fixture(wheel: Path) -> None:
    with ZipFile(wheel, "w") as archive:
        archive.writestr(
            "git_whatelse-0.1.0.dist-info/METADATA",
            "Name: git-whatelse\nVersion: 0.1.0\nLicense-Expression: MIT\n",
        )
        archive.writestr(
            "git_whatelse-0.1.0.dist-info/licenses/LICENSE", "license fixture"
        )
        archive.writestr("whatelse/replay_markdown.py", "heading = 'Replay'\n")


class VerifyDistributionsTests(unittest.TestCase):
    def test_optimized_verifier_rejects_bad_checksums_and_wrong_version(self) -> None:
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            standalone = directory / "git-whatelse.pyz"
            standalone.write_bytes(b"standalone fixture")
            wheel = directory / "git_whatelse-0.1.0-py3-none-any.whl"
            _write_wheel_fixture(wheel)
            checksums = "".join(
                f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
                for path in (standalone, wheel)
            )

            for manifest, tag, message in (
                (
                    "bad checksum\n",
                    "v0.1.0",
                    "Downloaded files do not match SHA256SUMS",
                ),
                (checksums, "v0.2.0", "does not match wheel version"),
            ):
                with self.subTest(tag=tag):
                    (directory / "SHA256SUMS").write_text(manifest, encoding="ascii")
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-O",
                            str(VERIFIER),
                            str(directory),
                            "--release-tag",
                            tag,
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_rejects_different_packaged_modules_before_installing(self) -> None:
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            standalone = directory / "git-whatelse.pyz"
            wheel = directory / "git_whatelse-0.1.0-py3-none-any.whl"
            _write_wheel_fixture(wheel)

            for name, source, message in (
                (
                    "whatelse/replay_markdown.py",
                    "heading = 'Replay diagnostics'\n",
                    r"Source differs for whatelse/replay_markdown\.py",
                ),
                (
                    "whatelse/other.py",
                    "heading = 'Replay'\n",
                    "contain different whatelse Python modules",
                ),
            ):
                with self.subTest(module=name):
                    with ZipFile(standalone, "w") as archive:
                        archive.writestr(name, source)

                    with (
                        patch(
                            "scripts.verify_distributions.subprocess.check_call",
                            side_effect=AssertionError(
                                "Installer ran before module verification"
                            ),
                        ),
                        self.assertRaisesRegex(DistributionVerificationError, message),
                    ):
                        verify(directory, release_tag=None)
