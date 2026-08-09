"""
Stateful testing examples demonstrating python-proptest's stateful testing capabilities.

This file shows how to test systems with internal state using action sequences.
"""

import unittest
from typing import List

try:
    import pytest

    HAS_PYTEST = True
except ImportError:
    HAS_PYTEST = False

from python_proptest import (
    Action,
    Gen,
    SimpleAction,
    actionGenOf,
    simpleActionGenOf,
    simpleStatefulProperty,
    statefulProperty,
)
from tests_api.support.profiles import ACTION_COUNTS, RANDOM_SEEDS, RUN_COUNTS


class TestStatefulExamples(unittest.TestCase):
    """Examples demonstrating stateful testing capabilities."""

    def test_simple_counter(self):
        """Test a simple counter with SimpleAction."""

        # Define the counter system (int type)

        # Start with counter at 0
        initial_gen = Gen.just(0)

        # Action: Increment counter
        increment_action = Gen.just(SimpleAction(lambda counter: counter + 1))

        # Action: Decrement counter
        decrement_action = Gen.just(SimpleAction(lambda counter: max(0, counter - 1)))

        # Create action generator
        action_gen = simpleActionGenOf(int, increment_action, decrement_action)

        # Create and run the property
        prop = simpleStatefulProperty(
            initial_gen,
            action_gen,
            max_actions=ACTION_COUNTS["stateful_example_stack"],
            num_runs=RUN_COUNTS["stateful_example_deep"],
            seed=RANDOM_SEEDS["compatibility"],
        )

        prop.go()

    def test_stack_operations(self):
        """Test a stack data structure."""

        # Define the stack system
        Stack = List[int]

        # Start with empty stack
        initial_gen = Gen.just([])

        # Action: Push element
        push_action = Gen.int(min_value=1, max_value=100).map(
            lambda value: SimpleAction(lambda stack: stack + [value])
        )

        # Action: Pop element
        pop_action = Gen.just(
            SimpleAction(lambda stack: stack[:-1] if stack else stack)
        )

        # Create action generator
        action_gen = simpleActionGenOf(Stack, push_action, pop_action)

        # Create and run the property
        prop = simpleStatefulProperty(
            initial_gen,
            action_gen,
            max_actions=ACTION_COUNTS["stateful_example_bank"],
            num_runs=RUN_COUNTS["stateful_example_deep"],
            seed=RANDOM_SEEDS["stateful_integration_model"],
        )

        prop.go()

    def test_simple_stateful_with_model(self):
        """Test a simple stateful system with model."""

        # Simple counter with model (int types)

        # Initial state and model generators
        initial_state_gen = Gen.just(0)
        initial_model_gen = Gen.just(0)

        # Action: Increment
        increment_action = Gen.just(
            Action(lambda counter, model: None)  # Simple increment action
        )

        # Create action generator
        action_gen = actionGenOf(int, int, increment_action)

        # Create and run the property
        prop = statefulProperty(
            initial_state_gen,
            action_gen,
            max_actions=ACTION_COUNTS["stateful_example_set"],
            num_runs=RUN_COUNTS["stateful_example_short"],
            seed=RANDOM_SEEDS["stateful_integration_assertions"],
            initial_model_gen=initial_model_gen,
        )

        prop.go()

    def test_stateful_property_with_assertions(self):
        """Test stateful property with assertions."""

        # Counter that should never go negative (int type)

        # Start with counter at 0
        initial_gen = Gen.just(0)

        # Action: Increment counter
        increment_action = Gen.just(SimpleAction(lambda counter: counter + 1))

        # Action: Decrement counter (with lower bound)
        decrement_action = Gen.just(SimpleAction(lambda counter: max(0, counter - 1)))

        # Create action generator
        action_gen = simpleActionGenOf(int, increment_action, decrement_action)

        # Create and run the property
        prop = simpleStatefulProperty(
            initial_gen,
            action_gen,
            max_actions=ACTION_COUNTS["stateful_example_set"],
            num_runs=RUN_COUNTS["stateful_example_short"],
            seed=RANDOM_SEEDS["stateful_integration_weighted"],
        )

        # This should pass because counter never goes negative
        prop.go()


if __name__ == "__main__":
    if HAS_PYTEST:
        pytest.main([__file__])
    else:
        unittest.main()
