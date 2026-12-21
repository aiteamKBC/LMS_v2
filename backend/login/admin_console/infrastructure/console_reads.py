"""Raw reads on the enrolment connection, isolated in a savepoint when already inside a transaction.

Moved from login/platform_admin.py unchanged.
"""
from django.db import DatabaseError, connections, transaction


def _scalars(sql, params=None):
    """Run one statement of scalar subqueries and return it as a dict."""
    with connections["enrolment"].cursor() as cur:
        cur.execute(sql, params or [])
        cols = [c[0] for c in cur.description]
        row = cur.fetchone()
    return dict(zip(cols, row)) if row else {}


def _rows(sql, params=None):
    with connections["enrolment"].cursor() as cur:
        cur.execute(sql, params or [])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def _isolated_database_call(callback):
    """Run ``callback`` without letting one failed optional query poison others.

    PostgreSQL only leaves the connection in an aborted state when the failed
    statement belongs to an open transaction. Django's normal request path is
    autocommit, where adding ``atomic`` would create a redundant BEGIN/COMMIT
    pair (two remote round trips) for every small dashboard query. Tests and
    any explicitly atomic caller still need a savepoint, so retain it there.
    """
    if connections["enrolment"].in_atomic_block:
        with transaction.atomic(using="enrolment"):
            return callback()
    return callback()


def _scalars_or_raise(sql, params=None):
    """Run ``_scalars`` in an existing transaction's savepoint when required.

    Used where a failure is worth surfacing (the login schema is this app's own —
    if it is missing, saying so beats showing zeros) but must still leave the
    connection usable for the rest of the request.
    """
    return _isolated_database_call(lambda: _scalars(sql, params))


def _optional_scalars(sql, params=None):
    """``_scalars`` that yields {} instead of raising when the tables are missing.

    The curriculum and Learner schemas are populated by separate provisioning
    steps. A console that 500s because a cohort table has not been created yet
    is worse than one that shows the counts it does have, so a failure here
    degrades to "unavailable" and the caller omits those cards.

    If the caller already has a transaction (notably Django ``TestCase``),
    ``_isolated_database_call`` opens a savepoint so one missing table cannot
    abort every later query. Normal autocommit requests need no extra wrapper.
    """
    try:
        return _isolated_database_call(lambda: _scalars(sql, params))
    except DatabaseError:
        return {}


def _optional_rows(sql, params=None):
    """Run ``_rows`` safely, degrading to ``(error, [])`` on failure.

    Returns ``(error, rows)``. Same reasoning as ``_optional_scalars``: a table
    that has not been provisioned is a deployment fact, not a request failure,
    and answering 200-with-nothing lets the console say "this deployment has no
    document store" instead of showing the operator a generic 502.
    """
    try:
        return None, _isolated_database_call(lambda: _rows(sql, params))
    except DatabaseError as exc:
        return str(exc), []
