"""Tests for concurrent stateful testing (``max_concurrency`` / ``post_check``)."""

import threading
import time
import unittest

from python_proptest import (
    Action,
    ConcurrencyNotSupportedError,
    ConcurrencyTimeoutError,
    Gen,
    PropertyTestError,
    SimpleAction,
    is_free_threaded,
    simpleActionGenOf,
    simpleStatefulProperty,
    statefulProperty,
)

FREE_THREADED = is_free_threaded()
needs_free_threading = unittest.skipUnless(
    FREE_THREADED, "requires free-threaded Python with the GIL disabled"
)
needs_gil_build = unittest.skipIf(
    FREE_THREADED, "only meaningful where concurrency is unsupported"
)


class Counter:
    """Counter whose ``increment`` is racy unless ``safe`` is set."""

    def __init__(self, safe: bool = False):
        self.n = 0
        self.expected = 0
        self.safe = safe
        self._lock = threading.Lock()

    def increment(self) -> None:
        with self._lock:
            self.expected += 1
        if self.safe:
            with self._lock:
                self.n += 1
        else:
            value = self.n
            time.sleep(0.001)  # widen the read-modify-write window
            self.n = value + 1

    def __repr__(self) -> str:
        return f"Counter(n={self.n}, expected={self.expected})"


def counter_property(safe: bool, **kwargs):
    increment = SimpleAction(lambda c: c.increment(), "Increment")
    return simpleStatefulProperty(
        Gen.lazy(lambda: Counter(safe)),
        Gen.just(increment),
        post_check=lambda c: _assert_equal(c.n, c.expected),
        **kwargs,
    )


def _assert_equal(actual, expected):
    if actual != expected:
        raise AssertionError(f"lost update: n={actual}, expected={expected}")


class TestConcurrencyGate(unittest.TestCase):
    @needs_gil_build
    def test_max_concurrency_above_one_raises_on_unsupported_interpreter(self):
        with self.assertRaises(ConcurrencyNotSupportedError):
            counter_property(True, max_concurrency=2)
        with self.assertRaises(ConcurrencyNotSupportedError):
            counter_property(True).set_max_concurrency(4)

    def test_zero_and_one_are_always_allowed(self):
        for value in (0, 1):
            counter_property(
                True, max_concurrency=value, num_runs=3, max_actions=3
            ).go()

    def test_invalid_values_rejected(self):
        with self.assertRaises(ValueError):
            counter_property(True, max_concurrency=-1)
        with self.assertRaises(TypeError):
            counter_property(True, max_concurrency="2")  # type: ignore[arg-type]

    def test_state_holding_a_lock_needs_no_deepcopy(self):
        # The state is rebuilt per run / shrink candidate by the generator
        # (seed replay, as in cppproptest2) rather than deep-copied.
        counter_property(True, max_concurrency=0, num_runs=3, max_actions=3).go()

    def test_error_message_names_the_requirement(self):
        if FREE_THREADED:
            self.skipTest("gate does not fire here")
        with self.assertRaises(ConcurrencyNotSupportedError) as ctx:
            counter_property(True, max_concurrency=2)
        self.assertIn("free-threaded", str(ctx.exception))


class TestPostCheckSequential(unittest.TestCase):
    def test_post_check_without_model_runs_after_actions(self):
        seen = []
        prop = simpleStatefulProperty(
            Gen.just([]),
            Gen.just(SimpleAction(lambda s: s.append(1))),
            num_runs=3,
            max_actions=4,
            post_check=lambda s: seen.append(len(s)),
        )
        prop.go()
        self.assertEqual(len(seen), 3)
        self.assertTrue(all(1 <= n <= 4 for n in seen))

    def test_post_check_with_model_receives_both(self):
        calls = []
        action = Action(lambda s, m: (s.append(1), m.append(1)), "Push")
        prop = statefulProperty(
            Gen.just([]),
            Gen.just(action),
            initial_model_gen=Gen.just([]),
            num_runs=2,
            max_actions=3,
            post_check=lambda s, m: calls.append((len(s), len(m))),
        )
        prop.go()
        self.assertTrue(all(a == b for a, b in calls))

    def test_failing_post_check_is_reported_and_shrunk(self):
        def check(s):
            if len(s) >= 2:
                raise AssertionError("too long")

        prop = simpleStatefulProperty(
            Gen.just([]),
            Gen.just(SimpleAction(lambda s: s.append(1), "Push")),
            num_runs=20,
            max_actions=10,
            seed=1,
            post_check=check,
        )
        with self.assertRaises(PropertyTestError) as ctx:
            prop.go()
        minimal = ctx.exception.minimal_inputs
        self.assertEqual(len(minimal[1]), 2)  # [state, front]
        self.assertEqual(len(minimal), 2)


