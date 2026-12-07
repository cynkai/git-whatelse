import html
import unittest
from dataclasses import replace

from whatelse.analysis import Suggestion
from whatelse.review import Review, ReviewSnapshot
from whatelse.review_markdown import (
    MarkdownError,
    code,
    empty_review_hint,
    normalize_repository_url,
    render_review_markdown,
)


class ReviewMarkdownTests(unittest.TestCase):
    def test_inclusion_count_is_optional_and_does_not_render_patterns(self) -> None:
        review = Review("branch", None, 0, False, [], [])
        self.assertNotIn("Including", render_review_markdown(review))
        for patterns, expected in (
            (("<script>[x]*",), "Including suggestions matching 1 pattern."),
            (("tests/**", "docs/**"), "Including suggestions matching 2 patterns."),
        ):
            with self.subTest(patterns=patterns):
                content = render_review_markdown(review, include_suggestions=patterns)
                self.assertIn(expected, content)
                self.assertNotIn("<script>", content)

    def test_focus_matches_complete_changed_names_and_unions_patterns(self) -> None:
        snapshot = ReviewSnapshot(
            "staged",
            None,
            False,
            {"src/parser.py", "src/nested/other.py", "docs/parser.py"},
            set(),
            [],
            None,
        )
        self.assertIsNone(snapshot.focused_paths(()))
        self.assertEqual(
            snapshot.focused_paths(("src/*.py", "docs/**")),
            {"src/parser.py", "docs/parser.py"},
        )
        self.assertEqual(snapshot.focused_paths(("parser.py",)), set())

    def review(self, evidence: tuple[str, ...]) -> Review:
        return Review(
            scope="branch",
            history_tip="a" * 40,
            eligible_commits=10,
            shallow=False,
            changed=["src/parser.py"],
            suggestions=[
                Suggestion(
                    path="tests/test_parser.py",
                    trigger="src/parser.py",
                    together=4,
                    trigger_commits=5,
                    candidate_commits=4,
                    eligible_commits=10,
                    confidence=0.8,
                    lift=2.0,
                    evidence=evidence,
                )
            ],
        )

    def test_empty_branch_hint_requires_a_reproducible_review(self) -> None:
        # Given a branch review with evidence but no suggestions.
        review = replace(
            self.review(()),
            suggestions=[],
            review_base="b" * 40,
            reviewed_head="c" * 40,
        )
        cases = (
            replace(review, scope="staged"),
            replace(review, scope="worktree"),
            replace(review, changed=[]),
            replace(review, eligible_commits=0),
            replace(review, focus_patterns=("docs/**",), focus_paths=[]),
            replace(review, review_base=None),
            replace(review, reviewed_head=None),
            replace(review, suggestions=self.review(()).suggestions),
        )
        for index, candidate in enumerate(cases):
            with self.subTest(index=index):
                # When the review cannot use the ordinary branch follow-up.
                hint = empty_review_hint(candidate)
                # Then it supplies no command with incomplete or unsuitable scope.
                self.assertIsNone(hint)

    def test_full_evidence_ids_render_without_repository_url(self) -> None:
        ids = ("a" * 40, "b" * 64)
        output = render_review_markdown(self.review(ids))
        for oid in ids:
            self.assertIn(f"<code>{oid}</code>", output)
        self.assertNotIn("https://", output)

    def test_linked_evidence_uses_full_hash_with_short_label(self) -> None:
        ids = ("a" * 40, "b" * 64)
        output = render_review_markdown(
            self.review(ids), "https://git.example.test:8443/owner/repo/"
        )
        for oid in ids:
            self.assertIn(
                f"[{oid[:12]}](https://git.example.test:8443/owner/repo/commit/{oid})",
                output,
            )
        self.assertIn("1 changed path · 10 eligible historical commits", output)

    def test_invalid_hashes_fail_for_both_evidence_formats(self) -> None:
        for oid in ("a" * 39, "b" * 41, "C" * 40, "a" * 40 + "\n", "bad)[link]"):
            for url in (None, "https://github.com/owner/repo"):
                with self.subTest(oid=oid, url=url), self.assertRaises(MarkdownError):
                    render_review_markdown(self.review((oid,)), url)

    def test_normalize_url_accepts_https_repository_and_optional_port(self) -> None:
        for supplied, expected in (
            ("https://github.com/owner/repo", "https://github.com/owner/repo"),
            ("https://github.com/owner/repo.git/", "https://github.com/owner/repo"),
            ("HTTPS://GitHub.com/owner/repo.GIT", "https://GitHub.com/owner/repo"),
            (
                "HTTPS://git.example.test:8443/a.b/repo_1/",
                "https://git.example.test:8443/a.b/repo_1",
            ),
            ("https://localhost/a/repo.git", "https://localhost/a/repo.git"),
        ):
            with self.subTest(supplied=supplied):
                self.assertEqual(normalize_repository_url(supplied), expected)
                self.assertEqual(normalize_repository_url(expected), expected)

    def test_url_rejects_ambiguous_and_injectable_values(self) -> None:
        for url in (
            "http://github.com/owner/repo",
            "https://user@github.com/owner/repo",
            "https://github.com/owner/repo?ref=main",
            "https://github.com/owner/repo?",
            "https://github.com/owner/repo#fragment",
            "https://github.com/owner/repo#",
            "https://github.com/owner/repo\n",
            "https://github.com/owner/../repo",
            "https://github.com/../repo",
            "https://github.com/owner/.",
            "https://github.com/owner/.git",
            "https://github.com/owner/...git",
            "https://github.com/owner/repo.git.git",
            "https://github.com/owner/repo/extra",
            "https://github.com/owner/repo//",
            "https://github.com/owner/%72epo",
            "https://github.com/owner/repo)[link](https://example.com)",
            "https://-bad.example/owner/repo",
            "https://github.com:65536/owner/repo",
            "https://github.com:0/owner/repo",
        ):
            with self.subTest(url=url), self.assertRaises(MarkdownError):
                normalize_repository_url(url)

    def test_paths_policy_source_and_aliases_cannot_escape_inline_code(self) -> None:
        dangerous = "</code>[click](https://other.invalid)\n<script>&\x1b"
        review = self.review(("a" * 40,))
        review = replace(
            review,
            suggestions=[
                replace(review.suggestions[0], path=dangerous, trigger=dangerous)
            ],
            previous_paths={dangerous: [dangerous]},
        )
        output = render_review_markdown(
            review, policy_source=dangerous, exclude_suggestions=("tests/**",)
        )
        self.assertEqual(html.unescape(code(dangerous)[6:-7]), ascii(dangerous))
        self.assertEqual(output.count(code(dangerous)), 5)
        self.assertNotIn("<script>", output)
        self.assertNotIn("[click]", output)
        self.assertIn("Excluding suggestions matching 1 pattern.", output)

    def test_empty_review_messages_follow_the_review_scope(self) -> None:
        for scope, expected in (
            ("staged", "No staged changes."),
            ("worktree", "No changes in the working tree."),
            ("branch", "No changes since the merge base."),
        ):
            review = replace(self.review(()), scope=scope, changed=[], suggestions=[])
            with self.subTest(scope=scope):
                self.assertIn(expected, render_review_markdown(review))

    def test_focus_displays_patterns_and_matched_count_without_hiding_changes(
        self,
    ) -> None:
        review = replace(
            self.review(("a" * 40,)),
            changed=["docs/readme.md", "src/parser.py"],
            focus_patterns=("src/**", "<script>[x]*"),
            focus_paths=["src/parser.py"],
        )
        output = render_review_markdown(review)
        self.assertIn("2 changed paths", output)
        self.assertIn("1 matching changed path.", output)
        self.assertIn(code("src/**"), output)
        self.assertIn(code("<script>[x]*"), output)
        self.assertNotIn("<script>", output)
        self.assertIn(code("tests/test_parser.py"), output)

    def test_unmatched_focus_has_distinct_empty_result_message(self) -> None:
        review = replace(
            self.review(()),
            suggestions=[],
            focus_patterns=("docs/**",),
            focus_paths=[],
        )
        output = render_review_markdown(review)
        self.assertIn("0 matching changed paths.", output)
        self.assertIn("No changed paths match the focus patterns.", output)
        self.assertNotIn("No companion files matched", output)

    def test_focus_on_empty_worktree_keeps_scope_message(self) -> None:
        review = replace(
            self.review(()),
            scope="worktree",
            changed=[],
            suggestions=[],
            focus_patterns=("src/**",),
            focus_paths=[],
        )
        output = render_review_markdown(review)
        self.assertIn("No changes in the working tree.", output)
        self.assertNotIn("No changed paths match the focus patterns.", output)
