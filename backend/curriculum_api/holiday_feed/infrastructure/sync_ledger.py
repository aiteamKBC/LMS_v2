"""The ledger of GOV.UK checks: recording one, reading the recent ones back, when the
feed was last read, and provisioning the ledger table for SQLite.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime

from django.db import connection

from curriculum_api import calendar_holidays
from curriculum_api.catalogue.domain import hierarchy_dates
from curriculum_api.catalogue.domain import values as catalogue_values
from curriculum_api.catalogue.infrastructure import database_reads
from curriculum_api.holiday_feed.domain.feed_changes import as_datetime
from curriculum_api.holiday_feed.domain.feed_settings import (
    HOLIDAYS_TABLE,
    SYNCS_TABLE,
)

logger = logging.getLogger('curriculum_api.catalogue.application.england_holidays')


def record_sync(summary):
    """Record the check. Best effort: a sync is not lost for want of a log.

    The ledger table is provisioned by
    sql/2026-09-14_curriculum_england_holiday_syncs.sql. An environment that has
    not applied it yet still syncs -- it just cannot yet say what changed.
    """
    if not database_reads.table_exists(SYNCS_TABLE):
        return False
    changes = {
        'added': summary.get('added') or [],
        'changed': summary.get('changed') or [],
        'moved': summary.get('moved') or [],
        'withdrawn': summary.get('withdrawn') or [],
        'agedOut': summary.get('agedOut') or [],
    }
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f'''insert into {database_reads.table_name(SYNCS_TABLE)}
                        (id, checked_at, source, status, feed_count,
                         added_count, changed_count, added, changed, message)
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)''',
                [
                    uuid.uuid4().hex,
                    summary.get('checkedAt') or datetime.utcnow().isoformat(),
                    summary.get('source') or 'auto',
                    summary.get('status') or 'ok',
                    summary.get('feedCount') or 0,
                    len(changes['added']),
                    # One "changed" count covering everything that was not a
                    # plain addition, so a reader of the table alone still sees
                    # that something moved.
                    len(changes['changed']) + len(changes['moved']) + len(changes['withdrawn']),
                    json.dumps(changes['added']),
                    json.dumps({
                        'changed': changes['changed'],
                        'moved': changes['moved'],
                        'withdrawn': changes['withdrawn'],
                        'agedOut': changes['agedOut'],
                    }),
                    catalogue_values.clean_str(summary.get('message')),
                ],
            )
        return True
    except Exception:
        logger.warning('Could not record the GOV.UK bank holiday check.', exc_info=True)
        return False


def serialize_sync_row(row):
    """One recorded check, in the shape the England Holidays page reads."""
    detail = catalogue_values.parse_json_value(row.get('changed'), {}) or {}
    if isinstance(detail, list):
        # Rows written before the detail column carried the four buckets.
        detail = {'changed': detail}
    return {
        'id': catalogue_values.clean_str(row.get('id')),
        'checkedAt': hierarchy_dates.format_created_at(row.get('checked_at')),
        'source': catalogue_values.clean_str(row.get('source')),
        'status': catalogue_values.clean_str(row.get('status')) or 'ok',
        'feedCount': catalogue_values.parse_int(row.get('feed_count')),
        'added': catalogue_values.parse_json_value(row.get('added'), []) or [],
        'changed': detail.get('changed') or [],
        'moved': detail.get('moved') or [],
        'withdrawn': detail.get('withdrawn') or [],
        'agedOut': detail.get('agedOut') or [],
        'message': catalogue_values.clean_str(row.get('message')),
    }


def recent_syncs(limit=20):
    """The most recent checks, newest first."""
    if not database_reads.table_exists(SYNCS_TABLE):
        return []
    try:
        rows = database_reads.fetch_all(
            f'''select * from {database_reads.table_name(SYNCS_TABLE)}
                 order by checked_at desc
                 limit %s''',
            [max(1, int(limit))],
        )
    except Exception:
        logger.warning('Could not read the GOV.UK bank holiday check log.', exc_info=True)
        return []
    return [serialize_sync_row(row) for row in rows]


def last_successful_check():
    """When GOV.UK was last read successfully, or ``None``.

    Falls back to the newest ``fetched_at`` on the holidays themselves, so an
    environment that has the mirror but not the ledger yet -- or one seeded
    straight from the SQL file -- is not treated as never checked.
    """
    if database_reads.table_exists(SYNCS_TABLE):
        rows = database_reads.fetch_all(
            f'''select max(checked_at) as checked_at
                  from {database_reads.table_name(SYNCS_TABLE)}
                 where status = %s''',
            ['ok'],
        )
        stamp = as_datetime(rows[0].get('checked_at') if rows else None)
        if stamp:
            return stamp
    if calendar_holidays.in_use():
        return as_datetime(calendar_holidays.last_fetched())
    if not database_reads.table_exists(HOLIDAYS_TABLE):
        return None
    rows = database_reads.fetch_all(
        f'select max(fetched_at) as fetched_at from {database_reads.table_name(HOLIDAYS_TABLE)}'
    )
    return as_datetime(rows[0].get('fetched_at') if rows else None)


def last_check():
    """When GOV.UK was last *attempted*, successfully or not."""
    if not database_reads.table_exists(SYNCS_TABLE):
        return last_successful_check()
    rows = database_reads.fetch_all(
        f'select max(checked_at) as checked_at from {database_reads.table_name(SYNCS_TABLE)}'
    )
    return as_datetime(rows[0].get('checked_at') if rows else None) or last_successful_check()


def provision_sync_table():
    """Mirror of sql/2026-09-14_curriculum_england_holiday_syncs.sql for SQLite.

    Schema is migration-owned in production; this exists so the test runner and
    local development have the ledger without running the SQL file by hand.
    """
    with connection.cursor() as cursor:
        if connection.vendor == 'postgresql':
            cursor.execute(f'create schema if not exists {database_reads.quote_ident(database_reads.CURRICULUM_SCHEMA)}')
        cursor.execute(f'''
            create table if not exists {database_reads.table_name(SYNCS_TABLE)} (
                id varchar(64) primary key,
                checked_at timestamp not null default current_timestamp,
                source varchar(32) not null default 'auto',
                status varchar(32) not null default 'ok',
                feed_count integer not null default 0,
                added_count integer not null default 0,
                changed_count integer not null default 0,
                added text not null default '[]',
                changed text not null default '[]',
                message text not null default ''
            )
        ''')
