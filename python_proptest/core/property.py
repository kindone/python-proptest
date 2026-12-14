"""
Core property testing functionality.

This module provides the main Property class and for_all function
for running property-based tests.
"""

import hashlib
import inspect
import math
import random
import time
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Optional,
    Tuple,
    TypeVar,
    Union,
    overload,
)

from .context import PropertyContext, _set_context
from .generator import Generator, Random
from .shrinker import Shrinkable

T = TypeVar("T")

ReproductionStats = Dict[str, Union[int, float, str]]
WriteStream = Any


class PropertyTestError(Exception):
    """Exception raised when a property test fails."""

    def __init__(
        self,
        message: str,
        failing_inputs: Optional[List[Any]] = None,
        minimal_inputs: Optional[List[Any]] = None,
    ):
        self.failing_inputs = failing_inputs
        self.minimal_inputs = minimal_inputs

        # Create a user-friendly error message
        full_message = message

        if minimal_inputs is not None:
            full_message += f"\n\nMinimal counterexample: {minimal_inputs}"

        if failing_inputs is not None and failing_inputs != minimal_inputs:
            full_message += f"\nOriginal failing inputs: {failing_inputs}"

        super().__init__(full_message)


class Property:
    """Main class for property-based testing."""

    def __init__(
        self,
        property_func: Callable[..., bool],
        num_runs: int = 100,
        seed: Optional[Union[str, int]] = None,
        examples: Optional[
            List[Union[Tuple[Any, ...], Tuple[Tuple[Any, ...], Dict[str, Any]]]]
        ] = None,
        original_func: Optional[Callable[..., Any]] = None,
        max_duration_ms: Optional[int] = None,
        on_startup: Optional[Callable[[], None]] = None,
        on_cleanup: Optional[Callable[[], None]] = None,
        shrink_max_retries: int = 0,
        shrink_timeout_ms: Optional[int] = None,
        shrink_retry_timeout_ms: Optional[int] = None,
        output_stream: Optional[WriteStream] = None,
        error_stream: Optional[WriteStream] = None,
        on_reproduction_stats: Optional[Callable[[ReproductionStats], None]] = None,
    ):
        self.property_func = property_func
        self.num_runs = self._validate_num_runs(num_runs)
        self._run_until_timeout = self.num_runs == 0
        self.seed = seed
        self.examples = examples or []
        self.max_duration_ms = self._validate_max_duration_ms(max_duration_ms)
        self.on_startup = on_startup
        self.on_cleanup = on_cleanup
        self.shrink_max_retries = self._validate_non_negative_int(
            shrink_max_retries, "shrink_max_retries"
        )
        self.shrink_timeout_ms = self._validate_max_duration_ms(shrink_timeout_ms)
        self.shrink_retry_timeout_ms = self._validate_max_duration_ms(
            shrink_retry_timeout_ms
        )
        self.output_stream = self._validate_stream(output_stream, "output_stream")
        self.error_stream = self._validate_stream(error_stream, "error_stream")
        self.on_reproduction_stats = on_reproduction_stats
        self._stat_assertions: List[dict] = []
        self._rng = self._create_rng()
        # Cache function signature for example resolution
        # Use original_func for signature if provided (for wrapped functions)
        sig_func = original_func if original_func is not None else property_func
        self._func_sig = inspect.signature(sig_func)
        self._param_names = [
            p.name
            for p in self._func_sig.parameters.values()
            if p.kind in (p.POSITIONAL_OR_KEYWORD, p.POSITIONAL_ONLY, p.KEYWORD_ONLY)
            and p.name != "self"  # Exclude 'self' for methods
        ]

    def set_num_runs(self, num_runs: int) -> "Property":
        """Set random runs; ``0`` runs until a positive duration expires."""
        self.num_runs = self._validate_num_runs(num_runs)
        self._run_until_timeout = self.num_runs == 0
        return self

    def set_run_until_timeout(self) -> "Property":
        """Run generated cases until the configured positive duration expires."""
        self._run_until_timeout = True
        return self

    def set_seed(self, seed: Optional[Union[str, int]]) -> "Property":
        """Set the random seed and return self for chaining."""
        self.seed = seed
        self._rng = self._create_rng()
        return self

    def set_max_duration_ms(self, max_duration_ms: Optional[int]) -> "Property":
        """Set the random test loop time budget and return self for chaining."""
        self.max_duration_ms = self._validate_max_duration_ms(max_duration_ms)
        return self

    def set_on_startup(self, callback: Optional[Callable[[], None]]) -> "Property":
        """Set the callback run before each property evaluation."""
        self.on_startup = callback
        return self

    def set_on_cleanup(self, callback: Optional[Callable[[], None]]) -> "Property":
        """Set the callback run after each successful property evaluation."""
        self.on_cleanup = callback
        return self

    def set_shrink_max_retries(self, shrink_max_retries: int) -> "Property":
        """Set extra retry attempts for each shrink candidate."""
        self.shrink_max_retries = self._validate_non_negative_int(
            shrink_max_retries, "shrink_max_retries"
        )
        return self

    def set_shrink_timeout_ms(self, shrink_timeout_ms: Optional[int]) -> "Property":
        """Set the total shrink phase time budget."""
        self.shrink_timeout_ms = self._validate_max_duration_ms(shrink_timeout_ms)
        return self

    def set_shrink_retry_timeout_ms(
        self, shrink_retry_timeout_ms: Optional[int]
    ) -> "Property":
        """Set the per-candidate shrink retry time budget."""
        self.shrink_retry_timeout_ms = self._validate_max_duration_ms(
            shrink_retry_timeout_ms
        )
        return self

    def set_output_stream(self, output_stream: Optional[WriteStream]) -> "Property":
        """Set the stream used for informational shrink output."""
        self.output_stream = self._validate_stream(output_stream, "output_stream")
        return self

    def set_error_stream(self, error_stream: Optional[WriteStream]) -> "Property":
        """Set the stream used for error output."""
        self.error_stream = self._validate_stream(error_stream, "error_stream")
        return self

    def set_on_reproduction_stats(
        self, callback: Optional[Callable[[ReproductionStats], None]]
    ) -> "Property":
        """Set the callback invoked after shrink candidate retry assessment."""
        self.on_reproduction_stats = callback
        return self

    def assert_stat_ge(self, key: str, bound: float) -> "Property":
        """Assert that the ratio of runs where ``stat(key, value)`` produced
        ``True`` is ≥ *bound*.  Evaluated after ``for_all()`` completes.

        Example::

            from python_proptest.core.context import stat

            Property(lambda n: (stat('pos', n > 0), True)[-1]) \\
                .assert_stat_ge('pos', 0.4) \\
                .run(Gen.int(-100, 100))
        """
        self._stat_assertions.append({"type": "GE", "key": key, "bound": bound})
        return self

    def assert_stat_le(self, key: str, bound: float) -> "Property":
        """Assert that the ratio of runs where ``stat(key, value)`` produced
        ``True`` is ≤ *bound*.  Evaluated after ``for_all()`` completes.
        """
        self._stat_assertions.append({"type": "LE", "key": key, "bound": bound})
        return self

    def assert_stat_in_range(
        self, key: str, min_bound: float, max_bound: float
    ) -> "Property":
        """Assert that the ratio of runs where ``stat(key, value)`` produced
        ``True`` is in [*min_bound*, *max_bound*].
        """
        self._stat_assertions.append(
            {"type": "IN_RANGE", "key": key, "min": min_bound, "max": max_bound}
        )
        return self

    @staticmethod
    def _validate_num_runs(num_runs: int) -> int:
        return Property._validate_non_negative_int(num_runs, "num_runs")

    @staticmethod
    def _validate_non_negative_int(value: int, name: str) -> int:
        if not isinstance(value, int):
            raise TypeError(f"{name} must be an integer")
        if value < 0:
            raise ValueError(f"{name} must be non-negative")
        return value

    @staticmethod
    def _validate_max_duration_ms(max_duration_ms: Optional[int]) -> Optional[int]:
        if max_duration_ms is None:
            return None
        if not isinstance(max_duration_ms, (int, float)):
            raise TypeError("max_duration_ms must be a number or None")
        if not math.isfinite(max_duration_ms):
            raise ValueError("max_duration_ms must be finite")
        if max_duration_ms < 0:
            raise ValueError("max_duration_ms must be non-negative")
        return int(max_duration_ms)

    @staticmethod
    def _validate_stream(
        stream: Optional[WriteStream], name: str
    ) -> Optional[WriteStream]:
        if stream is not None and not callable(getattr(stream, "write", None)):
            raise TypeError(f"{name} must have a write(str) method")
        return stream

    @staticmethod
    def _has_exceeded_timeout(started_at: float, timeout_ms: Optional[int]) -> bool:
        if timeout_ms is None:
            return False
        return (time.monotonic() - started_at) * 1000 >= timeout_ms

    def _write_output(self, message: str) -> None:
        if self.output_stream is not None:
            self.output_stream.write(message)

    def _run_property(self, inputs: Iterable[Any]) -> Any:
        """Run the property with lifecycle hooks around a single evaluation."""
        if self.on_startup is not None:
            self.on_startup()

        result = self.property_func(*inputs)

        if result and self.on_cleanup is not None:
            self.on_cleanup()

        return result

    def _resolve_example(
        self,
        example_data: Union[Tuple[Any, ...], Tuple[Tuple[Any, ...], Dict[str, Any]]],
        expected_count: int,
    ) -> Optional[Tuple[Any, ...]]:
        """Resolve example data (positional and/or named) to positional tuple.

        Args:
            example_data: Either a plain tuple (legacy) or (positional_tuple, named_dict)
            expected_count: Expected number of arguments

        Returns:
            Resolved positional tuple, or None if argument count doesn't match
        """
        # Check if this is the new format: (positional_tuple, named_dict)
        if (
            isinstance(example_data, tuple)
            and len(example_data) == 2
            and isinstance(example_data[0], tuple)
            and isinstance(example_data[1], dict)
        ):
            pos_values, named_values = example_data

            # If no named values, just validate positional count
            if not named_values:
                if len(pos_values) != expected_count:
                    return None
                return pos_values

            # Build final argument list by merging positional and named
            result = [None] * expected_count

            # Fill in positional arguments
            for i, val in enumerate(pos_values):
                if i >= expected_count:
                    return None  # Too many positional args
                result[i] = val

            # Fill in named arguments
            for param_name, value in named_values.items():
                # Find the position of this parameter
                if param_name not in self._param_names:
                    # Unknown parameter name - raise error
                    raise ValueError(
                        f"Unknown parameter '{param_name}' in @example. "
                        f"Available parameters: {self._param_names}"
                    )

                param_index = self._param_names.index(param_name)

                # Check if already filled by positional arg
                if param_index < len(pos_values):
                    raise ValueError(
                        f"Argument '{param_name}' specified both positionally and by name in @example"
                    )

                if param_index >= expected_count:
                    return None  # Parameter index out of range

                result[param_index] = value

            # Check if all positions are filled
            if None in result:
                return None  # Missing some arguments

            return tuple(result)
        else:
            # Legacy format: plain tuple of positional arguments
            if len(example_data) != expected_count:
                return None
            return example_data

    def _create_rng(self) -> Random:
        """Create a random number generator."""
        if self.seed is not None:
            if isinstance(self.seed, str):
                # Use a stable hash (hashlib) — Python's built-in hash() is
                # randomised per-process (PYTHONHASHSEED) and must not be used
                # for reproducible seeds.
                seed_int = int(hashlib.sha256(self.seed.encode()).hexdigest(), 16) % (
                    2**32
                )
            elif isinstance(self.seed, (list, dict, tuple)):
                seed_int = int(
                    hashlib.sha256(str(self.seed).encode()).hexdigest(), 16
                ) % (2**32)
            else:
                seed_int = self.seed
            return random.Random(seed_int)
        return random.Random()

    def for_all(self, *generators: Generator[Any]) -> bool:
        """
        Run property tests with the given generators.

        Args:
            *generators: Variable number of generators for test inputs

        Returns:
            True if all tests pass

        Raises:
            PropertyTestError: If any test fails
        """
        if len(generators) == 0:
            raise ValueError("At least one generator must be provided")

        # Test examples first
        for example_data in self.examples:
            # Resolve example to positional arguments
            example_inputs = self._resolve_example(example_data, len(generators))
            if example_inputs is None:
                continue  # Skip examples with wrong number of arguments

            try:
                result = self._run_property(example_inputs)
                if not result:
                    # Example failed, create error
                    raise PropertyTestError(
                        f"Property failed on example: {example_inputs}",
                        failing_inputs=list(example_inputs),
                        minimal_inputs=list(example_inputs),
                    )
            except Exception as e:
                if "Assumption failed" in str(e):
                    continue  # Skip examples that fail assumptions
                raise PropertyTestError(
                    f"Property failed on example: {example_inputs}",
                    failing_inputs=list(example_inputs),
                    minimal_inputs=list(example_inputs),
                ) from e

        # Set up a fresh per-for_all() context for tag/stat collection
        ctx = PropertyContext()
        _set_context(ctx)
        completed_runs = 0

        try:
            # Then run random tests
            if self._run_until_timeout and (
                self.max_duration_ms is None or self.max_duration_ms <= 0
            ):
                raise ValueError(
                    "set_num_runs(0) / set_run_until_timeout requires a positive "
                    "max_duration_ms"
                )
            start_time = time.monotonic()
            run = 0
            while self._run_until_timeout or run < self.num_runs:
                if self.max_duration_ms is not None:
                    elapsed_ms = (time.monotonic() - start_time) * 1000
                    if elapsed_ms >= self.max_duration_ms:
                        break

                saved_rng_state = self._rng.getstate()  # type: ignore[attr-defined]
                try:
                    # Generate test inputs
                    inputs = []
                    for generator in generators:
                        shrinkable = generator.generate(self._rng)
                        input_val = shrinkable.value
                        inputs.append(input_val)

                    # Run the property
                    result = self._run_property(inputs)

                    if not result:
                        # Suspend context during shrinking so shrink runs don't
                        # distort tag counts
                        _set_context(None)
                        # Property failed, try to shrink
                        minimal_inputs = self._shrink_failing_inputs(
                            inputs, list(generators), saved_rng_state
                        )
                        raise PropertyTestError(
                            f"Property failed on run {run + 1}",
                            failing_inputs=inputs,
                            minimal_inputs=minimal_inputs,
                        )

                    completed_runs += 1

                except PropertyTestError:
                    raise
                except Exception as e:
                    # Suspend context during shrinking
                    _set_context(None)
                    # Other exceptions are treated as property failures
                    minimal_inputs = self._shrink_failing_inputs(
                        inputs, list(generators), saved_rng_state
                    )
                    raise PropertyTestError(
                        f"Property failed with exception on run {run + 1}: {e}",
                        failing_inputs=inputs,
                        minimal_inputs=minimal_inputs,
                    ) from e
                finally:
                    run += 1
        finally:
            _set_context(None)

        # Check stat assertions and print summary (only reached on success)
        if self._stat_assertions:
            failures = ctx.check_stat_assertions(self._stat_assertions, completed_runs)
            if ctx.has_tags() and self.output_stream is not None:
                ctx.print_summary(self.output_stream)
            if failures:
                raise PropertyTestError(
                    "Stat assertion(s) failed:\n"
                    + "\n".join(f"  {f}" for f in failures)
                )
        elif ctx.has_tags() and self.output_stream is not None:
            ctx.print_summary(self.output_stream)

        return True

    def _shrink_failing_inputs(
        self,
        inputs: List[Any],
        generators: List[Generator[Any]],
        rng_state: Optional[Any] = None,
    ) -> List[Any]:
        """Attempt to shrink failing inputs to find minimal counterexamples."""
        if len(inputs) != len(generators):
            return inputs

        shrink_started_at = time.monotonic()

        # Create a predicate that tests if the property passes with given inputs
        def property_predicate(test_inputs: List[Any]) -> bool:
            candidate_started_at = time.monotonic()
            attempts = 0
            num_reproduced = 0
            max_attempts = self.shrink_max_retries + 1

            while attempts < max_attempts:
                if attempts > 0 and self._has_exceeded_timeout(
                    candidate_started_at, self.shrink_retry_timeout_ms
                ):
                    break

                attempts += 1
                try:
                    if not bool(self._run_property(test_inputs)):
                        num_reproduced += 1
                except Exception:
                    num_reproduced += 1

            elapsed_sec = time.monotonic() - candidate_started_at
            if self.on_reproduction_stats is not None:
                self.on_reproduction_stats(
                    {
                        "num_reproduced": num_reproduced,
                        "total_runs": attempts,
                        "elapsed_sec": elapsed_sec,
                        "args_as_string": repr(test_inputs),
                    }
                )

            return num_reproduced == 0

        # Regenerate the shrinkables for this run using the saved RNG state
        regenerated_shrinkables: List[Shrinkable[Any]] = []
        if rng_state is not None:
            original_state = self._rng.getstate()  # type: ignore[attr-defined]
            self._rng.setstate(rng_state)  # type: ignore[attr-defined]
        else:
            original_state = None
        try:
            for i, generator in enumerate(generators):
                regenerated = generator.generate(self._rng)
                regenerated_shrinkables.append(regenerated)
                if regenerated.value != inputs[i]:
                    raise RuntimeError(
                        f"Regenerated value {regenerated.value} != "
                        f"expected {inputs[i]}. "
                        "RNG state cloning may be incorrect."
                    )
        finally:
            if original_state is not None:
                self._rng.setstate(original_state)  # type: ignore[attr-defined]

        # Shrink each input individually using the shrinkable candidates
        shrunk_inputs: List[Any] = []
        for i, (input_val, shrinkable) in enumerate(
            zip(inputs, regenerated_shrinkables)
        ):
            # Ensure the regenerated shrinkable matches the failing input
            if shrinkable.value != input_val:
                raise RuntimeError(
                    "Regenerated shrinkable does not match failing input. "
                    "RNG state cloning may be incorrect."
                )

            # Try to find a smaller failing value using the shrinkable's candidates
            current_val = input_val
            improved = True

            while improved:
                if self._has_exceeded_timeout(
                    shrink_started_at, self.shrink_timeout_ms
                ):
                    break

                improved = False
                # Get shrinks as a stream (lazy evaluation, like cppproptest)
                shrinks_stream = shrinkable.shrinks()

                # Iterate through shrinks using the stream iterator
                current_stream = shrinks_stream
                while not current_stream.is_empty():
                    candidate_shrinkable = current_stream.head()
                    if candidate_shrinkable is None:
                        break

                    candidate_val = candidate_shrinkable.value

                    # Test if this candidate also fails
                    test_inputs = shrunk_inputs[:i] + [candidate_val] + inputs[i + 1 :]
                    if not property_predicate(test_inputs):
                        # This candidate also fails, use it as the new current value
                        current_val = candidate_val
                        shrinkable = candidate_shrinkable
                        improved = True
                        self._write_output(
                            f"  shrinking found simpler failing arg {i}: {test_inputs}\n"
                        )
                        break

                    # Move to next candidate in stream
                    current_stream = current_stream.tail()

            shrunk_inputs.append(current_val)

        return shrunk_inputs


