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
    def test_rejects_corrupt_archives_before_installing(self) -> None:
        for artifact in ("wheel", "standalone"):
            for damage in ("truncated", "license_crc"):
                with (
                    self.subTest(artifact=artifact, damage=damage),
                    TemporaryDirectory() as temporary,
                ):
                    directory = Path(temporary)
                    wheel = directory / "git_whatelse-0.1.0-py3-none-any.whl"
                    standalone = directory / "git-whatelse.pyz"
                    _write_wheel_fixture(wheel)
                    with ZipFile(standalone, "w") as archive:
                        archive.writestr("LICENSE", "license fixture")
                        archive.writestr(
                            "whatelse/replay_markdown.py", "heading = 'Replay'\n"
                        )
                    damaged = wheel if artifact == "wheel" else standalone
                    original = damaged.read_bytes()
                    damaged.write_bytes(
                        original[:-22]
                        if damage == "truncated"
                        else original.replace(b"license fixture", b"licensE fixture")
                    )

                    with (
                        patch(
                            "scripts.verify_distributions.subprocess.check_call",
                            side_effect=AssertionError(
                                "Installer ran before archive integrity verification"
                            ),
                        ),
                        self.assertRaisesRegex(
                            DistributionVerificationError, damaged.name
                        ),
                    ):
                        verify(directory, release_tag=None)

                    result = subprocess.run(
                        [sys.executable, "-O", str(VERIFIER), str(directory)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(damaged.name, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_reports_incomplete_or_ambiguous_artifact_downloads(self) -> None:
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            wheel = directory / "git_whatelse-0.1.0-py3-none-any.whl"
            extra = directory / "git_whatelse-0.2.0-py3-none-any.whl"
            standalone = directory / "git-whatelse.pyz"
            wheels = "Expected exactly one git_whatelse-*-py3-none-any.whl"

            def check(message: str) -> None:
                result = subprocess.run(
                    [
                        sys.executable,
                        "-O",
                        str(VERIFIER),
                        str(directory),
                        "--release-tag",
                        "v0.1.0",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(result.stdout, "")

            check(f"{wheels}, found 0.")
            wheel.touch()
            extra.touch()
            check(f"{wheels}, found 2.")
            extra.unlink()
            check("Missing standalone file git-whatelse.pyz.")
            standalone.touch()
            check("Missing release checksum manifest SHA256SUMS.")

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
