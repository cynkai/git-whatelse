"""Check a wheel and standalone CLI on the current Git and Python runner."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from email.parser import BytesParser
from hashlib import sha256
from importlib.metadata import distribution
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError


class DistributionVerificationError(ValueError):
    """A release file or installed command failed a verification check."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise DistributionVerificationError(message)


@contextmanager
def _verified_archive(path: Path) -> Iterator[ZipFile]:
    """Check every member before using or installing a distribution."""
    try:
        with ZipFile(path) as archive:
            damaged_entry = archive.testzip()
            _require(
                damaged_entry is None,
                f"Invalid archive {path.name}: corrupt entry {damaged_entry!r}.",
            )
            yield archive
    except (BadZipFile, EOFError, ZlibError) as error:
        raise DistributionVerificationError(
            f"Invalid archive {path.name}: {error}"
        ) from error


def _require_matching_modules(wheel: ZipFile, standalone: ZipFile) -> None:
    """Compare package sources independently of archive layout and compression."""
    wheel_modules, standalone_modules = (
        sorted(
            (
                entry
                for entry in archive.infolist()
                if entry.filename.startswith("whatelse/")
                and entry.filename.endswith(".py")
            ),
            key=lambda entry: entry.filename,
        )
        for archive in (wheel, standalone)
    )
    _require(
        [entry.filename for entry in wheel_modules]
        == [entry.filename for entry in standalone_modules],
        "Wheel and standalone contain different whatelse Python modules.",
    )
    for wheel_entry, standalone_entry in zip(
        wheel_modules, standalone_modules, strict=True
    ):
        _require(
            wheel.read(wheel_entry) == standalone.read(standalone_entry),
            f"Source differs for {wheel_entry.filename} in the wheel and standalone.",
        )


def verify(directory: Path, release_tag: str | None) -> None:
    directory = directory.resolve()
    wheel_pattern = "git_whatelse-*-py3-none-any.whl"
    wheels = [wheel for wheel in directory.glob(wheel_pattern) if wheel.is_file()]
    _require(
        len(wheels) == 1,
        f"Expected exactly one {wheel_pattern}, found {len(wheels)}.",
    )
    (wheel,) = wheels
    standalone = directory / "git-whatelse.pyz"
    _require(standalone.is_file(), f"Missing standalone file {standalone.name}.")
    if release_tag is not None:
        manifest = directory / "SHA256SUMS"
        _require(
            manifest.is_file(), f"Missing release checksum manifest {manifest.name}."
        )
        checksums = "".join(
            f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
            for path in (standalone, wheel)
        )
        _require(
            manifest.read_text(encoding="ascii") == checksums,
            "Downloaded files do not match SHA256SUMS.",
        )

    with _verified_archive(wheel) as archive:
        (metadata_name,) = (
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        )
        metadata = BytesParser().parsebytes(archive.read(metadata_name))
        _require(metadata["License-Expression"] == "MIT", "Expected an MIT wheel.")
        _require(
            metadata.get_all("Requires-Dist") is None,
            "Wheel metadata declares runtime dependencies.",
        )
        license_name = metadata_name.removesuffix("METADATA") + "licenses/LICENSE"
        _require(
            license_name in archive.namelist(), f"Wheel is missing {license_name}."
        )
        wheel_version = metadata["Version"]
        if release_tag is not None:
            _require(
                release_tag == f"v{wheel_version}",
                f"Release tag {release_tag!r} does not match wheel version {wheel_version!r}.",
            )
        with _verified_archive(standalone) as standalone_archive:
            _require_matching_modules(archive, standalone_archive)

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
    installed = distribution("git-whatelse")
    _require(
        installed.version == wheel_version,
        f"Installed version {installed.version!r} does not match wheel version {wheel_version!r}.",
    )
    script_name = "git-whatelse.exe" if os.name == "nt" else "git-whatelse"
    scripts = [record for record in installed.files or () if record.name == script_name]
    _require(
        len(scripts) == 1,
        f"Expected one installed {script_name} in the wheel RECORD.",
    )
    console_command = [str(Path(str(scripts[0].locate())).resolve())]
    git_command = ["git", "whatelse"]
    archive_command = [sys.executable, str(standalone)]
    version = f"git whatelse {wheel_version}"
    with TemporaryDirectory(prefix="whatelse-distributions-") as cwd:
        archive_demo = json.loads(
            subprocess.check_output([*archive_command, "demo", "--json"], cwd=cwd)
        )
        archive_help = subprocess.check_output([*archive_command, "--help"], cwd=cwd)
        _require(
            archive_help.startswith(b"usage: git whatelse "),
            f"{standalone.name} did not report git whatelse usage.",
        )
        for command in (console_command, git_command, archive_command):
            actual_version = subprocess.check_output(
                [*command, "--version"], cwd=cwd, text=True
            ).strip()
            _require(
                actual_version == version,
                f"{' '.join(command)} reported {actual_version!r}. Expected {version!r}.",
            )
        for command, help_flag in ((console_command, "--help"), (git_command, "-h")):
            actual_demo = json.loads(
                subprocess.check_output([*command, "demo", "--json"], cwd=cwd)
            )
            _require(
                actual_demo == archive_demo,
                f"{' '.join(command)} demo output differs from {standalone.name}.",
            )
            actual_help = subprocess.check_output([*command, help_flag], cwd=cwd)
            _require(
                actual_help == archive_help,
                f"{' '.join(command)} help differs from {standalone.name}.",
            )
    print(f"Verified the wheel and standalone CLI for {version}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="directory with both distributions"
    )
    parser.add_argument("--release-tag", help="check the tag version and SHA256SUMS")
    args = parser.parse_args()
    try:
        verify(args.directory, args.release_tag)
    except DistributionVerificationError as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
