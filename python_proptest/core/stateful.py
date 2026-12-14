"""
Stateful testing functionality.

This module provides classes and functions for testing stateful systems
using property-based testing.
"""

import inspect
import random
import time
from copy import deepcopy
from typing import Any, Callable, Generic, List, Optional, Tuple, TypeVar, Union, cast

from .concurrency import (
    ConcurrentTestDump,
    require_free_threaded,
    run_rear_threads,
)
from .generator import Gen, Generator
from .property import PropertyTestError, ReproductionStats, WriteStream
from .shrinker import Shrinkable
from .shrinker.list import shrinkable_array

S = TypeVar("S")  # State type
A = TypeVar("A")  # Action type

# Number of times each shrink candidate is run in concurrent mode (a candidate
# counts as failing if any run fails), since thread interleavings vary per run.
CONCURRENT_SHRINK_ASSESSMENT_RUNS = 10


class SimpleAction(Generic[S]):
    """A simple action that operates on state without a model."""

    def __init__(self, action_func: Callable[[S], None], name: Optional[str] = None):
        self.action_func = action_func
        self.name = name

    def run(self, state: S) -> None:
        """Run the action on the given state."""
        self.action_func(state)

    def __repr__(self) -> str:
        if self.name is not None:
            return self.name
        return f"SimpleAction({self.action_func!r})"


class Action(Generic[S, A]):
    """An action that operates on both state and model."""

    def __init__(self, action_func: Callable[[S, A], None], name: Optional[str] = None):
        self.action_func = action_func
        self.name = name

    def run(self, state: S, model: A) -> None:
        """Run the action on the given state and model."""
        self.action_func(state, model)

    def __repr__(self) -> str:
        if self.name is not None:
            return self.name
        return f"Action({self.action_func!r})"


