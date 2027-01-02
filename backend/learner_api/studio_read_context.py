"""Private facts and continuations, owned by one Studio read request only."""
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
from functools import wraps

_current = ContextVar('studio_read_request', default=None)


@contextmanager
def studio_read_scope():
    if _current.get() is not None:
        yield _current.get()
        return
    state = {'plans': {}, 'eligibility': {}}
    token = _current.set(state)
    try:
        yield state
    finally:
        try:
            for plan in state['plans'].values():
                plan.close()
        finally:
            _current.reset(token)


def current_studio_read():
    return _current.get()


def read_batch(connection, statements):
    """Pipeline independent SELECTs without changing types, SQL or ownership."""
    with ExitStack() as stack:
        cursors = [stack.enter_context(connection.cursor()) for _ in statements]
        # Each execute still uses Django's wrappers (including read-only guards).
        with connection.wrap_database_errors, connection.connection.pipeline():
            for cursor, (sql, params) in zip(cursors, statements):
                cursor.execute(sql, params)
        return [[dict(zip([column[0] for column in cursor.description], row))
                 for row in cursor.fetchall()] for cursor in cursors]


def studio_dashboard_read(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        if kwargs.get('home_projection') or kwargs.get('selection_only'):
            with studio_read_scope():
                return function(*args, **kwargs)
        return function(*args, **kwargs)
    return wrapped
