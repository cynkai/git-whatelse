"""Archived replay reports identify the implementation that generated them."""

import io
import json
import unittest
from contextlib import redirect_stdout
from dataclasses import replace

from whatelse import __version__
from whatelse.demo import demo_environment, demo_repository
from whatelse.policy import Policy
from whatelse.replay_command import print_replay
from whatelse.replay_policies import ReplayOptions
from whatelse.repository import Repository


class ReplayVersionTests(unittest.TestCase):
    def test_reports_identify_the_running_version_for_every_replay_shape(self) -> None:
        # Given single, axis, single-policy and batch replays on the same history.
        options = ReplayOptions(
            revision=None,
            trials=2,
            lookback=None,
            skip_trials=0,
            focus_patterns=(),
            hidden_path_patterns=(),
            tracked_only=False,
            follow_renames=False,
            compare=None,
            compare_policies=(),
            details=False,
            diagnose=False,
            top_curve=(),
            as_json=False,
        )
        with demo_repository() as root:
            repo = Repository.discover(root, env=demo_environment())
            candidates = (root / "same.json", root / "broader.json")
            candidates[0].write_text("{}", encoding="utf-8")
            candidates[1].write_text('{"broader":true}', encoding="utf-8")
            shapes = (
                options,
                replace(options, compare="broader"),
                replace(options, compare_policies=candidates[:1]),
                replace(options, compare_policies=candidates),
            )
            for shape in shapes:
                for as_json, as_markdown in (
                    (True, False),
                    (False, True),
                    (False, False),
                ):
                    with self.subTest(shape=shape, json=as_json, markdown=as_markdown):
                        output = io.StringIO()
                        # When the report is rendered in each supported format.
                        with redirect_stdout(output):
                            status = print_replay(
                                repo,
                                Policy(),
                                None,
                                replace(
                                    shape, as_json=as_json, as_markdown=as_markdown
                                ),
                            )
                        # Then version provenance is present exactly once.
                        self.assertEqual(status, 0)
                        if as_json:
                            payload = json.loads(output.getvalue())
                            self.assertEqual(payload["tool_version"], __version__)
                        else:
                            version_line = (
                                f"- git-whatelse {__version__}."
                                if as_markdown
                                else f"git-whatelse {__version__} replay"
                            )
                            self.assertEqual(
                                output.getvalue().splitlines().count(version_line), 1
                            )


if __name__ == "__main__":
    unittest.main()
