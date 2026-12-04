import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from whatelse.git_changes import PathChange
from whatelse.worktree_renames import find_worktree_moves


class WorktreeMoveTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def blob(self, data: bytes, algorithm: str = "sha1") -> tuple[str, int]:
        digest = hashlib.new(algorithm, usedforsecurity=False)
        digest.update(b"blob " + str(len(data)).encode("ascii") + b"\0" + data)
        return digest.hexdigest(), len(data)

    def symlink(self, name: str, target: Path, *, directory: bool = False) -> None:
        try:
            (self.root / name).symlink_to(target, target_is_directory=directory)
        except OSError as exc:
            if (
                isinstance(exc, PermissionError)
                or getattr(exc, "winerror", None) == 1314
            ):
                self.skipTest("Symlink creation requires additional privileges")
            raise

    def test_matches_large_binary_raw_bytes_against_git(self) -> None:
        data = bytes(range(256)) * 1025 + b"\r\n\0raw\xff\n"
        destination = "new.bin"
        (self.root / destination).write_bytes(data)
        oid = (
            subprocess.run(
                ["git", "hash-object", "--stdin"],
                input=data,
                capture_output=True,
                check=True,
            )
            .stdout.decode("ascii")
            .strip()
        )

        result = find_worktree_moves(
            self.root, {"old.bin": (oid, len(data))}, {destination}
        )

        self.assertEqual(result, (PathChange("R", destination, "old.bin"),))

    def test_matches_sha256_blob(self) -> None:
        data = b"raw\r\n\xff\0" * 20000
        (self.root / "new.bin").write_bytes(data)

        result = find_worktree_moves(
            self.root, {"old.bin": self.blob(data, "sha256")}, {"new.bin"}
        )

        self.assertEqual(result, (PathChange("R", "new.bin", "old.bin"),))

    def test_matches_empty_file(self) -> None:
        (self.root / "new").touch()

        result = find_worktree_moves(self.root, {"old": self.blob(b"")}, {"new"})

        self.assertEqual(result, (PathChange("R", "new", "old"),))

    def test_matches_when_handle_and_path_report_different_change_times(self) -> None:
        (self.root / "new").write_bytes(b"same")
        fstat = os.fstat

        def handle_stat(fd: int) -> os.stat_result:
            actual = fstat(fd)
            return os.stat_result(
                actual,
                {
                    "st_mtime_ns": actual.st_mtime_ns,
                    "st_ctime_ns": actual.st_ctime_ns + 1_000_000,
                },
            )

        with patch("whatelse.worktree_renames.os.fstat", side_effect=handle_stat):
            result = find_worktree_moves(
                self.root, {"old": self.blob(b"same")}, {"new"}
            )

        self.assertEqual(result, (PathChange("R", "new", "old"),))

    @unittest.skipIf(os.name == "nt", "Windows reserves colons in file names")
    def test_accepts_posix_colons_in_git_paths(self) -> None:
        (self.root / "x:new").write_bytes(b"same")
        result = find_worktree_moves(
            self.root, {"x:old": self.blob(b"same")}, {"x:new"}
        )
        self.assertEqual(result, (PathChange("R", "x:new", "x:old"),))

    def test_ignores_multiple_destinations_for_same_blob(self) -> None:
        for name in ("first", "second"):
            (self.root / name).write_bytes(b"same")

        result = find_worktree_moves(
            self.root, {"old": self.blob(b"same")}, {"first", "second"}
        )

        self.assertEqual(result, ())

    def test_ignores_multiple_sources_for_same_blob(self) -> None:
        (self.root / "new").write_bytes(b"same")
        deleted = {name: self.blob(b"same") for name in ("first", "second")}

        result = find_worktree_moves(self.root, deleted, {"new"})

        self.assertEqual(result, ())

    def test_does_not_open_candidates_when_all_sources_are_ambiguous(self) -> None:
        (self.root / "new").write_bytes(b"same")
        deleted = {name: self.blob(b"same") for name in ("first", "second")}

        with patch("whatelse.worktree_renames.os.open", wraps=os.open) as opened:
            result = find_worktree_moves(self.root, deleted, {"new"})

        self.assertEqual(result, ())
        opened.assert_not_called()

    def test_only_opens_sizes_with_an_unambiguous_source(self) -> None:
        (self.root / "ambiguous").write_bytes(b"same")
        (self.root / "unique-new").write_bytes(b"unique")
        deleted = {name: self.blob(b"same") for name in ("first", "second")}
        deleted["unique-old"] = self.blob(b"unique")

        with patch("whatelse.worktree_renames.os.open", wraps=os.open) as opened:
            result = find_worktree_moves(
                self.root, deleted, {"ambiguous", "unique-new"}
            )

        self.assertEqual(result, (PathChange("R", "unique-new", "unique-old"),))
        self.assertEqual(
            [call.args[0].name for call in opened.call_args_list], ["unique-new"]
        )

    def test_keeps_unique_sources_that_share_an_ambiguous_blob_size(self) -> None:
        (self.root / "ambiguous").write_bytes(b"same")
        (self.root / "unique-new").write_bytes(b"else")
        deleted = {name: self.blob(b"same") for name in ("first", "second")}
        deleted["unique-old"] = self.blob(b"else")

        result = find_worktree_moves(self.root, deleted, {"ambiguous", "unique-new"})

        self.assertEqual(result, (PathChange("R", "unique-new", "unique-old"),))

    def test_rejects_duplicate_destinations_beside_same_size_ambiguous_sources(
        self,
    ) -> None:
        (self.root / "ambiguous").write_bytes(b"same")
        for name in ("copy-one", "copy-two"):
            (self.root / name).write_bytes(b"else")
        deleted = {name: self.blob(b"same") for name in ("first", "second")}
        deleted["unique-old"] = self.blob(b"else")

        result = find_worktree_moves(
            self.root, deleted, {"ambiguous", "copy-one", "copy-two"}
        )

        self.assertEqual(result, ())

    def test_ignores_changed_content_with_same_size(self) -> None:
        (self.root / "new").write_bytes(b"edit")

        result = find_worktree_moves(self.root, {"old": self.blob(b"same")}, {"new"})

        self.assertEqual(result, ())

    def test_does_not_open_unrelated_size(self) -> None:
        with (self.root / "large").open("wb") as stream:
            stream.truncate(1024**2)
        with patch("whatelse.worktree_renames.os.open", wraps=os.open) as opened:
            result = find_worktree_moves(
                self.root, {"old": self.blob(b"small")}, {"large"}
            )

        self.assertEqual(result, ())
        opened.assert_not_called()

    def test_ignores_symlink_and_directory(self) -> None:
        (self.root / "actual").write_bytes(b"same")
        self.symlink("link", self.root / "actual")
        (self.root / "directory").mkdir()

        result = find_worktree_moves(
            self.root, {"old": self.blob(b"same")}, {"link", "directory"}
        )

        self.assertEqual(result, ())

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFOs require POSIX")
    def test_does_not_open_fifo(self) -> None:
        os.mkfifo(self.root / "pipe")
        with patch("whatelse.worktree_renames.os.open", wraps=os.open) as opened:
            result = find_worktree_moves(self.root, {"old": self.blob(b"")}, {"pipe"})

        self.assertEqual(result, ())
        opened.assert_not_called()

    def test_ignores_symlink_parent_inside_or_outside_root(self) -> None:
        (self.root / "actual").mkdir()
        (self.root / "actual" / "new").write_bytes(b"same")
        self.symlink("inside", self.root / "actual", directory=True)
        with tempfile.TemporaryDirectory() as outside:
            (Path(outside) / "new").write_bytes(b"same")
            self.symlink("outside", Path(outside), directory=True)

            result = find_worktree_moves(
                self.root, {"old": self.blob(b"same")}, {"inside/new", "outside/new"}
            )

        self.assertEqual(result, ())

    def test_rejects_nonrelative_paths_before_open(self) -> None:
        (self.root / "new").write_bytes(b"same")
        invalid = {
            "",
            "/new",
            "../new",
            "a/../new",
            "./new",
            "a//new",
            "new/",
            "C:/new",
            "C:new",
            "a/C:new",
            "bad\0name",
            str(self.root / "new"),
        }
        with patch("whatelse.worktree_renames.os.open", wraps=os.open) as opened:
            result = find_worktree_moves(
                self.root, {"old": self.blob(b"same")}, invalid
            )

        self.assertEqual(result, ())
        opened.assert_not_called()

    def test_rejects_invalid_deleted_path(self) -> None:
        (self.root / "new").write_bytes(b"same")

        result = find_worktree_moves(self.root, {"../old": self.blob(b"same")}, {"new"})

        self.assertEqual(result, ())

    def test_skips_vanished_candidate(self) -> None:
        result = find_worktree_moves(self.root, {"old": self.blob(b"same")}, {"gone"})

        self.assertEqual(result, ())

    def test_skips_unreadable_candidate(self) -> None:
        (self.root / "new").write_bytes(b"same")
        with patch("whatelse.worktree_renames.os.open", side_effect=PermissionError):
            result = find_worktree_moves(
                self.root, {"old": self.blob(b"same")}, {"new"}
            )

        self.assertEqual(result, ())

    def test_skips_file_changed_after_open(self) -> None:
        path = self.root / "new"
        path.write_bytes(b"same")
        original_fstat = os.fstat
        calls = 0

        def change_after_read(fd: int) -> os.stat_result:
            nonlocal calls
            calls += 1
            if calls == 2:
                path.write_bytes(b"changed")
            return original_fstat(fd)

        with patch("whatelse.worktree_renames.os.fstat", side_effect=change_after_read):
            result = find_worktree_moves(
                self.root, {"old": self.blob(b"same")}, {"new"}
            )

        self.assertEqual(result, ())

    def test_matches_through_symlinked_root(self) -> None:
        (self.root / "actual").mkdir()
        (self.root / "actual" / "new").write_bytes(b"same")
        self.symlink("root", self.root / "actual", directory=True)

        result = find_worktree_moves(
            self.root / "root", {"old": self.blob(b"same")}, {"new"}
        )

        self.assertEqual(result, (PathChange("R", "new", "old"),))
