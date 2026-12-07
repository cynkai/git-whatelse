"""Install the versioned GitHub Actions starter in a local working tree."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from . import __version__
from .repository import GitError, Repository

WORKFLOW_PATH: Final = Path(".github/workflows/companion-files.yml")
_WORKFLOW_TEMPLATE: Final = """name: Check companion files

on:
  pull_request:
  merge_group:
    types: [checks_requested]
  workflow_dispatch:
    inputs:
      base:
        description: "Base ref or commit (leave blank to use the default branch)"
        required: false
        type: string

permissions:
  contents: read

jobs:
  review:
    name: Review companion files
    runs-on: ubuntu-latest
    steps:
      - name: Check out the reviewed commit
        uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803 # v6
        with:
          ref: ${{ github.event.pull_request.head.sha || github.event.merge_group.head_sha || github.sha }}
          fetch-depth: 0
          persist-credentials: false
      - name: Review companion files
        uses: cynkai/git-whatelse@v@VERSION@
        with:
          base: >-
            ${{ github.event.pull_request.base.sha || github.event.merge_group.base_sha
                || inputs.base || format('refs/remotes/origin/{0}', github.event.repository.default_branch) }}
          require-full-history: 'true'
          summary-notice: 'true'
"""


@dataclass(frozen=True, slots=True)
class WorkflowSetupError(Exception):
    path: Path
    reason: str

    def __str__(self) -> str:
        return f"{ascii(str(self.path))}: {self.reason}"


def workflow_text() -> str:
    """Return the same release-pinned starter distributed in examples."""
    return _WORKFLOW_TEMPLATE.replace("@VERSION@", __version__)


def install_workflow(root: Path) -> Path:
    """Create the starter exclusively without following destination symlinks."""
    directory = root.resolve()
    for component in WORKFLOW_PATH.parent.parts:
        directory /= component
        if directory.is_symlink() or directory.resolve() != directory:
            raise WorkflowSetupError(
                directory,
                "refusing a redirected directory; use a real directory inside the repository",
            )
        directory.mkdir(exist_ok=True)
    destination = directory / WORKFLOW_PATH.name
    try:
        output = destination.open("xb")
    except FileExistsError as error:
        raise WorkflowSetupError(
            destination,
            "already exists; review it and rename or remove it before retrying",
        ) from error
    try:
        with output:
            output.write(workflow_text().encode("utf-8"))
    except OSError:
        destination.unlink(missing_ok=True)
        raise
    return destination


def run(argv: Sequence[str]) -> int:
    """Handle setup independently of review flags and repository policy."""
    parser = argparse.ArgumentParser(
        prog="git whatelse init-action",
        description=(
            "Create .github/workflows/companion-files.yml in this Git working tree "
            "for the installed release, without overwriting an existing file."
        ),
        epilog="No network access is needed. Review and commit the file, then open or update a pull request.",
    )
    parser.parse_args(argv)
    try:
        repo = Repository.discover()
        destination = install_workflow(repo.root)
    except (GitError, OSError, WorkflowSetupError) as error:
        detail = str(error)
        print(
            f"git whatelse init-action: {detail if detail.isprintable() else ascii(detail)}",
            file=sys.stderr,
        )
        return 2
    print(f"Created {WORKFLOW_PATH.as_posix()} in {ascii(str(destination.parents[2]))}.")
    print("Review and commit the workflow, then open or update a pull request.")
    print("Find the report in Actions > Check companion files > Summary.")
    return 0