@needs_free_threading
class TestConcurrentExecution(unittest.TestCase):
    def test_racy_counter_is_detected(self):
        prop = counter_property(
            False, max_concurrency=2, num_runs=20, max_actions=5, seed=7
        )
        with self.assertRaises(PropertyTestError) as ctx:
            prop.go()
        self.assertIn("lost update", str(ctx.exception))
        self.assertIn("Interleaving:", str(ctx.exception))

    def test_locked_counter_passes(self):
        counter_property(
            True, max_concurrency=4, num_runs=20, max_actions=8, seed=7
        ).go()

    def test_exception_in_rear_thread_is_reported(self):
        def boom(_):
            raise RuntimeError("boom in worker")

        prop = simpleStatefulProperty(
            Gen.just(0),
            Gen.just(SimpleAction(boom, "Boom")),
            max_concurrency=2,
            num_runs=1,
            max_actions=2,
        )
        with self.assertRaises(PropertyTestError) as ctx:
            prop.go()
        self.assertIn("boom in worker", str(ctx.exception))

    def test_shrinks_to_two_rear_threads(self):
        prop = counter_property(
            False, max_concurrency=4, num_runs=20, max_actions=5, seed=3
        )
        with self.assertRaises(PropertyTestError) as ctx:
            prop.go()
        minimal = ctx.exception.minimal_inputs
        # [state, front, rear0, rear1, ...]: a lost update needs two threads.
        self.assertEqual(len(minimal) - 2, 2)
        original = ctx.exception.failing_inputs
        self.assertLessEqual(len(minimal[1]), len(original[1]))
        self.assertLessEqual(len(minimal[2]), len(original[2]))

    def test_shrinking_revisits_rears_after_front_shrinks(self):
        # A check-then-act race on an account.  While the front list is still
        # the original one (it changes the starting balance), the rears need a
        # Deposit to overdraw; only once the front is shrunk away can the
        # rears shrink to the two bare Withdraws.  Needs repeated shrink passes.
        class Account:
            def __init__(self):
                self.balance = 100
                self._lock = threading.Lock()

            def withdraw(self, amount):
                if self.balance >= amount:  # check ...
                    time.sleep(0.0005)
                    self.balance -= amount  # ... then act

            def deposit(self, amount):
                with self._lock:
                    self.balance += amount

        withdraw = Gen.int(min_value=1, max_value=100).map(
            lambda n: SimpleAction(lambda a: a.withdraw(n), f"Withdraw({n})")
        )
        deposit = Gen.int(min_value=1, max_value=50).map(
            lambda n: SimpleAction(lambda a: a.deposit(n), f"Deposit({n})")
        )
        prop = simpleStatefulProperty(
            Gen.lazy(Account),
            simpleActionGenOf(Account, withdraw, deposit),
            max_concurrency=3,
            post_check=lambda a: _assert_equal(a.balance >= 0, True),
            num_runs=50,
            max_actions=6,
            seed=1,
        )
        with self.assertRaises(PropertyTestError) as ctx:
            prop.go()
        _, front, *rears = ctx.exception.minimal_inputs
        self.assertEqual(front, [])
        self.assertEqual([len(r) for r in rears], [1, 1])
        self.assertTrue(all(repr(r[0]).startswith("Withdraw") for r in rears))

    def test_state_dependent_factory_with_concurrency(self):
        increment = SimpleAction(lambda c: c.increment(), "Increment")
        prop = simpleStatefulProperty(
            Gen.lazy(lambda: Counter(safe=True)),
            action_gen_factory=lambda state, model: Gen.just(increment),
            max_concurrency=3,
            num_runs=5,
            max_actions=5,
            post_check=lambda c: _assert_equal(c.n, c.expected),
        )
        prop.go()

    def test_gil_reenabled_after_configuration_is_rejected(self):
        # Simulate the GIL coming back after set_max_concurrency().
        import sys
        from unittest import mock

        prop = counter_property(True, max_concurrency=2, num_runs=1)
        with mock.patch.object(sys, "_is_gil_enabled", lambda: True):
            with self.assertRaises(ConcurrencyNotSupportedError):
                prop.go()


