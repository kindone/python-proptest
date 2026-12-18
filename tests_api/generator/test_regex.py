"""Tests for ``Gen.regex`` (regex-matching string generation).

The authoritative matcher is Python's own :func:`re.fullmatch`. The invariants
mirror the Rust sibling ``kind-proptest``'s ``tests/regex.rs``: every generated
string is a whole match, repetition bounds and the unbounded cap are respected,
a literal round-trips, generation is deterministic in the seed, and a failing
property shrinks to a minimal match.
"""

import re
import unittest

from python_proptest import Gen, PropertyTestError, run_for_all
from python_proptest.core.generator.regex import REGEX_UNBOUNDED_REPEAT_MAX

# Covers every supported construct: literals, all quantifiers, class forms
# (ranges, negation, multi-range, shorthands, dot), alternation, capturing and
# non-capturing groups, case-insensitivity, anchors, nesting, and empties.
CORPUS = [
    r"",
    r"abc",
    r"a?",
    r"a*",
    r"a+",
    r"a{3}",
    r"a{2,}",
    r"a{2,5}",
    r"a{0}",
    r"[a-z]",
    r"[^a-z]",
    r"[a-cx-z]",
    r"[aeiou]+",
    r"\d",
    r"\w{1,4}",
    r"\s",
    r".",
    r"(foo|bar|baz)",
    r"(a|b)+",
    r"(?:ab)+",
    r"(ab)(cd)",
    r"(a|)",
    r"(?i)hello",
    r"(a{2}){3}",
    r"[a-z]+@[a-z]+\.(com|org)",
    r"\d{3}-\d{4}",
]


class TestRegexGeneration(unittest.TestCase):
    def test_every_generated_string_wholly_matches_its_pattern(self):
        for pattern in CORPUS:
            compiled = re.compile(pattern)
            run_for_all(
                lambda s, c=compiled: c.fullmatch(s) is not None,
                Gen.regex(pattern),
                num_runs=200,
                seed=99,
            )

    def test_literal_pattern_round_trips(self):
        for literal in ["Hello, World!", "a.b*c+", "", "λx—y", "[]{}()"]:
            gen = Gen.regex(re.escape(literal))
            # A pure literal has no randomness; every sample equals the literal.
            run_for_all(lambda s, lit=literal: s == lit, gen, num_runs=20, seed=0)

    def test_bounded_repetition_length_is_in_range(self):
        for lo, hi in [(0, 0), (0, 3), (2, 5), (3, 3)]:
            gen = Gen.regex(f"[a-c]{{{lo},{hi}}}")
            run_for_all(
                lambda s, lo=lo, hi=hi: lo <= len(s) <= hi,
                gen,
                num_runs=100,
                seed=777,
            )

    def test_unbounded_repetition_respects_min_and_cap(self):
        for minimum in [0, 1, 2, 6]:
            gen = Gen.regex(f"a{{{minimum},}}")
            high = minimum + REGEX_UNBOUNDED_REPEAT_MAX
            run_for_all(
                lambda s, lo=minimum, hi=high: lo <= len(s) <= hi,
                gen,
                num_runs=100,
                seed=555,
            )

    def test_same_seed_same_output(self):
        def draw():
            gen = Gen.regex(r"[a-z]{1,8}(foo|bar)\d*")
            return [gen.generate(_rng(2024)).value for _ in range(16)]

        # Each generator is built fresh and drawn from a fresh RNG at the same
        # seed, so the sequences must be identical.
        self.assertEqual(draw(), draw())

    def test_shrinks_to_a_minimal_matching_string(self):
        # A ``[a-z]{3,6}`` string is never shorter than 3, so this always fails;
        # shrinking must reach the minimum length (3) with the smallest letter.
        with self.assertRaises(PropertyTestError) as ctx:
            run_for_all(
                lambda s: len(s) < 3,
                Gen.regex(r"[a-z]{3,6}"),
                num_runs=50,
                seed=1,
            )
        self.assertEqual(ctx.exception.minimal_inputs[0], "aaa")

    def test_edge_anchors_still_whole_match(self):
        for pattern in [r"^abc$", r"^[a-z]+$", r"\bword\b"]:
            compiled = re.compile(pattern)
            run_for_all(
                lambda s, c=compiled: c.fullmatch(s) is not None,
                Gen.regex(pattern),
                num_runs=100,
                seed=5,
            )

    def test_invalid_pattern_raises(self):
        with self.assertRaises(ValueError):
            Gen.regex(r"[a-")

    def test_backreferences_raise(self):
        with self.assertRaises(ValueError):
            Gen.regex(r"(a)\1")


def _rng(seed):
    import random

    return random.Random(seed)


if __name__ == "__main__":
    unittest.main()