# Type overloads for run_for_all


def _property_option_kwargs(
    *,
    max_duration_ms: Optional[int],
    on_startup: Optional[Callable[[], None]],
    on_cleanup: Optional[Callable[[], None]],
    shrink_max_retries: int,
    shrink_timeout_ms: Optional[int],
    shrink_retry_timeout_ms: Optional[int],
    output_stream: Optional[WriteStream],
    error_stream: Optional[WriteStream],
    on_reproduction_stats: Optional[Callable[[ReproductionStats], None]],
) -> Dict[str, Any]:
    return {
        "max_duration_ms": max_duration_ms,
        "on_startup": on_startup,
        "on_cleanup": on_cleanup,
        "shrink_max_retries": shrink_max_retries,
        "shrink_timeout_ms": shrink_timeout_ms,
        "shrink_retry_timeout_ms": shrink_retry_timeout_ms,
        "output_stream": output_stream,
        "error_stream": error_stream,
        "on_reproduction_stats": on_reproduction_stats,
    }


def _settings_option_kwargs(
    settings: Dict[str, Any],
    defaults: Dict[str, Any],
) -> Dict[str, Any]:
    return {key: settings.get(key, value) for key, value in defaults.items()}


def _config_option_kwargs(
    config: Dict[str, Any],
    defaults: Dict[str, Any],
) -> Dict[str, Any]:
    return {key: config.get(key, value) for key, value in defaults.items()}


