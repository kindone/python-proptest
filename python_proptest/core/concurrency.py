"""
Concurrency support for stateful testing.

Concurrent stateful testing runs several *rear* action lists on worker threads
against one shared (state, model) pair, after a sequential *front* list has
run on the calling thread.  It is only supported on free-threaded CPython
(PEP 703) with the GIL disabled, where threads really run in parallel.
"""

import sys
import sysconfig
import threading
import time
import traceback
from typing import Any, Callable, List, Optional, Sequence, Tuple


class ConcurrencyNotSupportedError(RuntimeError):
    """Raised when concurrent stateful testing is requested on an unsupported interpreter."""


def is_free_threaded() -> bool:
    """Return True if running on a free-threaded CPython build with the GIL disabled.

    The GIL can be re-enabled at runtime (e.g. by importing an extension module
    that does not declare free-threading support), so this is evaluated on
    every call rather than cached.
    """
    if not sysconfig.get_config_var("Py_GIL_DISABLED"):
        return False
    is_gil_enabled = getattr(sys, "_is_gil_enabled", None)
    if is_gil_enabled is None:
        return False
    return not is_gil_enabled()


def require_free_threaded(feature: str = "concurrent stateful testing") -> None:
    """Raise :class:`ConcurrencyNotSupportedError` unless the GIL is disabled."""
    if is_free_threaded():
        return
    if sysconfig.get_config_var("Py_GIL_DISABLED"):
        reason = (
            "this is a free-threaded build, but the GIL is currently enabled "
            "(set PYTHON_GIL=0, or check for imported extension modules that "
            "re-enable it)"
        )
    else:
        reason = "this interpreter is not a free-threaded build"
    raise ConcurrencyNotSupportedError(
        f"{feature} requires free-threaded Python (3.13t or later) with the GIL "
        f"disabled, but {reason}: {sys.version.split()[0]}"
    )


class ConcurrencyTimeoutError(RuntimeError):
    """Raised when worker threads do not finish within ``concurrency_timeout_ms``.

    The message lists the stack of every still-running worker, which usually
    points straight at the deadlock or livelock.  Python cannot kill threads,
    so the stuck workers are left running as daemon threads.
    """


FRONT_THREAD_ID = -1


class ConcurrentTestDump:
    """Records action start/end events so a failing interleaving can be shown."""

    def __init__(self, front_names: Sequence[str] = ()) -> None:
        self.front_names = list(front_names)
        # (timestamp_ns, thread_id, "start" | "end", action name).
        # list.append is thread-safe, so workers can record without a lock.
        self._events: List[Tuple[int, int, str, str]] = []

    def mark(self, thread_id: int, kind: str, name: str) -> None:
        self._events.append((time.perf_counter_ns(), thread_id, kind, name))

    def running_action(self, thread_id: int) -> Optional[str]:
        """Return the action a thread started but has not finished, if any."""
        current: Optional[str] = None
        for _, tid, kind, name in sorted(self._events):
            if tid != thread_id:
                continue
            current = name if kind == "start" else None
        return current

    def render(self) -> str:
        parts = list(self.front_names)
        for _, thread_id, kind, name in sorted(self._events):
            parts.append(f"thr{thread_id} {name} {kind}")
        return " -> ".join(parts)


def run_rear_threads(
    state: Any,
    model: Any,
    rear_lists: Sequence[Sequence[Any]],
    run_action: Callable[[Any, Any, Any], None],
    dump: ConcurrentTestDump,
    timeout_ms: Optional[int] = None,
) -> None:
    """Run each rear action list on its own thread, started together by a barrier.

    The first exception raised by any worker is re-raised after all workers
    have finished.  If ``timeout_ms`` is given and the workers have not all
    finished by then, :class:`ConcurrencyTimeoutError` is raised with the
    stacks of the workers that are still running.
    """
    count = len(rear_lists)
    if count == 0:
        return

    barrier = threading.Barrier(count)
    lock = threading.Lock()
    errors: List[BaseException] = []

    def worker(index: int) -> None:
        try:
            barrier.wait()
            for action in rear_lists[index]:
                name = repr(action)
                dump.mark(index, "start", name)
                run_action(action, state, model)
                dump.mark(index, "end", name)
        except BaseException as exc:  # noqa: BLE001 - reported to the caller
            with lock:
                errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=(i,), daemon=True) for i in range(count)
    ]
    for thread in threads:
        thread.start()
    deadline = None if timeout_ms is None else time.monotonic() + timeout_ms / 1000.0
    for thread in threads:
        remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
        thread.join(remaining)
    stuck = [i for i, thread in enumerate(threads) if thread.is_alive()]
    if stuck:
        frames = sys._current_frames()
        parts = []
        for i in stuck:
            ident = threads[i].ident
            frame = frames.get(ident) if ident is not None else None
            stack = (
                "".join(traceback.format_stack(frame)) if frame else "  <no frame>\n"
            )
            running = dump.running_action(i)
            parts.append(f"thread {i} (running {running or 'nothing yet'}):\n{stack}")
        raise ConcurrencyTimeoutError(
            f"{len(stuck)} worker thread(s) still running after {timeout_ms} ms "
            f"(possible deadlock):\n" + "\n".join(parts)
        )
    if errors:
        raise errors[0]
