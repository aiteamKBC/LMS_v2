"""What the database holds: cached table columns, connection reachability, table references and revision boundaries."""

from __future__ import annotations

from django.conf import settings
from django.db import connection
from system_audit.timestamp_history.domain.feed_values import _as_moment
from system_audit.timestamp_history.domain.source_catalogue import CURRICULUM_SCHEMA
from system_audit.timestamp_history.domain.sql_text import quote_ident


_COLUMNS_CACHE = {}
_BOUNDARY_CACHE = {}


def reset_catalogue():
    """Forget what was learnt about the tables. Tests create and drop them."""
    _COLUMNS_CACHE.clear()
    _BOUNDARY_CACHE.clear()


def _cache_key(source):
    return (connection.vendor, source.schema.lower(), source.table.lower())


def _sqlite_columns(source):
    schema = '' if source.schema == CURRICULUM_SCHEMA else f'{quote_ident(source.schema)}.'
    try:
        with connection.cursor() as cursor:
            cursor.execute(f'pragma {schema}table_info({quote_ident(source.table)})')
            return [row[1] for row in cursor.fetchall()]
    except Exception:
        # An unattached schema is a table that is not there.
        return []


def table_columns(sources):
    """``{source: {lowercase name: real name}}`` for every source that exists.

    One catalogue query for all of them on PostgreSQL -- a request reading fifty
    tables must not make fifty round trips to ask whether they are there. A table
    that exists is remembered; one that does not is asked about again next time,
    so a table created after start-up is picked up without a restart.
    """
    found = {}
    missing = []
    for source in sources:
        cached = _COLUMNS_CACHE.get(_cache_key(source))
        if cached:
            found[source] = cached
        else:
            missing.append(source)
    if not missing:
        return found

    if connection.vendor == 'postgresql':
        pairs = sorted({(source.schema, source.table) for source in missing})
        placeholders = ', '.join(['(%s, %s)'] * len(pairs))
        params = [part for pair in pairs for part in pair]
        rows = {}
        with connection.cursor() as cursor:
            cursor.execute(
                'select table_schema, table_name, column_name from information_schema.columns '
                f'where (table_schema, table_name) in ({placeholders})',
                params,
            )
            for schema, table, column in cursor.fetchall():
                rows.setdefault((schema, table), []).append(column)
        for source in missing:
            columns = rows.get((source.schema, source.table)) or []
            if columns:
                mapping = {column.lower(): column for column in columns}
                _COLUMNS_CACHE[_cache_key(source)] = mapping
                found[source] = mapping
        return found

    for source in missing:
        columns = _sqlite_columns(source)
        if columns:
            found[source] = {column.lower(): column for column in columns}
    return found


def _same_database(alias):
    """Whether an alias is the connection this reading queries.

    In every deployment so far the enrolment and audit aliases are the same
    database as ``default``, which is what lets one statement read all of them.
    A deployment that split one off would otherwise be read through the wrong
    connection -- so such a source is reported unreadable instead.
    """
    if alias == 'default':
        return True
    databases = settings.DATABASES
    if alias not in databases:
        return False
    mine, theirs = databases['default'], databases[alias]
    if (theirs.get('TEST') or {}).get('MIRROR') == 'default':
        return True
    def where(config):
        # An unset port is the engine's default one; production's aliases spell
        # the same port both ways.
        port = str(config.get('PORT') or '')
        if not port and 'postgresql' in str(config.get('ENGINE') or ''):
            port = '5432'
        return (str(config.get('ENGINE') or ''), str(config.get('HOST') or ''), port, str(config.get('NAME') or ''))

    return where(mine) == where(theirs)


def table_ref(source):
    if source.schema == CURRICULUM_SCHEMA and connection.vendor != 'postgresql':
        return quote_ident(source.table)
    return f'{quote_ident(source.schema)}.{quote_ident(source.table)}'


def revision_boundaries(entities):
    """``{entity: first revision's moment, or None}`` for each record type.

    The boundary between the two readings, decided per record type from the log
    itself rather than from a date written down here: types started being
    recorded on different days, and some have not been recorded yet.

    The earliest revision is the safe line. Before it the log holds nothing of
    that type, so a recovered event there cannot be one the log also shows.
    After it a save the log missed is lost rather than shown twice -- the log
    is the authority, and a timestamp is never allowed to talk over it.

    One statement, one index probe per type on ``(entity_type, created_at)``. A
    found boundary is remembered: it can only move later if revisions are
    deleted, and a remembered earlier one then still recovers nothing the log
    holds. A type with no revision yet is asked about again on the next read.
    """
    from curriculum_api import versioning
    entities = sorted({entity for entity in entities if entity})
    found = {entity: _BOUNDARY_CACHE[entity] for entity in entities if entity in _BOUNDARY_CACHE}
    missing = [entity for entity in entities if entity not in found]
    if missing:
        table = versioning.qualified(versioning.REVISIONS_TABLE)
        sql = ' union all '.join(
            [f'select %s as entity, (select min(created_at) from {table} where entity_type = %s) as boundary']
            * len(missing)
        )
        with connection.cursor() as cursor:
            cursor.execute(sql, [part for entity in missing for part in (entity, entity)])
            for entity, boundary in cursor.fetchall():
                boundary = _as_moment(boundary)
                if boundary is not None:
                    _BOUNDARY_CACHE[entity] = boundary
                found[entity] = boundary
    return found


def _sql_moment(value):
    """A boundary as a query parameter: aware for Postgres, naive UTC for sqlite,
    which stores its stamps as naive text and would compare an offset as text."""
    from datetime import timezone
    if connection.vendor == 'postgresql':
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
