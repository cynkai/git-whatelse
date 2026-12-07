"""Read Git path lists and first-parent history without checking out files."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from .analysis import Commit
from .git_changes import ChangeCommit, PathChange, parse_changes
from .worktree_renames import find_worktree_moves


class GitError(Exception):
    """A repository could not be read or a revision could not be resolved."""


class PartialClonePolicyError(GitError):
    """The target policy blob is absent in a partial clone."""


class AmbiguousMergeBaseError(GitError):
    """The reviewed commits have several equally valid merge bases."""


class MissingMergeBaseError(GitError):
    """The reviewed commits have no merge base in the available history."""

    def __init__(self, detail: str, *, shallow: bool) -> None:
        super().__init__(detail)
        self.shallow = shallow


POLICY_PATH: Final = ".whatelse.json"
POLICY_MAX_BYTES: Final = 64 * 1024


def read_policy_file(path: Path, *, label: str) -> bytes | None:
    """Read a bounded regular policy file, returning None if it is missing."""
    try:
        before = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise GitError(f"Could not inspect {label}: {exc}") from exc
    if not stat.S_ISREG(before.st_mode):
        raise GitError(f"{label} must be a regular file, without a symlink.")
    if before.st_size > POLICY_MAX_BYTES:
        raise GitError(f"{label} exceeds the 65536-byte size limit.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            current = path.lstat()
            if (
                not stat.S_ISREG(opened.st_mode)
                or not stat.S_ISREG(current.st_mode)
                or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino)
                or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)
            ):
                raise GitError(f"{label} changed while it was being opened.")
            data = stream.read(POLICY_MAX_BYTES + 1)
    except OSError as exc:
        raise GitError(f"Could not read {label}: {exc}") from exc
    if len(data) > POLICY_MAX_BYTES:
        raise GitError(f"{label} exceeds the 65536-byte size limit.")
    return data


def _paths(raw: bytes) -> set[str]:
    return {os.fsdecode(path) for path in raw.split(b"\0") if path}


def _pinned_treeish(oid: str | None) -> str:
    """Accept a pinned full object ID or let Git resolve the default HEAD."""
    if oid is None:
        return "HEAD"
    if len(oid) not in (40, 64) or any(char not in "0123456789abcdef" for char in oid):
        raise GitError("Expected a full Git object ID for the reviewed tree.")
    return oid


_DIFF_OPTIONS = (
    "--name-only",
    "-z",
    "--no-color",
    "--no-relative",
    "--no-renames",
    "--no-ext-diff",
    "--no-textconv",
    "--ignore-submodules=none",
)

_RENAME_OPTIONS = (
    *_DIFF_OPTIONS[1:],
    "--name-status",
    "--find-renames=100%",
)

_PATCH_OPTIONS = (
    "--unified=0",
    "--no-color",
    "--no-relative",
    "--no-renames",
    "--no-ext-diff",
    "--no-textconv",
    "--ignore-submodules=none",
)

# The new-side start and length of a patch hunk. A missing length means one line.
_HUNK_HEADER: Final = re.compile(rb"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True, slots=True)
class WorktreeSnapshot:
    changed: set[str]
    unstaged_deleted: set[str]
    untracked: set[str]
    intent_to_add: set[str] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class Repository:
    root: Path
    env: Mapping[str, str] | None = field(default=None, repr=False, compare=False)

    def _git(
        self,
        *args: str,
        allow_missing: bool = False,
        input_data: bytes | None = None,
        literal_paths: bool = False,
    ) -> subprocess.CompletedProcess[bytes]:
        command = [
            "git",
            "--no-pager",
            "--no-optional-locks",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "log.follow=false",
            "-c",
            # Git for Windows also recognizes /dev/null as the null device.
            "diff.orderFile=/dev/null",
            *args,
        ]
        environment = dict(os.environ if self.env is None else self.env)
        # Older Git versions can implicitly fetch missing trees from a partial clone.
        environment.update(
            GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0"
        )
        if literal_paths:
            environment.update(
                GIT_LITERAL_PATHSPECS="1",
                GIT_GLOB_PATHSPECS="0",
                GIT_NOGLOB_PATHSPECS="0",
                GIT_ICASE_PATHSPECS="0",
            )
        try:
            result = subprocess.run(
                command,
                cwd=self.root,
                env=environment,
                check=False,
                capture_output=True,
                input=input_data,
            )
        except OSError as exc:
            raise GitError(f"Could not run Git: {exc}") from exc
        if result.returncode and not (allow_missing and result.returncode == 1):
            detail = result.stderr.decode(errors="replace").strip()
            raise GitError(
                detail or f"git {args[0]} exited with status {result.returncode}"
            )
        return result

    @classmethod
    def discover(
        cls,
        cwd: Path | None = None,
        *,
        env: Mapping[str, str] | None = None,
        allow_bare: bool = False,
    ) -> Repository:
        """Find a worktree or, for committed-object operations, a bare repository."""
        location = cls(cwd or Path.cwd(), env)
        try:
            raw = location._git("rev-parse", "--show-toplevel").stdout
        except GitError:
            if not allow_bare:
                raise
            bare, _, raw = location._git(
                "rev-parse", "--is-bare-repository", "--absolute-git-dir"
            ).stdout.partition(b"\n")
            if bare != b"true":
                raise
        root = Path(os.fsdecode(raw.removesuffix(b"\n")))
        environment = os.environ if env is None else env
        # Git resolves these overrides from the caller's directory. Later
        # commands run at the discovered root so all paths are repository-relative.
        overrides = {
            name: str((location.root / value).absolute())
            for name in (
                "GIT_DIR",
                "GIT_WORK_TREE",
                "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY",
            )
            if (value := environment.get(name)) and not Path(value).is_absolute()
        }
        if overrides:
            env = {**environment, **overrides}
        return cls(root, env)

    def resolve_revision(self, revision: str) -> str:
        """Resolve a revision or tag to its full commit object ID."""
        if not revision or "\0" in revision:
            raise GitError("Expected a Git revision.")
        result = self._git(
            "rev-parse",
            "--verify",
            "--quiet",
            "--end-of-options",
            revision + "^{commit}",
            allow_missing=True,
        )
        if result.returncode:
            raise GitError(
                f"Could not resolve {revision!r} to a commit. "
                "Check the name, or fetch it if it exists only on a remote."
            )
        return result.stdout.decode("ascii").strip()

    def head(self) -> str | None:
        result = self._git(
            "rev-parse", "--verify", "--quiet", "HEAD^{commit}", allow_missing=True
        )
        return None if result.returncode else result.stdout.decode("ascii").strip()

    def local_policy(self) -> bytes | None:
        """Read a bounded regular policy file at the working-tree root."""
        return read_policy_file(self.root / POLICY_PATH, label=POLICY_PATH)

    def branch_policy(self, ref: str) -> tuple[str, bytes | None]:
        """Read policy from the target ref itself, independent of the checkout."""
        revision = self.resolve_revision(ref)
        raw = self._git(
            "ls-tree",
            "-z",
            "--full-tree",
            revision,
            "--",
            POLICY_PATH,
            literal_paths=True,
        ).stdout
        if not raw:
            return revision, None
        entry, separator, path = raw.removesuffix(b"\0").partition(b"\t")
        fields = entry.split()
        if (
            not separator
            or path != POLICY_PATH.encode()
            or len(fields) != 3
            or fields[0] not in (b"100644", b"100755")
            or fields[1] != b"blob"
        ):
            raise GitError(f"{POLICY_PATH} at {revision} must be a regular file.")
        oid = fields[2]
        object_size = self._git(
            "cat-file", "--batch-check=%(objectsize)", input_data=oid + b"\n"
        ).stdout.strip()
        if object_size == oid + b" missing":
            label = f"{POLICY_PATH} at {revision}"
            if self.partial_clone():
                raise PartialClonePolicyError(
                    f"{label}: Policy blob is missing from this partial clone. "
                    "Use an unfiltered clone or pass --no-config to skip shared policy."
                )
            raise GitError(
                f"{label}: Policy blob is missing from the local object database. "
                "Restore the object or use a complete checkout."
            )
        if not object_size.isdigit():
            raise GitError(f"Could not read the size of {POLICY_PATH} at {revision}.")
        size = int(object_size)
        if size > POLICY_MAX_BYTES:
            raise GitError(f"{POLICY_PATH} exceeds the 65536-byte size limit.")
        data = self._git("cat-file", "blob", oid.decode("ascii")).stdout
        if len(data) != size:
            raise GitError(f"{POLICY_PATH} changed while it was being read.")
        return revision, data

    def shallow(self) -> bool:
        return (
            self._git("rev-parse", "--is-shallow-repository").stdout.strip() == b"true"
        )

    def partial_clone(self) -> bool:
        """Check the local promisor configuration without fetching objects."""
        legacy = self._git(
            "config", "--local", "--get", "extensions.partialClone", allow_missing=True
        ).stdout.strip()
        if legacy:
            return True
        remotes = self._git(
            "config",
            "--local",
            "--null",
            "--type=bool",
            "--get-regexp",
            r"^remote\..+\.promisor$",
            allow_missing=True,
        ).stdout
        return any(entry.endswith(b"\ntrue") for entry in remotes.split(b"\0"))

    def empty_tree(self) -> str:
        """Return the empty tree ID in this repository's object format."""
        result = self._git("hash-object", "-t", "tree", "--stdin", input_data=b"")
        return result.stdout.decode("ascii").strip()

    def _staged_diff(self, options: tuple[str, ...], base_oid: str | None) -> bytes:
        base = () if base_oid is None else (_pinned_treeish(base_oid),)
        return self._git("diff", "--cached", *options, *base, "--").stdout

    def staged(self, *, base_oid: str | None = None) -> set[str]:
        return _paths(self._staged_diff(_DIFF_OPTIONS, base_oid))

    def staged_changes(self, *, base_oid: str | None = None) -> tuple[PathChange, ...]:
        """Read index changes, pairing byte-identical moves as renames."""
        return parse_changes(self._staged_diff(_RENAME_OPTIONS, base_oid))

    def intent_to_add(self, *, base_oid: str) -> set[str]:
        """Identify placeholder entries without reading worktree contents."""
        options = (*_DIFF_OPTIONS[1:], "--name-status")
        visible = set(
            parse_changes(
                self._staged_diff((*options, "--ita-visible-in-index"), base_oid)
            )
        )
        invisible = set(
            parse_changes(
                self._staged_diff((*options, "--ita-invisible-in-index"), base_oid)
            )
        )
        return {change.path for change in visible ^ invisible}

    def worktree(self) -> set[str]:
        """Collect staged, unstaged and untracked paths."""
        return self.worktree_snapshot().changed

    def worktree_snapshot(self) -> WorktreeSnapshot:
        """Collect staged, unstaged and untracked paths using stable Git framing.

        Disable clean/process filters so reviewing a worktree cannot execute a
        configured filter program. Filtered files are compared as raw contents.
        """
        keys = self._git(
            "config",
            "--null",
            "--name-only",
            "--get-regexp",
            r"^filter\..*\.(clean|process|required)$",
            allow_missing=True,
        ).stdout
        overrides: list[str] = []
        for key in sorted(_paths(keys)):
            value = "false" if key.endswith(".required") else ""
            overrides.extend(("-c", f"{key}={value}"))
        raw = self._git(
            *overrides,
            "status",
            "--porcelain=v1",
            "-z",
            "--no-renames",
            "--untracked-files=all",
            "--ignore-submodules=dirty",
            "--",
        ).stdout
        changed: set[str] = set()
        deleted: set[str] = set()
        untracked: set[str] = set()
        intent_to_add: set[str] = set()
        conflicts = {b"DD", b"UD", b"DU", b"AU", b"UA", b"AA", b"UU"}
        for record in raw.split(b"\0"):
            if not record:
                continue
            if len(record) < 4 or record[2:3] != b" ":
                raise GitError("Malformed Git worktree status output.")
            status, path = record[:2], os.fsdecode(record[3:])
            if status == b"??":
                # Git marks untracked repository directories with a trailing slash.
                path = path.removesuffix("/")
                untracked.add(path)
            elif status == b" A":
                intent_to_add.add(path)
            elif status[1:2] == b"D" and status not in conflicts:
                deleted.add(path)
            changed.add(path)
        return WorktreeSnapshot(changed, deleted, untracked, intent_to_add)

    def worktree_moves(
        self,
        snapshot: WorktreeSnapshot,
        *,
        staged_deletions: set[str] | None = None,
        staged_additions: set[str] | None = None,
    ) -> tuple[PathChange, ...]:
        """Match missing tracked files to added worktree paths by exact content."""
        destinations = snapshot.untracked.union(
            snapshot.intent_to_add, staged_additions or ()
        )
        if not destinations:
            return ()
        blobs = self._staged_deleted_blobs(staged_deletions) if staged_deletions else {}
        deleted = snapshot.unstaged_deleted
        raw = b""
        if deleted:
            query = ("ls-files", "--stage", "--full-name", "-z", "--")
            environment = os.environ if self.env is None else self.env
            # Restrict small lookups without adding an oversized argument list
            # or conflicting with a caller's global Git pathspec settings.
            if (
                len(deleted) <= 32
                and sum(len(os.fsencode(path)) + 1 for path in deleted) <= 4096
                and not any(
                    environment.get(name)
                    for name in (
                        "GIT_GLOB_PATHSPECS",
                        "GIT_NOGLOB_PATHSPECS",
                        "GIT_ICASE_PATHSPECS",
                    )
                )
            ):
                query = ("--literal-pathspecs", *query, *sorted(deleted))
            raw = self._git(*query).stdout
        for record in raw.split(b"\0"):
            if not record:
                continue
            entry, separator, name = record.partition(b"\t")
            fields = entry.split()
            if not separator or len(fields) != 3:
                raise GitError("Malformed Git index entry.")
            path = os.fsdecode(name)
            if (
                path not in deleted
                or fields[0] not in (b"100644", b"100755")
                or fields[2] != b"0"
            ):
                continue
            blobs[path] = fields[1]
        if not blobs:
            return ()
        oids = sorted(set(blobs.values()))
        if any(
            len(oid) not in (40, 64) or any(c not in b"0123456789abcdef" for c in oid)
            for oid in oids
        ):
            raise GitError("Malformed Git deletion blob ID.")
        rows = self._git(
            "cat-file", "--batch-check", input_data=b"\n".join(oids) + b"\n"
        ).stdout.splitlines()
        if len(rows) != len(oids):
            raise GitError("Malformed Git blob metadata.")
        sizes: dict[bytes, int] = {}
        for oid, row in zip(oids, rows, strict=True):
            fields = row.split()
            if fields == [oid, b"missing"]:
                continue
            if (
                len(fields) != 3
                or fields[0] != oid
                or fields[1] != b"blob"
                or not fields[2].isdigit()
            ):
                raise GitError("Malformed Git blob metadata.")
            sizes[oid] = int(fields[2])
        deleted_blobs = {
            path: (oid.decode("ascii"), sizes[oid])
            for path, oid in blobs.items()
            if oid in sizes
        }
        return find_worktree_moves(self.root, deleted_blobs, destinations)

    def _staged_deleted_blobs(self, paths: set[str]) -> dict[str, bytes]:
        """Read HEAD blobs for staged deletions whose old files are gone."""
        raw = self._git(
            "diff",
            "--cached",
            *_DIFF_OPTIONS[1:],
            "--raw",
            "--no-abbrev",
            "--diff-filter=D",
            "--",
        ).stdout
        records = raw.removesuffix(b"\0").split(b"\0") if raw else []
        if len(records) % 2:
            raise GitError("Malformed Git staged deletion output.")
        blobs: dict[str, bytes] = {}
        for entry, name in zip(records[::2], records[1::2], strict=True):
            fields = entry.split()
            if len(fields) != 5 or fields[-1] != b"D":
                raise GitError("Malformed Git staged deletion output.")
            path = os.fsdecode(name)
            if path not in paths or fields[0] not in (b":100644", b":100755"):
                continue
            try:
                # A cached-only removal can leave an ignored file at the old path.
                old_file_exists = not stat.S_ISDIR((self.root / path).lstat().st_mode)
            except (FileNotFoundError, NotADirectoryError):
                old_file_exists = False
            except OSError:
                continue
            if not old_file_exists:
                blobs[path] = fields[2]
        return blobs

    def tracked(self) -> set[str]:
        return _paths(
            self._git("ls-files", "--cached", "--full-name", "-z", "--").stdout
        )

    def head_paths(self, *, head_oid: str | None = None) -> set[str]:
        if head_oid is None:
            return self.tree_paths("HEAD")
        return self._tree_paths_at_oid(_pinned_treeish(head_oid))

    def tree_paths(self, revision: str) -> set[str]:
        """List tracked paths in a pinned commit without reading the worktree."""
        return self._tree_paths_at_oid(self.resolve_revision(revision))

    def _tree_paths_at_oid(self, oid: str) -> set[str]:
        args = (
            "ls-tree",
            "--full-tree",
            "--name-only",
            "-r",
            "-z",
            oid,
            "--",
        )
        return _paths(self._git(*args).stdout)

    def merge_base(self, ref: str, *, head_oid: str | None = None) -> str:
        result = self._git(
            "merge-base",
            "--all",
            self.resolve_revision(ref),
            _pinned_treeish(head_oid),
            allow_missing=True,
        )
        target = "HEAD" if head_oid is None else f"Commit {head_oid}"
        if result.returncode:
            raise MissingMergeBaseError(
                f"{target} and {ref!r} have no common ancestor in the available history.",
                shallow=self.shallow(),
            )
        bases = result.stdout.decode("ascii").splitlines()
        if len(bases) > 1:
            raise AmbiguousMergeBaseError(
                f"{target} and {ref!r} have multiple best merge bases: "
                f"{', '.join(sorted(bases))}. "
                "Choose the intended ancestor explicitly with --base <chosen-ancestor>."
            )
        return bases[0]

    def branch_changes(self, base_oid: str, *, head_oid: str | None = None) -> set[str]:
        args = (
            "diff",
            *_DIFF_OPTIONS,
            self.resolve_revision(base_oid),
            _pinned_treeish(head_oid),
            "--",
        )
        return _paths(self._git(*args).stdout)

    def branch_path_changes(
        self, base_oid: str, *, head_oid: str | None = None
    ) -> tuple[PathChange, ...]:
        """Read committed changes from the base, including exact rename pairs."""
        args = (
            "diff",
            *_RENAME_OPTIONS,
            self.resolve_revision(base_oid),
            _pinned_treeish(head_oid),
            "--",
        )
        return parse_changes(self._git(*args).stdout)

    def branch_rename_deltas(
        self, base_oid: str, limit: int, *, head_oid: str | None = None
    ) -> list[tuple[PathChange, ...]]:
        """Read individual branch transitions when the first-parent chain fits.

        Fall back to the net tree change if the base is outside that chain or
        the history window cannot reach it.
        """
        base = self.resolve_revision(base_oid)
        head = _pinned_treeish(head_oid)
        if base == (self.head() if head_oid is None else head_oid):
            return []
        records = self._history_records(head, limit, _RENAME_OPTIONS, exclude_base=base)
        if records:
            boundary = self._git(
                "rev-parse",
                "--verify",
                "--quiet",
                records[-1][0] + "^1",
                allow_missing=True,
            )
            if (
                boundary.returncode == 0
                and boundary.stdout.decode("ascii").strip() == base
            ):
                return [parse_changes(names) for _, names in records]
        return [self.branch_path_changes(base, head_oid=head_oid)]

    def first_changed_line(
        self, base_oid: str, path: str, *, head_oid: str
    ) -> int | None:
        """Find where the head's change to one path starts.

        Return the head's first added line, or the line next to a removal. Return
        0 when the head has no such line, as for a deleted or binary file, and
        None when the head leaves the path as the base has it.
        """
        patch = self._git(
            "diff",
            *_PATCH_OPTIONS,
            self.resolve_revision(base_oid),
            _pinned_treeish(head_oid),
            "--",
            path,
            literal_paths=True,
        ).stdout
        if not patch:
            return None
        # Only header lines come before the first hunk, so content cannot match.
        for line in patch.split(b"\n"):
            if line == b"+++ /dev/null":
                return 0
            hunk = _HUNK_HEADER.match(line)
            if hunk:
                start = int(hunk[1])
                return start if hunk[2] != b"0" else max(start, 1)
        return 0

    def history(self, revision: str, limit: int) -> list[Commit]:
        """Read newest first, measuring each change against its first parent."""
        return [
            Commit(oid, frozenset(_paths(names)))
            for oid, names in self._history_records(revision, limit, _DIFF_OPTIONS)
        ]

    def rename_history(self, revision: str, limit: int) -> list[ChangeCommit]:
        """Read first-parent path changes, detecting only byte-identical moves."""
        return [
            ChangeCommit(oid, parse_changes(names))
            for oid, names in self._history_records(revision, limit, _RENAME_OPTIONS)
        ]

    def lifecycle_history(self, revision: str, limit: int) -> list[Commit]:
        """Read file additions and removals against each commit's first parent."""
        options = (*_DIFF_OPTIONS[1:], "--name-status")
        commits: list[Commit] = []
        for oid, raw in self._history_records(revision, limit, options):
            changes = parse_changes(raw)
            commits.append(
                Commit(
                    oid,
                    frozenset(change.path for change in changes),
                    additions=frozenset(c.path for c in changes if c.kind == "A"),
                    removals=frozenset(c.path for c in changes if c.kind == "D"),
                )
            )
        return commits

    def _history_records(
        self,
        revision: str,
        limit: int,
        options: tuple[str, ...],
        *,
        exclude_base: str | None = None,
    ) -> list[tuple[str, bytes]]:
        if not 1 <= limit <= 2**31 - 1:
            raise GitError("The history limit must be between 1 and 2147483647.")
        raw = self._git(
            "log",
            "--first-parent",
            "--diff-merges=first-parent",
            "--min-parents=1",
            f"--max-count={limit}",
            "--format=tformat:%x00%H",
            "--no-decorate",
            "--no-notes",
            "--no-show-signature",
            *options,
            self.resolve_revision(revision),
            *(["^" + self.resolve_revision(exclude_base)] if exclude_base else []),
            "--",
        ).stdout
        if not raw:
            return []
        # A NUL at the start of each header meets the preceding record's terminator.
        # Git separates that header from the first path with a NUL and a newline.
        records: list[tuple[str, bytes]] = []
        for record in raw[1:-1].split(b"\0\0"):
            oid, _, names = record.partition(b"\0\n")
            records.append((oid.decode("ascii"), names))
        return records
