"""Read-only database access: a READ ONLY, REPEATABLE READ transaction with a local statement timeout, and row fetch helpers.

Moved from login/monthly_email_analytics.py unchanged.
"""
from contextlib import contextmanager

from django.db import connections, transaction


DB_ALIAS = "enrolment"
STATEMENT_TIMEOUT_MS = 10000


@contextmanager
def read_only_cursor():
    """Yield a cursor inside a READ ONLY transaction with a statement timeout.

    The transaction is REPEATABLE READ, so every statement of one response sees
    the same snapshot: while n8n is sending, the headline figures, trend,
    programme rows, a table's count and its rows cannot drift apart.
    ``SET LOCAL`` keeps the timeout scoped to this transaction, which matters on
    Neon's transaction pooler where the server connection is shared.

    The isolation level can only be chosen by a transaction's first statement.
    Inside a caller's existing transaction (no view here does that) the access
    mode is still forced to READ ONLY -- PostgreSQL allows that at any point --
    and the snapshot is the caller's.
    """
    connection = connections[DB_ALIAS]
    nested = connection.in_atomic_block
    with transaction.atomic(using=DB_ALIAS):
        with connection.cursor() as cursor:
            if nested:
                cursor.execute("SET TRANSACTION READ ONLY")
            else:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute(f"SET LOCAL statement_timeout = {int(STATEMENT_TIMEOUT_MS)}")
            yield cursor


def _fetch_all(cursor, sql, params=()):
    cursor.execute(sql, list(params))
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _fetch_one(cursor, sql, params=()):
    rows = _fetch_all(cursor, sql, params)
    return rows[0] if rows else {}