@overload
def run_for_all(
    property_func_or_generator: Callable[..., bool],
    *generators: Generator[Any],
    num_runs: int = 100,
    seed: Optional[Union[str, int]] = None,
    max_duration_ms: Optional[int] = None,
    on_startup: Optional[Callable[[], None]] = None,
    on_cleanup: Optional[Callable[[], None]] = None,
    shrink_max_retries: int = 0,
    shrink_timeout_ms: Optional[int] = None,
    shrink_retry_timeout_ms: Optional[int] = None,
    output_stream: Optional[WriteStream] = None,
    error_stream: Optional[WriteStream] = None,
    on_reproduction_stats: Optional[Callable[[ReproductionStats], None]] = None,
) -> bool: ...


@overload
def run_for_all(
    property_func_or_generator: Generator[Any],
    *generators: Generator[Any],
    num_runs: int = 100,
    seed: Optional[Union[str, int]] = None,
    max_duration_ms: Optional[int] = None,
    on_startup: Optional[Callable[[], None]] = None,
    on_cleanup: Optional[Callable[[], None]] = None,
    shrink_max_retries: int = 0,
    shrink_timeout_ms: Optional[int] = None,
    shrink_retry_timeout_ms: Optional[int] = None,
    output_stream: Optional[WriteStream] = None,
    error_stream: Optional[WriteStream] = None,
    on_reproduction_stats: Optional[Callable[[ReproductionStats], None]] = None,
) -> Callable[..., Any]: ...


