"""The bank holiday mirror: what it holds, keyed by date, and writing a planned change
to it in one transaction.
"""

from __future__ import annotations

from datetime import datetime

from django.db import connection, transaction

from curriculum_api import calendar_holidays
from curriculum_api.catalogue.domain import values as catalogue_values
from curriculum_api.catalogue.infrastructure import database_reads
from curriculum_api.holiday_feed.domain.feed_settings import (
    DIVISION,
    HOLIDAYS_TABLE,
)


def stored_holidays():
    """What the mirror currently holds, keyed by date like the feed."""
    if calendar_holidays.in_use():
        return calendar_holidays.stored_official()
    rows = database_reads.fetch_all(
        f'select * from {database_reads.table_name(HOLIDAYS_TABLE)} where division = %s',
        [DIVISION],
    )
    return {catalogue_values.format_date(row.get('holiday_date')): row for row in rows}


def apply_changes(incoming, added, changed, removed, now=None):
    """Write the plan. One transaction, so the mirror is never half-updated.

    ``removed`` is every date that must no longer be in the mirror: the holidays
    GOV.UK withdrew, *and* the old date of every holiday it moved -- a move is an
    insert of the new date and a delete of the old one, because the date is the
    key. Leaving the old one behind would close a delivery day twice over.
    """
    now = now or datetime.utcnow()
    if calendar_holidays.in_use():
        # The current curriculum database: the mirror is calendar_holidays'
        # england_official rows (see calendar_holidays.apply_official).
        calendar_holidays.apply_official(incoming, added, changed, removed, DIVISION, now=now)
        return
    table = database_reads.table_name(HOLIDAYS_TABLE)
    with transaction.atomic():
        with connection.cursor() as cursor:
            for item in added:
                cursor.execute(
                    f'''insert into {table}
                            (id, division, title, holiday_date, notes, bunting,
                             fetched_at, created_at, updated_at)
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s)''',
                    [
                        item['id'], DIVISION, item['title'], item['date'],
                        item['notes'], item['bunting'], now, now, now,
                    ],
                )
            for item in changed:
                cursor.execute(
                    f'''update {table}
                           set title = %s, notes = %s, bunting = %s,
                               fetched_at = %s, updated_at = %s
                         where division = %s and holiday_date = %s''',
                    [
                        item['title'], item['notes'], item['bunting'], now, now,
                        DIVISION, item['date'],
                    ],
                )
            for item in removed:
                # GOV.UK has taken this date back. Keeping it would go on closing
                # a delivery day the country is open on, which is the one failure
                # this whole mechanism exists to prevent.
                cursor.execute(
                    f'delete from {table} where division = %s and holiday_date = %s',
                    [DIVISION, item['date']],
                )
            # Every date the feed still carries was confirmed today, whether or
            # not anything about it moved -- that is what fetched_at records, and
            # it is what lets the page say when the mirror was last known good.
            dates = sorted(incoming)
            placeholders = ', '.join(['%s'] * len(dates))
            cursor.execute(
                f'''update {table} set fetched_at = %s
                     where division = %s and holiday_date in ({placeholders})''',
                [now, DIVISION, *dates],
            )
