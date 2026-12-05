"""Match unambiguous worktree moves without invoking Git content filters."""

from __future__ import annotations

import hashlib
import os
import stat
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path

from .git_changes import PathChange


def _relative_parts(path: str) -> tuple[str, ...] | None:
    parts = tuple(path.split("/"))
    if (
        any(part in {"", ".", ".."} for part in parts)
        or "\0" in path
        or (os.name == "nt" and (":" in path or "\\" in path))
    ):
        return None
    return parts


def _candidate_path(root: Path, parts: tuple[str, ...]) -> Path | None:
    """Reject symlink parents, including links to another in-repository path."""
    parent = root
    for part in parts[:-1]:
        parent /= part
        if not stat.S_ISDIR(parent.lstat().st_mode):
            return None
    if not parent.resolve(strict=True).is_relative_to(root):
        return None
    return parent / parts[-1]


def _identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_size,
        info.st_mtime_ns,
    )


def _unchanged(before: os.stat_result, after: os.stat_result) -> bool:
    # On Windows, path and descriptor calls can report different change times.
    return (
        _identity(before) == _identity(after)
        and before.st_ctime_ns == after.st_ctime_ns
    )


def _blob_hashes(
    root: Path, parts: tuple[str, ...], sizes: Mapping[int, set[int]]
) -> tuple[str, ...]:
    """Stream a stable regular file, bounded by its initial relevant size."""
    try:
        path = _candidate_path(root, parts)
        if path is None:
            return ()
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_size not in sizes:
            return ()
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(
                before
            ):
                return ()
            if _candidate_path(root, parts) != path:
                return ()
            if not _unchanged(before, path.lstat()):
                return ()
            hashes = [
                hashlib.new("sha1" if length == 40 else "sha256", usedforsecurity=False)
                for length in sorted(sizes[before.st_size])
            ]
            for digest in hashes:
                digest.update(f"blob {before.st_size}\0".encode("ascii"))
            remaining = before.st_size
            while remaining:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    return ()
                remaining -= len(chunk)
                for digest in hashes:
                    digest.update(chunk)
            if stream.read(1) or not _unchanged(opened, os.fstat(stream.fileno())):
                return ()
            if _candidate_path(root, parts) != path:
                return ()
            if not _unchanged(before, path.lstat()):
                return ()
            return tuple(digest.hexdigest() for digest in hashes)
    except (OSError, RuntimeError):
        return ()


def find_worktree_moves(
    root: Path,
    deleted_blobs: Mapping[str, tuple[str, int]],
    added_paths: set[str],
) -> tuple[PathChange, ...]:
    """Return exact raw-byte moves with one source and destination per blob."""
    sources: dict[str, list[str]] = defaultdict(list)
    for source, (oid, _) in deleted_blobs.items():
        if _relative_parts(source) is not None:
            sources[oid].append(source)
    unique_sources = {
        oid: paths[0] for oid, paths in sources.items() if len(paths) == 1
    }
    if not unique_sources or not added_paths:
        return ()
    sizes: dict[int, set[int]] = defaultdict(set)
    for source in unique_sources.values():
        oid, size = deleted_blobs[source]
        sizes[size].add(len(oid))
    try:
        resolved_root = root.resolve(strict=True)
    except (OSError, RuntimeError):
        return ()
    destinations: dict[str, list[str]] = defaultdict(list)
    for destination in sorted(added_paths):
        parts = _relative_parts(destination)
        if parts is None:
            continue
        for oid in _blob_hashes(resolved_root, parts, sizes):
            if oid in unique_sources:
                destinations[oid].append(destination)
    return tuple(
        sorted(
            (
                PathChange("R", paths[0], unique_sources[oid])
                for oid, paths in destinations.items()
                if len(paths) == 1
            ),
            key=lambda change: change.path,
        )
    )
