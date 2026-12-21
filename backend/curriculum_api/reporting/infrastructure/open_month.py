"""Refuse Activity Log writes into a signed month, using the canonical learner policy."""
import re

from django.db import connection


def table(name, schema='Learner'):
    return f'"{schema}"."{name}"' if connection.vendor == 'postgresql' else f'"{name}"'


def query(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        if cursor.description is None:
            return []
        keys = [col[0] for col in cursor.description]
        return [dict(zip(keys, row)) for row in cursor.fetchall()]


def require_open_month(owner, month, *, read=None, name=None):
    """Raise ServiceError when the month is signed; read/name adapt the connection and table names."""
    from learner_api.manual_time_corrections import require_open_month as protect
    read, name = read or query, name or table

    def adapted(sql, params):
        return read(re.sub(r'"Learner"\.(\w+)', lambda match: name(match.group(1)), sql), params)
    return protect(owner, month, query=adapted)
