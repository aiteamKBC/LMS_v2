"""Request-local time budget for explicit imported Review resource checks."""
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic


_deadline = ContextVar('coach_imported_graph_read_deadline', default=None)


@contextmanager
def graph_read_budget(seconds):
    token = _deadline.set(monotonic() + seconds)
    try:
        yield
    finally:
        _deadline.reset(token)


def remaining_graph_read_budget():
    deadline = _deadline.get()
    return None if deadline is None else max(0.0, deadline - monotonic())
