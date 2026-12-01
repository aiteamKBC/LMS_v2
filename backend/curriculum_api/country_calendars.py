"""Compatibility entry points for retired non-England holiday calendars.

England uses england_holidays and GOV.UK. Retired country caches are never
read, refreshed or used to plan delivery, and migration 0092 removes them.
"""


class CalendarUnavailable(ValueError):
    pass


def saved_calendars():
    """Foreign caches are no longer available to the application."""
    return []


def fetch_holidays(country, year):
    raise CalendarUnavailable('Only England is supported; its holidays use the GOV.UK calendar.')


def ensure_calendar(country, year, *, force=False):
    raise CalendarUnavailable('Only England is supported; its holidays use the GOV.UK calendar.')


def holidays_for_period(country, start, end=None):
    raise CalendarUnavailable('Only England is supported. Choose the England delivery calendar.')


def sync_saved(*, due_only=False):
    """Legacy commands cannot refresh foreign calendars, including expired ones."""
    return []