def run_for_all(
    property_func_or_generator: Union[Callable[..., bool], Generator[Any]],
    *generators: Generator[Any],
    num_runs: int = 100,
    seed: Optional[Union[str, int]] = None,
    max_duration_ms: Optional[int] = None,
    on_startup: Optional[Callable[[], None]] = None,
    on_cleanup: Optional[Callable[[], None]] = None,
    shrink_max_retries: int = 0,
    shrink_timeout_ms: Optional[int] = None,
    shrink_retry_timeout_ms: Optional[int] = None,
    output_stream: Optional[WriteStream] = None,
    error_stream: Optional[WriteStream] = None,
    on_reproduction_stats: Optional[Callable[[ReproductionStats], None]] = None,
) -> Union[bool, Callable[..., Any]]:
    """
    Run property-based tests with the given function and generators.

    This function can be used in two ways:

    1. As a function call (returns bool):
        def check(x, y):
            return x + y == y + x
        run_for_all(check, Gen.int(), Gen.int(), num_runs=100)

    2. As a decorator (returns wrapper function):
        @run_for_all(
            Gen.chain(Gen.int(1, 10), lambda x: Gen.int(x, x + 10)),
            num_runs=20
        )
        def test_chain(self, pair):
            base, dependent = pair
            self.assertGreaterEqual(dependent, base)

    This function executes property-based tests by running the given function
    with randomly generated inputs from the provided generators.

    Args:
        property_func_or_generator: Either a function to test OR first
            generator (when used as decorator)
        *generators: Variable number of generators for test inputs
        num_runs: Number of test runs to perform
        seed: Optional seed for reproducible tests
        max_duration_ms: Optional time budget for random runs
        on_startup: Optional callback before each property evaluation
        on_cleanup: Optional callback after each successful property evaluation
        shrink_max_retries: Extra retries for shrink candidates
        shrink_timeout_ms: Optional total shrink phase budget
        shrink_retry_timeout_ms: Optional per-candidate retry budget
        output_stream: Optional stream for informational shrink output
        error_stream: Optional stream for error output
        on_reproduction_stats: Optional shrink retry stats callback

    Returns:
        True if all tests pass (function mode) or decorated function (decorator mode)

    Raises:
        PropertyTestError: If any test fails

    Examples:
        Function mode:
        >>> def test_addition_commutative(a, b):
        ...     return a + b == b + a
        >>>
        >>> run_for_all(
        ...     test_addition_commutative,
        ...     Gen.int(min_value=0, max_value=100),
        ...     Gen.int(min_value=0, max_value=100),
        ...     num_runs=100
        ... )
        True

        Decorator mode:
        >>> class TestProperties(unittest.TestCase):
        ...     @run_for_all(Gen.int(0, 10), num_runs=50)
        ...     def test_property(self, x):
        ...         self.assertGreaterEqual(x, 0)
    """
    property_options = _property_option_kwargs(
        max_duration_ms=max_duration_ms,
        on_startup=on_startup,
        on_cleanup=on_cleanup,
        shrink_max_retries=shrink_max_retries,
        shrink_timeout_ms=shrink_timeout_ms,
        shrink_retry_timeout_ms=shrink_retry_timeout_ms,
        output_stream=output_stream,
        error_stream=error_stream,
        on_reproduction_stats=on_reproduction_stats,
    )

    # Check if being used as decorator: first arg is a Generator
    if isinstance(property_func_or_generator, Generator):
        # Decorator mode: property_func_or_generator is actually the first generator
        all_generators = (property_func_or_generator,) + generators

        def decorator(func: Callable) -> Callable:
            import inspect

            # Preserve any existing _proptest_examples / _proptest_settings /
            # _proptest_matrices / _proptest_run_for_all_configs
            existing_examples = getattr(func, "_proptest_examples", [])
            existing_settings = getattr(func, "_proptest_settings", {})
            existing_matrices = getattr(func, "_proptest_matrices", [])
            existing_run_for_all_configs = getattr(
                func, "_proptest_run_for_all_configs", []
            )

            # Check if this is a nested function inside a test method
            # by looking at the call stack
            frame = inspect.currentframe()
            if frame and frame.f_back and frame.f_back.f_back:
                caller_locals = frame.f_back.f_locals
                # Check if 'self' exists in caller's scope (test method context)
                if "self" in caller_locals:
                    # This is a nested function in a test method - execute immediately
                    self_obj = caller_locals["self"]

                    # Determine if it's unittest or pytest
                    is_unittest_method = False
                    try:
                        import unittest

                        is_unittest_method = isinstance(self_obj, unittest.TestCase)
                    except ImportError:
                        is_unittest_method = False

                    try:
                        # Check if function signature has 'self' as first parameter
                        import inspect

                        sig = inspect.signature(func)
                        params = list(sig.parameters.values())
                        has_self = params and params[0].name == "self"

                        if has_self:
                            # Function expects self as first parameter
                            def test_property(*generated_values):
                                try:
                                    func(self_obj, *generated_values)
                                    return True
                                except AssertionError:
                                    return False
                                except Exception as e:
                                    if "Assumption failed" in str(e):
                                        return True
                                    raise

                        else:
                            # Function doesn't have self parameter
                            def test_property(*generated_values):
                                try:
                                    func(*generated_values)
                                    return True
                                except AssertionError:
                                    return False
                                except Exception as e:
                                    if "Assumption failed" in str(e):
                                        return True
                                    raise

                        # Run all previous @run_for_all configurations
                        for config in existing_run_for_all_configs:
                            config_generators = config["generators"]
                            config_num_runs = config.get("num_runs", num_runs)
                            config_seed = config.get("seed", seed)
                            config_options = _config_option_kwargs(
                                config, property_options
                            )
                            property_test = Property(
                                test_property,
                                config_num_runs,
                                config_seed,
                                **config_options,
                            )
                            property_test.for_all(*config_generators)

                        # Run current configuration
                        property_test = Property(
                            test_property,
                            num_runs,
                            seed,
                            **property_options,
                        )
                        property_test.for_all(*all_generators)
                        # Return the original function for potential inspection
                        return func

                    except PropertyTestError as e:
                        if is_unittest_method:
                            try:
                                import unittest

                                raise self_obj.failureException(str(e)) from e
                            except (ImportError, AttributeError):
                                raise AssertionError(str(e)) from e
                        else:
                            raise AssertionError(str(e)) from e

            # Not a nested function in test method - return wrapper for test framework
            # Get function signature
            # If function is already wrapped by @run_for_all, use the original signature
            if hasattr(func, "_proptest_original_sig"):
                sig = func._proptest_original_sig  # type: ignore
            else:
                sig = inspect.signature(func)
            params = [
                p for p in sig.parameters.values() if p.kind == p.POSITIONAL_OR_KEYWORD
            ]

            # Check if this is a test class method (has 'self' as first parameter)
            is_test_method = params and params[0].name == "self"

            # Determine if it's unittest or pytest
            is_unittest_method = False

            if is_test_method:
                # Get the class that contains this method
                if hasattr(func, "__qualname__") and "." in func.__qualname__:
                    class_name = func.__qualname__.split(".")[0]
                    module = inspect.getmodule(func)
                    if module and hasattr(module, class_name):
                        test_class = getattr(module, class_name)
                        try:
                            import unittest

                            is_unittest_method = issubclass(
                                test_class, unittest.TestCase
                            )
                        except (ImportError, TypeError):
                            is_unittest_method = False

            # Validate generator count
            param_count = len(params) - (1 if is_test_method else 0)
            if param_count != len(all_generators):
                raise ValueError(
                    f"Function {func.__name__} expects {param_count} "
                    f"argument(s), but {len(all_generators)} generator(s) "
                    f"were provided"
                )

            # If func is already wrapped, update its existing configs list
            # Otherwise, create a new list
            if hasattr(func, "_proptest_run_for_all_configs"):
                # Update the existing list (shared via closure in the existing wrapper)
                shared_configs = func._proptest_run_for_all_configs  # type: ignore
                shared_configs.append(
                    {
                        "generators": all_generators,
                        "num_runs": num_runs,
                        "seed": seed,
                        **property_options,
                    }
                )
            else:
                # Create a new list
                shared_configs = list(existing_run_for_all_configs)
                shared_configs.append(
                    {
                        "generators": all_generators,
                        "num_runs": num_runs,
                        "seed": seed,
                        **property_options,
                    }
                )

            def wrapper(*args, **kwargs):
                # For test methods, args[0] is 'self'
                if is_test_method and len(args) == 1:
                    self_obj = args[0]

                    try:
                        # Unlike @for_all, pass values directly
                        def test_property(*generated_values):
                            try:
                                # Pass each value directly (no unpacking)
                                func(self_obj, *generated_values)
                                return True
                            except AssertionError:
                                return False
                            except Exception as e:
                                if "Assumption failed" in str(e):
                                    return True
                                raise

                        # Apply settings overrides if provided
                        override_num_runs = existing_settings.get("num_runs", num_runs)
                        override_seed = existing_settings.get("seed", seed)
                        settings_options = _settings_option_kwargs(
                            existing_settings, property_options
                        )

                        # Execute matrix cases first (do not count toward num_runs)
                        # Run each matrix spec independently
                        from .decorators import _run_matrix_cases

                        for matrix_spec in existing_matrices:
                            _run_matrix_cases(func, self_obj, matrix_spec)

                        # Run all @run_for_all configurations (append behavior)
                        # Use shared_configs from closure (will be updated when attribute is set)
                        # Examples are shared across all configs
                        for config in shared_configs:
                            config_generators = config["generators"]
                            config_num_runs = config.get("num_runs", override_num_runs)
                            config_seed = config.get("seed", override_seed)
                            config_options = _config_option_kwargs(
                                config, settings_options
                            )
                            property_test = Property(
                                test_property,
                                config_num_runs,
                                config_seed,
                                **config_options,
                            )
                            property_test.for_all(*config_generators)
                        return None

                    except PropertyTestError as e:
                        if is_unittest_method:
                            raise self_obj.failureException(str(e)) from e
                        else:
                            raise AssertionError(str(e)) from e

                elif not is_test_method:
                    # Standalone function
                    try:
                        # Unlike @for_all, pass values directly
                        def test_property(*generated_values):
                            try:
                                # Pass each value directly (no unpacking)
                                func(*generated_values)
                                return True
                            except AssertionError:
                                return False
                            except Exception as e:
                                if "Assumption failed" in str(e):
                                    return True
                                raise

                        # Apply settings overrides if provided
                        override_num_runs = existing_settings.get("num_runs", num_runs)
                        override_seed = existing_settings.get("seed", seed)
                        settings_options = _settings_option_kwargs(
                            existing_settings, property_options
                        )

                        # Execute matrix cases first (do not count toward num_runs)
                        # Run each matrix spec independently
                        from .decorators import _run_matrix_cases

                        for matrix_spec in existing_matrices:
                            _run_matrix_cases(func, None, matrix_spec)

                        # Run all @run_for_all configurations (append behavior)
                        # Use shared_configs from closure (will be updated when attribute is set)
                        # Examples are shared across all configs
                        for config in shared_configs:
                            config_generators = config["generators"]
                            config_num_runs = config.get("num_runs", override_num_runs)
                            config_seed = config.get("seed", override_seed)
                            config_options = _config_option_kwargs(
                                config, settings_options
                            )
                            property_test = Property(
                                test_property,
                                config_num_runs,
                                config_seed,
                                **config_options,
                            )
                            property_test.for_all(*config_generators)
                        return None

                    except PropertyTestError as e:
                        raise AssertionError(str(e)) from e
                else:
                    # Called with extra arguments
                    return func(*args, **kwargs)

            # Set function metadata
            wrapper.__name__ = func.__name__
            wrapper.__qualname__ = func.__qualname__
            wrapper.__doc__ = func.__doc__
            wrapper.__module__ = func.__module__
            wrapper.__annotations__ = func.__annotations__

            # Store original signature for validation when stacking decorators
            # If func is already wrapped, preserve its original signature
            if hasattr(func, "_proptest_original_sig"):
                wrapper._proptest_original_sig = func._proptest_original_sig  # type: ignore
            else:
                # Store the original function's signature (before wrapping)
                wrapper._proptest_original_sig = sig  # type: ignore

            # Preserve examples, settings, and matrices from other decorators
            wrapper._proptest_examples = existing_examples  # type: ignore
            wrapper._proptest_settings = existing_settings  # type: ignore
            wrapper._proptest_matrices = existing_matrices  # type: ignore

            # Append this @run_for_all configuration to the list (append behavior)
            # Store the configuration for this decorator
            # Update shared_configs to match what we set on the wrapper
            wrapper._proptest_run_for_all_configs = shared_configs  # type: ignore

            return wrapper

        return decorator

    else:
        # Function mode: property_func_or_generator is the function to test
        property_test = Property(
            property_func_or_generator,
            num_runs,
            seed,
            **property_options,
        )
        return property_test.for_all(*generators)


