# Stateful Testing

!!! warning "Work in Progress"
    Stateful testing feature is still in progress. It may be usable in some cases but may have bugs and behave unexpectedly.

Stateful testing involves defining a sequence of actions that can be applied to a system under test and verifying properties or invariants about the system's state after executing these sequences.

`python-proptest` lets you describe the system's initial state, generate random sequences of actions that mutate it, and check invariants along the way. When a sequence fails, it is shrunk to a minimal counterexample.

## Core Concepts

1.  **Initial state**: a generator (`Generator[S]`) that produces the system under test. It is generated once per run; the generated value is deep-copied before use so shrinking can restart from a clean copy (see [Concurrent Stateful Testing](#concurrent-stateful-testing) for the exception).
2.  **Actions** operate on the state:
    *   `SimpleAction(func, name=None)`: `func(state) -> None`. Use it when you have no model.
    *   `Action(func, name=None)`: `func(state, model) -> None`. Updates both the real object and the model.
3.  **Model** (optional): a simplified representation of the expected state, supplied through `initial_model_gen`. Actions typically assert that the system agrees with the model.
4.  **Action generation**, one of:
    *   `action_gen`: a single `Generator` of actions that ignores the current state. Combine several with `simpleActionGenOf(StateType, *gens)` or `actionGenOf(StateType, ModelType, *gens)` (both are thin wrappers around `Gen.one_of`).
    *   `action_gen_factory`: a function `(state, model) -> Generator` that picks the generator for the *next* action based on the *current* state (`model` is `None` without a model). This is the only mode that supports prefix-parameter shrinking.

Exactly one of `action_gen` or `action_gen_factory` must be given.

## Creating a Stateful Property

*   **`simpleStatefulProperty(initial_gen, action_gen=None, ..., action_gen_factory=None)`**: no explicit model. Checks are made inside the `SimpleAction`s or in a `post_check`.

    ```python
    from python_proptest import Gen, SimpleAction, simpleActionGenOf, simpleStatefulProperty

    initial_gen = Gen.just([])  # the system under test: a list

    add_gen = Gen.int().map(lambda val: SimpleAction(lambda arr: arr.append(val), f"Add({val})"))
    clear_gen = Gen.just(SimpleAction(lambda arr: arr.clear(), "Clear"))

    prop = simpleStatefulProperty(
        initial_gen,
        simpleActionGenOf(list, add_gen, clear_gen),
        num_runs=50,
        max_actions=20,
    )
    prop.go()
    ```

*   **`statefulProperty(initial_gen, action_gen=None, ..., initial_model_gen=None, action_gen_factory=None)`**: maintains a model next to the system.

    ```python
    from python_proptest import Action, Gen, actionGenOf, statefulProperty

    def add_action(val):
        def run(arr, model):
            arr.append(val)
            model["count"] += 1
            assert len(arr) == model["count"]
        return Action(run, f"Add({val})")

    def pop_action(arr, model):
        if arr:
            arr.pop()
            model["count"] -= 1
        assert len(arr) == model["count"]

    add_gen = Gen.int().map(add_action)
    pop_gen = Gen.just(Action(pop_action, "Pop"))

    prop = statefulProperty(
        Gen.just([]),
        actionGenOf(list, dict, add_gen, pop_gen),
        initial_model_gen=Gen.lazy(lambda: {"count": 0}),
        num_runs=50,
    )
    prop.go()
    ```

*   **State-dependent actions** with `action_gen_factory`:

    ```python
    from python_proptest import Gen, SimpleAction, simpleStatefulProperty

    push_gen = Gen.int().map(lambda v: SimpleAction(lambda s: s.append(v), f"Push({v})"))
    pop_gen = Gen.just(SimpleAction(lambda s: s.pop(), "Pop"))

    def action_factory(stack, model):
        # only allow Pop when there is something to pop
        return push_gen if not stack else Gen.one_of(push_gen, pop_gen)

    simpleStatefulProperty(Gen.just([]), action_gen_factory=action_factory).go()
    ```

## Configuration

Most options are keyword arguments of the factory functions (and of `StatefulProperty`), and many also have chainable setters:

| Option | Meaning |
|---|---|
| `num_runs` (default 100) | Number of action sequences to try. `0` runs until a positive duration expires. |
| `max_duration_ms` / `set_max_duration_ms(ms)` | Wall-clock budget for starting generated action sequences. |
| `max_actions` (default 100) | Each sequence has between 1 and `max_actions` actions |
| `seed` | Seed for reproducible runs (`int` or `str`) |
| `post_check` / `set_post_check(fn)` | Called after all actions (and worker threads) finish, as `fn(state)` or `fn(state, model)` depending on how many positional parameters it declares; raise to fail |
| `setOnStartup(fn)` / `setOnCleanup(fn)` | Callbacks before / after each sequence (cleanup also runs after a failure) |
| `shrink_max_retries` / `set_shrink_max_retries(n)` | Retry each shrink candidate `n` extra times (for flaky properties) |
| `shrink_timeout_ms` / `set_shrink_timeout_ms(ms)` | Cap total shrinking time |
| `shrink_retry_timeout_ms` / `set_shrink_retry_timeout_ms(ms)` | Cap retry time per shrink candidate |
| `output_stream` / `error_stream` | Objects with `write(str)` that receive runner output |
| `on_reproduction_stats` | Receives `{"num_reproduced", "total_runs", "elapsed_sec", "args_as_string"}` per shrink candidate |
| `max_concurrency`, `concurrency_timeout_ms`, `on_action_start`, `on_action_end` | See [Concurrent Stateful Testing](#concurrent-stateful-testing) |

```python
from python_proptest import Gen, SimpleAction, simpleStatefulProperty

def check_not_empty(counter):
    assert len(counter) >= 1, "expected at least one increment"

def test_configured_stateful_property():
    increment = Gen.just(SimpleAction(lambda c: c.append(1), "Increment"))
    prop = simpleStatefulProperty(
        Gen.just([]),
        increment,
        seed=42,
        num_runs=50,
        max_actions=20,
        post_check=check_not_empty,
    )
    prop.set_shrink_max_retries(2).set_shrink_timeout_ms(1000)
    prop.go()

test_configured_stateful_property()
```

## Shrinking in Stateful Testing

A failure is an exception raised by an action, by `post_check`, or by an assertion. `python-proptest` then raises a `PropertyTestError` whose `minimal_inputs` is `[initial_state, actions]` for the smallest failing case it found, by:

1.  **Sequence shrinking**: dropping actions and simplifying their parameters.
2.  **Initial-state shrinking**: trying simpler initial states.
3.  **Prefix-parameter shrinking** (only with `action_gen_factory`): re-generating each earlier action against the state it actually ran on, so shrunk parameters stay valid.

```python
from python_proptest import Gen, PropertyTestError, SimpleAction, simpleStatefulProperty

def must_not_go_negative(counter):
    if counter[0] < 0:
        raise AssertionError("counter went negative")

inc = Gen.just(SimpleAction(lambda c: c.__setitem__(0, c[0] + 1), "Inc"))
dec = Gen.just(SimpleAction(lambda c: c.__setitem__(0, c[0] - 1), "Dec"))

prop = simpleStatefulProperty(
    Gen.lazy(lambda: [0]),
    Gen.one_of(inc, dec),
    num_runs=50,
    post_check=must_not_go_negative,
)
try:
    prop.go()
except PropertyTestError as e:
    print(e.minimal_inputs)  # [[0], [Dec]]
```

## Concurrent Stateful Testing

With `max_concurrency=n` (n > 1) a run has two parts:

1. a sequential **front** action list, run on the calling thread, and
2. `n` **rear** action lists, each run on its own thread against the **same** state and model, started together by a barrier.

After all threads have joined, `post_check` runs. Any exception raised by an action on any thread fails the run. This mirrors the concurrency model of [cppproptest2](https://github.com/kindone/cppproptest2).

```python
import threading
from python_proptest import Gen, SimpleAction, simpleStatefulProperty

class Counter:
    def __init__(self):
        self.n = 0
        self.expected = 0
        self.lock = threading.Lock()

    def increment_unsafe(self):
        with self.lock:
            self.expected += 1
        value = self.n
        self.n = value + 1          # lost update when threads interleave

def check(c):
    assert c.n == c.expected, f"lost update: {c.n} != {c.expected}"

increment = SimpleAction(lambda c: c.increment_unsafe(), "Increment")

prop = simpleStatefulProperty(
    Gen.lazy(Counter),               # a *new* Counter per run / shrink candidate
    Gen.just(increment),
    max_concurrency=4,
    post_check=check,
)
prop.go()
```

### Requirements

*   **Free-threaded Python only.** `max_concurrency > 1` requires a free-threaded build (3.13t or later) with the GIL disabled. Otherwise `ConcurrencyNotSupportedError` is raised, both when configuring the property and at the start of `go()` (the GIL can be re-enabled by importing an extension module that doesn't support free threading). `max_concurrency` of `0` or `1` is always sequential. Use `python_proptest.is_free_threaded()` to check.
*   **State must be created fresh per call.** As in cppproptest2, the initial state is rebuilt by replaying the generator from a saved RNG state for every rear simulation and shrink candidate, instead of being copied. Use a generator that builds a new object each time (`Gen.lazy(Counter)`); this lets state hold locks and other non-copyable resources. A generator that returns one shared instance (`Gen.just(obj)`) is deep-copied when possible; if it cannot be deep-copied, the shared instance is reused and will accumulate changes across runs. The generator must be deterministic for a given RNG.
*   **Actions and the model are shared across threads.** The model is accessed concurrently too, so put model checks in `post_check` rather than synchronizing them in actions. Generation always happens on the calling thread.

### Timeouts, deadlocks and hooks

*   `concurrency_timeout_ms` / `set_concurrency_timeout_ms(ms)`: fail the run if the worker threads are still running after `ms` milliseconds. A `ConcurrencyTimeoutError` is raised listing each stuck worker's current action and stack, so a deadlock is reported (and shrunk) instead of hanging the test run. Python cannot kill threads, so stuck workers are left running as daemon threads. The default is no timeout, and the front list on the calling thread is not covered by it.
*   `on_action_start(state, model)` / `on_action_end(state, model)` (and `set_on_action_start` / `set_on_action_end`): called around every action, on the thread running it, so they must be thread-safe when `max_concurrency > 1`. Setting a hook, like `post_check`, makes `go()` use this execution path even with `max_concurrency` of `0` or `1`.

### Reproducing and shrinking

A seed fixes the generated action lists but **not** the thread interleaving, so a failure may not reproduce on every run. To cope with this, every shrink candidate is run 10 times and counts as failing if any run fails (set `shrink_max_retries` to use `shrink_max_retries + 1` runs instead). Shrinking proceeds in this order, and the initial state itself is not shrunk:

1. drop rear threads (all of them first, then one at a time),
2. shrink each rear list (sequence pruning, element-wise, and prefix parameters),
3. shrink the front list.

The failure report lists the interleaving observed in the failing run (`front -> thr0 Inc start -> thr1 Inc start -> ...`), and `PropertyTestError.minimal_inputs` is `[state, front, rear0, rear1, ...]`.

Stateful testing is particularly powerful for testing systems with complex state transitions, concurrent operations, or systems where the order of operations matters. It helps uncover race conditions, state inconsistencies, and other subtle bugs that are difficult to find with traditional unit tests.
