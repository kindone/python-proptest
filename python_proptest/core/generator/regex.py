"""Generate strings that match a regular expression.

The pattern is parsed into the standard library's ``sre`` AST and each node is
mapped onto an ordinary generator built from the existing combinators
(:func:`Gen.just`, :func:`Gen.one_of`, :func:`Gen.tuple`, :func:`Gen.list`,
:func:`Gen.interval` and ``.map``). Because the result is composed entirely of
those, **shrinking is integrated for free**: a counterexample minimizes toward
fewer repetitions, earlier alternation branches, and lower code points, exactly
like any other generator.

Supported constructs: literals, character classes (ranges, negation,
shorthands ``\\d \\w \\s`` and their complements), ``.``, concatenation,
alternation, capturing and non-capturing groups, and repetition
(``? * + {n} {n,} {n,m}``).

Limitations (mirroring the Rust sibling ``kind-proptest``):

* An **unbounded** repetition (``*``, ``+``, ``{n,}``) is capped at
  ``n + REGEX_UNBOUNDED_REPEAT_MAX`` repetitions so generation always
  terminates and counterexamples stay small.
* **Anchors and look-around** (``^ $ \\b \\B (?=...) (?<=...)``) generate the
  empty string. They are match-position assertions, not characters, so the
  generated string is not guaranteed to satisfy the assertion in context.
* **Backreferences** (``(...)\\1``) and **conditionals** (``(?(id)yes|no)``)
  are not supported and raise :class:`ValueError`.
* Negated classes, ``.``, ``\\D \\W \\S`` and ``[^...]`` draw from printable
  ASCII (``0x20``-``0x7E``) minus the excluded code points.
"""

import re
from typing import Any, List, Tuple

from .base import Generator
from .gen import Gen

try:  # Python 3.11+
    import re._constants as sre_constants  # type: ignore[import-not-found]
    import re._parser as sre_parse  # type: ignore[import-not-found]
except ImportError:  # Python 3.10
    import sre_constants  # type: ignore[no-redef]
    import sre_parse  # type: ignore[no-redef]

__all__ = ["regex_string", "REGEX_UNBOUNDED_REPEAT_MAX"]

#: Repetitions added past the minimum for an unbounded quantifier
#: (``*``, ``+``, ``{n,}``). Keeps generation finite and counterexamples small.
REGEX_UNBOUNDED_REPEAT_MAX = 16

# Universe used for ``.``, negated classes and ``\D \W \S``: printable ASCII.
_UNIVERSE_LO = 0x20
_UNIVERSE_HI = 0x7E

_Range = Tuple[int, int]

# Shorthand categories as inclusive code-point ranges.
_CATEGORY_RANGES = {
    sre_constants.CATEGORY_DIGIT: [(0x30, 0x39)],  # \d -> [0-9]
    sre_constants.CATEGORY_WORD: [  # \w -> [0-9A-Z_a-z]
        (0x30, 0x39),
        (0x41, 0x5A),
        (0x5F, 0x5F),
        (0x61, 0x7A),
    ],
    sre_constants.CATEGORY_SPACE: [(0x09, 0x0D), (0x20, 0x20)],  # \s
}
_NEGATED_CATEGORY = {
    sre_constants.CATEGORY_NOT_DIGIT: sre_constants.CATEGORY_DIGIT,
    sre_constants.CATEGORY_NOT_WORD: sre_constants.CATEGORY_WORD,
    sre_constants.CATEGORY_NOT_SPACE: sre_constants.CATEGORY_SPACE,
}


def _complement(
    excluded: List[_Range], lo: int = _UNIVERSE_LO, hi: int = _UNIVERSE_HI
) -> List[_Range]:
    """Return the ranges in ``[lo, hi]`` not covered by ``excluded``."""
    clipped = sorted(
        (max(a, lo), min(b, hi)) for a, b in excluded if a <= hi and b >= lo
    )
    allowed: List[_Range] = []
    cursor = lo
    for a, b in clipped:
        if a > cursor:
            allowed.append((cursor, a - 1))
        cursor = max(cursor, b + 1)
        if cursor > hi:
            break
    if cursor <= hi:
        allowed.append((cursor, hi))
    return allowed


def _category_ranges(category: Any) -> List[_Range]:
    if category in _CATEGORY_RANGES:
        return list(_CATEGORY_RANGES[category])
    if category in _NEGATED_CATEGORY:
        return _complement(_CATEGORY_RANGES[_NEGATED_CATEGORY[category]])
    raise ValueError(f"unsupported regex category: {category}")


