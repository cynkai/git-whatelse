import subprocess
import sys
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

VERIFIER = Path(__file__).resolve().parents[1] / "scripts" / "verify_distributions.py"


class VerifyDistributionsTests(unittest.TestCase):
    def test_optimized_verifier_rejects_bad_checksums_and_wrong_version(self) -> None:
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            standalone = directory / "git-whatelse.pyz"
            standalone.write_bytes(b"standalone fixture")
            wheel = directory / "git_whatelse-0.1.0-py3-none-any.whl"
            with ZipFile(wheel, "w") as archive:
                archive.writestr(
                    "git_whatelse-0.1.0.dist-info/METADATA",
                    "Name: git-whatelse\nVersion: 0.1.0\nLicense-Expression: MIT\n",
                )
                archive.writestr(
                    "git_whatelse-0.1.0.dist-info/licenses/LICENSE", "license fixture"
                )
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
