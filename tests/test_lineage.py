import unittest

from whatelse.analysis import Settings, rank
from whatelse.git_changes import ChangeCommit, PathChange
from whatelse.lineage import prepare_history, project_history, project_prepared_history


class LineageTests(unittest.TestCase):
    def test_prepared_windows_preserve_renames_creation_boundaries_and_bulk_counts(
        self,
    ) -> None:
        history = [
            ChangeCommit("newest", (PathChange("M", "new"), PathChange("M", "test"))),
            ChangeCommit("move", (PathChange("R", "new", "old"),)),
            ChangeCommit(
                "bulk",
                (
                    PathChange("M", "old"),
                    PathChange("M", "test"),
                    PathChange("D", "retired"),
                ),
            ),
            ChangeCommit("create", (PathChange("A", "old"), PathChange("M", "test"))),
            ChangeCommit(
                "previous-life", (PathChange("M", "old"), PathChange("M", "test"))
            ),
        ]
        prepared = tuple(prepare_history(iter(history)))
        current = project_prepared_history(prepared, {"new", "test"}, ())
        earlier = project_prepared_history(prepared[2:], {"old", "test"}, ())

        self.assertEqual(
            [row.paths for row in current.commits],
            [{"new", "test"}, set(), {"new", "test"}, {"new", "test"}, {"test"}],
        )
        self.assertEqual([row.edit_count for row in current.commits], [2, 0, 3, 2, 2])
        self.assertEqual(current.previous_paths, {"new": ["old"]})
        self.assertEqual(
            [row.paths for row in earlier.commits],
            [{"old", "test"}, {"old", "test"}, {"test"}],
        )
        self.assertEqual([row.edit_count for row in earlier.commits], [3, 2, 2])
        self.assertEqual(earlier.previous_paths, {})
        self.assertEqual(
            project_prepared_history(prepared, {"new", "test"}, ()), current
        )

    def test_recreated_path_has_no_evidence_from_previous_lifetime(self) -> None:
        history = [
            ChangeCommit("create", (PathChange("A", "parser"),)),
            ChangeCommit("delete", (PathChange("D", "parser"),)),
            ChangeCommit(
                "earlier", (PathChange("M", "parser"), PathChange("M", "test"))
            ),
        ]
        projected = project_history(history, {"parser", "test"}, ())

        self.assertEqual(projected.commits[0].paths, {"parser"})
        self.assertEqual(projected.commits[1].paths, set())
        self.assertEqual(projected.commits[2].paths, {"test"})
        self.assertEqual([row.edit_count for row in projected.commits], [1, 1, 2])

    def test_reverse_moves_read_the_same_child_snapshot(self) -> None:
        history = [
            ChangeCommit(
                "move", (PathChange("R", "b", "a"), PathChange("R", "c", "b"))
            ),
            ChangeCommit("orig-a", (PathChange("M", "a"), PathChange("M", "test-a"))),
            ChangeCommit("orig-b", (PathChange("M", "b"), PathChange("M", "test-b"))),
        ]
        projected = project_history(history, {"b", "c", "test-a", "test-b"}, ())

        self.assertEqual(projected.commits[0].edit_count, 0)
        self.assertEqual(projected.commits[1].paths, {"b", "test-a"})
        self.assertEqual(projected.commits[2].paths, {"c", "test-b"})

    def test_retired_paths_keep_bulk_commit_out_even_when_projection_shrinks_it(
        self,
    ) -> None:
        history = [
            ChangeCommit(
                "bulk",
                (
                    PathChange("M", "parser"),
                    PathChange("M", "test"),
                    PathChange("D", "retired"),
                ),
            ),
        ]
        projected = project_history(history, {"parser", "test"}, ())

        self.assertEqual(projected.commits[0].paths, {"parser", "test"})
        self.assertEqual(projected.commits[0].edit_count, 3)
        settings = Settings(min_support=1, min_confidence=0, min_lift=1, max_files=2)
        self.assertEqual(rank(projected.commits, {"parser"}, {"test"}, settings), [])

    def test_current_addition_does_not_reuse_older_path_as_a_trigger(self) -> None:
        pending = (PathChange("A", "parser"),)
        previous = ChangeCommit("previous", (PathChange("M", "parser"),))
        projected = project_history([previous], {"parser"}, pending)

        self.assertEqual(projected.commits[0].paths, set())
