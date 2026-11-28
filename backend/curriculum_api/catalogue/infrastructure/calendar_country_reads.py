"""Bounded country-reference read; no snapshots, provisioning, or provider calls."""
from curriculum_api.catalogue.application.calendar_reference import load_reference
from curriculum_api.catalogue.domain.calendar_policy import CalendarReferenceUnavailable
from curriculum_api.catalogue.infrastructure.database_reads import fetch_all, scoped_curriculum_read


@scoped_curriculum_read
def calendar_countries():
    return read_calendar_countries()


def read_calendar_countries():
    """Fresh reference read for mutation guards; payload reads keep their memo."""
    try:
        rows = fetch_all('SELECT country_code, country_name, is_supported, default_weekend_days '
                         'FROM curriculum.calendar_countries ORDER BY country_code LIMIT %s', [1001])
    except Exception as exc:
        raise CalendarReferenceUnavailable('The delivery calendar country reference is unavailable.') from exc
    if len(rows) >= 1001:
        raise CalendarReferenceUnavailable('The delivery calendar country reference exceeds its read limit.')
    return load_reference(lambda: rows)


@scoped_curriculum_read
def calendar_parent_rows(ids):
    if not ids:
        return {}
    try:
        rows = fetch_all('SELECT cohort_id, calendar_country_code, observe_public_holidays, '
                         'weekend_days_mode, weekend_days FROM curriculum.cohorts '
                         'WHERE cohort_id = ANY(%s)', [ids])
    except Exception as exc:
        raise CalendarReferenceUnavailable('The parent delivery calendar is unavailable.') from exc
    if len(rows) != len(set(ids)):
        raise CalendarReferenceUnavailable('The parent delivery calendar is unavailable.')
    return {row['cohort_id']: row for row in rows}


def prepare_calendar_rows(rows, *, modules=True):
    from curriculum_api.catalogue.application.calendar_reference import prepare_calendar_rows as query
    return query(rows, read_reference=calendar_countries, read_parents=calendar_parent_rows, modules=modules)


def calendar_status_rows():
    """Existing status payload without transferring provider snapshots."""
    from datetime import datetime, timedelta, timezone
    from curriculum_api.catalogue.infrastructure.country_calendar_reads import REFRESH_DAYS, EXPIRY_DAYS
    try:
        rows = fetch_all('SELECT country, year, fetched_at, last_error, jsonb_array_length(holidays) AS count '
                         'FROM curriculum.country_holiday_calendars ORDER BY country, year LIMIT %s', [1001])
    except Exception as exc:
        raise CalendarReferenceUnavailable('Saved country calendar status is unavailable.') from exc
    if len(rows) >= 1001:
        raise CalendarReferenceUnavailable('Saved country calendar status exceeds its read limit.')
    now = datetime.now(timezone.utc)
    result = []
    for row in rows:
        stamp = row['fetched_at']
        age = now - stamp if stamp else timedelta(days=EXPIRY_DAYS)
        result.append(dict(country=row['country'], year=row['year'], fetchedAt=stamp.isoformat() if stamp else '',
                           due=age >= timedelta(days=REFRESH_DAYS), expired=age >= timedelta(days=EXPIRY_DAYS),
                           count=row['count'], message=row['last_error'] or ''))
    return result
