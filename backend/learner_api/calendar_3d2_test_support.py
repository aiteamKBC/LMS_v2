"""Prepared calendar input fixtures for DB-free consumer tests, not a scheduler."""
from .weekly_calendar import normalise_projected_calendar


def prepared_modules(rows, holidays=()):
    return [{**normalise_projected_calendar(row), 'holidayCalendar':{
        'effectivePolicy':{'country':'GB','observePublicHolidays':True,'weekendDays':['Saturday','Sunday']},
        'effectiveHolidays':list(holidays)}} for row in rows]
