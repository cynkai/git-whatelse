"""Build the standalone CLI from package sources using Python's standard library."""

from __future__ import annotations

import argparse
import stat
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory


def build(output: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    files = {
        "__main__.py": b"from whatelse.cli import main\nraise SystemExit(main())\n",
        "LICENSE": (root / "LICENSE").read_bytes(),
    }
    for path in sorted((root / "whatelse").glob("*.py")):
        files[f"whatelse/{path.name}"] = path.read_bytes()
    output.parent.mkdir(parents=True, exist_ok=True)
    destination = output.resolve()
    with TemporaryDirectory(
        prefix=".whatelse-build-", dir=destination.parent
    ) as directory:
        staged = Path(directory) / "git-whatelse.pyz"
        with staged.open("wb") as handle:
            handle.write(b"#!/usr/bin/env python3\n")
            with zipfile.ZipFile(handle, "w") as archive:
                for name, data in files.items():
                    entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    entry.create_system = 3
                    entry.external_attr = (stat.S_IFREG | 0o644) << 16
                    archive.writestr(entry, data)
        staged.chmod(0o755)
        staged.replace(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="destination .pyz file")
    build(parser.parse_args().output)
