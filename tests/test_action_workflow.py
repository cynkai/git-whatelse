import errno
import io
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from unittest.mock import patch

from whatelse.action_workflow import WORKFLOW_PATH, install_workflow, workflow_text
from whatelse.demo import demo_environment, demo_repository

PROJECT = Path(__file__).resolve().parents[1]


def git(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    env = demo_environment()
    env["PATH"] = str(PROJECT) + os.pathsep + env.get("PATH", "")
    env["GIT_CEILING_DIRECTORIES"] = str(Path(gettempdir()).resolve())
    command = ["git", *arguments]
    if os.name == "nt" and arguments[:1] == ("whatelse",):
        command = [sys.executable, "-I", str(PROJECT / "git-whatelse"), *arguments[1:]]
    return subprocess.run(
        command,
        cwd=root,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


class ActionWorkflowTests(unittest.TestCase):
    def test_template_matches_downloadable_release_example(self) -> None:
        expected = (PROJECT / "examples/companion-files.yml").read_text(
            encoding="utf-8"
        )
        rendered = workflow_text().encode("utf-8")
        self.assertEqual(rendered, expected.encode("utf-8"))

    def test_init_action_creates_starter_in_an_unborn_repository(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(git(root, "init", "--template=").returncode, 0)

            result = git(root, "whatelse", "init-action")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                (root / WORKFLOW_PATH).read_bytes(), workflow_text().encode()
            )
            self.assertFalse((root / ".git/index").exists())

    def test_init_action_uses_root_from_subdirectory_and_ignores_bad_policy(
        self,
    ) -> None:
        with demo_repository() as root:
            (root / ".whatelse.json").write_bytes(b"invalid policy")

            result = git(root / "src", "whatelse", "init-action")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                (root / WORKFLOW_PATH).read_bytes(), workflow_text().encode()
            )
            self.assertFalse((root / "src/.github").exists())

    def test_init_action_preserves_head_index_and_existing_worktree_changes(
        self,
    ) -> None:
        with demo_repository() as root:
            before_head = git(root, "rev-parse", "HEAD").stdout
            before_index = (root / ".git/index").read_bytes()
            source = root / "src/parser.py"
            source.write_bytes(source.read_bytes() + b"\n# Unstaged work\n")
            before_source = source.read_bytes()

            result = git(root, "whatelse", "init-action")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(git(root, "rev-parse", "HEAD").stdout, before_head)
            self.assertEqual((root / ".git/index").read_bytes(), before_index)
            self.assertEqual(source.read_bytes(), before_source)

    def test_second_run_refuses_to_overwrite_the_existing_workflow(self) -> None:
        with demo_repository() as root:
            self.assertEqual(git(root, "whatelse", "init-action").returncode, 0)
            destination = root / WORKFLOW_PATH
            destination.write_bytes(b"# Customized workflow\n")

            result = git(root, "whatelse", "init-action")

            self.assertEqual(result.returncode, 2)
            self.assertIn(destination.name, result.stderr)
            self.assertEqual(destination.read_bytes(), b"# Customized workflow\n")

    def test_help_works_without_a_repository_or_writing_files(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)

            result = git(root, "whatelse", "init-action", "--help")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("git whatelse init-action", result.stdout)
            self.assertEqual(list(root.iterdir()), [])

    def test_non_repository_fails_without_creating_directories(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)

            result = git(root, "whatelse", "init-action")

            self.assertEqual(result.returncode, 2)
            self.assertTrue(result.stderr)
            self.assertEqual(list(root.iterdir()), [])

    def test_bare_repository_fails_without_creating_workflow(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(git(root, "init", "--bare", "--template=").returncode, 0)

            result = git(root, "whatelse", "init-action")

            self.assertEqual(result.returncode, 2)
            self.assertFalse((root / ".github").exists())

    def test_rejects_review_flags_before_writing(self) -> None:
        with demo_repository() as root:
            result = git(root, "whatelse", "init-action", "--base", "HEAD")

            self.assertEqual(result.returncode, 2)
            self.assertFalse((root / ".github").exists())

    @unittest.skipIf(os.name == "nt", "Creating symlinks requires Windows privileges")
    def test_workflow_symlink_is_preserved_without_touching_its_target(self) -> None:
        for target_exists in (True, False):
            with self.subTest(target_exists=target_exists), demo_repository() as root:
                destination = root / WORKFLOW_PATH
                destination.parent.mkdir(parents=True)
                target = root / "external.yml"
                if target_exists:
                    target.write_bytes(b"# Keep this file\n")
                destination.symlink_to(target)

                result = git(root, "whatelse", "init-action")

                self.assertEqual(result.returncode, 2)
                self.assertTrue(destination.is_symlink())
                self.assertEqual(target.exists(), target_exists)
                if target_exists:
                    self.assertEqual(target.read_bytes(), b"# Keep this file\n")

    @unittest.skipIf(os.name == "nt", "Creating symlinks requires Windows privileges")
    def test_symlinked_directory_components_never_write_outside_repository(
        self,
    ) -> None:
        for component in (".github", ".github/workflows"):
            for target_exists in (True, False):
                with (
                    self.subTest(component=component, target_exists=target_exists),
                    demo_repository() as root,
                    TemporaryDirectory() as temporary,
                ):
                    outside = Path(temporary) / "target"
                    if target_exists:
                        outside.mkdir()
                    destination = root / component
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.symlink_to(outside, target_is_directory=True)

                    result = git(root, "whatelse", "init-action")

                    self.assertEqual(result.returncode, 2)
                    self.assertIn(destination.name, result.stderr)
                    self.assertTrue(destination.is_symlink())
                    self.assertEqual(outside.exists(), target_exists)
                    if target_exists:
                        self.assertEqual(list(outside.iterdir()), [])

    def test_file_instead_of_workflow_directory_is_preserved(self) -> None:
        with demo_repository() as root:
            blocker = root / ".github"
            blocker.write_bytes(b"existing file")

            result = git(root, "whatelse", "init-action")

            self.assertEqual(result.returncode, 2)
            self.assertIn(blocker.name, result.stderr)
            self.assertEqual(blocker.read_bytes(), b"existing file")

    def test_failed_write_removes_only_the_new_partial_workflow(self) -> None:
        class FullDiskWriter(io.BufferedWriter):
            def write(self, data: bytes) -> int:
                super().write(data[:8])
                self.flush()
                raise OSError(errno.ENOSPC, "No space left on device")

        def open_on_full_disk(path: Path, mode: str) -> FullDiskWriter:
            return FullDiskWriter(io.FileIO(path, mode))

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            unrelated = root / "keep.txt"
            unrelated.write_bytes(b"existing work")

            with (
                patch(
                    "pathlib.Path.open", autospec=True, side_effect=open_on_full_disk
                ),
                self.assertRaises(OSError) as raised,
            ):
                install_workflow(root)

            self.assertEqual(raised.exception.errno, errno.ENOSPC)
            self.assertFalse((root / WORKFLOW_PATH).exists())
            self.assertEqual(unrelated.read_bytes(), b"existing work")