def run_matrix(
    test_func: Callable[..., Any],
    matrix_spec: Dict[str, Iterable[Any]],
    *,
    self_obj: Optional[Any] = None,
) -> None:
    """
    Execute an exhaustive matrix (Cartesian product) of inputs for a test function.

    Matrix cases are executed once each, without shrinking and without counting
    toward property num_runs.
    """
    # Resolve parameter order
    import inspect
    import itertools

    sig = inspect.signature(test_func)
    params: List[str] = [
        p.name for p in sig.parameters.values() if p.kind == p.POSITIONAL_OR_KEYWORD
    ]
    is_method = bool(params and params[0] == "self")
    call_params = params[1:] if is_method else params

    # Only run matrix cases if all call parameters are covered by matrix spec
    if not all(name in matrix_spec for name in call_params):
        return

    # Only include parameters that are actually needed by the function
    needed_keys = [k for k in matrix_spec.keys() if k in call_params]
    if not needed_keys:
        return

    values_product = itertools.product(*[list(matrix_spec[k]) for k in needed_keys])

    for combo in values_product:
        arg_map: Dict[str, Any] = dict(zip(needed_keys, combo))
        args_in_order: List[Any] = [arg_map[name] for name in call_params]
        if is_method or self_obj is not None:
            target = self_obj
            if target is None:
                raise ValueError("self_obj must be provided for bound methods")
            test_func(target, *args_in_order)
        else:
            test_func(*args_in_order)


