import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from whatelse.analysis import Settings
from whatelse.git_changes import PathChange
from whatelse.repository import (
    AmbiguousMergeBaseError,
    GitError,
    Repository,
    WorktreeSnapshot,
)
from whatelse.review import inspect_diff


class RepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name, "source")
        self.root.mkdir()
        environment = patch.dict(
            os.environ,
            {
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "Example",
                "GIT_AUTHOR_EMAIL": "example@example.invalid",
                "GIT_COMMITTER_NAME": "Example",
                "GIT_COMMITTER_EMAIL": "example@example.invalid",
            },
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.git("init", "-q", "-b", "main")
        self.repo = Repository.discover(self.root)

    def git(self, *args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=self.root).decode().strip()

    def commit(self, *names: str) -> str:
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("ab") as file:
                file.write(b"one more line\n")
        self.git("add", "-A")
        self.git("commit", "--allow-empty", "-qm", "record change")
        return self.git("rev-parse", "HEAD")

    def test_staged_paths_before_first_commit(self) -> None:
        (self.root / "new file").write_bytes(b"x")
        self.git("add", ".")
        self.assertIsNone(self.repo.head())
        self.assertEqual(self.repo.staged(), {"new file"})

    def test_staged_review_uses_empty_tree_if_head_was_unborn(self) -> None:
        self.commit("file")
        self.git("symbolic-ref", "HEAD", "refs/heads/unborn")
        read_head = Repository.head

        def switch_after_head(repo: Repository) -> str | None:
            head = read_head(repo)
            self.git("symbolic-ref", "HEAD", "refs/heads/main")
            return head

        with patch.object(
            Repository, "head", autospec=True, side_effect=switch_after_head
        ):
            result = inspect_diff(self.repo, Settings(), 20, None, follow_renames=True)

        self.assertIsNone(result.history_tip)
        self.assertEqual(result.changed, ["file"])
        self.assertEqual(result.previous_paths, {})

    def test_lifecycle_tracks_rename_and_merge_with_exact_path_snapshots(self) -> None:
        base = self.commit("old", "kept")
        self.git("switch", "-qc", "feature")
        self.git("mv", "old", "new")
        self.commit("added")
        self.git("switch", "-q", "main")
        self.git("merge", "--no-ff", "-qm", "merge lifecycle", "feature")
        merge = self.repo.head()
        empty = self.commit()
        self.git("rm", "kept")
        removed = self.commit()
        history = self.repo.lifecycle_history("HEAD", 10)
        self.assertEqual(
            [(c.oid, c.paths) for c in history],
            [(c.oid, c.paths) for c in self.repo.history("HEAD", 10)],
        )
        self.assertEqual([c.oid for c in history], [removed, empty, merge])
        self.assertEqual(history[0].removals, {"kept"})
        self.assertEqual(history[1].additions | history[1].removals, set())
        self.assertEqual(history[2].additions, {"new", "added"})
        self.assertEqual(history[2].removals, {"old"})
        self.assertEqual(self.repo.lifecycle_history("HEAD", 1), history[:1])
        active = self.repo.tree_paths("HEAD")
        for commit in history:
            self.assertEqual(active, self.repo.tree_paths(commit.oid))
            active = (active - commit.additions) | commit.removals
        self.assertEqual(active, self.repo.tree_paths(base))

    def test_tree_paths_pins_nonhead_from_dirty_subdirectory(self) -> None:
        before = self.commit("sub/old")
        self.git("mv", "sub/old", "sub/new")
        self.commit()
        self.git("rm", "sub/new")
        (self.root / "sub").mkdir(exist_ok=True)
        repo = Repository.discover(self.root / "sub")
        self.assertEqual(repo.tree_paths(before), {"sub/old"})
        self.assertEqual(repo.head_paths(), {"sub/new"})
        self.assertEqual(repo.tracked(), set())

    @unittest.skipIf(os.name == "nt", "Creating symlinks requires Windows privileges")
    def test_lifecycle_type_change_keeps_path_present(self) -> None:
        self.commit("file")
        (self.root / "file").unlink()
        (self.root / "file").symlink_to("target")
        self.commit()
        row = self.repo.lifecycle_history("HEAD", 1)[0]
        self.assertEqual(row.paths, {"file"})
        self.assertEqual(row.additions | row.removals, set())

    def test_branch_policy_uses_target_tip_instead_of_merge_base_or_checkout(
        self,
    ) -> None:
        policy = self.root / ".whatelse.json"
        policy.write_bytes(b'{"top": 1}')
        common = self.commit()
        self.git("switch", "-qc", "topic")
        policy.write_bytes(b'{"top": 2}')
        self.commit()
        self.git("switch", "-q", "main")
        policy.write_bytes(b'{"top": 3}')
        target = self.commit()
        self.git("switch", "-q", "topic")
        policy.write_bytes(b'{"top": 4}')
        (self.root / "subdir").mkdir()
        repo = Repository.discover(self.root / "subdir")
        index = (self.root / ".git/index").read_bytes()

        self.assertEqual(repo.branch_policy("main"), (target, b'{"top": 3}'))
        self.assertEqual(repo.branch_policy(common), (common, b'{"top": 1}'))
        self.assertEqual(repo.local_policy(), b'{"top": 4}')
        self.assertEqual((self.root / ".git/index").read_bytes(), index)
        self.assertEqual(policy.read_bytes(), b'{"top": 4}')

        for name in (
            "GIT_GLOB_PATHSPECS",
            "GIT_ICASE_PATHSPECS",
            "GIT_NOGLOB_PATHSPECS",
            "GIT_LITERAL_PATHSPECS",
        ):
            with self.subTest(pathspec_setting=name):
                environment = {**os.environ, name: "1"}
                configured = Repository.discover(self.root / "subdir", env=environment)
                self.assertEqual(
                    configured.branch_policy("main"), (target, b'{"top": 3}')
                )
                self.assertEqual(environment[name], "1")
        self.assertEqual((self.root / ".git/index").read_bytes(), index)

    def test_policy_missing_empty_and_deleted_are_distinct(self) -> None:
        absent = self.commit("root")
        self.assertIsNone(self.repo.local_policy())
        self.assertEqual(self.repo.branch_policy(absent), (absent, None))
        policy = self.root / ".whatelse.json"
        policy.write_bytes(b"")
        empty = self.commit()
        self.assertEqual(self.repo.local_policy(), b"")
        self.assertEqual(self.repo.branch_policy(empty), (empty, b""))
        self.git("rm", "-q", ".whatelse.json")
        deleted = self.commit()
        self.assertIsNone(self.repo.local_policy())
        self.assertEqual(self.repo.branch_policy(deleted), (deleted, None))

    def test_policy_size_limit_is_inclusive_for_local_and_committed_files(self) -> None:
        policy = self.root / ".whatelse.json"
        policy.write_bytes(b"x" * 65536)
        boundary = self.commit()
        self.assertEqual(len(self.repo.local_policy()), 65536)
        self.assertEqual(self.repo.branch_policy(boundary), (boundary, b"x" * 65536))
        policy.write_bytes(b"x" * 65537)
        large = self.commit()
        with self.assertRaisesRegex(GitError, "size limit"):
            self.repo.local_policy()
        with self.assertRaisesRegex(GitError, "size limit"):
            self.repo.branch_policy(large)

    def test_tree_and_gitlink_policy_entries_fail(self) -> None:
        target = self.commit("root")
        policy = self.root / ".whatelse.json"
        policy.mkdir()
        (policy / "nested").write_bytes(b"{}")
        tree = self.commit()
        with self.assertRaisesRegex(GitError, "regular file"):
            self.repo.local_policy()
        with self.assertRaisesRegex(GitError, "regular file"):
            self.repo.branch_policy(tree)
        self.git("rm", "-rq", ".whatelse.json")
        self.git(
            "update-index", "--add", "--cacheinfo", f"160000,{target},.whatelse.json"
        )
        self.git("commit", "-qm", "Record gitlink policy")
        with self.assertRaisesRegex(GitError, "regular file"):
            self.repo.branch_policy("HEAD")

    @unittest.skipIf(os.name == "nt", "Creating symlinks requires Windows privileges")
    def test_symlink_policy_cannot_read_its_destination(self) -> None:
        target = self.root / "target"
        target.write_bytes(b"secret")
        policy = self.root / ".whatelse.json"
        policy.symlink_to("target")
        revision = self.commit()
        with self.assertRaisesRegex(GitError, "regular file"):
            self.repo.local_policy()
        with self.assertRaisesRegex(GitError, "regular file"):
            self.repo.branch_policy(revision)
        target.unlink()
        with self.assertRaisesRegex(GitError, "regular file"):
            self.repo.local_policy()

    @unittest.skipIf(os.name == "nt", "Windows has no POSIX named pipes")
    def test_fifo_policy_is_rejected_before_opening(self) -> None:
        os.mkfifo(self.root / ".whatelse.json")
        with self.assertRaisesRegex(GitError, "regular file"):
            self.repo.local_policy()

    def test_merge_covers_side_branch_once_and_window_counts_first_parents(
        self,
    ) -> None:
        self.commit("base")
        main_change = self.commit("one")
        self.git("switch", "-qc", "feature")
        self.commit("two")
        self.commit("three")
        self.git("switch", "-q", "main")
        self.git("merge", "--no-ff", "-qm", "integrate feature", "feature")
        merge = self.repo.head()

        history = self.repo.history("main", 30)
        self.assertEqual([commit.oid for commit in history], [merge, main_change])
        self.assertEqual(history[0].paths, {"two", "three"})
        self.assertEqual(self.repo.history("main", 1), history[:1])

    def test_shallow_boundary_is_not_an_initial_change_to_every_file(self) -> None:
        self.commit("already-here")
        self.commit("boundary")
        tip = self.commit("new")
        dest = Path(self.temp.name, "shallow")
        self.git("clone", "-q", "--depth=2", self.root.resolve().as_uri(), str(dest))
        shallow = Repository.discover(dest)

        self.assertTrue(shallow.shallow())
        self.assertFalse(self.repo.shallow())
        self.assertEqual([c.oid for c in shallow.history("HEAD", 100)], [tip])
        self.assertEqual([c.oid for c in shallow.lifecycle_history("HEAD", 100)], [tip])

    def test_branch_changes_and_head_paths_use_commits_even_with_dirty_index(
        self,
    ) -> None:
        base = self.commit("old", "shared")
        self.git("switch", "-qc", "topic")
        self.git("mv", "old", "renamed")
        self.commit("topic-only")
        self.git("rm", "-q", "shared")
        self.git("mv", "topic-only", "pending")
        (self.root / "sub").mkdir()
        repo = Repository.discover(self.root / "sub")

        self.assertEqual(repo.root.resolve(), self.root.resolve())
        self.assertEqual(repo.merge_base("main"), base)
        self.assertEqual(repo.branch_changes(base), {"old", "renamed", "topic-only"})
        self.assertEqual(repo.head_paths(), {"renamed", "shared", "topic-only"})
        self.assertEqual(repo.staged(), {"shared", "pending", "topic-only"})
        self.assertEqual(repo.tracked(), {"renamed", "pending"})

    def test_followed_reviews_read_changed_paths_and_moves_in_one_diff(self) -> None:
        (self.root / "before").write_bytes(b"contents of the moved file\n")
        base = self.commit("deleted", "modified")
        self.git("mv", "before", "after")
        self.git("rm", "-q", "deleted")
        (self.root / "added").write_bytes(b"new contents\n")
        (self.root / "modified").write_bytes(b"updated contents\n")
        self.git("add", "--", "added", "modified")

        for scope, revision in (("staged", None), ("branch", base)):
            with self.subTest(scope=scope):
                if revision is not None:
                    self.commit()
                with patch.object(
                    Repository, "_git", autospec=True, side_effect=Repository._git
                ) as traced_git:
                    result = inspect_diff(
                        self.repo, Settings(), 10, revision, follow_renames=True
                    )
                net_diffs = [
                    call.args[1:]
                    for call in traced_git.call_args_list
                    if call.args[1] == "diff"
                    and not any(arg.startswith("--ita-") for arg in call.args[2:])
                ]

                self.assertEqual(result.scope, scope)
                self.assertEqual(
                    result.changed, ["added", "after", "before", "deleted", "modified"]
                )
                self.assertEqual(result.previous_paths, {"after": ["before"]})
                self.assertEqual(len(net_diffs), 1, net_diffs)
                self.assertIn("--find-renames=100%", net_diffs[0])

    def test_staged_review_diffs_index_against_its_original_head(self) -> None:
        self.commit("README")
        for _ in range(3):
            self.commit("trigger", "companion")
            self.commit("noise")
        tip = self.git("rev-parse", "HEAD")
        self.git("switch", "-qc", "alternate")
        self.git("rm", "-q", "companion")
        self.commit()
        self.git("switch", "-q", "main")
        self.git("mv", "trigger", "renamed")
        index = self.root / ".git" / "index"
        initial_index = index.read_bytes()
        read_head = Repository.head

        def switch_after_head(repo: Repository) -> str | None:
            head = read_head(repo)
            self.git("symbolic-ref", "HEAD", "refs/heads/alternate")
            return head

        for follow in (False, True):
            with self.subTest(follow_renames=follow):
                expected = inspect_diff(
                    self.repo, Settings(), 20, None, follow_renames=follow
                )
                self.assertEqual(expected.history_tip, tip)
                self.assertEqual(expected.changed, ["renamed", "trigger"])
                (suggestion,) = expected.suggestions
                self.assertEqual(suggestion.path, "companion")
                self.assertEqual(suggestion.trigger, "renamed" if follow else "trigger")

                with patch.object(
                    Repository, "head", autospec=True, side_effect=switch_after_head
                ) as traced_head:
                    actual = inspect_diff(
                        self.repo, Settings(), 20, None, follow_renames=follow
                    )

                self.assertEqual(self.git("branch", "--show-current"), "alternate")
                self.git("symbolic-ref", "HEAD", "refs/heads/main")
                traced_head.assert_called_once_with(self.repo)
                self.assertEqual(actual, expected)
                self.assertEqual(index.read_bytes(), initial_index)

    def test_worktree_review_rejects_head_change(self) -> None:
        tip = self.commit("trigger", "companion")
        self.git("switch", "-qc", "alternate")
        self.git("rm", "-q", "companion")
        self.commit()
        self.git("switch", "-q", "main")
        (self.root / "trigger").write_bytes(b"worktree change\n")
        index = self.root / ".git" / "index"
        initial_index = index.read_bytes()
        read_head = Repository.head

        def switch_after_head(repo: Repository) -> str | None:
            head = read_head(repo)
            if head == tip:
                self.git("symbolic-ref", "HEAD", "refs/heads/alternate")
            return head

        for follow_renames in (False, True):
            with self.subTest(follow_renames=follow_renames):
                try:
                    with (
                        patch.object(
                            Repository,
                            "head",
                            autospec=True,
                            side_effect=switch_after_head,
                        ),
                        self.assertRaisesRegex(GitError, "HEAD changed"),
                    ):
                        inspect_diff(
                            self.repo,
                            Settings(),
                            20,
                            None,
                            worktree=True,
                            follow_renames=follow_renames,
                        )
                    self.assertEqual(self.git("branch", "--show-current"), "alternate")
                    self.assertEqual(index.read_bytes(), initial_index)
                finally:
                    self.git("symbolic-ref", "HEAD", "refs/heads/main")

    def test_branch_review_keeps_the_original_head_during_ref_changes(self) -> None:
        self.commit("README")
        for _ in range(3):
            self.commit("trigger", "companion")
            self.commit("noise")
        self.git("switch", "-qc", "topic")
        self.git("mv", "trigger", "renamed")
        self.commit()
        self.git("switch", "-qc", "alternate", "main^")
        self.git("rm", "-q", "companion")
        self.commit("noise")
        self.git("switch", "-q", "topic")
        run_git = Repository._git

        for follow_renames in (False, True):
            with self.subTest(follow_renames=follow_renames):
                expected = inspect_diff(
                    self.repo, Settings(), 20, "main", follow_renames=follow_renames
                )
                self.assertEqual(expected.changed, ["renamed", "trigger"])
                self.assertEqual(
                    [(item.path, item.trigger) for item in expected.suggestions],
                    [("companion", "renamed" if follow_renames else "trigger")],
                )

                for switch_after in (
                    ("rev-parse", "--verify", "--quiet", "HEAD^{commit}"),
                    ("merge-base",),
                    ("diff",),
                ):
                    with self.subTest(switch_after=switch_after):

                        def switch_head(
                            repo: Repository,
                            *args: str,
                            allow_missing: bool = False,
                            input_data: bytes | None = None,
                            literal_paths: bool = False,
                            switch_point: tuple[str, ...] = switch_after,
                        ) -> subprocess.CompletedProcess[bytes]:
                            result = run_git(
                                repo,
                                *args,
                                allow_missing=allow_missing,
                                input_data=input_data,
                                literal_paths=literal_paths,
                            )
                            if args[: len(switch_point)] == switch_point:
                                self.git("symbolic-ref", "HEAD", "refs/heads/alternate")
                            return result

                        try:
                            with patch.object(Repository, "_git", switch_head):
                                actual = inspect_diff(
                                    self.repo,
                                    Settings(),
                                    20,
                                    "main",
                                    follow_renames=follow_renames,
                                )
                            self.assertEqual(
                                self.git("branch", "--show-current"), "alternate"
                            )
                            self.assertEqual(actual, expected)
                        finally:
                            self.git("symbolic-ref", "HEAD", "refs/heads/topic")

    @unittest.skipIf(os.name == "nt", "NTFS forbids newline and tab in file names")
    def test_path_framing_survives_git_settings_empty_commits_and_newlines(
        self,
    ) -> None:
        self.commit("root")
        blank1 = self.commit()
        names = {"nested/x\ty", "\nstarts with newline", "a" * 40, "trailing\n", "-x"}
        files = self.commit(*names)
        blank2 = self.commit()
        for key, value in (
            ("color.ui", "always"),
            ("diff.relative", "true"),
            ("diff.external", "should-never-run"),
            ("log.showSignature", "true"),
            ("log.decorate", "full"),
            ("log.follow", "true"),
        ):
            self.git("config", key, value)
        repo = Repository.discover(self.root / "nested")

        self.assertEqual(
            [(c.oid, c.paths) for c in repo.history("HEAD", 20)],
            [(blank2, set()), (files, names), (blank1, set())],
        )

    def test_option_looking_revision_is_handled_as_input(self) -> None:
        self.commit("root")
        with self.assertRaises(GitError):
            self.repo.merge_base("--all")

    def test_metadata_reads_ignore_a_missing_diff_order_file(self) -> None:
        self.commit("original", "other")
        self.git("mv", "original", "renamed")
        tip = self.commit("other")
        (self.root / "staged").touch()
        self.git("add", "--", "staged")
        (self.root / "unstaged").touch()
        self.git("config", "diff.orderFile", "missing-review-order")

        self.assertEqual(self.repo.staged(), {"staged"})
        self.assertEqual(self.repo.worktree(), {"staged", "unstaged"})
        self.assertEqual(
            self.repo.history(tip, 10)[0].paths, {"original", "renamed", "other"}
        )
        self.assertCountEqual(
            self.repo.rename_history(tip, 10)[0].changes,
            (PathChange("R", "renamed", "original"), PathChange("M", "other")),
        )
        self.assertEqual(
            self.git("config", "--get", "diff.orderFile"), "missing-review-order"
        )

    def test_branch_review_rejects_multiple_best_merge_bases(self) -> None:
        root = self.commit("root")
        left = self.commit("left")
        self.git("switch", "-qc", "topic", root)
        right = self.commit("right")
        self.git("merge", "--no-ff", "-qm", "topic merge", left)
        self.git("switch", "-q", "main")
        self.git("merge", "--no-ff", "-qm", "main merge", right)
        self.git("switch", "-q", "topic")
        topic = self.commit("extra")
        self.assertEqual(
            set(self.git("merge-base", "--all", "main", topic).splitlines()),
            {left, right},
        )

        for follow_renames in (False, True):
            for head in (None, topic):
                with self.subTest(follow_renames=follow_renames, head=head):
                    with self.assertRaises(AmbiguousMergeBaseError) as raised:
                        inspect_diff(
                            self.repo,
                            Settings(),
                            20,
                            "main",
                            head=head,
                            follow_renames=follow_renames,
                        )
                    self.assertIn(left, str(raised.exception))
                    self.assertIn(right, str(raised.exception))

        for base, expected in (
            (left, ["extra", "right"]),
            (right, ["extra", "left"]),
        ):
            with self.subTest(selected_base=base):
                result = inspect_diff(self.repo, Settings(), 20, base)
                self.assertEqual(result.history_tip, base)
                self.assertEqual(result.changed, expected)

    def test_resolve_revision_peels_tag_from_dirty_subdirectory(self) -> None:
        tip = self.commit("nested/file")
        self.git("tag", "-a", "release", "-m", "annotated release")
        (self.root / "nested" / "file").write_bytes(b"dirty staged contents")
        self.git("add", ".")
        repo = Repository.discover(self.root / "nested")
        index = self.root / ".git" / "index"
        before = index.read_bytes()
        self.assertEqual(repo.resolve_revision(tip), tip)
        self.assertEqual(repo.resolve_revision("release"), tip)
        self.assertEqual(repo.resolve_revision("HEAD"), tip)
        self.assertEqual(index.read_bytes(), before)

    def test_resolve_revision_rejects_flags_and_noncommit_objects(self) -> None:
        self.commit("root")
        for revision in ("--all", "--help", "HEAD:root", "HEAD:", "", "bad\0ref"):
            with self.subTest(revision=revision), self.assertRaises(GitError):
                self.repo.resolve_revision(revision)

    def test_unresolved_revisions_name_the_reference(self) -> None:
        self.commit("root")
        for revision in ("origin/missing", "HEAD:root", "HEAD~3", "--all"):
            with (
                self.subTest(revision=revision),
                self.assertRaisesRegex(
                    GitError,
                    re.escape(f"Could not resolve {revision!r} to a commit."),
                ),
            ):
                self.repo.resolve_revision(revision)

    def test_changed_git_limits_have_clear_diagnostics(self) -> None:
        self.commit("root")
        for limit in (0, 2**31):
            with (
                self.subTest(limit=limit),
                self.assertRaisesRegex(GitError, "history limit"),
            ):
                self.repo.history("HEAD", limit)

    @unittest.skipIf(os.name == "nt", "NTFS forbids newline in directory names")
    def test_discovery_preserves_trailing_newline_in_repository_root(self) -> None:
        odd = self.root.with_name("trailing\n")
        self.root.rename(odd)
        self.assertEqual(Repository.discover(odd).root.resolve(), odd.resolve())

    def test_metadata_queries_preserve_index_and_suppress_configured_programs(
        self,
    ) -> None:
        self.commit("docs")
        tip = self.commit("src")
        self.git("mv", "docs", "manual")
        marker = self.root / "metadata-hook-ran"
        hook = self.root / "fsmonitor-hook"
        hook.write_bytes(b"#!/bin/sh\necho ran >metadata-hook-ran\n")
        hook.chmod(0o755)
        self.git("config", "core.fsmonitor", str(hook))
        self.git("config", "diff.external", str(hook))
        index = self.root / ".git" / "index"
        before = (index.read_bytes(), index.stat().st_mtime_ns)

        self.repo.staged()
        self.repo.worktree()
        self.repo.tracked()
        self.repo.branch_changes(tip)
        self.repo.history(tip, 10)
        self.repo.staged_changes()
        self.repo.branch_path_changes(tip)
        self.repo.rename_history(tip, 10)
        self.repo.lifecycle_history(tip, 10)
        self.repo.tree_paths(tip)

        self.assertEqual((index.read_bytes(), index.stat().st_mtime_ns), before)
        self.assertFalse(marker.exists())

    def test_explicit_environment_applies_to_discovery_and_later_reads(self) -> None:
        expected = self.commit("hello")
        fixture_env = dict(os.environ)
        with patch.dict(os.environ, {"GIT_DIR": str(self.root / "missing")}):
            repo = Repository.discover(self.root, env=fixture_env)
            self.assertEqual(repo.head(), expected)

    def test_relative_git_environment_keeps_nested_staged_review(self) -> None:
        self.commit("edited", "untouched")
        nested = self.root / "nested"
        nested.mkdir()
        (self.root / "edited").write_bytes(b"staged edit")
        self.git("add", "edited")

        overrides = (
            {"GIT_DIR": "../.git", "GIT_WORK_TREE": ".."},
            {"GIT_COMMON_DIR": "../.git"},
            {"GIT_OBJECT_DIRECTORY": "../.git/objects"},
        )
        for values in overrides:
            with self.subTest(values=values), patch.dict(os.environ, values):
                repo = Repository.discover(nested)
                self.assertEqual(repo.staged(), {"edited"})

    def test_relative_work_tree_keeps_the_linked_worktree(self) -> None:
        self.commit("edited", "untouched")
        linked = Path(self.temp.name) / "linked"
        self.git("worktree", "add", "--detach", "-q", str(linked))
        nested = linked / "nested"
        nested.mkdir()
        (linked / "edited").write_bytes(b"unstaged edit")
        env = {**os.environ, "GIT_DIR": str(linked / ".git"), "GIT_WORK_TREE": ".."}

        repo = Repository.discover(nested, env=env)

        self.assertEqual(repo.worktree(), {"edited"})

    def test_sha256_commits_use_the_full_object_name(self) -> None:
        self.root = Path(self.temp.name, "sha256")
        self.root.mkdir()
        initialized = subprocess.run(
            ["git", "init", "-q", "--object-format=sha256"],
            cwd=self.root,
            check=False,
            capture_output=True,
        )
        if initialized.returncode:
            self.skipTest("installed Git has no SHA-256 repository support")
        self.commit("root")
        tip = self.commit("b" * 64)
        history = Repository.discover(self.root).history("HEAD", 10)
        self.assertEqual([(c.oid, c.paths) for c in history], [(tip, {"b" * 64})])
        self.assertEqual(len(tip), 64)
        self.assertEqual(
            Repository.discover(self.root).rename_history("HEAD", 10)[0].oid, tip
        )

    def test_exact_rename_chain_and_empty_history_commits(self) -> None:
        self.commit("original")
        self.git("mv", "original", "middle")
        middle = self.commit()
        self.git("mv", "middle", "final")
        final = self.commit()
        empty = self.commit()
        self.assertEqual(
            [(c.oid, c.changes) for c in self.repo.rename_history("HEAD", 10)],
            [
                (empty, ()),
                (final, (PathChange("R", "final", "middle"),)),
                (middle, (PathChange("R", "middle", "original"),)),
            ],
        )
        self.assertEqual(self.repo.rename_history("HEAD", 1)[0].oid, empty)

    def test_rename_merge_is_relative_to_first_parent(self) -> None:
        base = self.commit("old")
        self.git("switch", "-qc", "feature")
        self.git("mv", "old", "middle")
        self.commit()
        self.git("mv", "middle", "new")
        self.commit()
        self.git("switch", "-q", "main")
        self.git("merge", "--no-ff", "-qm", "merge moves", "feature")
        merge = self.repo.head()
        expected = (PathChange("R", "new", "old"),)
        self.assertEqual(
            [(c.oid, c.changes) for c in self.repo.rename_history("HEAD", 20)],
            [(merge, expected)],
        )
        self.assertEqual(self.repo.branch_path_changes(base), expected)

    def test_copy_config_and_edited_moves_do_not_create_exact_renames(self) -> None:
        self.commit("original", "edited")
        (self.root / "edited").write_bytes(b"distinct original contents\n")
        self.commit()
        (self.root / "copied").write_bytes((self.root / "original").read_bytes())
        self.git("mv", "edited", "moved")
        (self.root / "moved").write_bytes(b"entirely different contents\n")
        self.git("add", ".")
        self.git("config", "diff.renames", "copies")
        self.assertEqual(
            set(self.repo.staged_changes()),
            {
                PathChange("A", "copied"),
                PathChange("D", "edited"),
                PathChange("A", "moved"),
            },
        )

    def test_branch_deltas_keep_rename_then_edit_and_recreated_path(self) -> None:
        base = self.commit("old", "reused")
        self.git("mv", "old", "new")
        self.commit()
        self.commit("new")
        self.git("rm", "reused")
        self.commit()
        self.commit("reused")
        self.assertEqual(
            self.repo.branch_rename_deltas(base, 4),
            [
                (PathChange("A", "reused"),),
                (PathChange("D", "reused"),),
                (PathChange("M", "new"),),
                (PathChange("R", "new", "old"),),
            ],
        )
        self.assertEqual(self.repo.branch_rename_deltas("HEAD", 4), [])
        self.assertEqual(
            self.repo.branch_rename_deltas(base, 3),
            [self.repo.branch_path_changes(base)],
        )

    def test_branch_deltas_fall_back_for_second_parent_base(self) -> None:
        self.commit("initial")
        self.git("switch", "-qc", "feature")
        base = self.commit("side")
        self.git("switch", "-q", "main")
        self.commit("main")
        self.git("merge", "--no-ff", "-qm", "merge", "feature")
        self.assertEqual(
            self.repo.branch_rename_deltas(base, 10),
            [self.repo.branch_path_changes(base)],
        )

    def test_staged_change_metadata_before_first_commit(self) -> None:
        (self.root / "new").write_bytes(b"new file")
        self.git("add", ".")
        self.assertEqual(self.repo.staged_changes(), (PathChange("A", "new"),))

    def test_rename_history_omits_shallow_boundary(self) -> None:
        base = self.commit("original")
        self.git("mv", "original", "middle")
        self.commit()
        self.git("mv", "middle", "final")
        tip = self.commit()
        dest = Path(self.temp.name, "shallow")
        self.git("clone", "-q", "--depth=2", self.root.resolve().as_uri(), str(dest))
        self.assertEqual(
            [
                (c.oid, c.changes)
                for c in Repository.discover(dest).rename_history("HEAD", 100)
            ],
            [(tip, (PathChange("R", "final", "middle"),))],
        )
        self.git("-C", str(dest), "fetch", "-q", "--depth=1", "origin", base)
        shallow = Repository.discover(dest)
        self.assertEqual(
            shallow.branch_rename_deltas(base, 10),
            [shallow.branch_path_changes(base)],
        )

    @unittest.skipIf(os.name == "nt", "NTFS forbids newline and tab in names")
    def test_rename_metadata_preserves_unusual_paths_and_subdirectory_context(
        self,
    ) -> None:
        original = "\noriginal\t"
        destination = "nested/renamed\n"
        self.commit(original)
        (self.root / "nested").mkdir()
        self.git("mv", original, destination)
        self.git("config", "diff.relative", "true")
        self.git("config", "color.ui", "always")
        self.git("config", "diff.renames", "copies")
        repo = Repository.discover(self.root / "nested")
        self.assertEqual(
            repo.staged_changes(), (PathChange("R", destination, original),)
        )
        tip = self.commit()
        self.assertEqual(
            [(c.oid, c.changes) for c in repo.rename_history("HEAD", 10)],
            [(tip, (PathChange("R", destination, original),))],
        )

    def test_outside_work_tree_reports_git_error(self) -> None:
        with self.assertRaises(GitError):
            Repository.discover(Path(self.temp.name))

    def test_worktree_includes_all_change_states_from_subdirectory(self) -> None:
        self.commit("staged", "unstaged", "deleted", "renamed")
        (self.root / "staged").write_bytes(b"staged change")
        self.git("add", "staged")
        (self.root / "staged").write_bytes(b"another unstaged change")
        (self.root / "unstaged").write_bytes(b"unstaged change")
        (self.root / "deleted").unlink()
        self.git("mv", "renamed", "destination")
        (self.root / "sub").mkdir()
        (self.root / "sub" / "new").write_bytes(b"new")
        (self.root / ".git" / "info" / "exclude").write_text("ignored\n")
        (self.root / "ignored").write_bytes(b"ignored")
        self.git("config", "status.relativePaths", "true")
        repo = Repository.discover(self.root / "sub")
        snapshot = repo.worktree_snapshot()
        self.assertEqual(snapshot.unstaged_deleted, {"deleted"})
        self.assertEqual(snapshot.untracked, {"sub/new"})
        self.assertEqual(
            repo.worktree(),
            {
                "staged",
                "unstaged",
                "deleted",
                "renamed",
                "destination",
                "sub/new",
            },
        )

    def test_worktree_before_first_commit_includes_untracked_files(self) -> None:
        (self.root / "staged").write_bytes(b"one")
        self.git("add", "staged")
        (self.root / "new").write_bytes(b"two")
        self.assertEqual(self.repo.worktree(), {"staged", "new"})

    def test_worktree_reports_untracked_nested_repositories_as_paths(self) -> None:
        self.commit("tracked")
        vendor = self.root / "vendor"
        vendor.mkdir()
        self.git("init", "-q", str(vendor / "embedded"))
        origin = Path(self.temp.name, "origin")
        self.git("init", "-q", str(origin))
        self.git("-C", str(origin), "commit", "--allow-empty", "-qm", "initial")
        self.git(
            "-C",
            str(origin),
            "worktree",
            "add",
            "--detach",
            "-q",
            str(vendor / "linked"),
        )
        ordinary = vendor / "ordinary"
        ordinary.mkdir()
        (ordinary / "file").write_bytes(b"ordinary")

        snapshot = self.repo.worktree_snapshot()

        paths = {"vendor/embedded", "vendor/linked", "vendor/ordinary/file"}
        self.assertEqual(snapshot.changed, paths)
        self.assertEqual(snapshot.untracked, paths)

    @unittest.skipIf(os.name == "nt", "NTFS forbids control characters in names")
    def test_worktree_preserves_newline_and_tab_paths(self) -> None:
        names = {"trailing\n", "a\tb", " lead", "-option"}
        self.commit(*names)
        for name in names:
            (self.root / name).write_bytes(b"changed")
        self.assertEqual(self.repo.worktree(), names)

    def test_sparse_worktree_does_not_treat_omitted_files_as_deleted(self) -> None:
        self.commit("included/a", "omitted/b")
        self.git("sparse-checkout", "set", "included")
        (self.root / "included" / "a").write_bytes(b"changed")
        self.assertEqual(self.repo.worktree(), {"included/a"})
        snapshot = self.repo.worktree_snapshot()
        self.assertEqual(snapshot.unstaged_deleted, set())
        self.assertEqual(self.repo.worktree_moves(snapshot), ())

    @unittest.skipIf(os.name == "nt", "NTFS forbids control characters in names")
    def test_worktree_moves_use_index_blobs_and_preserve_odd_names(self) -> None:
        old, new = "-old\n\t", "nested/new\n"
        self.commit(old)
        (self.root / old).write_bytes(b"staged content, distinct from HEAD")
        self.git("add", "--", old)
        (self.root / "nested").mkdir()
        (self.root / old).rename(self.root / new)
        (self.root / "ignored").write_bytes((self.root / new).read_bytes())
        (self.root / ".git/info/exclude").write_text("ignored\n")
        (self.root / ".git/info/attributes").write_text("* filter=demo\n")
        self.git("config", "filter.demo.clean", "this-program-must-not-run")
        self.git("config", "filter.demo.process", "this-program-must-not-run")
        self.git("config", "filter.demo.required", "true")
        self.git("config", "core.fsmonitor", "this-program-must-not-run")
        index = self.root / ".git/index"
        before = index.read_bytes(), index.stat().st_mtime_ns
        repo = Repository.discover(self.root / "nested")
        snapshot = repo.worktree_snapshot()
        self.assertEqual(snapshot, WorktreeSnapshot({old, new}, {old}, {new}))
        self.assertEqual(repo.worktree_moves(snapshot), (PathChange("R", new, old),))
        self.assertEqual((index.read_bytes(), index.stat().st_mtime_ns), before)

    def test_worktree_moves_return_without_git_reads_when_candidates_absent(
        self,
    ) -> None:
        for snapshot in (
            WorktreeSnapshot(set(), set(), set()),
            WorktreeSnapshot({"new"}, set(), {"new"}),
            WorktreeSnapshot({"old"}, {"old"}, set()),
        ):
            with patch.object(Repository, "_git", side_effect=AssertionError("read")):
                self.assertEqual(self.repo.worktree_moves(snapshot), ())

    def test_small_worktree_move_limits_index_metadata(self) -> None:
        old = "-old" if os.name == "nt" else ":(glob)*[old]"
        self.commit(old, *(f"quiet/file-{i:02d}" for i in range(40)))
        (self.root / old).rename(self.root / "new")
        snapshot = self.repo.worktree_snapshot()
        index_rows: list[bytes] = []
        run_git = Repository._git

        def measure_git(
            repo: Repository,
            *args: str,
            allow_missing: bool = False,
            input_data: bytes | None = None,
        ) -> subprocess.CompletedProcess[bytes]:
            result = run_git(
                repo, *args, allow_missing=allow_missing, input_data=input_data
            )
            if "ls-files" in args:
                index_rows.append(result.stdout)
            return result

        with patch.object(Repository, "_git", measure_git):
            moves = self.repo.worktree_moves(snapshot)

        self.assertEqual(moves, (PathChange("R", "new", old),))
        self.assertLess(sum(map(len, index_rows)), 512)

    def test_worktree_move_uses_alternate_index_when_a_file_becomes_a_directory(
        self,
    ) -> None:
        self.commit("old")
        old = self.root / "old"
        alternate = self.root / ".git" / "alternate-index"
        with patch.dict(os.environ, {"GIT_INDEX_FILE": str(alternate)}):
            self.git("read-tree", "HEAD")
            old.write_bytes(b"only in the alternate index")
            self.git("add", "--", "old")
            content = old.read_bytes()
            old.unlink()
            old.mkdir()
            (old / "new").write_bytes(content)

            moves = self.repo.worktree_moves(self.repo.worktree_snapshot())

        self.assertEqual(moves, (PathChange("R", "old/new", "old"),))

    def test_worktree_review_keeps_move_when_only_deletion_is_staged(self) -> None:
        old, new, companion = "src/old", "src/new", "tests/companion"
        self.commit(old, companion)
        self.commit(old, companion)
        self.commit("unrelated")
        (self.root / old).rename(self.root / new)
        settings = Settings(min_support=1, min_lift=1.0)
        before = inspect_diff(
            self.repo,
            settings,
            10,
            None,
            worktree=True,
            follow_renames=True,
            focus_patterns=(new,),
        )
        self.assertEqual(
            [(item.path, item.trigger) for item in before.suggestions],
            [(companion, new)],
        )
        self.git("add", "-u")
        index = self.root / ".git" / "index"
        index_bytes = index.read_bytes()

        after = inspect_diff(
            self.repo,
            settings,
            10,
            None,
            worktree=True,
            follow_renames=True,
            focus_patterns=(new,),
        )

        self.assertEqual(after, before)
        self.assertEqual(index.read_bytes(), index_bytes)

    def test_worktree_move_replacement_uses_only_incoming_file_history(self) -> None:
        source, destination = "source", "destination"
        current_check, retired_check = "current-check", "retired-check"
        self.commit(source, destination, current_check, retired_check)
        for _ in range(2):
            self.commit(source, current_check)
            self.commit(destination, retired_check)
        self.commit("unrelated")
        self.git("rm", "--", destination)
        (self.root / source).rename(self.root / destination)
        settings = Settings(min_support=2, min_confidence=0.5)

        for source_staged in (False, True):
            with self.subTest(source_staged=source_staged):
                if source_staged:
                    self.git("add", "-u", "--", source)

                result = inspect_diff(
                    self.repo,
                    settings,
                    10,
                    None,
                    worktree=True,
                    follow_renames=True,
                    focus_patterns=(destination,),
                )

                self.assertEqual(result.changed, [destination, source])
                self.assertEqual(result.previous_paths, {destination: [source]})
                self.assertEqual(
                    [
                        (item.path, item.trigger, item.confidence)
                        for item in result.suggestions
                    ],
                    [(current_check, destination, 1.0)],
                )

    def test_worktree_move_counts_staged_and_unstaged_sources_together(self) -> None:
        self.commit("staged", "unstaged")
        self.git("rm", "--", "staged")
        (self.root / "unstaged").rename(self.root / "destination")

        result = inspect_diff(
            self.repo, Settings(), 10, None, worktree=True, follow_renames=True
        )

        self.assertEqual(result.previous_paths, {})

    def test_worktree_review_keeps_move_when_staging_its_destination(self) -> None:
        old, new, companion = "src/old", "src/new", "tests/companion"
        self.commit(old, companion)
        self.commit(old, companion)
        self.commit("unrelated")
        (self.root / old).rename(self.root / new)
        settings = Settings(min_support=1, min_lift=1.0)
        for options in (("--intent-to-add",), ()):
            with self.subTest(options=options):
                self.git("add", *options, "--", new)
                expected_delta = () if options else (PathChange("A", new),)
                self.assertEqual(self.repo.staged_changes(), expected_delta)
                index = self.root / ".git" / "index"
                index_bytes = index.read_bytes()

                result = inspect_diff(
                    self.repo,
                    settings,
                    10,
                    None,
                    worktree=True,
                    follow_renames=True,
                    focus_patterns=(new,),
                )

                self.assertEqual(result.previous_paths, {new: [old]})
                self.assertEqual(
                    [(item.path, item.trigger) for item in result.suggestions],
                    [(companion, new)],
                )
                self.assertEqual(index.read_bytes(), index_bytes)

    def test_worktree_intent_to_add_starts_a_new_path_lifetime(self) -> None:
        path, companion = "parser.py", "test_parser.py"
        self.commit("README")
        for _ in range(3):
            self.commit(path, companion)
            self.commit("README")
        self.git("rm", "--", path)
        self.commit()
        (self.root / path).write_bytes(b"A new and unrelated implementation\n")
        index = self.root / ".git" / "index"

        for options in (None, ("--intent-to-add",), ()):
            with self.subTest(options=options):
                if options is not None:
                    self.git("add", *options, "--", path)
                index_bytes = index.read_bytes()

                result = inspect_diff(
                    self.repo,
                    Settings(),
                    20,
                    None,
                    worktree=True,
                    follow_renames=True,
                    focus_patterns=(path,),
                )

                self.assertEqual(result.changed, [path])
                self.assertEqual(result.focus_paths, [path])
                self.assertEqual(result.previous_paths, {})
                self.assertEqual(result.suggestions, [])
                self.assertEqual(index.read_bytes(), index_bytes)

    def test_staged_review_does_not_recommend_recreated_intent_to_add_path(
        self,
    ) -> None:
        path, companion = "parser.py", "test_parser.py"
        self.commit("README")
        for _ in range(3):
            self.commit(path, companion)
            self.commit("README")
        self.git("rm", "--", path)
        self.commit()
        (self.root / path).write_bytes(b"A new and unrelated implementation\n")
        self.git("add", "--intent-to-add", "--", path)
        with (self.root / companion).open("ab") as stream:
            stream.write(b"staged edit\n")
        self.git("add", "--", companion)
        index = self.root / ".git" / "index"
        index_bytes = index.read_bytes()

        result = inspect_diff(self.repo, Settings(), 20, None, follow_renames=True)

        self.assertEqual(result.changed, [companion])
        self.assertEqual(result.suggestions, [])
        self.assertEqual(index.read_bytes(), index_bytes)

    def test_intent_to_add_distinguishes_placeholders_from_staged_empty_files(
        self,
    ) -> None:
        tip = self.commit("existing", "old")
        self.git("mv", "old", "renamed")
        (self.root / "staged-empty").touch()
        self.git("add", "--", "staged-empty")
        self.git("rm", "--cached", "--", "existing")
        (self.root / "placeholder-empty").touch()
        (self.root / "placeholder-content").write_bytes(b"new contents\n")
        placeholders = {"existing", "placeholder-empty", "placeholder-content"}
        self.git("add", "--intent-to-add", "--", *sorted(placeholders))
        index = self.root / ".git" / "index"
        index_bytes = index.read_bytes()

        actual = self.repo.intent_to_add(base_oid=tip)

        self.assertEqual(actual, placeholders)
        self.assertEqual(index.read_bytes(), index_bytes)

    def test_worktree_move_counts_staged_and_untracked_destinations_together(
        self,
    ) -> None:
        self.commit("old")
        (self.root / "old").rename(self.root / "staged")
        self.git("add", "--", "staged")
        (self.root / "untracked").write_bytes((self.root / "staged").read_bytes())

        result = inspect_diff(
            self.repo, Settings(), 10, None, worktree=True, follow_renames=True
        )

        self.assertEqual(result.previous_paths, {})

    def test_worktree_move_needs_exact_bytes_at_a_staged_destination(self) -> None:
        self.commit("old")
        destination = self.root / "new"
        (self.root / "old").rename(destination)
        self.git("add", "--", "new")
        destination.write_bytes(destination.read_bytes().upper())

        result = inspect_diff(
            self.repo, Settings(), 10, None, worktree=True, follow_renames=True
        )

        self.assertEqual(result.previous_paths, {})

    def test_worktree_move_skips_staged_deletion_still_present_and_ignored(
        self,
    ) -> None:
        self.commit("kept")
        (self.root / ".git" / "info" / "exclude").write_bytes(b"/kept\n")
        self.git("rm", "--cached", "--", "kept")
        (self.root / "copy").write_bytes((self.root / "kept").read_bytes())

        result = inspect_diff(
            self.repo, Settings(), 10, None, worktree=True, follow_renames=True
        )

        self.assertEqual(result.previous_paths, {})

    def test_worktree_move_follows_staged_deletions_through_type_changes(self) -> None:
        old_file = self.root / "file-to-dir"
        old_child = self.root / "dir-to-file" / "old"
        self.commit("file-to-dir", "dir-to-file/old")
        self.commit("file-to-dir")
        file_bytes, child_bytes = old_file.read_bytes(), old_child.read_bytes()
        self.git("rm", "--", "file-to-dir", "dir-to-file/old")
        old_file.mkdir()
        (old_file / "new").write_bytes(file_bytes)
        if old_child.parent.is_dir():
            old_child.parent.rmdir()
        old_child.parent.write_bytes(child_bytes)

        result = inspect_diff(
            self.repo, Settings(), 10, None, worktree=True, follow_renames=True
        )

        self.assertEqual(
            result.previous_paths,
            {"dir-to-file": ["dir-to-file/old"], "file-to-dir/new": ["file-to-dir"]},
        )

    def test_worktree_snapshot_excludes_all_unmerged_deletion_candidates(self) -> None:
        self.commit("seed")
        oid = self.git("rev-parse", "HEAD:seed")
        stages = {
            "DD": (1,),
            "AU": (2,),
            "UD": (1, 2),
            "UA": (3,),
            "DU": (1, 3),
            "AA": (2, 3),
            "UU": (1, 2, 3),
        }
        entries = "".join(
            f"100644 {oid} {stage}\t{status}\n"
            for status, values in stages.items()
            for stage in values
        )
        subprocess.run(
            ["git", "update-index", "--index-info"],
            cwd=self.root,
            input=entries.encode(),
            check=True,
        )
        (self.root / "new").write_bytes(b"one more line\n")
        snapshot = self.repo.worktree_snapshot()
        self.assertEqual(snapshot.changed, set(stages) | {"new"})
        self.assertEqual(snapshot.unstaged_deleted, set())
        self.assertEqual(snapshot.untracked, {"new"})
        self.assertEqual(self.repo.worktree_moves(snapshot), ())

    def test_worktree_moves_skip_missing_old_blobs(self) -> None:
        self.commit("old")
        oid = self.git("rev-parse", ":old")
        (self.root / "old").rename(self.root / "new")
        snapshot = self.repo.worktree_snapshot()
        blob = self.root / ".git/objects" / oid[:2] / oid[2:]
        blob.chmod(0o600)
        blob.unlink()
        self.assertEqual(self.repo.worktree_moves(snapshot), ())

    @unittest.skipIf(os.name == "nt", "Symlinks need additional Windows privileges")
    def test_worktree_moves_skip_deleted_symlinks(self) -> None:
        (self.root / "old-link").symlink_to("target")
        self.commit()
        (self.root / "old-link").unlink()
        (self.root / "new").write_text("target")
        snapshot = self.repo.worktree_snapshot()
        self.assertEqual(snapshot.unstaged_deleted, {"old-link"})
        self.assertEqual(self.repo.worktree_moves(snapshot), ())

    def test_worktree_suppresses_clean_and_process_filters(self) -> None:
        self.commit("filtered")
        (self.root / ".gitattributes").write_text("filtered filter=demo\n")
        (self.root / "filtered").write_bytes(b"changed bytes")
        self.git("config", "filter.demo.clean", "this-program-must-not-run")
        self.git("config", "filter.demo.process", "this-program-must-not-run")
        self.git("config", "filter.demo.required", "true")
        self.assertEqual(self.repo.worktree(), {"filtered", ".gitattributes"})

    def test_worktree_reads_submodule_commits_without_scanning_its_filters(
        self,
    ) -> None:
        self.commit("root")
        source = Path(self.temp.name, "module-source")
        self.git("init", "-q", "-b", "main", str(source))
        subprocess.run(
            ["git", "-C", str(source), "commit", "--allow-empty", "-qm", "initial"],
            check=True,
        )
        self.git(
            "-c",
            "protocol.file.allow=always",
            "submodule",
            "add",
            "-q",
            str(source),
            "module",
        )
        self.git("commit", "-qam", "add submodule")
        module = self.root / "module"
        subprocess.run(
            ["git", "-C", str(module), "commit", "--allow-empty", "-qm", "advance"],
            check=True,
        )
        (module / ".gitattributes").write_text("* filter=bad\n")
        subprocess.run(
            ["git", "-C", str(module), "config", "filter.bad.clean", "must-not-run"],
            check=True,
        )
        (module / "untracked").write_bytes(b"local edit")
        self.assertEqual(self.repo.worktree(), {"module"})
        self.git("add", "module")
        self.git("commit", "-qm", "update submodule")
        self.assertEqual(self.repo.worktree(), set())
