"""Verify the browser demo receives the actual three CLI outcomes."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.build_demo_site import build_site
from whatelse import __version__


class DemoSiteTests(unittest.TestCase):
    def test_build_preserves_the_recommendation_and_both_omission_reasons(self) -> None:
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "site"
            build_site(output)
            html = (output / "index.html").read_text(encoding="utf-8")
            preview = (output / "parser-history.png").read_bytes()
            data = json.loads((output / "data.json").read_text(encoding="utf-8"))

        self.assertIn(
            f"releases/download/v{__version__}/git_whatelse-{__version__}-py3-none-any.whl",
            html,
        )
        self.assertIn(
            f'href="https://github.com/cynkai/git-whatelse/blob/v{__version__}/'
            'examples/companion-files.yml"',
            html,
        )
        self.assertNotIn("__GIT_WHATELSE_VERSION__", html)
        self.assertTrue(preview.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(data["tool_version"], __version__)
        scenarios = data["scenarios"]
        parser_only = scenarios["parser-only"]
        both = scenarios["parser-and-test"]
        strict = scenarios["higher-threshold"]
        self.assertEqual(parser_only["status"], "recommended")
        self.assertEqual(parser_only["changed"], ["src/parser.py"])
        self.assertEqual(parser_only["suggestion"]["path"], "tests/test_parser.py")
        self.assertEqual(
            (
                parser_only["suggestion"]["together"],
                parser_only["suggestion"]["trigger_commits"],
            ),
            (4, 5),
        )
        self.assertEqual(
            [entry["oid"] for entry in parser_only["evidence"]],
            parser_only["suggestion"]["evidence"],
        )
        self.assertTrue(all(entry["subject"] for entry in parser_only["evidence"]))
        self.assertEqual(both["status"], "already_changed")
        self.assertEqual(both["changed"], ["src/parser.py", "tests/test_parser.py"])
        self.assertIsNone(both["suggestion"])
        self.assertEqual(both["evidence"], [])
        self.assertEqual(strict["status"], "below_threshold")
        self.assertLess(strict["suggestion"]["confidence"], strict["min_confidence"])
        self.assertEqual(strict["evidence"], parser_only["evidence"])


if __name__ == "__main__":
    unittest.main()
