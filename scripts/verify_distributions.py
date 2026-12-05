"""Check a wheel and standalone CLI on the current Git and Python runner."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from email.parser import BytesParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def verify(directory: Path, release_tag: str | None) -> None:
    directory = directory.resolve()
    (wheel,) = directory.glob("git_whatelse-*-py3-none-any.whl")
    standalone = directory / "git-whatelse.pyz"
    if release_tag is not None:
        checksums = "".join(
            f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
            for path in (standalone, wheel)
        )
        assert (directory / "SHA256SUMS").read_text(encoding="ascii") == checksums, (
            "Downloaded files do not match SHA256SUMS."
        )

    with ZipFile(wheel) as archive:
        (metadata_name,) = (
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        )
        metadata = BytesParser().parsebytes(archive.read(metadata_name))
        assert metadata["License-Expression"] == "MIT"
        assert metadata.get_all("Requires-Dist") is None
        license_name = metadata_name.removesuffix("METADATA") + "licenses/LICENSE"
        assert license_name in archive.namelist()
    if release_tag is not None:
        assert release_tag == f"v{metadata['Version']}", (
            release_tag,
            metadata["Version"],
        )

    subprocess.check_call(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-index",
            "--no-deps",
            "--force-reinstall",
            str(wheel),
        ]
    )
    installed = ["git", "whatelse"]
    archive_command = [sys.executable, str(standalone)]
    version = f"git whatelse {metadata['Version']}"
    with TemporaryDirectory(prefix="whatelse-distributions-") as cwd:
        installed_demo = subprocess.check_output(
            [*installed, "demo", "--json"], cwd=cwd
        )
        archive_demo = subprocess.check_output(
            [*archive_command, "demo", "--json"], cwd=cwd
        )
        assert json.loads(installed_demo) == json.loads(archive_demo)
        for command in (installed, archive_command):
            actual_version = subprocess.check_output(
                [*command, "--version"], cwd=cwd, text=True
            ).strip()
            assert actual_version == version, (actual_version, version)
        installed_help = subprocess.check_output([*installed, "-h"], cwd=cwd)
        assert installed_help.startswith(b"usage: git whatelse ")
        assert installed_help == subprocess.check_output(
            [*archive_command, "--help"], cwd=cwd
        )
    print(f"Verified the wheel and standalone CLI for {version}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="directory with both distributions"
    )
    parser.add_argument("--release-tag", help="check the tag version and SHA256SUMS")
    args = parser.parse_args()
    verify(args.directory, args.release_tag)
