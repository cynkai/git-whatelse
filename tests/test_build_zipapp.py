import errno
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from scripts.build_zipapp import build


class BuildZipappTests(unittest.TestCase):
    def test_write_failure_preserves_the_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "git-whatelse.pyz"
            previous = b"previous build"
            output.write_bytes(previous)

            with (
                patch.object(
                    ZipFile, "writestr", side_effect=OSError(errno.ENOSPC, "disk full")
                ),
                self.assertRaises(OSError),
            ):
                build(output)

            self.assertEqual(output.read_bytes(), previous)
            self.assertEqual(list(output.parent.iterdir()), [output])
