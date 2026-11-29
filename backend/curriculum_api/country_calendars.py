"""Shared country/year holiday cache; never writes manual or England data."""
import os
from datetime import date, datetime, timedelta, timezone

import requests
from django.db import transaction

from .catalogue.infrastructure.calendar_country_reads import calendar_countries
from .catalogue.domain.calendar_policy import CalendarReferenceUnavailable
from .catalogue.infrastructure.calendarific_provider import fetch_holidays
from .catalogue.infrastructure.country_calendar_sync import RecordedSyncFailure, record_failure, synchronize
from .catalogue.infrastructure.country_calendar_reads import (
    CalendarUnavailable, EXPIRY_DAYS, REFRESH_DAYS, TABLE, _stamp, cache_status, holidays_for_period, saved_calendars,
)


def _views():
    from . import views
    return views


def ensure_calendar(country, year, *, force=False):
    v = _views()
    country = str(country).upper()
    year = int(year)
    reference = calendar_countries()
    if country == 'GB' or country not in reference or not reference[country]['is_supported'] or not 2000 <= year <= 2100:
        raise CalendarUnavailable('Choose a supported country and year; England uses its existing GOV.UK calendar.')
    if not v.table_exists(TABLE):
        raise CalendarUnavailable('Country calendar storage is unavailable.')
    return synchronize(country, year, force=force, connection=v.connection,
                       fetch_holidays=fetch_holidays, invalidate=v.invalidate_curriculum_cache)


def sync_saved(*, due_only=False):
    """Refresh used calendars only; keep last-known-good data on failure."""
    results = []
    for row in saved_calendars():
        if due_only and not cache_status(row)['due']:
            continue
        try:
            updated = ensure_calendar(row['country'], row['year'], force=not due_only)
            results.append({**cache_status(updated), 'status': 'ok'})
        except (CalendarUnavailable, CalendarReferenceUnavailable) as exc:
            results.append(record_sync_failure(row, exc))
    return results


def record_sync_failure(row, error):
    v = _views()
    return record_failure(row, error, connection=v.connection, invalidate=v.invalidate_curriculum_cache)
