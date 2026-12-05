import unittest
from fnmatch import fnmatchcase
from itertools import product

from whatelse.path_patterns import PathPatternError, PathPatterns, validate_patterns


class PathPatternTests(unittest.TestCase):
    def test_star_question_and_classes_stay_inside_segments(self) -> None:
        patterns = PathPatterns(validate_patterns(("src/test_?.[py]", "*.lock")))
        for path in ("src/test_a.p", "src/test_b.y", "yarn.lock", ".hidden.lock"):
            with self.subTest(path=path):
                self.assertTrue(patterns.matches(path))
        for path in ("src/test_ab.p", "src/sub/test_a.p", "sub/yarn.lock", "YARN.LOCK"):
            with self.subTest(path=path):
                self.assertFalse(patterns.matches(path))

    def test_double_star_matches_zero_or_many_components(self) -> None:
        patterns = PathPatterns(
            validate_patterns(("**/*.lock", "docs/**/generated/**"))
        )
        for path in (
            "yarn.lock",
            "a/b/pnpm.lock",
            "docs/generated",
            "docs/a/generated/x/y",
        ):
            with self.subTest(path=path):
                self.assertTrue(patterns.matches(path))
        for path in ("yarn.lock.backup", "prefix/docs/generated/x", "docs/generate/x"):
            with self.subTest(path=path):
                self.assertFalse(patterns.matches(path))

    def test_brackets_use_fnmatchcase_semantics(self) -> None:
        patterns = PathPatterns(
            validate_patterns(("a/[!x].txt", "literal[.txt", "[[]a].txt"))
        )
        for path in ("a/y.txt", "literal[.txt", "[a].txt"):
            self.assertTrue(patterns.matches(path))
        self.assertFalse(patterns.matches("a/x.txt"))

    def test_patterns_are_relative_and_case_sensitive_on_every_os(self) -> None:
        patterns = PathPatterns(validate_patterns(("Docs/**", "read me.txt")))
        self.assertTrue(patterns.matches("Docs/guide.md"))
        self.assertTrue(patterns.matches("read me.txt"))
        for path in (
            "docs/guide.md",
            "./Docs/guide.md",
            "/Docs/guide.md",
            "Docs//guide.md",
            "",
        ):
            with self.subTest(path=path):
                self.assertFalse(patterns.matches(path))
        self.assertFalse(PathPatterns(()).matches("anywhere"))

    def test_short_patterns_match_independent_recursive_oracle(self) -> None:
        def oracle(pattern: tuple[str, ...], path: tuple[str, ...]) -> bool:
            if not pattern:
                return not path
            if pattern[0] == "**":
                return any(
                    oracle(pattern[1:], path[index:]) for index in range(len(path) + 1)
                )
            return (
                bool(path)
                and fnmatchcase(path[0], pattern[0])
                and oracle(pattern[1:], path[1:])
            )

        paths = [
            components
            for length in range(1, 5)
            for components in product(("a", "b", ".hidden"), repeat=length)
        ]
        for length in range(1, 4):
            for segments in product(("a", "b", "*", "?", "[!a]", "**"), repeat=length):
                matcher = PathPatterns(("/".join(segments),))
                for components in paths:
                    path = "/".join(components)
                    self.assertEqual(
                        matcher.matches(path),
                        oracle(segments, components),
                        (segments, path),
                    )

    def test_invalid_patterns_are_rejected(self) -> None:
        cases = (
            ("", "empty"),
            ("!docs/**", "negation"),
            ("/tmp/file", "relative"),
            ("C:/temp/file", "relative"),
            ("C:file", "relative"),
            ("src\\file", "backslash"),
            ("a\nfile", "control"),
            ("a\x7ffile", "control"),
            ("a\x85file", "control"),
            ("a//b", "component"),
            ("a/", "component"),
            ("./a", "component"),
            ("a/../b", "component"),
            ("a/.hidden/..", "component"),
            ("a/**b", "whole component"),
            ("a/b**", "whole component"),
            ("a/***", "whole component"),
        )
        for value, error in cases:
            with (
                self.subTest(pattern=value),
                self.assertRaisesRegex(PathPatternError, error),
            ):
                validate_patterns((value,))

    def test_duplicates_are_removed_in_first_seen_order(self) -> None:
        self.assertEqual(
            validate_patterns(iter(("**/*.lock", "docs/**", "**/*.lock"))),
            ("**/*.lock", "docs/**"),
        )

    def test_many_double_stars_do_not_require_recursive_backtracking(self) -> None:
        pattern = "/".join(["**"] * 150 + ["needle"])
        paths = PathPatterns(validate_patterns((pattern,)))
        self.assertFalse(paths.matches("/".join(["hay"] * 200)))
        self.assertTrue(paths.matches("/".join(["hay"] * 200 + ["needle"])))
