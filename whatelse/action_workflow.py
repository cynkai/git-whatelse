"""Install the versioned GitHub Actions starter in a local working tree."""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, NewType

from . import __version__
from .repository import GitError, Repository

WORKFLOW_PATH: Final = Path(".github/workflows/companion-files.yml")
ActionSHA = NewType("ActionSHA", str)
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
        uses: cynkai/git-whatelse@@ACTION_REF@
        with:
          base: >-
            ${{ github.event.pull_request.base.sha || github.event.merge_group.base_sha
                || inputs.base || format('refs/remotes/origin/{0}', github.event.repository.default_branch) }}
          require-full-history: 'true'
          summary-notice: 'true'
"""
_STEP_TEMPLATE: Final = """- uses: cynkai/git-whatelse@@ACTION_REF@
  id: whatelse
  if: github.event_name == 'pull_request' || github.event_name == 'merge_group'
  with:
    head: ${{ github.event.pull_request.head.sha || github.event.merge_group.head_sha }}
    require-full-history: 'true'
    summary-notice: 'true'
"""


@dataclass(frozen=True, slots=True)
class WorkflowSetupError(Exception):
    path: Path
    reason: str

    def __str__(self) -> str:
        return f"{str(self.path)!a}: {self.reason}"


def _action_sha(value: str) -> ActionSHA:
    """Parse a full commit SHA before any repository or filesystem access."""
    if re.fullmatch(r"[0-9a-fA-F]{40}", value) is None:
        raise argparse.ArgumentTypeError(
            "expected a full 40-character hexadecimal commit SHA"
        )
    return ActionSHA(value.lower())


def workflow_text(
    *, action_sha: ActionSHA | None = None, suggestion_annotations: bool = False
) -> str:
    """Return the same release-pinned starter distributed in examples."""
    rendered = _WORKFLOW_TEMPLATE.replace("@ACTION_REF@", action_sha or f"v{__version__}")
    if suggestion_annotations:
        rendered += "          suggestion-annotations: 'true'\n"
    return rendered


def step_text(
    *, action_sha: ActionSHA | None = None, suggestion_annotations: bool = False
) -> str:
    """Return an unindented action step for an existing PR or merge queue job."""
    rendered = _STEP_TEMPLATE.replace("@ACTION_REF@", action_sha or f"v{__version__}")
    if suggestion_annotations:
        rendered += "    suggestion-annotations: 'true'\n"
    return rendered


def install_workflow(
    root: Path,
    *,
    action_sha: ActionSHA | None = None,
    suggestion_annotations: bool = False,
) -> Path:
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
            output.write(
                workflow_text(
                    action_sha=action_sha,
                    suggestion_annotations=suggestion_annotations,
                ).encode("utf-8")
            )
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
    parser.add_argument(
        "--action-sha",
        type=_action_sha,
        metavar="SHA",
        help="pin Git Whatelse to a trusted full commit SHA instead of the installed release tag",
    )
    parser.add_argument(
        "--suggestion-annotations",
        action="store_true",
        help="add file-line notices for suggested companion files to the workflow or step",
    )
    preview = parser.add_mutually_exclusive_group()
    preview.add_argument(
        "--print",
        action="store_true",
        dest="print_only",
        help="print the workflow without creating files; works outside a Git repository",
    )
    preview.add_argument(
        "--print-step",
        action="store_true",
        help="print a step for existing CI without creating files; keep your checkout and indent it under steps",
    )
    args = parser.parse_args(argv)
    if args.print_only or args.print_step:
        render = step_text if args.print_step else workflow_text
        sys.stdout.write(
            render(
                action_sha=args.action_sha,
                suggestion_annotations=args.suggestion_annotations,
            )
        )
        return 0
    try:
        repo = Repository.discover()
        destination = install_workflow(
            repo.root,
            action_sha=args.action_sha,
            suggestion_annotations=args.suggestion_annotations,
        )
    except (GitError, OSError, WorkflowSetupError) as error:
        detail = str(error)
        print(
            f"git whatelse init-action: {detail if detail.isprintable() else ascii(detail)}",
            file=sys.stderr,
        )
        return 2
    print(f"Created {WORKFLOW_PATH.as_posix()} in {str(destination.parents[2])!a}.")
    print("Review and commit the workflow, then open or update a pull request.")
    print("Find the report in Actions > Check companion files > Summary.")
    return 0
