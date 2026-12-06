"""Shared test profiles and black-box helpers.

The constants in this module name execution budgets and replay fixtures used by
tests. They should not change semantic boundaries such as generator min/max
values or known failing examples.
"""

import random
from collections import Counter
from typing import Any, Callable, Dict, List, Optional, TypeVar

T = TypeVar("T")


COMPATIBILITY_SEED = 42

RUN_COUNTS = {
    "tiny": 1,
    "smoke": 10,
    "short_sequence": 5,
    "decorator_example_settings": 10,
    "decorator_settings_example": 5,
    "decorator_for_all_example_settings": 8,
    "decorator_last_wins": 3,
    "decorator_shadowed_settings": 6,
    "decorator_unittest_method": 4,
    "decorator_pytest_method": 5,
    "decorator_generator_mix": 7,
    "decorator_failure_guard": 50,
    "decorator_lifecycle_settings": 3,
    "decorator_run_for_all_aggregate": 15,
    "decorator_run_for_all_chain": 20,
    "dependent_failure_replay": 50,
    "chain_property": 50,
    "chain_contract": 20,
    "chain_nested_contract": 10,
    "chain_extended_dependency": 60,
    "chain_failure_replay": 1,
    "combinator_type_mix": 30,
    "combinator_contract": 60,
    "combinator_mid_contract": 80,
    "combinator_map_contract": 40,
    "combinator_distribution": 120,
    "combinator_construct": 100,
    "combinator_singleton": 20,
    "combinator_lazy_smoke": 5,
    "string_contract": 200,
    "generator_contract": 50,
    "generator_deep_contract": 200,
    "shrink_tree_domain": 20,
    "generator_forced_value": 50,
    "documentation_contract": 200,
    "documentation_settings": 50,
    "property_contract": 10,
    "property_exception": 5,
    "property_duration_guard": 100,
    "stateful_seed_replay": 10,
    "stateful_model_smoke": 2,
    "stateful_factory_smoke": 5,
    "stateful_integration_smoke": 5,
    "stateful_integration_model": 3,
    "stateful_integration_weighted": 2,
    "stateful_integration_edge": 1,
    "stateful_example_deep": 50,
    "stateful_example_short": 20,
    "stateful_prefix_search": 300,
    "float_contract": 200,
    "float_forced_special": 20,
    "float_partial_probability": 1_000,
    "float_singleton": 50,
    "random_distribution_sweep": 1_000,
    "large_random_sweep": 10_000,
    "failure_search": 100,
}

ACTION_COUNTS = {
    "single": 1,
    "bounded": 5,
    "factory_smoke": 10,
    "weighted_sequence": 20,
    "prefix_search": 4,
    "stateful_integration_deep": 50,
    "stateful_integration_assertions": 30,
    "stateful_integration_model": 20,
    "stateful_integration_complex": 15,
    "stateful_integration_edge": 5,
    "stateful_integration_single_action": 10,
    "stateful_example_stack": 15,
    "stateful_example_bank": 20,
    "stateful_example_set": 10,
}

SAMPLE_COUNTS = {
    "chain_dependency": 20,
    "chain_short_dependency": 10,
    "chain_minimal_dependency": 3,
    "generator_type_mix": 20,
    "generator_smoke_samples": 10,
    "generator_broad_range": 100,
    "generator_short_examples": 5,
    "generator_constant_replay": 10,
    "reproducibility_replays": 5,
    "transform_chain_samples": 20,
    "aggregate_chain_samples": 20,
    "aggregate_short_samples": 10,
    "aggregate_search_samples": 100,
    "combinator_samples": 20,
    "combinator_type_mix": 30,
    "combinator_short_samples": 10,
    "combinator_minimal_samples": 5,
    "no_shrink_contract_samples": 50,
    "no_shrink_type_samples": 30,
    "no_shrink_idempotent_samples": 20,
    "flat_map_edge_replays": 10,
    "float_ieee_space": 50_000,
    "float_special_exhaustive": 100,
    "primitive_deep_samples": 100,
    "primitive_contract_samples": 50,
    "primitive_short_samples": 20,
    "primitive_broad_samples": 30,
    "shrink_domain_short_samples": 10,
    "shrink_domain_special_float_samples": 20,
    "shrink_domain_broad_float_samples": 30,
    "shrink_domain_list_sweep": 50,
    "constraint_roots": 10,
    "constraint_boundary_search": 50,
    "tuple_position_seed_search": 100,
    "weighted_distribution": 10_000,
    "weighted_singleton": 1_000,
}

