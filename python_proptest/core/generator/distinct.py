"""Shared bounded generation for containers that require unique identities."""

from typing import Callable, Hashable, List, TypeVar

from ..shrinker import Shrinkable
from .base import GenerationError, Generator, Random

T = TypeVar("T")
Identity = TypeVar("Identity", bound=Hashable)

MAX_DISTINCT_GENERATION_ATTEMPTS = 1024


def generate_distinct(
    rng: Random,
    generator: Generator[T],
    target_size: int,
    identity: Callable[[T], Identity],
    description: str,
) -> List[Shrinkable[T]]:
    """Generate exactly ``target_size`` values with distinct identities."""

    values: List[Shrinkable[T]] = []
    identities = set()

    for _ in range(MAX_DISTINCT_GENERATION_ATTEMPTS):
        if len(values) == target_size:
            return values
        candidate = generator.generate(rng)
        candidate_identity = identity(candidate.value)
        if candidate_identity in identities:
            continue
        identities.add(candidate_identity)
        values.append(candidate)

    if len(values) != target_size:
        raise GenerationError(
            f"could not generate {target_size} distinct {description} after "
            f"{MAX_DISTINCT_GENERATION_ATTEMPTS} attempts; found {len(values)}"
        )

    return values
