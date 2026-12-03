"""Path changes returned by Git's NUL-framed name-status format."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PathChange:
    kind: str
    path: str
    old_path: str | None = None


@dataclass(frozen=True, slots=True)
class ChangeCommit:
    oid: str
    changes: tuple[PathChange, ...]


def parse_changes(raw: bytes) -> tuple[PathChange, ...]:
    """Decode statuses and preserve paths including tabs, newlines and raw bytes."""
    fields = iter(raw.removesuffix(b"\0").split(b"\0")) if raw else iter(())
    changes: list[PathChange] = []
    for status in fields:
        path = os.fsdecode(next(fields))
        if status == b"R100":
            changes.append(PathChange("R", os.fsdecode(next(fields)), path))
        else:
            changes.append(PathChange(status.decode("ascii"), path))
    return tuple(changes)
