import contextvars
import logging
import time
from contextlib import ExitStack, contextmanager

from django.conf import settings
from django.db import connections


logger = logging.getLogger('performance')

# Per-request measurement state, set only while PERFORMANCE_DIAGNOSTICS is on.
# ``stage()`` is a no-op otherwise, so hot paths can name their phases freely.
_REQUEST_STATE = contextvars.ContextVar('performance_request_state', default=None)


@contextmanager
def stage(name):
    """Time one named phase of a request and the SQL it issued.

    The phase appears as its own entry in the Server-Timing header
    (``name;dur=ms;desc="N queries, X ms db"``), so DevTools shows where a slow
    endpoint spends its time without anyone timing against a database.
    """
    state = _REQUEST_STATE.get()
    if state is None:
        yield
        return
    started = time.perf_counter()
    queries_before = state['queries']
    database_before = state['db_ms']
    try:
        yield
    finally:
        state['stages'].append((
            name,
            (time.perf_counter() - started) * 1000,
            state['queries'] - queries_before,
            state['db_ms'] - database_before,
        ))


class PerformanceTimingMiddleware:
    """Measure request and SQL time when PERFORMANCE_DIAGNOSTICS is enabled."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not getattr(settings, 'PERFORMANCE_DIAGNOSTICS', False):
            return self.get_response(request)

        state = {'queries': 0, 'db_ms': 0.0, 'stages': []}

        def measure_query(execute, sql, params, many, context):
            started = time.perf_counter()
            try:
                return execute(sql, params, many, context)
            finally:
                state['queries'] += 1
                state['db_ms'] += (time.perf_counter() - started) * 1000

        started = time.perf_counter()
        token = _REQUEST_STATE.set(state)
        try:
            with ExitStack() as stack:
                for database in connections.all():
                    stack.enter_context(database.execute_wrapper(measure_query))
                response = self.get_response(request)
        finally:
            _REQUEST_STATE.reset(token)

        query_count = state['queries']
        database_ms = state['db_ms']
        total_ms = (time.perf_counter() - started) * 1000
        application_ms = max(0.0, total_ms - database_ms)
        # Production headers are exposed only to explicitly allowlisted signed-
        # in diagnostic accounts. A browser header cannot opt itself in.
        from system_audit.performance import diagnostic_account_allowed
        diagnostic_account = diagnostic_account_allowed(getattr(request, 'login_account', None))
        if settings.DEBUG or diagnostic_account:
            response['Server-Timing'] = (
                f'db;dur={database_ms:.1f};desc="{query_count} queries", '
                f'app;dur={application_ms:.1f}, total;dur={total_ms:.1f}'
                + ''.join(
                    f', {name};dur={duration:.1f};desc="{queries} queries, {db:.0f} ms db"'
                    for name, duration, queries, db in state['stages']
                )
            )
            response['X-DB-Query-Count'] = str(query_count)
            # Payload bytes are part of the uncached endpoint inventory. Never
            # materialise a streaming response merely to measure it.
            if not getattr(response, 'streaming', False):
                response['X-Response-Bytes'] = str(len(response.content))
        if diagnostic_account:
            response['X-LMS-Performance-Diagnostic'] = '1'

        threshold = getattr(settings, 'SLOW_REQUEST_THRESHOLD_MS', 750)
        if total_ms >= threshold:
            logger.warning(
                'Slow request method=%s path=%s status=%s total_ms=%.1f db_ms=%.1f queries=%s',
                request.method,
                request.path,
                response.status_code,
                total_ms,
                database_ms,
                query_count,
            )
        return response
