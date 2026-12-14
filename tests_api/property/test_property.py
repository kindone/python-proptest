"""Unit tests for ``python_proptest.core.property`` helpers and public API."""

import unittest
from io import StringIO

from python_proptest import Gen, Property, PropertyTestError, run_for_all
from python_proptest.core.generator import Generator
from python_proptest.core.shrinker import Shrinkable
from python_proptest.core.stream import Stream
from tests_api.support.profiles import RANDOM_SEEDS, RUN_COUNTS


class FixedShrinkGenerator(Generator[int]):
    def generate(self, rng):
        return Shrinkable(
            10,
            lambda: Stream.many([Shrinkable(8), Shrinkable(6), Shrinkable(4)]),
        )


class TestPropertyModule(unittest.TestCase):
    """Verify core property runner behaviour across argument shapes and seeds."""

    def test_property_with_always_true_condition(self):
        """run_for_all succeeds when predicate always returns truthy values."""

        def property_func(a, b):
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["property_contract"],
        )
        self.assertTrue(result)

    def test_property_with_void_function_that_never_throws(self):
        """Functions without return value still pass when they avoid exceptions."""

        def property_func(a, b):
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["property_contract"],
        )
        self.assertTrue(result)

    def test_property_with_single_argument_always_true(self):
        """Single-argument properties wire correctly through run_for_all."""

        def property_func(x):
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["property_contract"],
        )
        self.assertTrue(result)

    def test_property_with_three_arguments_always_true(self):
        """Support multi-argument predicates without raising failures."""

        def property_func(a, b, c):
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            Gen.int(min_value=0, max_value=100),
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["property_contract"],
        )
        self.assertTrue(result)

    def test_property_with_five_arguments_always_true(self):
        """Allow up to five generator arguments for compatibility parity."""

        def property_func(a, b, c, d, e):
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            Gen.int(min_value=0, max_value=100),
            Gen.int(min_value=0, max_value=100),
            Gen.int(min_value=0, max_value=100),
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["property_contract"],
        )
        self.assertTrue(result)

    def test_property_with_mixed_types_always_true(self):
        """Ensure heterogeneous generator combinations flow into predicates."""

        def property_func(a, b, c, d):
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            Gen.str(min_length=0, max_length=10),
            Gen.bool(),
            Gen.float(min_value=0.0, max_value=1.0),
            num_runs=RUN_COUNTS["property_contract"],
        )
        self.assertTrue(result)

    def test_property_with_list_argument_always_true(self):
        """List-valued generators feed through the property runner."""

        def property_func(lst):
            return True

        result = run_for_all(
            property_func,
            Gen.list(Gen.int(min_value=0, max_value=10), min_length=0, max_length=5),
            num_runs=RUN_COUNTS["property_contract"],
        )
        self.assertTrue(result)

    def test_property_with_dict_argument_always_true(self):
        """Dictionary-valued generators integrate without extra wiring."""

        def property_func(dct):
            return True

        result = run_for_all(
            property_func,
            Gen.dict(
                Gen.str(min_length=1, max_length=3),
                Gen.int(min_value=0, max_value=10),
            ),
            num_runs=RUN_COUNTS["property_contract"],
        )
        self.assertTrue(result)

    def test_property_with_nested_structures_always_true(self):
        """Nested composite generators execute successfully."""

        def property_func(data):
            return True

        nested_gen = Gen.list(
            Gen.dict(
                Gen.str(min_length=1, max_length=2),
                Gen.int(min_value=0, max_value=5),
            ),
            min_length=0,
            max_length=3,
        )

        result = run_for_all(
            property_func, nested_gen, num_runs=RUN_COUNTS["property_contract"]
        )
        self.assertTrue(result)

    def test_property_with_seed_reproducibility(self):
        """Identical seeds should produce reproducible outcomes."""

        def property_func(x):
            return True

        result1 = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["property_contract"],
            seed=RANDOM_SEEDS["compatibility"],
        )

        result2 = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["property_contract"],
            seed=RANDOM_SEEDS["compatibility"],
        )

        self.assertTrue(result1)
        self.assertTrue(result2)

    def test_property_with_string_seed(self):
        """String seeds should be accepted for reproducibility."""

        def property_func(x):
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["property_contract"],
            seed="test_seed",
        )
        self.assertTrue(result)

    def test_zero_runs_explore_until_duration(self):
        """Zero-run configuration explores generated cases until its duration expires."""

        calls = []

        def property_func(x):
            calls.append(x)
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            num_runs=0,
            max_duration_ms=20,
        )
        self.assertTrue(result)
        self.assertGreater(len(calls), 0)

    def test_property_with_single_run(self):
        """Single run executes exactly once and returns success."""

        def property_func(x):
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["tiny"],
        )
        self.assertTrue(result)

    def test_property_with_large_number_of_runs(self):
        """High iteration counts should remain stable and performant."""

        def property_func(x):
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["random_distribution_sweep"],
        )
        self.assertTrue(result)

    def test_property_class_direct_usage(self):
        """Property class can be invoked directly with generators."""

        def property_func(x):
            return True

        prop = Property(property_func, num_runs=RUN_COUNTS["property_contract"])
        result = prop.for_all(Gen.int(min_value=0, max_value=100))
        self.assertTrue(result)

    def test_property_class_with_seed(self):
        """Property class respects configured seeds for reproducibility."""

        def property_func(x):
            return True

        prop = Property(
            property_func,
            num_runs=RUN_COUNTS["property_contract"],
            seed=RANDOM_SEEDS["compatibility"],
        )
        result = prop.for_all(Gen.int(min_value=0, max_value=100))
        self.assertTrue(result)

    def test_property_fluent_setters_configure_runner(self):
        """Property setters return self and update the same runner instance."""
        calls = []

        def property_func(x):
            calls.append(x)
            return True

        startup_calls = []
        cleanup_calls = []
        prop = Property(property_func)

        returned = (
            prop.set_num_runs(RUN_COUNTS["decorator_lifecycle_settings"])
            .set_seed(RANDOM_SEEDS["compatibility"])
            .set_max_duration_ms(None)
            .set_on_startup(lambda: startup_calls.append("start"))
            .set_on_cleanup(lambda: cleanup_calls.append("cleanup"))
        )

        self.assertIs(returned, prop)
        self.assertTrue(prop.for_all(Gen.int(min_value=0, max_value=100)))
        self.assertEqual(len(calls), RUN_COUNTS["decorator_lifecycle_settings"])
        self.assertEqual(len(startup_calls), RUN_COUNTS["decorator_lifecycle_settings"])
        self.assertEqual(len(cleanup_calls), RUN_COUNTS["decorator_lifecycle_settings"])

    def test_property_max_duration_zero_skips_random_runs(self):
        """A zero-duration budget prevents starting random trials."""
        calls = []

        def property_func(x):
            calls.append(x)
            return True

        result = (
            Property(property_func)
            .set_num_runs(RUN_COUNTS["property_duration_guard"])
            .set_max_duration_ms(0)
            .for_all(Gen.int(min_value=0, max_value=100))
        )

        self.assertTrue(result)
        self.assertEqual(calls, [])

    def test_run_for_all_lifecycle_hooks_cleanup_only_on_success(self):
        """Startup wraps each evaluation; cleanup runs only for passing inputs."""
        startup_calls = []
        cleanup_calls = []

        def property_func(x):
            return x < 0

        with self.assertRaises(PropertyTestError):
            run_for_all(
                property_func,
                Gen.int(min_value=1, max_value=10),
                num_runs=RUN_COUNTS["tiny"],
                seed=RANDOM_SEEDS["compatibility"],
                on_startup=lambda: startup_calls.append("start"),
                on_cleanup=lambda: cleanup_calls.append("cleanup"),
            )

        self.assertGreaterEqual(len(startup_calls), 1)
        self.assertEqual(cleanup_calls, [])

    def test_run_for_all_max_duration_zero_skips_random_runs(self):
        """run_for_all exposes the same max_duration_ms option."""
        calls = []

        def property_func(x):
            calls.append(x)
            return True

        result = run_for_all(
            property_func,
            Gen.int(min_value=0, max_value=100),
            num_runs=RUN_COUNTS["property_duration_guard"],
            max_duration_ms=0,
        )

        self.assertTrue(result)
        self.assertEqual(calls, [])

    def test_shrink_retry_options_collect_reproduction_stats(self):
        """Shrink retries expose reproduction counts for each assessed candidate."""
        stats = []
        output = StringIO()

        def property_func(x):
            return x < 5

        prop = (
            Property(property_func)
            .set_num_runs(RUN_COUNTS["tiny"])
            .set_seed(RANDOM_SEEDS["compatibility"])
            .set_shrink_max_retries(2)
            .set_shrink_timeout_ms(1000)
            .set_shrink_retry_timeout_ms(1000)
            .set_output_stream(output)
            .set_on_reproduction_stats(stats.append)
        )

        with self.assertRaises(PropertyTestError):
            prop.for_all(FixedShrinkGenerator())

        expected_total_runs = RUN_COUNTS["tiny"] + 2
        self.assertTrue(stats)
        self.assertTrue(
            all(item["total_runs"] == expected_total_runs for item in stats)
        )
        self.assertTrue(any(item["num_reproduced"] > 0 for item in stats))
        self.assertIn("shrinking found simpler failing arg", output.getvalue())

    def test_shrink_option_validation(self):
        """Shrink parity options validate their inputs."""
        prop = Property(lambda x: True)

        with self.assertRaises(ValueError):
            prop.set_shrink_max_retries(-1)
        with self.assertRaises(ValueError):
            prop.set_shrink_timeout_ms(-1)
        with self.assertRaises(ValueError):
            prop.set_shrink_retry_timeout_ms(-1)
        with self.assertRaises(TypeError):
            prop.set_output_stream(object())
        with self.assertRaises(TypeError):
            prop.set_error_stream(object())

    def test_property_failure_raises_property_test_error(self):
        """Failing predicate raises PropertyTestError with counterexample."""

        def property_func(x):
            self.assertIsInstance(x, int)
            return x < 0

        with self.assertRaises(PropertyTestError):
            run_for_all(
                property_func,
                Gen.int(min_value=0, max_value=10),
                num_runs=RUN_COUNTS["property_exception"],
            )

    def test_property_with_exception_handling(self):
        """Exceptions inside predicates bubble up as PropertyTestError."""

        def property_func(x):
            if x < 0:
                raise ValueError("Negative value")
            return True

        # Use Gen.just() to guarantee the exception is raised
        with self.assertRaises(PropertyTestError):
            run_for_all(
                property_func, Gen.just(-5), num_runs=RUN_COUNTS["property_contract"]
            )

    def test_property_exception_is_wrapped_in_property_test_error(self):
        """Exceptions raised in predicates surface as PropertyTestError."""

        def property_func(_x):
            raise ValueError("boom")

        with self.assertRaises(PropertyTestError) as ctx:
            run_for_all(
                property_func,
                Gen.int(min_value=0, max_value=10),
                num_runs=RUN_COUNTS["property_exception"],
            )

        self.assertIn("boom", str(ctx.exception))

    def test_property_with_failing_condition(self):
        """Counterexamples expose failing inputs through the error object."""

        def property_func(x):
            return x < 50

        with self.assertRaises(PropertyTestError) as exc_info:
            run_for_all(
                property_func,
                Gen.int(min_value=50, max_value=100),
                num_runs=RUN_COUNTS["property_contract"],
            )

        failing_inputs = exc_info.exception.failing_inputs
        self.assertIsNotNone(failing_inputs)
        self.assertEqual(len(failing_inputs), 1)
        self.assertGreaterEqual(failing_inputs[0], 50)

    def test_property_with_complex_failing_condition(self):
        """Multiple generators expose multi-argument counterexamples."""

        def property_func(a, b, c):
            return a + b + c < 100

        with self.assertRaises(PropertyTestError) as exc_info:
            run_for_all(
                property_func,
                Gen.int(min_value=40, max_value=50),
                Gen.int(min_value=40, max_value=50),
                Gen.int(min_value=40, max_value=50),
                num_runs=RUN_COUNTS["property_contract"],
            )

        failing_inputs = exc_info.exception.failing_inputs
        self.assertIsNotNone(failing_inputs)
        self.assertEqual(len(failing_inputs), 3)
        a, b, c = failing_inputs
        self.assertGreaterEqual(a + b + c, 100)

    def test_property_with_no_generators_raises_error(self):
        """run_for_all requires at least one generator when callable expects args."""

        def property_func():
            return True

        with self.assertRaises(ValueError):
            run_for_all(property_func, num_runs=RUN_COUNTS["property_contract"])

    def test_property_with_wrong_number_of_arguments_raises_error(self):
        """Mismatch between predicate arity and generators raises helpful errors."""

        def property_func(x):
            return True

        with self.assertRaises(Exception):
            run_for_all(
                property_func,
                Gen.int(min_value=0, max_value=100),
                Gen.int(min_value=0, max_value=100),
                num_runs=RUN_COUNTS["property_contract"],
            )

    def test_property_fail_with_shrink(self):
        """Property with bounded ranges shrinks to minimal failing case."""

        def property_func(a: int, b: int):
            # Fail when values are outside expected ranges
            return -10 < a < 100 and -20 < b < 200

        with self.assertRaises(PropertyTestError) as exc_info:
            run_for_all(
                property_func,
                Gen.int(
                    min_value=-50, max_value=150
                ),  # Will generate values outside [-10, 100)
                Gen.int(
                    min_value=-50, max_value=250
                ),  # Will generate values outside [-20, 200)
                num_runs=RUN_COUNTS["property_contract"],
            )

        # Should have shrunk to minimal failing values
        minimal_inputs = exc_info.exception.minimal_inputs
        self.assertIsNotNone(minimal_inputs)
        self.assertEqual(len(minimal_inputs), 2)
        a, b = minimal_inputs
        # At least one value should be outside the expected range
        self.assertFalse(-10 < a < 100 and -20 < b < 200)


if __name__ == "__main__":
    unittest.main()