class StatefulProperty(Generic[S, A]):
    """A property for testing stateful systems.

    Supports two action-generation modes:

    * **State-independent** (``action_gen``): a plain ``Generator[Action]`` that does
      not see the current state.  Simple but cannot model "actions only valid in
      certain states".  No PrefixParams shrinking.

    * **State-dependent** (``action_gen_factory``): a callable ``(state, model) →
      Generator[Action]`` that can produce different generators based on the current
      (obj, model) pair.  Actions are generated one-at-a-time interleaved with
      execution so each action sees the real state.  Enables PrefixParams shrinking:
      after sequence pruning, stale shrink trees are refreshed by replaying the
      prefix and regenerating from the stored Random bookmark.

    Exactly one of ``action_gen`` or ``action_gen_factory`` must be supplied.
    """

    def __init__(
        self,
        initial_state_gen: Generator[S],
        action_gen: Optional[Generator[Union[SimpleAction[S], Action[S, A]]]] = None,
        max_actions: int = 100,
        num_runs: int = 100,
        seed: Optional[Union[str, int]] = None,
        initial_model_gen: Optional[Generator[A]] = None,
        shrink_max_retries: int = 0,
        shrink_timeout_ms: Optional[int] = None,
        shrink_retry_timeout_ms: Optional[int] = None,
        output_stream: Optional[WriteStream] = None,
        error_stream: Optional[WriteStream] = None,
        on_reproduction_stats: Optional[Callable[[ReproductionStats], None]] = None,
        action_gen_factory: Optional[
            Callable[
                [S, Optional[A]],
                Generator[Union[SimpleAction[S], Action[S, A]]],
            ]
        ] = None,
        max_concurrency: int = 0,
        post_check: Optional[Callable[..., None]] = None,
        concurrency_timeout_ms: Optional[int] = None,
        on_action_start: Optional[Callable[[Any, Any], None]] = None,
        on_action_end: Optional[Callable[[Any, Any], None]] = None,
        max_duration_ms: Optional[int] = None,
    ):
        if action_gen is None and action_gen_factory is None:
            raise ValueError("Supply either action_gen or action_gen_factory")
        if action_gen is not None and action_gen_factory is not None:
            raise ValueError("Supply action_gen OR action_gen_factory, not both")

        self.initial_state_gen = initial_state_gen
        self.action_gen = action_gen
        self.action_gen_factory = action_gen_factory
        self.initial_model_gen = initial_model_gen
        self.max_actions = max_actions
        self.num_runs = self._validate_non_negative_int(num_runs, "num_runs")
        self._run_until_timeout = self.num_runs == 0
        self.max_duration_ms = self._validate_timeout_ms(max_duration_ms)
        self.seed = seed
        self.shrink_max_retries = self._validate_non_negative_int(
            shrink_max_retries, "shrink_max_retries"
        )
        self.shrink_timeout_ms = self._validate_timeout_ms(shrink_timeout_ms)
        self.shrink_retry_timeout_ms = self._validate_timeout_ms(
            shrink_retry_timeout_ms
        )
        self.output_stream = self._validate_stream(output_stream, "output_stream")
        self.error_stream = self._validate_stream(error_stream, "error_stream")
        self.on_reproduction_stats = on_reproduction_stats
        self.last_reproduction_stats: Optional[ReproductionStats] = None
        self._rng = self._create_rng()
        self._startup_callbacks: List[Callable[[], None]] = []
        self._cleanup_callbacks: List[Callable[[], None]] = []
        self.max_concurrency = self._validate_non_negative_int(
            max_concurrency, "max_concurrency"
        )
        if self.max_concurrency > 1:
            require_free_threaded()
        self.post_check = self._validate_post_check(post_check)
        self.concurrency_timeout_ms = self._validate_timeout_ms(concurrency_timeout_ms)
        self.on_action_start = self._validate_hook(on_action_start, "on_action_start")
        self.on_action_end = self._validate_hook(on_action_end, "on_action_end")

    @staticmethod
    def _validate_hook(
        hook: Optional[Callable[[Any, Any], None]], name: str
    ) -> Optional[Callable[[Any, Any], None]]:
        if hook is not None and not callable(hook):
            raise TypeError(f"{name} must be callable or None")
        return hook

    @staticmethod
    def _validate_post_check(
        post_check: Optional[Callable[..., None]],
    ) -> Optional[Callable[..., None]]:
        if post_check is not None and not callable(post_check):
            raise TypeError("post_check must be callable or None")
        return post_check

    @staticmethod
    def _validate_non_negative_int(value: int, name: str) -> int:
        if not isinstance(value, int):
            raise TypeError(f"{name} must be an integer")
        if value < 0:
            raise ValueError(f"{name} must be non-negative")
        return value

    @staticmethod
    def _validate_timeout_ms(timeout_ms: Optional[int]) -> Optional[int]:
        if timeout_ms is None:
            return None
        if not isinstance(timeout_ms, (int, float)):
            raise TypeError("timeout_ms must be a number or None")
        if timeout_ms != timeout_ms or timeout_ms in (float("inf"), float("-inf")):
            raise ValueError("timeout_ms must be finite")
        if timeout_ms < 0:
            raise ValueError("timeout_ms must be non-negative")
        return int(timeout_ms)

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

    def _write_error(self, message: str) -> None:
        if self.error_stream is not None:
            self.error_stream.write(message)

    def _create_rng(self) -> random.Random:
        """Create a random number generator."""
        if self.seed is not None:
            if isinstance(self.seed, str):
                seed_int = hash(self.seed) % (2**32)
            elif isinstance(self.seed, (list, dict, tuple)):
                seed_int = hash(str(self.seed)) % (2**32)
            else:
                seed_int = self.seed
            return random.Random(seed_int)
        return random.Random()

    def setOnStartup(self, callback: Callable[[], None]) -> "StatefulProperty[S, A]":
        """Set a startup callback."""
        self._startup_callbacks.append(callback)
        return self

    def setOnCleanup(self, callback: Callable[[], None]) -> "StatefulProperty[S, A]":
        """Set a cleanup callback."""
        self._cleanup_callbacks.append(callback)
        return self

    def set_num_runs(self, num_runs: int) -> "StatefulProperty[S, A]":
        """Set action-sequence runs; ``0`` runs until a positive duration expires."""
        self.num_runs = self._validate_non_negative_int(num_runs, "num_runs")
        self._run_until_timeout = self.num_runs == 0
        return self

    def set_run_until_timeout(self) -> "StatefulProperty[S, A]":
        """Run action sequences until the configured positive duration expires."""
        self._run_until_timeout = True
        return self

    def set_max_duration_ms(
        self, max_duration_ms: Optional[int]
    ) -> "StatefulProperty[S, A]":
        """Set the wall-clock budget for starting generated action sequences."""
        self.max_duration_ms = self._validate_timeout_ms(max_duration_ms)
        return self

    def _validate_run_until_timeout(self) -> None:
        if self._run_until_timeout and (
            self.max_duration_ms is None or self.max_duration_ms <= 0
        ):
            raise ValueError(
                "set_num_runs(0) / set_run_until_timeout requires a positive "
                "max_duration_ms"
            )

    def set_max_concurrency(self, max_concurrency: int) -> "StatefulProperty[S, A]":
        """Set the number of rear worker threads (0 or 1 means sequential).

        Values greater than 1 require free-threaded Python with the GIL
        disabled; otherwise ``ConcurrencyNotSupportedError`` is raised.
        """
        value = self._validate_non_negative_int(max_concurrency, "max_concurrency")
        if value > 1:
            require_free_threaded()
        self.max_concurrency = value
        return self

    def set_post_check(
        self, post_check: Optional[Callable[..., None]]
    ) -> "StatefulProperty[S, A]":
        """Set a check run after all actions (and rear threads) have finished.

        The callable receives ``(state)`` or ``(state, model)``, depending on
        how many positional parameters it declares.  Raise to fail the run.
        """
        self.post_check = self._validate_post_check(post_check)
        return self

    def set_concurrency_timeout_ms(
        self, concurrency_timeout_ms: Optional[int]
    ) -> "StatefulProperty[S, A]":
        """Fail a concurrent run if its worker threads outlive this many ms.

        ``None`` (the default) waits forever.  On timeout a
        ``ConcurrencyTimeoutError`` listing the stuck workers' stacks is raised
        and counts as a failure (so a deadlock is reported and shrunk).
        """
        self.concurrency_timeout_ms = self._validate_timeout_ms(concurrency_timeout_ms)
        return self

    def set_on_action_start(
        self, hook: Optional[Callable[[Any, Any], None]]
    ) -> "StatefulProperty[S, A]":
        """Call ``hook(state, model)`` before every action in concurrent mode.

        Hooks run on the thread executing the action, so they must be
        thread-safe when ``max_concurrency > 1``.
        """
        self.on_action_start = self._validate_hook(hook, "on_action_start")
        return self

    def set_on_action_end(
        self, hook: Optional[Callable[[Any, Any], None]]
    ) -> "StatefulProperty[S, A]":
        """Call ``hook(state, model)`` after every action in concurrent mode."""
        self.on_action_end = self._validate_hook(hook, "on_action_end")
        return self

    def set_shrink_max_retries(
        self, shrink_max_retries: int
    ) -> "StatefulProperty[S, A]":
        """Set extra retry attempts for each stateful shrink candidate."""
        self.shrink_max_retries = self._validate_non_negative_int(
            shrink_max_retries, "shrink_max_retries"
        )
        return self

    def set_shrink_timeout_ms(
        self, shrink_timeout_ms: Optional[int]
    ) -> "StatefulProperty[S, A]":
        """Set the total stateful shrink phase time budget."""
        self.shrink_timeout_ms = self._validate_timeout_ms(shrink_timeout_ms)
        return self

    def set_shrink_retry_timeout_ms(
        self, shrink_retry_timeout_ms: Optional[int]
    ) -> "StatefulProperty[S, A]":
        """Set the per-candidate stateful shrink retry time budget."""
        self.shrink_retry_timeout_ms = self._validate_timeout_ms(
            shrink_retry_timeout_ms
        )
        return self

    def set_output_stream(
        self, output_stream: Optional[WriteStream]
    ) -> "StatefulProperty[S, A]":
        """Set the stream used for informational stateful shrink output."""
        self.output_stream = self._validate_stream(output_stream, "output_stream")
        return self

    def set_error_stream(
        self, error_stream: Optional[WriteStream]
    ) -> "StatefulProperty[S, A]":
        """Set the stream used for stateful runner error output."""
        self.error_stream = self._validate_stream(error_stream, "error_stream")
        return self

    def set_on_reproduction_stats(
        self, callback: Optional[Callable[[ReproductionStats], None]]
    ) -> "StatefulProperty[S, A]":
        """Set the callback invoked after stateful shrink retry assessment."""
        self.on_reproduction_stats = callback
        return self

    def get_last_reproduction_stats(self) -> Optional[ReproductionStats]:
        """Return the most recent stateful shrink reproduction stats."""
        return self.last_reproduction_stats

    def go(self) -> None:
        """Run the stateful property test."""
        self._validate_run_until_timeout()
        if (
            self.max_concurrency > 1
            or self.post_check is not None
            or self.on_action_start is not None
            or self.on_action_end is not None
        ):
            self._go_concurrent()
            return
        started_at = time.monotonic()
        run = 0
        while self._run_until_timeout or run < self.num_runs:
            if self._has_exceeded_timeout(started_at, self.max_duration_ms):
                break
            initial_state_shrinkable: Optional[Shrinkable[S]] = None
            model_shrinkable: Optional[Shrinkable[A]] = None
            # bookmarked_action_shrs: List[Shrinkable[Tuple[rng_state, action_value]]]
            # Each element pairs its generation-time Random bookmark with the action's
            # shrink tree.  Used by PrefixParams to refresh stale shrink candidates.
            # Only populated when action_gen_factory is provided.
            bookmarked_action_shrs: List[Shrinkable[Any]] = []
            # Legacy path: plain Shrinkable[action_value] list (action_gen mode)
            action_shrinkables: List[Shrinkable[Any]] = []
            state: Any = None
            model: Any = None
            try:
                # Run startup callbacks
                for callback in self._startup_callbacks:
                    callback()

                # Generate initial state.
                # IMPORTANT: deepcopy before running actions so that
                # initial_state_shrinkable.value remains the clean generated
                # value for use as the shrink-phase starting point.
                # Without the copy, actions would mutate the shrinkable's
                # stored value, making every shrink candidate appear to fail
                # (the "initial" state would already have accumulated mutations).
                initial_state_shrinkable = self.initial_state_gen.generate(self._rng)
                state = deepcopy(initial_state_shrinkable.value)

                # Generate initial model if needed
                if self.initial_model_gen is not None:
                    model_shrinkable = self.initial_model_gen.generate(self._rng)
                    model = deepcopy(model_shrinkable.value)

                # Generate and run actions
                if self.max_actions > 0:
                    num_actions = self._rng.randint(1, self.max_actions)

                    if self.action_gen_factory is not None:
                        # State-dependent path: generate one action at a time, execute
                        # immediately so the next factory call sees updated state.
                        # Store (bookmark, action_value) pairs for PrefixParams.
                        for _ in range(num_actions):
                            bk = self._rng.getstate()  # snapshot before generation
                            gen = self.action_gen_factory(state, model)
                            action_shr = gen.generate(self._rng)
                            # Map: action_value → (bk, action_value)
                            bk_copy = bk  # capture for closure
                            bookmarked_action_shrs.append(
                                action_shr.map(lambda a, b=bk_copy: (b, a))  # type: ignore[misc]
                            )
                            action = action_shr.value
                            if isinstance(action, Action):
                                action.run(state, cast(A, model))
                            else:
                                action.run(state)
                    else:
                        # State-independent path (legacy): generate all actions, then run
                        for _ in range(num_actions):
                            action_shr = self.action_gen.generate(self._rng)  # type: ignore[union-attr]
                            action_shrinkables.append(action_shr)
                        self._run_actions(
                            state,
                            model,
                            [shr.value for shr in action_shrinkables],
                        )

                # Run cleanup callbacks
                cleanup_exception = None
                for callback in self._cleanup_callbacks:
                    try:
                        callback()
                    except Exception as cleanup_err:
                        # Store cleanup exception but don't raise it yet
                        cleanup_exception = cleanup_err

            except Exception as e:
                # Run cleanup callbacks even on failure
                cleanup_exception = None
                for callback in self._cleanup_callbacks:
                    try:
                        callback()
                    except Exception as cleanup_err:
                        # Store cleanup exception but don't raise it
                        cleanup_exception = cleanup_err
                # Only raise the original exception, not cleanup exceptions
                minimal_inputs: Optional[List[Any]] = None
                if initial_state_shrinkable is not None:
                    if self.action_gen_factory is not None:
                        minimal_inputs = self._shrink_failure_factory(
                            initial_state_shrinkable,
                            model_shrinkable,
                            bookmarked_action_shrs,
                        )
                    else:
                        minimal_inputs = self._shrink_failure(
                            initial_state_shrinkable,
                            model_shrinkable,
                            action_shrinkables,
                        )
                # Build the "original actions" list for the error message
                if self.action_gen_factory is not None:
                    orig_actions = [shr.value[1] for shr in bookmarked_action_shrs]
                else:
                    orig_actions = [shr.value for shr in action_shrinkables]
                raise PropertyTestError(
                    f"Stateful property failed on run {run + 1}: {e}",
                    failing_inputs=[state, orig_actions],
                    minimal_inputs=minimal_inputs,
                )
            else:
                # If no exception occurred, but cleanup raised, log it but don't fail
                if cleanup_exception is not None:
                    # Cleanup exceptions are ignored - they shouldn't fail the test
                    pass
            run += 1

    def _run_actions(
        self,
        state: S,
        model: Optional[A],
        actions: List[Union[SimpleAction[S], Action[S, A]]],
    ) -> None:
        for action in actions:
            if isinstance(action, Action):
                action.run(state, cast(A, model))
            else:
                action.run(state)

    def _candidate_fails(
        self, state: S, model: Optional[A], actions: List[Any]
    ) -> bool:
        try:
            self._run_actions(deepcopy(state), deepcopy(model), deepcopy(actions))
        except Exception:
            return True
        return False

    def _test_shrink_candidate_with_retries(
        self,
        args_as_string: str,
        run_candidate: Callable[[], bool],
        shrink_started_at: float,
        max_attempts: Optional[int] = None,
    ) -> bool:
        candidate_started_at = time.monotonic()
        attempts = 0
        num_reproduced = 0
        if max_attempts is None:
            max_attempts = self.shrink_max_retries + 1

        while attempts < max_attempts:
            if self._has_exceeded_timeout(shrink_started_at, self.shrink_timeout_ms):
                break
            if attempts > 0 and self._has_exceeded_timeout(
                candidate_started_at, self.shrink_retry_timeout_ms
            ):
                break

            attempts += 1
            if run_candidate():
                num_reproduced += 1

        stats: ReproductionStats = {
            "num_reproduced": num_reproduced,
            "total_runs": attempts,
            "elapsed_sec": time.monotonic() - candidate_started_at,
            "args_as_string": args_as_string,
        }
        self.last_reproduction_stats = stats
        if self.on_reproduction_stats is not None:
            self.on_reproduction_stats(stats)

        return num_reproduced > 0

    def _run_action(self, action: Any, state: S, model: Optional[A]) -> None:
        """Execute a single action (SimpleAction or Action) on (state, model)."""
        if isinstance(action, Action):
            action.run(state, cast(A, model))
        else:
            action.run(state)

    def _shrink_failure_factory(
        self,
        initial_state_shrinkable: Shrinkable[S],
        model_shrinkable: Optional[Shrinkable[A]],
        bookmarked_action_shrs: List[Shrinkable[Any]],
    ) -> List[Any]:
        """Shrink a failure produced by the state-dependent action_gen_factory path.

        Each element of ``bookmarked_action_shrs`` is a
        ``Shrinkable[Tuple[rng_state, action_value]]`` created in ``go()`` by mapping
        the original ``Shrinkable[action_value]`` to ``(bookmark, action_value)``.
        The bookmark is the RNG state *before* that action was generated.

        Phases:
          1. Membership-wise / element-wise shrinking of the (bookmark, action) pair list.
          2. Initial-state shrinking (navigate the shrink tree of initial_state_shrinkable).
          2b. PrefixParams: for each non-last slot i, replay prefix [0,i) on a deepcopy
              of the best current initial state, call action_gen_factory with the live
              state, seed with the stored bookmark, and walk the fresh shrink tree.
        """
        shrink_started_at = time.monotonic()

        # ── bookkeeping helpers ────────────────────────────────────────────────
        def actions_of(pairs: List[Tuple[Any, Any]]) -> List[Any]:
            return [p[1] for p in pairs]

        def candidate_fails_pairs(
            init_state: Any, init_model: Any, pairs: List[Tuple[Any, Any]]
        ) -> bool:
            acts = actions_of(pairs)
            try:
                s = deepcopy(init_state)
                m = deepcopy(init_model)
                for a in acts:
                    self._run_action(a, s, m)
            except Exception:
                return True
            return False

        def candidate_fails_actions(
            init_state: Any, init_model: Any, acts: List[Any]
        ) -> bool:
            try:
                s = deepcopy(init_state)
                m = deepcopy(init_model)
                for a in acts:
                    self._run_action(a, s, m)
            except Exception:
                return True
            return False

        # Initial values
        current_pairs: List[Tuple[Any, Any]] = [
            shr.value for shr in bookmarked_action_shrs
        ]
        current_init_state: Any = initial_state_shrinkable.value
        current_init_model: Any = (
            model_shrinkable.value if model_shrinkable is not None else None
        )

        # ── Phase 1: action-sequence shrinking ────────────────────────────────
        pair_list_shr = shrinkable_array(bookmarked_action_shrs, min_size=0)
        pair_stream = pair_list_shr.shrinks()
        while not pair_stream.is_empty():
            if self._has_exceeded_timeout(shrink_started_at, self.shrink_timeout_ms):
                break
            candidate = pair_stream.head()
            if candidate is None:
                break
            candidate_pairs = candidate.value  # List[Tuple[rng_state, action_value]]

            reproduced = self._test_shrink_candidate_with_retries(
                f"actions={actions_of(candidate_pairs)!r}",
                lambda: candidate_fails_pairs(
                    current_init_state, current_init_model, candidate_pairs
                ),
                shrink_started_at,
            )
            if reproduced:
                current_pairs = candidate_pairs
                pair_stream = candidate.shrinks()
                self._write_output(
                    "  stateful shrinking found simpler failing action sequence: "
                    f"{len(current_pairs)} actions\n"
                )
                continue
            pair_stream = pair_stream.tail()

        # ── Phase 2: initial-state shrinking ──────────────────────────────────
        state_stream = initial_state_shrinkable.shrinks()
        while not state_stream.is_empty():
            if self._has_exceeded_timeout(shrink_started_at, self.shrink_timeout_ms):
                break
            state_candidate = state_stream.head()
            if state_candidate is None:
                break
            candidate_state = state_candidate.value

            reproduced = self._test_shrink_candidate_with_retries(
                f"initial_state={candidate_state!r}",
                lambda: candidate_fails_pairs(
                    candidate_state, current_init_model, current_pairs
                ),
                shrink_started_at,
            )
            if reproduced:
                current_init_state = candidate_state
                state_stream = state_candidate.shrinks()
                self._write_output(
                    f"  stateful shrinking found simpler initial state: {current_init_state!r}\n"
                )
                continue
            state_stream = state_stream.tail()

        # ── Phase 2b: PrefixParams ─────────────────────────────────────────────
        # For each non-last slot i: replay prefix [0,i) on a fresh (deep-copied)
        # state, regenerate the action from its bookmark using the live state, walk
        # the resulting fresh shrink tree.
        for i in range(len(current_pairs) - 1):
            if self._has_exceeded_timeout(shrink_started_at, self.shrink_timeout_ms):
                break

            # Reconstruct live state at position i
            live_state = deepcopy(current_init_state)
            live_model = deepcopy(current_init_model)
            replay_ok = True
            for j in range(i):
                try:
                    self._run_action(current_pairs[j][1], live_state, live_model)
                except Exception:
                    replay_ok = False
                    break
            if not replay_ok:
                continue

            # Regenerate action i from its bookmark with the live state
            bk = current_pairs[i][0]  # rng_state (from getstate())
            fresh_rng = random.Random()
            fresh_rng.setstate(bk)
            try:
                fresh_gen = self.action_gen_factory(live_state, live_model)  # type: ignore[misc]
                fresh_shr = fresh_gen.generate(fresh_rng)
            except Exception:
                continue

            # Walk the fresh shrink tree
            shrinks = fresh_shr.shrinks()
            while not shrinks.is_empty():
                if self._has_exceeded_timeout(
                    shrink_started_at, self.shrink_timeout_ms
                ):
                    break
                candidate_action_shr = shrinks.head()
                if candidate_action_shr is None:
                    break
                candidate_acts = actions_of(current_pairs).copy()
                candidate_acts[i] = candidate_action_shr.value

                reproduced = self._test_shrink_candidate_with_retries(
                    f"prefix params slot {i}",
                    lambda: candidate_fails_actions(
                        current_init_state, current_init_model, candidate_acts
                    ),
                    shrink_started_at,
                )
                if reproduced:
                    current_pairs[i] = (bk, candidate_action_shr.value)
                    shrinks = candidate_action_shr.shrinks()
                    self._write_output(
                        f"  stateful shrinking found simpler action at slot {i} via prefix params\n"
                    )
                else:
                    shrinks = shrinks.tail()

        return [current_init_state, actions_of(current_pairs)]

    def _shrink_failure(
        self,
        initial_state_shrinkable: Shrinkable[S],
        model_shrinkable: Optional[Shrinkable[A]],
        action_shrinkables: List[Shrinkable[Any]],
    ) -> List[Any]:
        shrink_started_at = time.monotonic()
        current_state: Any = initial_state_shrinkable.value
        current_model: Any = (
            model_shrinkable.value if model_shrinkable is not None else None
        )
        current_actions: List[Any] = [shr.value for shr in action_shrinkables]

        action_list_shrinkable = shrinkable_array(action_shrinkables, min_size=0)
        action_stream = action_list_shrinkable.shrinks()
        while not action_stream.is_empty():
            if self._has_exceeded_timeout(shrink_started_at, self.shrink_timeout_ms):
                break

            action_candidate = action_stream.head()
            if action_candidate is None:
                break
            candidate_actions = action_candidate.value

            def run_action_candidate(
                actions: List[Any] = candidate_actions,
            ) -> bool:
                return self._candidate_fails(current_state, current_model, actions)

            reproduced = self._test_shrink_candidate_with_retries(
                f"actions={candidate_actions!r}",
                run_action_candidate,
                shrink_started_at,
            )
            if reproduced:
                current_actions = candidate_actions
                action_stream = action_candidate.shrinks()
                self._write_output(
                    "  stateful shrinking found simpler failing action sequence: "
                    f"{len(current_actions)} actions\n"
                )
                continue

            action_stream = action_stream.tail()

        state_stream = initial_state_shrinkable.shrinks()
        while not state_stream.is_empty():
            if self._has_exceeded_timeout(shrink_started_at, self.shrink_timeout_ms):
                break

            state_candidate = state_stream.head()
            if state_candidate is None:
                break
            candidate_state = state_candidate.value

            def run_state_candidate(state: Any = candidate_state) -> bool:
                return self._candidate_fails(state, current_model, current_actions)

            reproduced = self._test_shrink_candidate_with_retries(
                f"initial_state={candidate_state!r}",
                run_state_candidate,
                shrink_started_at,
            )
            if reproduced:
                current_state = candidate_state
                state_stream = state_candidate.shrinks()
                self._write_output(
                    "  stateful shrinking found simpler initial state: "
                    f"{current_state!r}\n"
                )
                continue

            state_stream = state_stream.tail()

        return [current_state, current_actions]

    # ── concurrent / post-check mode ───────────────────────────────────────
    #
    # Used when max_concurrency > 1 (front list on the calling thread, then
    # one rear list per worker thread against the shared state/model) or when
    # a post_check is set.  Actions are generated on the calling thread only;
    # workers just execute finished lists.  Lists are stored as
    # Shrinkable[(rng_bookmark, action)] exactly like the state-dependent
    # sequential path (bookmark is None when action_gen is used).

    def _run_action_hooked(self, action: Any, state: Any, model: Any) -> None:
        """Run one action surrounded by the on_action_start/end hooks."""
        if self.on_action_start is not None:
            self.on_action_start(state, model)
        self._run_action(action, state, model)
        if self.on_action_end is not None:
            self.on_action_end(state, model)

    def _call_post_check(self, state: Any, model: Any) -> None:
        post_check = self.post_check
        if post_check is None:
            return
        try:
            params = list(inspect.signature(post_check).parameters.values())
            takes_model = len(
                [
                    p
                    for p in params
                    if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
                ]
            ) >= 2 or any(p.kind == p.VAR_POSITIONAL for p in params)
        except (TypeError, ValueError):
            takes_model = True
        if takes_model:
            post_check(state, model)
        else:
            post_check(state)

    def _gen_pair(self, state: Any, model: Any) -> Shrinkable[Any]:
        """Generate one action as a Shrinkable[(bookmark, action)]."""
        if self.action_gen_factory is not None:
            bookmark = self._rng.getstate()
            action_shr = self.action_gen_factory(state, model).generate(self._rng)
        else:
            bookmark = None
            action_shr = self.action_gen.generate(self._rng)  # type: ignore[union-attr]
        return action_shr.map(lambda a, b=bookmark: (b, a))  # type: ignore[misc]

    def _generate_initial(self, rng: random.Random) -> Tuple[Any, Any]:
        """Generate a fresh (state, model) from ``rng``.

        Like cppproptest2's seed-replay ``initialFactory``, this is called
        again for every shrink candidate instead of copying a used state, so
        state holding locks (or other non-copyable resources) works as long as
        the generator builds a *new* object per call (e.g. ``Gen.lazy``).  As a
        convenience for generators that hand back one shared instance
        (``Gen.just``), a deep copy is taken when possible; if the value cannot
        be deep-copied it is used as is.
        """
        state = self.initial_state_gen.generate(rng).value
        model = (
            self.initial_model_gen.generate(rng).value
            if self.initial_model_gen is not None
            else None
        )

        def fresh(value: Any) -> Any:
            try:
                return deepcopy(value)
            except Exception:
                return value

        return fresh(state), fresh(model)

    def _initial_factory(self, saved_rng_state: Any) -> Callable[[], Tuple[Any, Any]]:
        """Return a factory replaying initial generation from a saved RNG state."""

        def make() -> Tuple[Any, Any]:
            rng = random.Random()
            rng.setstate(saved_rng_state)
            return self._generate_initial(rng)

        return make

    def _post_front_factory(
        self,
        make: Callable[[], Tuple[Any, Any]],
        front_actions: List[Any],
    ) -> Callable[[], Tuple[Any, Any]]:
        """Return a factory for the state reached after running the front list."""

        def make_post_front() -> Tuple[Any, Any]:
            state, model = make()
            for action in front_actions:
                self._run_action(action, state, model)
            return state, model

        return make_post_front

    def _candidate_fails_concurrent(
        self,
        make: Callable[[], Tuple[Any, Any]],
        front: List[Any],
        rears: List[List[Any]],
    ) -> bool:
        try:
            s, m = make()
        except Exception:
            return False  # cannot build the scenario: not a reproduction
        try:
            for action in front:
                self._run_action_hooked(action, s, m)
            run_rear_threads(
                s,
                m,
                rears,
                self._run_action_hooked,
                ConcurrentTestDump(),
                self.concurrency_timeout_ms,
            )
            self._call_post_check(s, m)
        except Exception:
            return True
        return False

    def _go_concurrent(self) -> None:
        num_rears = self.max_concurrency if self.max_concurrency > 1 else 0
        if num_rears:
            # The GIL may have been re-enabled since configuration.
            require_free_threaded()

        started_at = time.monotonic()
        run = 0
        while self._run_until_timeout or run < self.num_runs:
            if self._has_exceeded_timeout(started_at, self.max_duration_ms):
                break
            make: Optional[Callable[[], Tuple[Any, Any]]] = None
            front_shrs: List[Shrinkable[Any]] = []
            rear_shrs: List[List[Shrinkable[Any]]] = []
            state: Any = None
            model: Any = None
            dump = ConcurrentTestDump()
            try:
                for callback in self._startup_callbacks:
                    callback()

                # Remember where initial generation starts so every later
                # replay (rear simulation, shrink candidates) gets a fresh,
                # equivalent state from ``make`` instead of a copy.
                make = self._initial_factory(self._rng.getstate())
                state, model = self._generate_initial(self._rng)

                def pick_size() -> int:
                    if self.max_actions <= 0:
                        return 0
                    return self._rng.randint(1, self.max_actions)

                # Front: generated and executed one action at a time.
                for _ in range(pick_size()):
                    pair_shr = self._gen_pair(state, model)
                    front_shrs.append(pair_shr)
                    dump.front_names.append(repr(pair_shr.value[1]))
                    self._run_action_hooked(pair_shr.value[1], state, model)

                # Rears: generated by simulating on a fresh post-front state.
                make_post_front = self._post_front_factory(
                    make, [shr.value[1] for shr in front_shrs]
                )
                for _ in range(num_rears):
                    sim_state, sim_model = make_post_front()
                    rear: List[Shrinkable[Any]] = []
                    for _ in range(pick_size()):
                        pair_shr = self._gen_pair(sim_state, sim_model)
                        rear.append(pair_shr)
                        try:
                            self._run_action(pair_shr.value[1], sim_state, sim_model)
                        except Exception:
                            break  # state beyond this point is undefined
                    rear_shrs.append(rear)

                run_rear_threads(
                    state,
                    model,
                    [[p.value[1] for p in rear] for rear in rear_shrs],
                    self._run_action_hooked,
                    dump,
                    self.concurrency_timeout_ms,
                )
                self._call_post_check(state, model)

                for callback in self._cleanup_callbacks:
                    try:
                        callback()
                    except Exception:
                        pass  # cleanup errors never fail the test
            except Exception as e:
                for callback in self._cleanup_callbacks:
                    try:
                        callback()
                    except Exception:
                        pass
                minimal_inputs: Optional[List[Any]] = None
                initial_repr: Any = state
                if make is not None:
                    minimal_inputs = self._shrink_concurrent(
                        make, front_shrs, rear_shrs
                    )
                    try:
                        initial_repr = make()[0]
                    except Exception:
                        pass
                failing_inputs: List[Any] = [
                    initial_repr,
                    [shr.value[1] for shr in front_shrs],
                ]
                failing_inputs.extend([p.value[1] for p in rear] for rear in rear_shrs)
                message = f"Stateful property failed on run {run + 1}: {e}"
                if num_rears:
                    message += f"\nInterleaving: {dump.render()}"
                raise PropertyTestError(
                    message,
                    failing_inputs=failing_inputs,
                    minimal_inputs=minimal_inputs,
                )
            run += 1

    def _shrink_pair_list(
        self,
        shrinkables: List[Shrinkable[Any]],
        base: Callable[[], Tuple[Any, Any]],
        fails: Callable[[List[Tuple[Any, Any]]], bool],
        shrink_started_at: float,
        max_attempts: Optional[int],
        label: str,
    ) -> List[Tuple[Any, Any]]:
        """Shrink one action list (front or a rear) while everything else is fixed.

        ``fails(pairs)`` runs the whole scenario with this list replaced by
        ``pairs``.  ``base`` builds a fresh (state, model) the list starts from,
        used to replay prefixes for PrefixParams shrinking.
        """
        if not shrinkables:
            return []
        current: List[Tuple[Any, Any]] = [shr.value for shr in shrinkables]

        stream = shrinkable_array(shrinkables, min_size=0).shrinks()
        while not stream.is_empty():
            if self._has_exceeded_timeout(shrink_started_at, self.shrink_timeout_ms):
                break
            candidate = stream.head()
            if candidate is None:
                break
            pairs = candidate.value
            if self._test_shrink_candidate_with_retries(
                f"{label}={[p[1] for p in pairs]!r}",
                lambda: fails(pairs),
                shrink_started_at,
                max_attempts,
            ):
                current = pairs
                stream = candidate.shrinks()
                self._write_output(
                    f"  stateful shrinking found simpler {label}: "
                    f"{len(current)} actions\n"
                )
                continue
            stream = stream.tail()

        if self.action_gen_factory is None:
            return current

        # PrefixParams: regenerate each non-last action from its bookmark against
        # the live state reached by replaying the prefix, then walk its shrinks.
        for i in range(len(current) - 1):
            if self._has_exceeded_timeout(shrink_started_at, self.shrink_timeout_ms):
                break
            try:
                live_state, live_model = base()
                for j in range(i):
                    self._run_action(current[j][1], live_state, live_model)
            except Exception:
                continue
            bookmark = current[i][0]
            fresh_rng = random.Random()
            fresh_rng.setstate(bookmark)
            try:
                fresh_shr = self.action_gen_factory(live_state, live_model).generate(
                    fresh_rng
                )
            except Exception:
                continue
            shrinks = fresh_shr.shrinks()
            while not shrinks.is_empty():
                if self._has_exceeded_timeout(
                    shrink_started_at, self.shrink_timeout_ms
                ):
                    break
                action_candidate = shrinks.head()
                if action_candidate is None:
                    break
                trial = list(current)
                trial[i] = (bookmark, action_candidate.value)
                if self._test_shrink_candidate_with_retries(
                    f"{label} prefix params slot {i}",
                    lambda: fails(trial),
                    shrink_started_at,
                    max_attempts,
                ):
                    current = trial
                    shrinks = action_candidate.shrinks()
                    self._write_output(
                        f"  stateful shrinking found simpler action at {label} "
                        f"slot {i} via prefix params\n"
                    )
                else:
                    shrinks = shrinks.tail()
        return current

    @staticmethod
    def _reshrinkables(
        current: List[Tuple[Any, Any]], originals: List[Shrinkable[Any]]
    ) -> List[Shrinkable[Any]]:
        """Return shrinkables whose values are ``current``.

        After a first shrink pass ``current`` is a subsequence/simplification of
        the original list, so later passes start from fresh leaf shrinkables of
        the current values (still re-shrunk by dropping elements); values that
        are unchanged keep their original shrink trees.
        """
        by_repr = {repr(shr.value[1]): shr for shr in originals}
        result: List[Shrinkable[Any]] = []
        for pair in current:
            known = by_repr.get(repr(pair[1]))
            if known is not None and repr(known.value[1]) == repr(pair[1]):
                result.append(known)
            else:
                result.append(Shrinkable(pair))
        return result

    def _shrink_concurrent(
        self,
        make: Callable[[], Tuple[Any, Any]],
        front_shrs: List[Shrinkable[Any]],
        rear_shrs: List[List[Shrinkable[Any]]],
    ) -> List[Any]:
        """Shrink a failure from concurrent / post-check mode.

        Modeled on cppproptest2: every candidate starts from a fresh state
        built by ``make`` (seed replay), and the initial state itself is not
        shrunk.  Stages: drop rear threads (all of them first), shrink each
        rear, then shrink the front.  Rears are shrunk before the front because
        their PrefixParams replay from the post-front state of the *original*
        front.  Every candidate is run several times
        (``CONCURRENT_SHRINK_ASSESSMENT_RUNS``, or ``shrink_max_retries + 1``
        if set) since interleavings differ from run to run.
        """
        started = time.monotonic()
        max_attempts: Optional[int] = None
        if rear_shrs:
            max_attempts = (
                self.shrink_max_retries + 1
                if self.shrink_max_retries > 0
                else CONCURRENT_SHRINK_ASSESSMENT_RUNS
            )

        cur_front: List[Tuple[Any, Any]] = [shr.value for shr in front_shrs]
        cur_rears: List[List[Tuple[Any, Any]]] = [
            [shr.value for shr in rear] for rear in rear_shrs
        ]
        rear_shrs = list(rear_shrs)
        original_post_front = self._post_front_factory(
            make, [pair[1] for pair in cur_front]
        )

        def acts(pairs: List[Tuple[Any, Any]]) -> List[Any]:
            return [p[1] for p in pairs]

        def fails(
            front: List[Tuple[Any, Any]], rears: List[List[Tuple[Any, Any]]]
        ) -> bool:
            return self._candidate_fails_concurrent(
                make, acts(front), [acts(r) for r in rears]
            )

        def attempt(label: str, run: Callable[[], bool]) -> bool:
            return self._test_shrink_candidate_with_retries(
                label, run, started, max_attempts
            )

        def timed_out() -> bool:
            return self._has_exceeded_timeout(started, self.shrink_timeout_ms)

        # Stage 1: drop rear threads (fully sequential first, then one at a time).
        progress = True
        while cur_rears and progress and not timed_out():
            progress = False
            keeps: List[List[int]] = [[]]
            if len(cur_rears) > 1:
                keeps += [
                    [k for k in range(len(cur_rears)) if k != i]
                    for i in range(len(cur_rears))
                ]
            for keep in keeps:
                if attempt(
                    f"rear threads kept={keep}",
                    lambda: fails(cur_front, [cur_rears[k] for k in keep]),
                ):
                    cur_rears = [cur_rears[k] for k in keep]
                    rear_shrs = [rear_shrs[k] for k in keep]
                    progress = True
                    self._write_output(
                        f"  stateful shrinking reduced rear threads to {len(keep)}\n"
                    )
                    break

        # Stages 2 and 3, repeated until a fixed point: shrinking the front
        # changes the state the rears start from, which can make further rear
        # shrinks possible (and vice versa), so one pass is not enough.
        max_rounds = 5
        for _ in range(max_rounds):
            before = ([acts(cur_front)], [acts(r) for r in cur_rears])

            # Stage 2: each remaining rear list.
            for i in range(len(rear_shrs)):

                def fails_rear(pairs: List[Tuple[Any, Any]], i: int = i) -> bool:
                    rears = list(cur_rears)
                    rears[i] = pairs
                    return fails(cur_front, rears)

                cur_rears[i] = self._shrink_pair_list(
                    self._reshrinkables(cur_rears[i], rear_shrs[i]),
                    original_post_front,
                    fails_rear,
                    started,
                    max_attempts,
                    f"rear{i}",
                )

            # Stage 3: the front list.
            cur_front = self._shrink_pair_list(
                self._reshrinkables(cur_front, front_shrs),
                make,
                lambda pairs: fails(pairs, cur_rears),
                started,
                max_attempts,
                "front",
            )

            after = ([acts(cur_front)], [acts(r) for r in cur_rears])
            if after == before or timed_out():
                break

        initial_state = make()[0]
        return [initial_state, acts(cur_front)] + [acts(r) for r in cur_rears]


