import subprocess
import tempfile
import unittest
from pathlib import Path

from whatelse.analysis import Settings, replay
from whatelse.demo import demo_environment
from whatelse.rename_replay import _raw_commit, replay_with_renames
from whatelse.repository import Repository


class RenameReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = demo_environment()
        self.git("init", "-q", "-b", "main", "--template=")
        self.repo = Repository.discover(self.root, env=self.env)

    def git(self, *args: str) -> str:
        return subprocess.check_output(
            ["git", *args],
            cwd=self.root,
            env=self.env,
            text=True,
        ).strip()

    def commit(self, *paths: str) -> str:
        for name in paths:
            with (self.root / name).open("ab") as handle:
                handle.write(f"edit {name}\n".encode())
        self.git("add", "-A")
        self.git("commit", "--allow-empty", "-qm", "record")
        return self.git("rev-parse", "HEAD")

    def paired_history(self) -> None:
        self.commit("source-old", "test-old", "docs")
        for _ in range(3):
            self.commit("source-old", "test-old")
            self.commit("docs")

    def run_at(self, revision: str, *, lookback: int | None = None, skip: int = 0):
        return replay_with_renames(
            self.repo.rename_history(revision, 100),
            Settings(),
            1,
            tracked_at_tip=self.repo.tree_paths(revision),
            details=True,
            lookback=lookback,
            skip_trials=skip,
        )

    def test_raw_sampling_and_lifecycle_match_no_rename_git_output(self) -> None:
        self.paired_history()
        self.git("mv", "source-old", "source")
        self.commit()
        self.git("rm", "docs")
        self.commit("new")
        renamed = [_raw_commit(c) for c in self.repo.rename_history("HEAD", 100)]
        self.assertEqual(renamed, self.repo.lifecycle_history("HEAD", 100))

    def test_completed_moves_recover_evidence_for_current_paths(self) -> None:
        self.paired_history()
        self.git("mv", "source-old", "source")
        self.git("mv", "test-old", "test")
        self.commit()
        self.commit("source", "test")
        raw = replay(
            self.repo.lifecycle_history("HEAD", 100),
            Settings(),
            1,
            tracked_at_tip=self.repo.tree_paths("HEAD"),
            details=True,
        )
        followed = self.run_at("HEAD")
        self.assertEqual(raw.hits, 0)
        self.assertEqual(followed.hits, 1)
        self.assertEqual(followed.trials, raw.trials)
        self.assertEqual(followed.details[0].hidden, raw.details[0].hidden)
        self.assertEqual(followed.details[0].suggestions, (followed.details[0].hidden,))
        self.assertTrue(
            set(followed.details[0].frequency) <= {"source", "test", "docs"}
        )

    def test_future_move_cannot_change_an_earlier_trial(self) -> None:
        self.paired_history()
        self.git("mv", "source-old", "source")
        self.git("mv", "test-old", "test")
        self.commit()
        target = self.commit("source", "test")
        before = self.run_at(target, lookback=7)
        self.git("mv", "source", "future-source")
        self.commit()
        after = self.run_at("HEAD", lookback=7, skip=1)
        self.assertEqual(after, before)

    def test_held_out_move_does_not_supply_training_identity(self) -> None:
        self.paired_history()
        self.git("mv", "source-old", "unseen")
        self.commit()
        result = self.run_at("HEAD")
        row = result.details[0]
        self.assertEqual(set(row.visible) | {row.hidden}, {"source-old", "unseen"})
        self.assertNotIn("unseen", row.suggestions)
        self.assertNotIn("unseen", row.frequency)
        self.assertEqual(row.hidden_tracked, row.hidden == "source-old")

    def test_edited_moves_start_fresh_evidence(self) -> None:
        self.paired_history()
        self.git("mv", "source-old", "source")
        self.git("mv", "test-old", "test")
        (self.root / "source").write_bytes(b"completely rewritten source")
        (self.root / "test").write_bytes(b"completely rewritten test")
        self.commit()
        self.commit("source", "test")
        result = self.run_at("HEAD")
        self.assertEqual(result.hits, 0)
        self.assertEqual(result.covered, 0)
