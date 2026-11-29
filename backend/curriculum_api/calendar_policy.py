"""Compatibility facade. Pure rules live in catalogue.domain.calendar_policy."""
import json
from curriculum_api.catalogue.domain.calendar_policy import (
    DAYS, FIELDS, normalise_compatibility_policy, effective_configuration,
    apply_holiday_choices, non_delivery_reason,
)


def country_reference():
    from curriculum_api.catalogue.infrastructure.calendar_country_reads import calendar_countries
    return calendar_countries()


def read_policy(row, *, reference=None):
    row = row or {}
    if row.get('_calendar_error'):
        raise ValueError(row['_calendar_error'])
    if '_effective_calendar_policy' in row:
        return row['_effective_calendar_policy']
    if any(key in row for key in FIELDS):
        return {**effective_configuration(row, None, country_reference() if reference is None else reference),
                'excludedHolidayIds': [], 'manualHolidays': []}
    value = row.get('calendarPolicy') if 'calendarPolicy' in row else row.get('calendar_policy')
    if isinstance(value, str):
        value = json.loads(value) if value else None
    return normalise_policy(value, reference=reference)


def normalise_policy(value, *, reference=None):
    if value is None:
        return None
    return normalise_compatibility_policy(value, country_reference() if reference is None else reference)


def merge_policy(payload, stored=None):
    if 'calendarPolicy' in payload or 'calendar_policy' in payload:
        return read_policy(payload)
    return read_policy(stored)
