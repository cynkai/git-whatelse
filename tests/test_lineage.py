import unittest

from whatelse.analysis import Settings, rank
from whatelse.git_changes import ChangeCommit, PathChange
from whatelse.lineage import project_history


class LineageTests(unittest.TestCase):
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
