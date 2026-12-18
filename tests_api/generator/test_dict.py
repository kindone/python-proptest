"""Tests for ``python_proptest.core.generator.dict``."""

import unittest

from python_proptest import Gen, PropertyTestError, for_all, matrix, run_for_all
from python_proptest.core.generator.base import GenerationError
from tests_api.support.profiles import RUN_COUNTS


class TestDictGenerator(unittest.TestCase):
    """Validate dictionary generator behaviour."""

    @for_all(
        Gen.dict(
            Gen.str(min_length=1, max_length=2),
            Gen.int(min_value=0, max_value=5),
            min_size=0,
            max_size=3,
        ),
        num_runs=RUN_COUNTS["generator_deep_contract"],
    )
    def test_dict_respects_key_value_generators(self, value):
        """Generated dictionaries obey key/value constraints."""

        self.assertIsInstance(value, dict)
        self.assertLessEqual(len(value), 3)
        for key, val in value.items():
            self.assertIsInstance(key, str)
            self.assertGreaterEqual(len(key), 1)
            self.assertLessEqual(len(key), 2)
            self.assertIsInstance(val, int)
            self.assertGreaterEqual(val, 0)
            self.assertLessEqual(val, 5)

    def test_dict_zero_min_size_allows_empty(self):
        """Zero minimum size lets failing property shrink to empty dict."""

        generator = Gen.dict(
            Gen.str(min_length=1, max_length=2),
            Gen.int(min_value=0, max_value=5),
            min_size=0,
            max_size=3,
        )

        with self.assertRaises(PropertyTestError) as ctx:
            run_for_all(lambda value: False, generator, num_runs=RUN_COUNTS["tiny"])

        self.assertEqual(ctx.exception.minimal_inputs[0], {})

    @matrix(required_size=[2, 3])
    def test_dict_rejects_impossible_distinct_key_count(self, required_size):
        """A constant key generator is rejected instead of weakening the size contract."""

        generator = Gen.dict(
            Gen.just("same"),
            Gen.just(1),
            min_size=required_size,
            max_size=required_size,
        )
        with self.assertRaises(PropertyTestError) as context:
            run_for_all(lambda _value: True, generator, num_runs=RUN_COUNTS["tiny"])
        self.assertIsInstance(context.exception.__cause__, GenerationError)


if __name__ == "__main__":
    unittest.main()