class TestActionHooks(unittest.TestCase):
    def test_hooks_wrap_every_action_in_sequential_mode(self):
        events = []
        prop = simpleStatefulProperty(
            Gen.lazy(list),
            Gen.just(SimpleAction(lambda s: s.append(1), "Push")),
            num_runs=1,
            max_actions=5,
            seed=1,
            on_action_start=lambda s, m: events.append(("start", len(s))),
            on_action_end=lambda s, m: events.append(("end", len(s))),
        )
        prop.go()
        starts = [e for e in events if e[0] == "start"]
        ends = [e for e in events if e[0] == "end"]
        self.assertTrue(starts)
        self.assertEqual(len(starts), len(ends))
        # each action is bracketed: end sees one more element than start
        for (_, before), (_, after) in zip(starts, ends):
            self.assertEqual(after, before + 1)

    def test_setters_and_validation(self):
        calls = []
        prop = simpleStatefulProperty(
            Gen.lazy(list), Gen.just(SimpleAction(lambda s: None)), num_runs=1
        )
        prop.set_on_action_start(lambda s, m: calls.append("s"))
        prop.set_on_action_end(lambda s, m: calls.append("e"))
        prop.go()
        self.assertIn("s", calls)
        self.assertIn("e", calls)
        with self.assertRaises(TypeError):
            prop.set_on_action_start("nope")  # type: ignore[arg-type]

    @needs_free_threading
    def test_hooks_run_for_rear_threads_too(self):
        count = [0]
        lock = threading.Lock()

        def bump(s, m):
            with lock:
                count[0] += 1

        prop = simpleStatefulProperty(
            Gen.lazy(list),
            Gen.just(SimpleAction(lambda s: None, "Nop")),
            max_concurrency=3,
            num_runs=1,
            max_actions=4,
            on_action_start=bump,
        )
        prop.go()
        self.assertGreater(count[0], 0)


@needs_free_threading
class TestConcurrencyTimeout(unittest.TestCase):
    def test_deadlocked_worker_is_reported_with_stack(self):
        release = threading.Event()

        def block_in_worker(_state):
            if threading.current_thread() is not threading.main_thread():
                release.wait()  # simulated deadlock, only on worker threads

        prop = simpleStatefulProperty(
            Gen.lazy(list),
            Gen.just(SimpleAction(block_in_worker, "Block")),
            max_concurrency=2,
            num_runs=1,
            max_actions=2,
            concurrency_timeout_ms=200,
            shrink_max_retries=1,
            shrink_timeout_ms=3000,
        )
        try:
            with self.assertRaises(PropertyTestError) as ctx:
                prop.go()
        finally:
            release.set()
        message = str(ctx.exception)
        self.assertIn("possible deadlock", message)
        self.assertIn("running Block", message)
        self.assertIn("block_in_worker", message)

    def test_timeout_error_is_exported(self):
        self.assertTrue(issubclass(ConcurrencyTimeoutError, RuntimeError))

    def test_fast_run_does_not_time_out(self):
        counter_property(
            True,
            max_concurrency=3,
            num_runs=5,
            max_actions=4,
            concurrency_timeout_ms=10_000,
        ).go()


if __name__ == "__main__":
    unittest.main()