def _ranges_to_char_gen(ranges: List[_Range]) -> Generator:
    """A single-character generator drawn from ``ranges``.

    Branches are weighted by range size so the distribution is (near) uniform
    over the class's characters. Every branch except the last gets an explicit
    weight ``size / total``; the last is left bare so it absorbs the remaining
    probability, avoiding float rounding pushing the sum past 1.0.
    """
    ranges = [(lo, hi) for lo, hi in ranges if lo <= hi]
    if not ranges:
        raise ValueError("character class matches no characters")
    if len(ranges) == 1:
        lo, hi = ranges[0]
        return Gen.interval(lo, hi).map(chr)

    total = sum(hi - lo + 1 for lo, hi in ranges)
    last = len(ranges) - 1
    branches: List[Any] = []
    for i, (lo, hi) in enumerate(ranges):
        char_gen = Gen.interval(lo, hi).map(chr)
        if i == last:
            branches.append(char_gen)
        else:
            branches.append(Gen.weighted_gen(char_gen, (hi - lo + 1) / total))
    return Gen.one_of(*branches)


def _in_to_gen(items: List[Any]) -> Generator:
    negate = False
    ranges: List[_Range] = []
    for op, arg in items:
        if op is sre_constants.NEGATE:
            negate = True
        elif op is sre_constants.LITERAL:
            ranges.append((arg, arg))
        elif op is sre_constants.RANGE:
            ranges.append((arg[0], arg[1]))
        elif op is sre_constants.CATEGORY:
            ranges.extend(_category_ranges(arg))
        else:
            raise ValueError(f"unsupported character-class item: {op}")
    if negate:
        ranges = _complement(ranges)
    return _ranges_to_char_gen(ranges)


# Lazy, possessive and greedy repeats differ only in matching, not in the set
# of strings they can produce, so they all map the same way.
_REPEAT_OPS = {sre_constants.MAX_REPEAT, sre_constants.MIN_REPEAT}
if hasattr(sre_constants, "POSSESSIVE_REPEAT"):
    _REPEAT_OPS.add(sre_constants.POSSESSIVE_REPEAT)


def _item_to_gen(op: Any, arg: Any) -> Generator:
    if op is sre_constants.LITERAL:
        return Gen.just(chr(arg))
    if op is sre_constants.NOT_LITERAL:
        return _ranges_to_char_gen(_complement([(arg, arg)]))
    if op is sre_constants.ANY:
        # ``.`` is any character except newline; the printable universe has none.
        return Gen.interval(_UNIVERSE_LO, _UNIVERSE_HI).map(chr)
    if op is sre_constants.IN:
        return _in_to_gen(arg)
    if op in _REPEAT_OPS:
        minimum, maximum, sub = arg
        if maximum is sre_parse.MAXREPEAT:
            high = minimum + REGEX_UNBOUNDED_REPEAT_MAX
        else:
            high = maximum
        inner = _seq_to_gen(sub)
        return Gen.list(inner, minimum, high).map(lambda parts: "".join(parts))
    if op is sre_constants.BRANCH:
        _, alternatives = arg
        return Gen.one_of(*[_seq_to_gen(alt) for alt in alternatives])
    if op is sre_constants.SUBPATTERN:
        # arg is (group, add_flags, del_flags, SubPattern); the body is last.
        return _seq_to_gen(arg[-1])
    if op is sre_constants.AT:
        return Gen.just("")  # anchor (^ $ \b ...)
    if op in (sre_constants.ASSERT, sre_constants.ASSERT_NOT):
        return Gen.just("")  # look-around
    if op in (sre_constants.GROUPREF, sre_constants.GROUPREF_EXISTS):
        raise ValueError(
            "backreferences and conditionals are not supported by regex_string"
        )
    raise ValueError(f"unsupported regex construct: {op}")


def _seq_to_gen(seq: Any) -> Generator:
    """Map a sequence of ``(opcode, arg)`` items (a concat) onto a generator."""
    parts = [_item_to_gen(op, arg) for op, arg in seq]
    if not parts:
        return Gen.just("")
    if len(parts) == 1:
        return parts[0]
    return Gen.tuple(*parts).map(lambda t: "".join(t))


def regex_string(pattern: str, flags: int = 0) -> Generator:
    """Return a generator of strings matching ``pattern``.

    Args:
        pattern: A regular expression (as accepted by :mod:`re`).
        flags: Optional :mod:`re` flags baked into the parsed pattern.

    Raises:
        ValueError: If the pattern is invalid, or uses an unsupported construct
            (backreferences, conditionals).
    """
    try:
        parsed = sre_parse.parse(pattern, flags)
    except re.error as exc:
        raise ValueError(f"invalid regex pattern {pattern!r}: {exc}") from exc
    return _seq_to_gen(parsed)
