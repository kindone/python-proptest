"""
Focused checks for the chain combinator.
"""

from python_proptest.core.generator import Gen
from tests_api.support.profiles import (
    RANDOM_SEEDS,
    SAMPLE_COUNTS,
    seeded_random,
)


def test_simple_chain():
    """Test basic chain functionality."""

    def days_in_month(month):
        days = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        return days[month - 1]

    date_gen = Gen.chain(
        Gen.int(1, 12),
        lambda month: Gen.int(1, days_in_month(month)),
    )

    rng = seeded_random(RANDOM_SEEDS["compatibility"])

    for _ in range(SAMPLE_COUNTS["chain_short_dependency"]):
        shrinkable = date_gen.generate(rng)
        month, day = shrinkable.value

        assert 1 <= month <= 12, f"Invalid month: {month}"
        assert 1 <= day <= days_in_month(month), f"Invalid day {day} for month {month}"


def test_fluent_chain():
    """Test fluent API chain functionality."""
    base_gen = Gen.int(1, 10)
    chained_gen = base_gen.chain(lambda x: Gen.int(x, x + 10))

    rng = seeded_random(RANDOM_SEEDS["chain_fluent"])

    for _ in range(SAMPLE_COUNTS["reproducibility_replays"]):
        shrinkable = chained_gen.generate(rng)
        base_val, dependent_val = shrinkable.value

        assert (
            base_val <= dependent_val <= base_val + 10
        ), f"Dependency violated: {base_val} -> {dependent_val}"


def test_multiple_chains():
    """Test chaining multiple times."""
    datetime_gen = Gen.chain(
        Gen.chain(
            Gen.int(1, 12),
            lambda month: Gen.int(1, 28),
        ),
        lambda date_tuple: Gen.int(0, 23),
    )

    rng = seeded_random(RANDOM_SEEDS["chain_nested"])

    for _ in range(SAMPLE_COUNTS["chain_minimal_dependency"]):
        shrinkable = datetime_gen.generate(rng)
        month, day, hour = shrinkable.value

        assert 1 <= month <= 12, f"Invalid month: {month}"
        assert 1 <= day <= 28, f"Invalid day: {day}"
        assert 0 <= hour <= 23, f"Invalid hour: {hour}"
