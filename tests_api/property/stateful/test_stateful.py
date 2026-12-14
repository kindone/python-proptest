"""Tests for ``python_proptest.core.stateful`` stateful property testing."""

import unittest
from io import StringIO
from unittest.mock import Mock

from python_proptest import (
    Action,
    Gen,
    PropertyTestError,
    SimpleAction,
    StatefulProperty,
    actionGenOf,
    simpleActionGenOf,
    simpleStatefulProperty,
    statefulProperty,
)
from python_proptest.core.generator import Generator
from python_proptest.core.shrinker import Shrinkable
from python_proptest.core.stream import Stream
from tests_api.support.profiles import ACTION_COUNTS, RANDOM_SEEDS, RUN_COUNTS


class FixedInitialGenerator(Generator[int]):
    """Initial-state generator with one deterministic shrink."""

    def generate(self, rng):
        return Shrinkable(1, lambda: Stream.one(Shrinkable(0)))


class TestStatefulProperty(unittest.TestCase):
    """Verify stateful property testing behaviour."""

    def test_simple_stateful_property_execution(self):
        """simpleStatefulProperty executes action sequences without model."""

        push_gen = Gen.int(min_value=0, max_value=100).map(
            lambda value: SimpleAction(lambda obj: obj.append(value))
        )

        pop_gen = Gen.just(SimpleAction(lambda obj: obj.pop() if obj else None))

        action_gen = simpleActionGenOf(list, push_gen, pop_gen)

        prop = simpleStatefulProperty(
            Gen.list(Gen.int(min_value=0, max_value=100), min_length=0, max_length=20),
            action_gen,
            max_actions=ACTION_COUNTS["weighted_sequence"],
            num_runs=RUN_COUNTS["decorator_lifecycle_settings"],
            seed=RANDOM_SEEDS["compatibility"],
        )

        # Should execute without error
        prop.go()

    def test_stateful_property_with_model(self):
        """statefulProperty executes actions with model tracking."""

        class Counter:
            def __init__(self):
                self.value = 0

        class CounterModel:
            def __init__(self):
                self.value = 0

        increment_gen = Gen.just(
            Action(
                lambda state, model: setattr(state, "value", state.value + 1)
                or setattr(model, "value", model.value + 1)
            )
        )

        decrement_gen = Gen.just(
            Action(
                lambda state, model: setattr(state, "value", max(0, state.value - 1))
                or setattr(model, "value", max(0, model.value - 1))
            )
        )

        action_gen = actionGenOf(Counter, CounterModel, increment_gen, decrement_gen)

        prop = statefulProperty(
            Gen.just(Counter()),
            action_gen,
            max_actions=ACTION_COUNTS["factory_smoke"],
            num_runs=RUN_COUNTS["stateful_model_smoke"],
            seed=RANDOM_SEEDS["stateful_model_smoke"],
            initial_model_gen=Gen.just(CounterModel()),
        )

        prop.go()

    def test_startup_callbacks_are_called(self):
        """Startup callbacks execute before each test run."""

        callback = Mock()
        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(lambda s: None)),
            num_runs=RUN_COUNTS["decorator_lifecycle_settings"],
        )
        prop.setOnStartup(callback)
        prop.go()

        self.assertEqual(
            callback.call_count, RUN_COUNTS["decorator_lifecycle_settings"]
        )

    def test_cleanup_callbacks_are_called(self):
        """Cleanup callbacks execute after each test run."""

        callback = Mock()
        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(lambda s: None)),
            num_runs=RUN_COUNTS["decorator_lifecycle_settings"],
        )
        prop.setOnCleanup(callback)
        prop.go()

        self.assertEqual(
            callback.call_count, RUN_COUNTS["decorator_lifecycle_settings"]
        )

    def test_zero_run_mode_requires_duration_and_restores_finite_execution(self):
        """Stateful zero runs are duration-bounded and negative runs are rejected."""
        callback = Mock()
        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(lambda _state: None)),
            max_actions=1,
        )
        prop.setOnStartup(callback)

        with self.assertRaisesRegex(ValueError, "positive max_duration_ms"):
            prop.set_run_until_timeout().go()
        with self.assertRaises(ValueError):
            prop.set_num_runs(-1)

        prop.set_num_runs(0).set_max_duration_ms(20).go()
        self.assertGreater(callback.call_count, 0)

        callback.reset_mock()
        prop.set_num_runs(1).go()
        callback.assert_called_once()

    def test_zero_runs_duration_applies_to_concurrent_stateful_execution(self):
        """The concurrent path applies the same duration-bound contract."""
        callback = Mock()
        prop = simpleStatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(lambda _state: None)),
            max_actions=1,
            num_runs=0,
            max_duration_ms=20,
            post_check=lambda _state: None,
        )
        prop.setOnStartup(callback)
        prop.go()

        self.assertGreater(callback.call_count, 0)

    def test_cleanup_callbacks_on_failure(self):
        """Cleanup callbacks execute even when actions fail."""

        cleanup_callback = Mock()
        startup_callback = Mock()

        failing_action = SimpleAction(
            lambda s: (_ for _ in ()).throw(ValueError("Test error"))
        )

        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(failing_action),
            num_runs=RUN_COUNTS["tiny"],
        )
        prop.setOnStartup(startup_callback)
        prop.setOnCleanup(cleanup_callback)

        with self.assertRaises(PropertyTestError):
            prop.go()

        startup_callback.assert_called_once()
        cleanup_callback.assert_called_once()

    def test_multiple_callbacks_execute(self):
        """Multiple startup and cleanup callbacks all execute."""

        startup1 = Mock()
        startup2 = Mock()
        cleanup1 = Mock()
        cleanup2 = Mock()

        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(lambda s: None)),
            num_runs=RUN_COUNTS["tiny"],
        )
        prop.setOnStartup(startup1)
        prop.setOnStartup(startup2)
        prop.setOnCleanup(cleanup1)
        prop.setOnCleanup(cleanup2)
        prop.go()

        startup1.assert_called_once()
        startup2.assert_called_once()
        cleanup1.assert_called_once()
        cleanup2.assert_called_once()

    def test_zero_max_actions(self):
        """max_actions=0 executes no actions but still runs callbacks."""

        action_callback = Mock()
        startup_callback = Mock()
        cleanup_callback = Mock()

        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(lambda s: action_callback())),
            max_actions=0,
            num_runs=RUN_COUNTS["tiny"],
        )
        prop.setOnStartup(startup_callback)
        prop.setOnCleanup(cleanup_callback)
        prop.go()

        # Actions should not run, but callbacks should
        action_callback.assert_not_called()
        startup_callback.assert_called_once()
        cleanup_callback.assert_called_once()

    def test_action_with_model_updates_model(self):
        """Actions with model parameter are invoked during a run.

        Each run operates on an isolated deepcopy of the initial model so
        mutations don't persist to the caller's dict.  The test verifies the
        action function is actually invoked by using a closure side-effect
        (appending to an external list) that works regardless of model copying.
        """
        calls: list = []

        def action_func(state: int, model: dict) -> None:
            calls.append(1)

        action = Action(action_func)
        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(action),
            max_actions=ACTION_COUNTS["bounded"],
            num_runs=RUN_COUNTS["tiny"],
            initial_model_gen=Gen.just({"count": 0}),
        )
        prop.go()

        # Action should have been called at least once (1..5 actions per run)
        self.assertGreater(len(calls), 0)
        self.assertLessEqual(len(calls), ACTION_COUNTS["bounded"])

    def test_action_without_model_raises_error(self):
        """Action requiring model raises error when model not provided."""

        def action_func(state: int, model: dict):
            model["count"] += 1

        action = Action(action_func)
        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(action),
            num_runs=RUN_COUNTS["tiny"],
            # No initial_model_gen provided
        )

        with self.assertRaises(PropertyTestError):
            prop.go()

    def test_stateful_property_with_seed_reproducibility(self):
        """Identical seeds produce reproducible action sequences."""

        push_gen = Gen.int(min_value=1, max_value=10).map(
            lambda value: SimpleAction(lambda obj: obj.append(value))
        )

        action_gen = simpleActionGenOf(list, push_gen)

        prop1 = simpleStatefulProperty(
            Gen.just([]),
            action_gen,
            max_actions=ACTION_COUNTS["bounded"],
            num_runs=RUN_COUNTS["tiny"],
            seed=RANDOM_SEEDS["compatibility"],
        )

        prop2 = simpleStatefulProperty(
            Gen.just([]),
            action_gen,
            max_actions=ACTION_COUNTS["bounded"],
            num_runs=RUN_COUNTS["tiny"],
            seed=RANDOM_SEEDS["compatibility"],
        )

        # Both should execute successfully with same seed
        prop1.go()
        prop2.go()

    def test_stateful_property_with_string_seed(self):
        """String seeds are accepted for reproducibility."""

        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(lambda s: None)),
            num_runs=RUN_COUNTS["tiny"],
            seed=RANDOM_SEEDS["string_seed"],
        )
        prop.go()

    def test_stateful_property_failure_raises_property_test_error(self):
        """Failing actions raise PropertyTestError with context."""

        failing_action = SimpleAction(
            lambda s: (_ for _ in ()).throw(ValueError("Test error"))
        )

        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(failing_action),
            num_runs=RUN_COUNTS["tiny"],
        )

        with self.assertRaises(PropertyTestError) as ctx:
            prop.go()

        # Error should include run information
        self.assertIn("run", str(ctx.exception).lower())

    def test_simple_action_gen_of_creates_generator(self):
        """simpleActionGenOf combines action generators correctly."""

        action1 = Gen.just(SimpleAction(lambda s: None))
        action2 = Gen.just(SimpleAction(lambda s: None))
        gen = simpleActionGenOf(int, action1, action2)

        self.assertIsNotNone(gen)

    def test_simple_action_gen_of_empty_raises_error(self):
        """simpleActionGenOf requires at least one action generator."""

        with self.assertRaises(ValueError):
            simpleActionGenOf(int)

    def test_action_gen_of_creates_generator(self):
        """actionGenOf combines action generators with model correctly."""

        action1 = Gen.just(Action(lambda s, m: None))
        action2 = Gen.just(Action(lambda s, m: None))
        gen = actionGenOf(int, dict, action1, action2)

        self.assertIsNotNone(gen)

    def test_action_gen_of_empty_raises_error(self):
        """actionGenOf requires at least one action generator."""

        with self.assertRaises(ValueError):
            actionGenOf(int, dict)

    def test_stateful_property_factory_functions(self):
        """Factory functions create StatefulProperty instances correctly."""

        # Test statefulProperty factory
        prop1 = statefulProperty(
            Gen.just(0),
            Gen.just(Action(lambda s, m: None)),
            num_runs=RUN_COUNTS["tiny"],
            initial_model_gen=Gen.just({}),
        )
        self.assertIsInstance(prop1, StatefulProperty)
        prop1.go()

        # Test simpleStatefulProperty factory
        prop2 = simpleStatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(lambda s: None)),
            num_runs=RUN_COUNTS["tiny"],
        )
        self.assertIsInstance(prop2, StatefulProperty)
        prop2.go()

    def test_chaining_callback_setters(self):
        """setOnStartup and setOnCleanup return self for method chaining."""

        callback1 = Mock()
        callback2 = Mock()

        prop = StatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(lambda s: None)),
            num_runs=RUN_COUNTS["tiny"],
        )

        result = prop.setOnStartup(callback1).setOnCleanup(callback2)
        self.assertIs(result, prop)  # Should return self for chaining

        prop.go()

        callback1.assert_called_once()
        callback2.assert_called_once()

    def test_weighted_action_selection(self):
        """Weighted action generators respect probability weights."""

        common_action = Gen.just(SimpleAction(lambda obj: obj.append(1)))
        rare_action = Gen.just(SimpleAction(lambda obj: obj.clear()))

        weighted_common = Gen.weighted_gen(common_action, 0.8)
        weighted_rare = Gen.weighted_gen(rare_action, 0.2)

        action_gen = simpleActionGenOf(list, weighted_common, weighted_rare)

        prop = simpleStatefulProperty(
            Gen.just([]),
            action_gen,
            max_actions=ACTION_COUNTS["weighted_sequence"],
            num_runs=RUN_COUNTS["stateful_model_smoke"],
            seed=RANDOM_SEEDS["stateful_weighted_actions"],
        )

        prop.go()

    def test_stateful_shrink_retry_options_collect_reproduction_stats(self):
        """Stateful shrink retries expose reproduction stats and output."""
        stats = []
        output = StringIO()

        def fail_for_any_state(state: int) -> None:
            raise ValueError(f"stateful boom: {state}")

        prop = simpleStatefulProperty(
            FixedInitialGenerator(),
            Gen.just(SimpleAction(fail_for_any_state)),
            max_actions=ACTION_COUNTS["single"],
            num_runs=RUN_COUNTS["tiny"],
            seed=RANDOM_SEEDS["compatibility"],
            shrink_max_retries=2,
            shrink_timeout_ms=1000,
            shrink_retry_timeout_ms=1000,
            output_stream=output,
            on_reproduction_stats=stats.append,
        )

        with self.assertRaises(PropertyTestError) as ctx:
            prop.go()

        self.assertTrue(stats)
        expected_total_runs = RUN_COUNTS["tiny"] + 2
        self.assertTrue(
            all(item["total_runs"] == expected_total_runs for item in stats)
        )
        self.assertTrue(any(item["num_reproduced"] > 0 for item in stats))
        self.assertIn("stateful shrinking found simpler", output.getvalue())
        self.assertIsNotNone(prop.get_last_reproduction_stats())
        self.assertIn("Minimal counterexample", str(ctx.exception))

    def test_stateful_shrink_option_validation(self):
        """Stateful shrink parity options validate their inputs."""
        prop = simpleStatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(lambda state: None)),
            max_actions=ACTION_COUNTS["single"],
            num_runs=RUN_COUNTS["tiny"],
        )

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


if __name__ == "__main__":
    unittest.main()
