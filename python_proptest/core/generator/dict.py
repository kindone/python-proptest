"""Generator for dictionary types using pair shrinking and membership-wise
and element-wise strategies aligned with cppproptest's map shrinking."""

from typing import Dict, TypeVar

from ..shrinker import Shrinkable
from ..shrinker.list import shrink_dict
from .base import Generator, Random
from .distinct import generate_distinct

T = TypeVar("T")
U = TypeVar("U")


class DictGenerator(Generator[Dict[T, U]]):
    """Generator for dictionaries.

    Shrinking now delegates to `shrink_dict`, enabling:
    - Membership-wise shrinking (removing key/value pairs)
    - Element-wise pair shrinking (keys and values both shrink)
    Matches cppproptest's `shrinkMap` behavior.
    """

    def __init__(
        self,
        key_generator: Generator[T],
        value_generator: Generator[U],
        min_size: int,
        max_size: int,
    ):
        self.key_generator = key_generator
        self.value_generator = value_generator
        self.min_size = min_size
        self.max_size = max_size

    def generate(self, rng: Random) -> Shrinkable[Dict[T, U]]:
        size = rng.randint(self.min_size, self.max_size)
        key_shrinkables = generate_distinct(
            rng, self.key_generator, size, lambda value: value, "dictionary keys"
        )
        value_shrinkables = [
            self.value_generator.generate(rng) for _ in key_shrinkables
        ]
        return shrink_dict(key_shrinkables, value_shrinkables, self.min_size)
