import json
import unittest
from dataclasses import FrozenInstanceError

from whatelse.analysis import Settings
from whatelse.policy import Policy, PolicyError, parse, parse_comparison


class PolicyTests(unittest.TestCase):
    def test_optional_utf8_bom_preserves_policy_and_comparison_values(self) -> None:
        raw = '{"top":2,"include-suggestions":["테스트/**","a\\ufeffb"]}'.encode()
        bom = b"\xef\xbb\xbf"
        self.assertEqual(parse(bom + raw), parse(raw))
        baseline = Policy(top=5, min_support=7)
        self.assertEqual(
            parse_comparison(bom + raw, baseline), parse_comparison(raw, baseline)
        )
        self.assertEqual(
            parse(bom + raw).include_suggestions, ("테스트/**", "a\ufeffb")
        )
        self.assertEqual(parse_comparison(bom + raw, baseline).min_support, 7)

    def test_utf8_bom_does_not_relax_encoding_or_json_validation(self) -> None:
        for raw, message in (
            (b"\xef\xbb\xbf\xef\xbb\xbf{}", "Invalid policy JSON"),
            (b" \xef\xbb\xbf{}", "Invalid policy JSON"),
            (b'\xef\xbb\xbf{"top":\xff}', "invalid byte at offset 10"),
            (b'\xef\xbb\xbf{"top":1,"top":2}', "Duplicate policy key"),
            (b'\xef\xbb\xbf{"top":0}', "must be positive"),
            ('{"top":1}'.encode("utf-16"), "Policy must be UTF-8"),
        ):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(PolicyError, message):
                    parse(raw)
                with self.assertRaisesRegex(PolicyError, message):
                    parse_comparison(raw, Policy())

    def test_empty_comparison_preserves_every_effective_baseline_setting(self) -> None:
        baseline = Policy(
            history=900,
            top=7,
            min_support=2,
            min_confidence=0.4,
            min_lift=1.8,
            max_files=12,
            broader=True,
            follow_renames=True,
            exclude_suggestions=("docs/**",),
            include_suggestions=("src/**",),
            broader_ranking="pair-confidence",
        )
        policy = parse_comparison(b"{}", baseline)
        self.assertEqual(policy, baseline)

    def test_comparison_overrides_only_present_ranking_settings(self) -> None:
        baseline = Policy(
            history=900,
            top=7,
            min_support=2,
            min_confidence=0.4,
            min_lift=1.8,
            max_files=12,
            broader=True,
            follow_renames=True,
            exclude_suggestions=("docs/**",),
        )
        policy = parse_comparison(
            b'{"top":5,"min-support":4,"min-confidence":0.8,"min-lift":2.5,'
            b'"broader":false,"exclude-suggestions":[]}',
            baseline,
        )
        self.assertEqual(
            policy,
            Policy(
                history=900,
                top=5,
                min_support=4,
                min_confidence=0.8,
                min_lift=2.5,
                max_files=12,
                broader=False,
                follow_renames=True,
                exclude_suggestions=(),
            ),
        )
        self.assertEqual(baseline.top, 7)
        self.assertTrue(baseline.broader)
        self.assertEqual(baseline.exclude_suggestions, ("docs/**",))

    def test_single_comparison_override_inherits_other_ranking_settings(self) -> None:
        baseline = Policy(top=8, min_confidence=0.2, exclude_suggestions=("docs/**",))
        policy = parse_comparison(b'{"min-confidence":0.7}', baseline)
        self.assertEqual(
            policy, Policy(top=8, min_confidence=0.7, exclude_suggestions=("docs/**",))
        )

    def test_comparison_can_switch_only_the_broader_ranking(self) -> None:
        baseline = Policy(top=7, broader=True, exclude_suggestions=("docs/**",))
        pair = parse_comparison(b'{"broader-ranking":"pair-confidence"}', baseline)
        self.assertEqual(
            pair,
            Policy(
                top=7,
                broader=True,
                exclude_suggestions=("docs/**",),
                broader_ranking="pair-confidence",
            ),
        )
        self.assertEqual(
            parse_comparison(b'{"broader-ranking":"similar-commits"}', pair),
            baseline,
        )

    def test_comparison_rejects_settings_that_change_history_or_path_identity(
        self,
    ) -> None:
        for key, value in (
            ("history", 500),
            ("max-files", 25),
            ("follow-renames", False),
        ):
            with self.subTest(key=key), self.assertRaisesRegex(PolicyError, key):
                parse_comparison(json.dumps({key: value}).encode(), Policy())

    def test_comparison_uses_strict_policy_json_and_field_validation(self) -> None:
        for raw, diagnostic in (
            (b'{"top":1,"top":2}', "Duplicate policy key"),
            (b'{"top":1,"\\u0074op":2}', "Duplicate policy key"),
            (b'{"typo":1}', "Unknown policy key"),
            (b'{"top":\xff}', "UTF-8"),
            (b'{"top":}', "Invalid policy JSON"),
            (b"[]", "JSON object"),
            (b'{"top":false}', "top must be an integer"),
            (b'{"top":0}', "top must be positive"),
            (b'{"min-support":1.5}', "min-support must be an integer"),
            (b'{"min-confidence":1.1}', "min-confidence must be between"),
            (b'{"min-confidence":NaN}', "min-confidence must be finite"),
            (b'{"min-lift":0}', "min-lift must be positive"),
            (b'{"broader":0}', "broader must be true or false"),
            (b'{"broader-ranking":"lift"}', "broader-ranking must be"),
            (b'{"exclude-suggestions":null}', "exclude-suggestions must be an array"),
            (b'{"exclude-suggestions":["../secret"]}', "exclude-suggestions"),
        ):
            with self.subTest(raw=raw), self.assertRaisesRegex(PolicyError, diagnostic):
                parse_comparison(raw, Policy())

    def test_exclusion_patterns_are_validated_and_forwarded_to_settings(self) -> None:
        policy = parse(b'{"exclude-suggestions":["**/*.lock","docs/**","**/*.lock"]}')
        self.assertEqual(policy.exclude_suggestions, ("**/*.lock", "docs/**"))
        self.assertEqual(
            policy.settings().exclude_suggestions, policy.exclude_suggestions
        )
        self.assertEqual(parse(b'{"exclude-suggestions":[]}').exclude_suggestions, ())

    def test_exclusion_policy_rejects_bad_types_and_patterns(self) -> None:
        for value in (
            None,
            True,
            "docs/**",
            {},
            [1],
            [None],
            [False],
            [[]],
            ["../secret"],
            ["!docs/**"],
            ["src/**.py"],
        ):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(PolicyError, "exclude-suggestions"),
            ):
                parse(json.dumps({"exclude-suggestions": value}).encode())

    def test_inclusion_patterns_are_validated_and_forwarded_to_settings(self) -> None:
        policy = parse(b'{"include-suggestions":["src/**","tests/**","src/**"]}')
        self.assertEqual(policy.include_suggestions, ("src/**", "tests/**"))
        self.assertEqual(
            policy.settings().include_suggestions, policy.include_suggestions
        )

    def test_empty_inclusions_retain_unrestricted_defaults(self) -> None:
        policy = parse(b'{"include-suggestions":[]}')
        self.assertEqual(policy, Policy())
        self.assertEqual(policy.settings(), Settings())

    def test_comparison_inclusions_replace_or_clear_without_changing_exclusions(
        self,
    ) -> None:
        baseline = Policy(
            include_suggestions=("src/**",), exclude_suggestions=("**/*.lock",)
        )
        for patterns in ([], ["tests/**"], ["src/**", "tests/**"]):
            with self.subTest(patterns=patterns):
                policy = parse_comparison(
                    json.dumps({"include-suggestions": patterns}).encode(), baseline
                )
                self.assertEqual(policy.include_suggestions, tuple(patterns))
                self.assertEqual(policy.exclude_suggestions, ("**/*.lock",))
                self.assertEqual(baseline.include_suggestions, ("src/**",))

    def test_comparison_exclusion_override_preserves_inclusions(self) -> None:
        baseline = Policy(
            include_suggestions=("src/**",), exclude_suggestions=("**/*.lock",)
        )
        policy = parse_comparison(b'{"exclude-suggestions":[]}', baseline)
        self.assertEqual(policy.include_suggestions, ("src/**",))
        self.assertEqual(policy.exclude_suggestions, ())

    def test_inclusion_policy_rejects_bad_types_and_patterns(self) -> None:
        for value in (
            None,
            True,
            "src/**",
            {},
            [1],
            [None],
            [False],
            [[]],
            ["../secret"],
            ["!src/**"],
            ["src/**.py"],
            ["/src/**"],
            [""],
        ):
            raw = json.dumps({"include-suggestions": value}).encode()
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(PolicyError, "include-suggestions"),
            ):
                parse(raw)
            with (
                self.subTest(comparison_value=value),
                self.assertRaisesRegex(PolicyError, "include-suggestions"),
            ):
                parse_comparison(raw, Policy(include_suggestions=("src/**",)))

    def test_duplicate_inclusion_keys_are_rejected(self) -> None:
        raw = b'{"include-suggestions":[],"include-suggestions":["src/**"]}'
        with self.assertRaisesRegex(PolicyError, "Duplicate policy key"):
            parse(raw)

    def test_empty_policy_matches_existing_ranking_defaults(self) -> None:
        policy = parse(b"{}")
        self.assertEqual(policy, Policy())
        self.assertEqual(policy.settings(), Settings())
        field = "top"
        with self.assertRaises(FrozenInstanceError):
            setattr(policy, field, 9)

    def test_partial_policy_retains_defaults_and_maps_kebab_case_keys(self) -> None:
        policy = parse(
            b'{"top": 5, "min-support": 2, "min-confidence": 0,'
            b' "min-lift": 2, "max-files": 8, "broader": true,'
            b' "follow-renames": true, "history": 2147483647}'
        )
        self.assertEqual(policy.history, 2147483647)
        self.assertTrue(policy.follow_renames)
        self.assertEqual(
            policy.settings(),
            Settings(
                top=5,
                min_support=2,
                min_confidence=0,
                min_lift=2,
                max_files=8,
                broader=True,
            ),
        )
        self.assertEqual(parse(b'{"min-confidence": 1}').min_confidence, 1)
        self.assertEqual(parse(b'{"top": 1}').history, 500)

    def test_broader_ranking_defaults_to_similar_commits_and_reaches_settings(
        self,
    ) -> None:
        self.assertEqual(Policy().broader_ranking, "similar-commits")
        self.assertEqual(Settings().broader_ranking, "similar-commits")
        self.assertEqual(parse(b'{"broader-ranking":"similar-commits"}'), Policy())
        policy = parse(b'{"broader":true,"broader-ranking":"pair-confidence"}')
        self.assertEqual(
            policy.settings(),
            Settings(broader=True, broader_ranking="pair-confidence"),
        )

    def test_broader_ranking_accepts_only_the_named_rankings(self) -> None:
        message = (
            r"^broader-ranking must be 'pair-confidence' or 'similar-commits'\.$"
        )
        for value in (
            "similar",
            "Similar-Commits",
            " similar-commits",
            "",
            1,
            True,
            None,
            ["similar-commits"],
            {},
        ):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(PolicyError, message),
            ):
                parse(json.dumps({"broader-ranking": value}).encode())

    def test_duplicates_and_unknown_keys_are_reported(self) -> None:
        for raw, diagnostic in (
            (b'{"top": 1, "top": 2}', "Duplicate policy key 'top'"),
            (b'{"top": 1, "\\u0074op": 2}', "Duplicate policy key 'top'"),
            (b'{"min_confidence": 0.3}', "Unknown policy key 'min_confidence'"),
            (b'{"command": "echo hello"}', "Unknown policy key 'command'"),
        ):
            with self.subTest(raw=raw), self.assertRaisesRegex(PolicyError, diagnostic):
                parse(raw)

    def test_malformed_encoding_and_json_have_actionable_errors(self) -> None:
        cases = (
            (b'{"top": \xff}', "UTF-8"),
            (b'{\n"top":}', "line 2, column 7"),
            (b"{} trailing", "Invalid policy JSON"),
            (b"[]", "JSON object"),
            (b"null", "JSON object"),
            (b"true", "JSON object"),
            (
                b'{"history":' + b"1" * 10000 + b"}",
                "Invalid policy JSON number|2147483647",
            ),
            (b"[" * 2000 + b"]" * 2000, "nested too deeply|JSON object"),
        )
        for raw, diagnostic in cases:
            with (
                self.subTest(diagnostic=diagnostic),
                self.assertRaisesRegex(PolicyError, diagnostic),
            ):
                parse(raw)

    def test_integer_settings_reject_boolean_fractional_and_nonpositive_values(
        self,
    ) -> None:
        for key in ("history", "top", "min-support", "max-files"):
            for value in (True, False, 2.0, "3", None, [], {}, 0, -1):
                with (
                    self.subTest(key=key, value=value),
                    self.assertRaisesRegex(PolicyError, key),
                ):
                    parse(json.dumps({key: value}).encode())
        with self.assertRaisesRegex(PolicyError, "2147483647"):
            parse(b'{"history":2147483648}')

    def test_numeric_thresholds_reject_nonfinite_invalid_types_and_ranges(self) -> None:
        for key in ("min-confidence", "min-lift"):
            for raw_value in (
                "true",
                "null",
                '"0.5"',
                "[]",
                "{}",
                "NaN",
                "Infinity",
                "-Infinity",
                "1e999",
                "1" + "0" * 400,
            ):
                with (
                    self.subTest(key=key, value=raw_value),
                    self.assertRaisesRegex(PolicyError, key),
                ):
                    parse(('{"' + key + '":' + raw_value + "}").encode())
        for raw in (
            b'{"min-confidence":-0.1}',
            b'{"min-confidence":1.1}',
            b'{"min-lift":0}',
            b'{"min-lift":-1}',
        ):
            with self.subTest(raw=raw), self.assertRaises(PolicyError):
                parse(raw)

    def test_boolean_settings_accept_only_json_booleans(self) -> None:
        for key in ("broader", "follow-renames"):
            for value in (1, 0, "true", "false", None, [], {}):
                with (
                    self.subTest(key=key, value=value),
                    self.assertRaisesRegex(PolicyError, key),
                ):
                    parse(json.dumps({key: value}).encode())
