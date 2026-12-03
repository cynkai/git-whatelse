import json
import unittest
from dataclasses import FrozenInstanceError

from whatelse.analysis import Settings
from whatelse.policy import Policy, PolicyError, parse


class PolicyTests(unittest.TestCase):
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
