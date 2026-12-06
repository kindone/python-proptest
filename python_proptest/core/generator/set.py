"""
Generator for set types.
"""

from typing import Set, TypeVar

from .base import Generator, Random
from .distinct import generate_distinct
from ..shrinker import Shrinkable
from ..shrinker.list import shrink_set

T = TypeVar("T")


class SetGenerator(Generator[Set[T]]):
    """Generator for sets."""

    def __init__(self, element_generator: Generator[T], min_size: int, max_size: int):
        self.element_generator = element_generator
        self.min_size = min_size
        self.max_size = max_size

    def generate(self, rng: Random) -> Shrinkable[Set[T]]:
        size = rng.randint(self.min_size, self.max_size)
        elements = generate_distinct(
            rng, self.element_generator, size, lambda value: value, "set elements"
        )
        return shrink_set(elements, self.min_size)