# Convenience function for pytest integration
def property_test(
    *generators: Generator[Any],
    num_runs: int = 100,
    seed: Optional[Union[str, int]] = None,
    max_duration_ms: Optional[int] = None,
    on_startup: Optional[Callable[[], None]] = None,
    on_cleanup: Optional[Callable[[], None]] = None,
    shrink_max_retries: int = 0,
    shrink_timeout_ms: Optional[int] = None,
    shrink_retry_timeout_ms: Optional[int] = None,
    output_stream: Optional[WriteStream] = None,
    error_stream: Optional[WriteStream] = None,
    on_reproduction_stats: Optional[Callable[[ReproductionStats], None]] = None,
):
    """
    Decorator for property-based tests that integrates with pytest.

    Args:
        *generators: Variable number of generators for test inputs
        num_runs: Number of test runs to perform
        seed: Optional seed for reproducible tests

    Examples:
        >>> @property_test(
        ...     Gen.int(min_value=0, max_value=100),
        ...     Gen.int(min_value=0, max_value=100),
        ...     num_runs=100
        ... )
        ... def test_addition_commutative(a, b):
        ...     assert a + b == b + a
    """

    def decorator(func: Callable[..., bool]) -> Callable[[], bool]:
        def wrapper() -> bool:
            return run_for_all(
                func,
                *generators,
                num_runs=num_runs,
                seed=seed,
                max_duration_ms=max_duration_ms,
                on_startup=on_startup,
                on_cleanup=on_cleanup,
                shrink_max_retries=shrink_max_retries,
                shrink_timeout_ms=shrink_timeout_ms,
                shrink_retry_timeout_ms=shrink_retry_timeout_ms,
                output_stream=output_stream,
                error_stream=error_stream,
                on_reproduction_stats=on_reproduction_stats,
            )

        return wrapper

    return decorator
