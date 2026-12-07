"""Verify the browser demo receives the actual three CLI outcomes."""

import json
import re
import unittest
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.build_demo_site import ROOT, build_site
from whatelse import __version__


class DemoSiteTests(unittest.TestCase):
    def test_build_preserves_the_recommendation_and_both_omission_reasons(self) -> None:
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "site"
            build_site(output)
            html = (output / "index.html").read_text(encoding="utf-8")
            preview = (output / "parser-history.png").read_bytes()
            download = (output / "companion-files.yml").read_bytes()
            data = json.loads((output / "data.json").read_text(encoding="utf-8"))

        self.assertIn(
            f"releases/download/v{__version__}/git_whatelse-{__version__}-py3-none-any.whl",
            html,
        )
        command = re.search(
            r'<textarea id="branch-review-command"[^>]*>(.*?)</textarea>', html
        )
        assert command is not None
        self.assertEqual(
            command.group(1),
            f"uvx --from https://github.com/cynkai/git-whatelse/releases/download/v{__version__}/"
            f"git_whatelse-{__version__}-py3-none-any.whl git-whatelse --base origin/main",
        )
        self.assertIn(
            f'href="https://github.com/cynkai/git-whatelse/blob/v{__version__}/'
            'examples/companion-files.yml"',
            html,
        )
        for section in (
            "install-the-workflow-from-your-terminal",
            "use-in-a-pull-request",
            "see-a-pr-review",
        ):
            self.assertIn(
                f'href="https://github.com/cynkai/git-whatelse/blob/v{__version__}/'
                f'README.md#{section}"',
                html,
            )
        self.assertNotIn("__GIT_WHATELSE_VERSION__", html)
        self.assertNotIn("__GIT_WHATELSE_WORKFLOW__", html)
        workflow = re.search(
            r'<textarea id="quick-start-workflow"[^>]*>(.*?)</textarea>',
            html,
            re.DOTALL,
        )
        assert workflow is not None
        source = (ROOT / "examples" / "companion-files.yml").read_text(encoding="utf-8")
        self.assertEqual(unescape(workflow.group(1)), source)
        self.assertIn('<a href="./companion-files.yml" download>', html)
        self.assertEqual(download, source.encode("utf-8"))
        self.assertIn(f"uses: cynkai/git-whatelse@v{__version__}\n", source)
        self.assertIn('<details id="workflow-source">', html)
        self.assertIn(
            '<label for="quick-start-workflow">Complete workflow YAML</label>', html
        )
        self.assertIn('<button id="copy-workflow" type="button" hidden>', html)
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

    def test_workflow_text_is_html_safe_and_preserved_verbatim(self) -> None:
        source = (
            "name: '<workflow> & review'\n"
            "run: echo '${{ inputs.base }}'\n"
            "# </textarea><script>alert('injected')</script>\n"
            "# __GIT_WHATELSE_VERSION__ __GIT_WHATELSE_WORKFLOW__\n"
        )
        read_text = Path.read_text

        def read_source(path: Path, encoding: str | None = None) -> str:
            if path == ROOT / "examples" / "companion-files.yml":
                return source
            return read_text(path, encoding=encoding)

        with (
            TemporaryDirectory() as temporary,
            patch.object(Path, "read_text", autospec=True, side_effect=read_source),
        ):
            output = Path(temporary) / "site"
            build_site(output)
            html = (output / "index.html").read_text(encoding="utf-8")

        workflow = re.search(
            r'<textarea id="quick-start-workflow"[^>]*>(.*?)</textarea>',
            html,
            re.DOTALL,
        )
        assert workflow is not None
        self.assertEqual(unescape(workflow.group(1)), source)
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;workflow&gt; &amp; review", html)


if __name__ == "__main__":
    unittest.main()
