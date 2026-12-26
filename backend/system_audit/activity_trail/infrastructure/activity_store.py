"""The ``activity_events`` table: availability checks, the workspace column, the qualified table name, the retired purge and the workspace SQL clause.

Moved from system_audit/activity.py unchanged.
"""
from curriculum_api import versioning
from django.db import connection
from system_audit.activity_trail.domain.page_workspaces import workspace_roots


ACTIVITY_TABLE = 'activity_events'
#: Legacy purge constants retained for callers; the compatibility hook is inert.
PURGE_INTERVAL_SECONDS = 3600
PURGE_BATCH = 5000
PURGE_MAX_BATCHES = 40
#: Former purge advisory-lock key; no request acquires it now.
PURGE_LOCK_KEY = 7_202_609_240
_PURGE = {}
_AVAILABLE = {}


def activity_available():
    """True when ``curriculum.activity_events`` exists. Cached; a miss is not.

    Deliberately the same shape as ``versioning.history_available``: probed with
    ``to_regclass`` so a missing relation answers NULL rather than raising and
    aborting the surrounding transaction, and a negative answer is not cached,
    because the table is created by hand against Neon and a process that started
    before that SQL ran has to begin recording once it has, without a restart.
    """
    if _AVAILABLE.get('ready'):
        return True
    try:
        with connection.cursor() as cursor:
            if connection.vendor == 'postgresql':
                cursor.execute('select to_regclass(%s) is not null', [f'curriculum.{ACTIVITY_TABLE}'])
            else:
                cursor.execute(
                    "select count(*) = 1 from sqlite_master where type = 'table' and name = %s",
                    [ACTIVITY_TABLE],
                )
            row = cursor.fetchone()
    except Exception:
        return False
    if not (row and row[0]):
        return False
    _AVAILABLE['ready'] = True
    return True


def workspace_column_available():
    """True once ``activity_events.workspace`` exists.

    Same probe shape and the same reason for not caching a miss: the column is
    added by hand against Neon, and a running process must start filling it the
    moment it appears. Until then the workspace is derived from the stored path
    on read, which is correct but cannot be filtered on in SQL.
    """
    if _AVAILABLE.get('workspace'):
        return True
    if not activity_available():
        return False
    try:
        columns = {name.lower() for name in _column_names()}
    except Exception:
        return False
    if 'workspace' not in columns:
        return False
    _AVAILABLE['workspace'] = True
    return True


def _column_names():
    with connection.cursor() as cursor:
        if connection.vendor == 'postgresql':
            cursor.execute(
                'select column_name from information_schema.columns '
                'where table_schema = %s and table_name = %s',
                ['curriculum', ACTIVITY_TABLE],
            )
            return [row[0] for row in cursor.fetchall()]
        cursor.execute(f'pragma table_info("{ACTIVITY_TABLE}")')
        return [row[1] for row in cursor.fetchall()]


def reset_availability():
    _AVAILABLE.pop('ready', None)
    _AVAILABLE.pop('workspace', None)


def table():
    return versioning.qualified(ACTIVITY_TABLE)


def purge_expired_activity():
    """Compatibility hook: retain all activity history.

    Report windows restrict reads only. History deletion requires a separately
    approved maintenance operation; recording a new event must never purge it.
    """
    return 0


def workspace_clause(workspace, alias=''):
    """SQL fragment + params restricting rows to one workspace.

    Two readings, because the column is added by hand and a process may be
    running before it exists:

    * With the column, an equality test that rides its index.
    * Without it, a path prefix test. Correct for every workspace whose routes
      all sit under one prefix, which is all of them except ``platform`` and the
      handful of aliased roots -- so those are matched by listing their prefixes
      rather than by pretending one prefix covers them.
    """
    if not workspace:
        return '', []
    prefix = f'{alias}.' if alias else ''
    if workspace_column_available():
        return f'{prefix}workspace = %s', [workspace]
    roots = workspace_roots(workspace)
    if not roots:
        return '1 = 0', []
    clauses = []
    params = []
    for root in roots:
        clauses.append(f'({prefix}path = %s or {prefix}path like %s)')
        params.extend([root, f'{root}/%'])
    return '(' + ' or '.join(clauses) + ')', params
