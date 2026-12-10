"""Timeout accounting for parent tool calls made by a script."""

from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from threading import Event, Lock, Thread
from time import monotonic

from backend.tools.envelope import make_envelope


class ToolClock:
    def __init__(self):
        self.started = monotonic()
        self.paused_at = None
        self.paused_total = 0.0
        self.lock = Lock()
        self.expired = Event()

    def elapsed(self):
        with self.lock:
            now = self.paused_at if self.paused_at is not None else monotonic()
            return now - self.started - self.paused_total


_tool_clock = ContextVar("script_tool_clock", default=None)


@contextmanager
def pause_for_approval():
    clock = _tool_clock.get()
    if clock is None or clock.paused_at is not None:
        yield
        return
    with clock.lock:
        clock.paused_at = monotonic()
    try:
        yield
    finally:
        with clock.lock:
            clock.paused_total += monotonic() - clock.paused_at
            clock.paused_at = None


def script_tool_expired():
    clock = _tool_clock.get()
    return clock is not None and clock.expired.is_set()


def run_with_tool_budget(execute, per_tool_seconds, remaining_seconds):
    """Return the envelope and elapsed time, excluding approval waits."""
    clock = ToolClock()
    completed = Event()
    result = None
    limit = min(per_tool_seconds, remaining_seconds)

    def work():
        nonlocal result
        token = _tool_clock.set(clock)
        try:
            result = execute()
        except Exception as exc:
            result = make_envelope(500, str(exc))
        finally:
            _tool_clock.reset(token)
            completed.set()

    # Synchronous tools may lack cancellation. A timed-out worker is detached,
    # and the script receives an error without waiting for that worker to exit.
    context = copy_context()
    Thread(target=context.run, args=(work,), daemon=True).start()
    while True:
        elapsed = clock.elapsed()
        if elapsed >= limit:
            clock.expired.set()
            scope = "overall script" if remaining_seconds <= per_tool_seconds else "tool call"
            return make_envelope(408, f"Exceeded {scope} time limit"), elapsed
        if completed.wait(min(0.01, limit - elapsed)):
            elapsed = clock.elapsed()
            if elapsed < limit:
                return result, elapsed
