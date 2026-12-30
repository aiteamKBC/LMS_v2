"""Which curriculum tables and columns exist, cached per process; quoted table names.

Moved from quiz_api/views.py unchanged; logs on the views channel as before.
"""
import logging

from django.db import DatabaseError, connection

logger = logging.getLogger('quiz_api.views')


_TABLE_EXISTS_CACHE = set()
_COLUMN_EXISTS_CACHE = set()


def _quote_ident(value):
    return '"' + str(value).replace('"', '""') + '"'


def _curriculum_table_name(table):
    return f'curriculum.{_quote_ident(table)}'


def _curriculum_table_exists(table):
    # Cached like curriculum_api.views.table_exists: the list endpoints ask the
    # same question hundreds of times per request. Only "exists" is cached, so a
    # table created later is still found and a failed probe is retried.
    if table in _TABLE_EXISTS_CACHE:
        return True
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                select 1
                from information_schema.tables
                where table_schema = 'curriculum'
                  and table_name = %s
                limit 1
                """,
                [table],
            )
            exists = bool(cursor.fetchone())
    except DatabaseError:
        logger.exception("quiz_api _curriculum_table_exists: database read failed")
        raise
    if exists:
        _TABLE_EXISTS_CACHE.add(table)
    return exists


def _curriculum_column_exists(table, column):
    if (table, column) in _COLUMN_EXISTS_CACHE:
        return True
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                select 1
                from information_schema.columns
                where table_schema = 'curriculum'
                  and table_name = %s
                  and column_name = %s
                limit 1
                """,
                [table, column],
            )
            exists = bool(cursor.fetchone())
    except DatabaseError:
        logger.exception("quiz_api _curriculum_column_exists: database read failed")
        raise
    if exists:
        _COLUMN_EXISTS_CACHE.add((table, column))
    return exists


def _first_existing_curriculum_table(*tables):
    return next((table for table in tables if _curriculum_table_exists(table)), "")


_COLUMN_TYPE_CACHE = {}


def _curriculum_column_type(table, column):
    """information_schema data_type of a curriculum column ('' if unknown)."""
    if connection.vendor != "postgresql":
        return "text"
    key = (table, column)
    if key not in _COLUMN_TYPE_CACHE:
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select data_type from information_schema.columns "
                    "where table_schema = 'curriculum' and table_name = %s and column_name = %s limit 1",
                    [table, column],
                )
                row = cursor.fetchone()
        except DatabaseError:
            logger.exception("quiz_api column type lookup: database read failed")
            raise
        _COLUMN_TYPE_CACHE[key] = (row[0] if row else "") or ""
    return _COLUMN_TYPE_CACHE[key]