def simpleActionGenOf(
    state_type: type, *action_gens: Generator[SimpleAction[S]]
) -> Generator[SimpleAction[S]]:
    """Create a generator that randomly selects from multiple action generators."""
    if not action_gens:
        raise ValueError("At least one action generator must be provided")

    return Gen.one_of(*action_gens)


def actionGenOf(
    state_type: type, model_type: type, *action_gens: Generator[Action[S, A]]
) -> Generator[Action[S, A]]:
    """Create a generator that randomly selects from multiple action generators."""
    if not action_gens:
        raise ValueError("At least one action generator must be provided")

    return Gen.one_of(*action_gens)


def statefulProperty(
    initial_state_gen: Generator[S],
    action_gen: Optional[Generator[Action[S, A]]] = None,
    max_actions: int = 100,
    num_runs: int = 100,
    seed: Optional[Union[str, int]] = None,
    initial_model_gen: Optional[Generator[A]] = None,
    shrink_max_retries: int = 0,
    shrink_timeout_ms: Optional[int] = None,
    shrink_retry_timeout_ms: Optional[int] = None,
    output_stream: Optional[WriteStream] = None,
    error_stream: Optional[WriteStream] = None,
    on_reproduction_stats: Optional[Callable[[ReproductionStats], None]] = None,
    action_gen_factory: Optional[
        Callable[[S, Optional[A]], Generator[Action[S, A]]]
    ] = None,
    max_concurrency: int = 0,
    post_check: Optional[Callable[..., None]] = None,
    concurrency_timeout_ms: Optional[int] = None,
    on_action_start: Optional[Callable[[Any, Any], None]] = None,
    on_action_end: Optional[Callable[[Any, Any], None]] = None,
    max_duration_ms: Optional[int] = None,
) -> StatefulProperty[S, A]:
    """Create a stateful property for testing.

    Pass ``action_gen`` for state-independent action generation (legacy/simple mode)
    or ``action_gen_factory`` for state-dependent generation with PrefixParams shrinking.
    Exactly one must be supplied.
    """
    return StatefulProperty(
        initial_state_gen,
        cast(Optional[Generator[Union[SimpleAction[S], Action[S, A]]]], action_gen),
        max_actions,
        num_runs,
        seed,
        initial_model_gen,  # type: ignore
        shrink_max_retries,
        shrink_timeout_ms,
        shrink_retry_timeout_ms,
        output_stream,
        error_stream,
        on_reproduction_stats,
        cast(
            Optional[
                Callable[
                    [S, Optional[A]], Generator[Union[SimpleAction[S], Action[S, A]]]
                ]
            ],
            action_gen_factory,
        ),
        max_concurrency=max_concurrency,
        post_check=post_check,
        concurrency_timeout_ms=concurrency_timeout_ms,
        on_action_start=on_action_start,
        on_action_end=on_action_end,
        max_duration_ms=max_duration_ms,
    )


