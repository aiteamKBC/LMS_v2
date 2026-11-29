"""Atomic country/year persistence on one alias and the existing advisory lock.

NEW 3C.5 status contract: pending is transaction-local, not separately committed.
A savepoint rolls back the proposed snapshot/identities on failure; only safe
failure metadata commits. Cooperative success/failure writers use this lock.
External writers ignoring it are not coordinated by this application protocol.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import re
from django.db import DatabaseError, transaction

from ..domain.international_holidays import InvalidHolidayResponse, canonical_holiday_id, plan_country_holidays
from .country_calendar_reads import CalendarUnavailable, _stamp, cache_status
from .holiday_store import apply_country_holidays, country_sync_identities


class RecordedSyncFailure(CalendarUnavailable):
    """Failure metadata already handled under the attempt's lock."""
    def __init__(self, message, row):
        super().__init__(message)
        self.row = row


def _safe_error(error):
    if not isinstance(error, (CalendarUnavailable, InvalidHolidayResponse)):
        return 'Country calendar synchronization failed; saved data was retained.'
    message = str(error)
    # Never persist transport URLs, credential assignments, or bearer tokens.
    message = re.sub(r'https?://\S+|(?:api[_-]?key|password|token|secret)\s*[=:]\s*\S+|Bearer\s+\S+',
                     '[redacted]', message, flags=re.IGNORECASE)
    return message[:500]


def _row(cursor):
    values = cursor.fetchone()
    return dict(zip([column[0] for column in cursor.description], values)) if values is not None else None


@contextmanager
def locked_calendar(key, *, connection):
    if connection.vendor != 'postgresql':
        raise CalendarUnavailable('Country calendar synchronization requires PostgreSQL locking.')
    with transaction.atomic(using=connection.alias):
        with connection.cursor() as cursor:
            cursor.execute('select pg_advisory_xact_lock(hashtext(%s))', ['holiday-calendar:' + key])
            cursor.execute('SELECT * FROM curriculum.country_holiday_calendars WHERE id = %s FOR UPDATE', [key])
            row = _row(cursor)
        yield row


def synchronize(country, year, *, force, connection, fetch_holidays, invalidate):
    key = f'{country}:{year}'
    failure = None
    with locked_calendar(key, connection=connection) as existing:
        if existing and (existing['country'] != country or existing['year'] != year
                         or existing['provider'] != 'calendarific'):
            raise CalendarUnavailable('Country calendar ownership or provider conflicts with this request.')
        if existing and not force and not cache_status(existing)['due']:
            return existing
        attempted = datetime.now(timezone.utc)
        with connection.cursor() as cursor:
            if existing:
                cursor.execute("""UPDATE curriculum.country_holiday_calendars
                    SET sync_status='pending',last_attempt_at=%s WHERE id=%s""", [attempted, key])
            else:
                cursor.execute("""INSERT INTO curriculum.country_holiday_calendars
                    (id,country,year,provider,last_attempt_at,sync_status)
                    VALUES (%s,%s,%s,'calendarific',%s,'pending')""", [key, country, year, attempted])
        try:
            with transaction.atomic(using=connection.alias):
                holidays = fetch_holidays(country, year)
                source_ids = [item['id'] for item in holidays]
                candidates = [canonical_holiday_id('country_official', identity) for identity in source_ids]
                identities = country_sync_identities(key, source_ids, candidates, connection=connection)
                saved = existing['holidays'] if existing else []
                if isinstance(saved, str):
                    saved = json.loads(saved)
                planned = plan_country_holidays(holidays, identities, saved, country=country, calendar_id=key)
                succeeded = datetime.now(timezone.utc)
                apply_country_holidays(planned, country, key, succeeded, connection=connection)
                with connection.cursor() as cursor:
                    cursor.execute("""UPDATE curriculum.country_holiday_calendars SET holidays=%s::jsonb,
                        fetched_at=%s,last_error='',sync_status='synced' WHERE id=%s RETURNING *""",
                        [json.dumps(holidays), succeeded, key])
                    row = _row(cursor)
        except (CalendarUnavailable, InvalidHolidayResponse, DatabaseError, ValueError) as error:
            message = _safe_error(error)
            with connection.cursor() as cursor:
                cursor.execute("""UPDATE curriculum.country_holiday_calendars
                    SET sync_status='failed',last_error=%s WHERE id=%s RETURNING *""", [message, key])
                row = _row(cursor)
            failure = RecordedSyncFailure(message, row)
        transaction.on_commit(invalidate, using=connection.alias)
    # Raise after commit so failure metadata survives; an enclosing transaction
    # can still roll the entire attempt back, including its cache callback.
    if failure is not None:
        raise failure from None
    return row


def record_failure(observed, error, *, connection, invalidate):
    """API compatibility; never let delayed failures replace newer attempts."""
    message = _safe_error(error)
    if isinstance(error, RecordedSyncFailure):
        return {**cache_status(error.row), 'status': 'error', 'message': message}
    with locked_calendar(observed['id'], connection=connection) as current:
        if current is None:
            raise CalendarUnavailable('The country calendar no longer exists.')
        owns_calendar = (current['provider'] == 'calendarific'
                         and current['id'] == f"{current['country']}:{current['year']}")
        if owns_calendar and all(_stamp(current.get(field)) == _stamp(observed.get(field))
                                 for field in ('fetched_at', 'last_attempt_at')):
            with connection.cursor() as cursor:
                cursor.execute("""UPDATE curriculum.country_holiday_calendars SET last_error=%s,
                    sync_status='failed',last_attempt_at=%s WHERE id=%s RETURNING *""",
                    [message, datetime.now(timezone.utc), current['id']])
                current = _row(cursor)
            transaction.on_commit(invalidate, using=connection.alias)
        return {**cache_status(current), 'status': 'error', 'message': message}