SHRINK_LIMITS = {
    "constraint_depth": 5,
    "affordance_tree_depth": 10,
    "affordance_deep_tree_depth": 20,
    "affordance_element_tree_depth": 8,
}

STATISTICS = {
    "probability_tolerance": 0.05,
    "chi_square_loose_bound": 20.0,
}

DECORATOR_SEEDS = {
    "example_then_settings": 123,
    "settings_then_example": 456,
    "for_all_example_settings": 789,
    "unittest_method": 321,
    "pytest_method": 654,
    "generator_mix": 111,
}

SHRINK_TREE_SEEDS = {
    "compatibility": COMPATIBILITY_SEED,
    "tuple_recursive": 3,
}

RANDOM_SEEDS = {
    "compatibility": COMPATIBILITY_SEED,
    "chain_fluent": 123,
    "chain_nested": 456,
    "string_seed": "test_seed",
    "different_seed_a": "seed1",
    "different_seed_b": "seed2",
    "large_positive": 2**31 - 1,
    "large_negative": -(2**31),
    "unicode_text": "测试种子🚀",
    "float_value": 42.5,
    "empty_text": "",
    "true_value": True,
    "false_value": False,
    "list_value": [1, 2, 3],
    "dict_value": {"key": "value"},
    "reproducibility": 12345,
    "string_codepoint_uppercase": 42,
    "string_charset_xyz": 100,
    "string_codepoint_digits": 200,
    "shrink_affordance_flat_map": "flat-map-t-axis",
    "shrink_affordance_minimal": "shrink-minimal",
    "shrink_affordance_element": "elem-shrink",
    "shrink_affordance_element_property": "elem-shrink-prop",
    "shrink_affordance_chain": "chain-base",
    "stateful_factory_failure": 1,
    "stateful_model_smoke": 123,
    "stateful_weighted_actions": 789,
    "stateful_prefix_search": 2,
    "stateful_factory_smoke": 99,
    "stateful_integration_smoke": 42,
    "stateful_integration_model": 123,
    "stateful_integration_assertions": 456,
    "stateful_integration_weighted": 789,
    "stateful_integration_complex": 999,
    "stateful_integration_failure": 111,
    "stateful_integration_seed_a": 111,
    "stateful_integration_seed_b": 222,
    "stateful_integration_zero_actions": 333,
    "stateful_integration_single_action": 444,
}


def seeded_random(seed: Any = COMPATIBILITY_SEED) -> random.Random:
    return random.Random(seed)


def sample_values(
    generator: Any, sample_count: int, seed: int = COMPATIBILITY_SEED
) -> List[Any]:
    rng = seeded_random(seed)
    return [generator.generate(rng).value for _ in range(sample_count)]


def sample_probabilities(samples: List[Any]) -> Dict[Any, float]:
    counter = Counter(samples)
    total = len(samples)
    return {value: count / total for value, count in counter.items()}


def shrink_violations(
    shrinkable: Any,
    predicate: Callable[[Any], bool],
    max_depth: int = SHRINK_LIMITS["constraint_depth"],
) -> List[Any]:
    problems: List[Any] = []

    def visit(node: Any, depth: int) -> None:
        if depth > max_depth:
            return
        if not predicate(node.value):
            problems.append((depth, node.value))
        for child in node.shrinks().to_list():
            visit(child, depth + 1)

    visit(shrinkable, 0)
    return problems


def assert_no_shrink_violations(
    testcase: Any,
    shrinkable: Any,
    predicate: Callable[[Any], bool],
    message: str,
) -> None:
    problems = shrink_violations(shrinkable, predicate)
    testcase.assertEqual(len(problems), 0, f"{message}: {problems[:5]}")


def first_generated(
    generator: Any,
    predicate: Callable[[Any], bool],
    attempts: int,
    seed: int = COMPATIBILITY_SEED,
) -> Optional[Any]:
    rng = seeded_random(seed)
    for _ in range(attempts):
        shrinkable = generator.generate(rng)
        if predicate(shrinkable.value):
            return shrinkable
    return None