def simpleStatefulProperty(
    initial_state_gen: Generator[S],
    action_gen: Optional[Generator[SimpleAction[S]]] = None,
    max_actions: int = 100,
    num_runs: int = 100,
    seed: Optional[Union[str, int]] = None,
    shrink_max_retries: int = 0,
    shrink_timeout_ms: Optional[int] = None,
    shrink_retry_timeout_ms: Optional[int] = None,
    output_stream: Optional[WriteStream] = None,
    error_stream: Optional[WriteStream] = None,
    on_reproduction_stats: Optional[Callable[[ReproductionStats], None]] = None,
    action_gen_factory: Optional[
        Callable[[S, None], Generator[SimpleAction[S]]]
    ] = None,
    max_concurrency: int = 0,
    post_check: Optional[Callable[..., None]] = None,
    concurrency_timeout_ms: Optional[int] = None,
    on_action_start: Optional[Callable[[Any, Any], None]] = None,
    on_action_end: Optional[Callable[[Any, Any], None]] = None,
    max_duration_ms: Optional[int] = None,
) -> StatefulProperty[S, A]:
    """Create a simple stateful property for testing without a model.

    Pass ``action_gen`` for state-independent action generation (legacy/simple mode)
    or ``action_gen_factory`` for state-dependent generation with PrefixParams shrinking.
    Exactly one must be supplied.
    """
    return StatefulProperty(
        initial_state_gen,
        cast(Optional[Generator[Union[SimpleAction[S], Action[S, A]]]], action_gen),
        max_actions,
        num_runs,
        seed,  # type: ignore
        None,
        shrink_max_retries,
        shrink_timeout_ms,
        shrink_retry_timeout_ms,
        output_stream,
        error_stream,
        on_reproduction_stats,
        cast(
            Optional[
                Callable[
                    [S, Optional[A]], Generator[Union[SimpleAction[S], Action[S, A]]]
                ]
            ],
            action_gen_factory,
        ),
        max_concurrency=max_concurrency,
        post_check=post_check,
        concurrency_timeout_ms=concurrency_timeout_ms,
        on_action_start=on_action_start,
        on_action_end=on_action_end,
        max_duration_ms=max_duration_ms,
    )
