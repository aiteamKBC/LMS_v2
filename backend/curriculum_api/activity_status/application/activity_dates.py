"""Check a learner activity's declared interval and date against the working day and the
learner's open month before an override is saved.
"""
from config.working_hours import (
    UK,
    WORKING_DAY_END,
    WORKING_DAY_START,
    WORKING_HOURS_LABEL,
    WORKING_WEEKDAYS,
)
from datetime import date, datetime, timedelta, timezone
from old_otjh.service import ServiceError

from curriculum_api.activity_status.infrastructure.activity_store import query, table
from curriculum_api.reporting.infrastructure import open_month


def interval(payload, owner):
    seconds = payload.get('durationSeconds')
    if type(seconds) is not int or not 0 < seconds <= 28800:
        raise ServiceError('Enter an OTH duration greater than zero and at most 8 hours.')
    mode = payload.get('timeEntryMode', 'timestamp')
    if mode not in {'input', 'timestamp'}:
        raise ServiceError('Choose Input or Timestamp.')
    if mode == 'input':
        if 'startedAt' in payload:
            raise ServiceError('Input accepts a date and duration only.')
        try:
            activity_date = date.fromisoformat(payload['activityDate'])
            if activity_date.isoformat() != payload['activityDate']:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise ServiceError('A valid activity date is required.')
        validate_date(activity_date, owner)
        return seconds, None, None, activity_date.strftime('%Y-%m')
    try:
        start = datetime.fromisoformat(payload['startedAt'].replace('Z', '+00:00'))
        if start.tzinfo is None:
            raise ValueError()
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ServiceError('A valid start date and time with timezone is required.')
    end = start + timedelta(seconds=seconds)
    local, finish = start.astimezone(UK), end.astimezone(UK)
    if (local.date() != finish.date() or local.weekday() not in WORKING_WEEKDAYS
            or not (WORKING_DAY_START <= local.time() < WORKING_DAY_END)
            or finish.time() > WORKING_DAY_END):
        raise ServiceError(f'Enter a weekday interval within {WORKING_HOURS_LABEL}.')
    validate_date(local.date(), owner)
    if end > datetime.now(timezone.utc):
        raise ServiceError('Completed activity time cannot be in the future.')
    return seconds, start, end, local.strftime('%Y-%m')


def validate_date(activity_date, owner):
    if activity_date.weekday() not in WORKING_WEEKDAYS:
        raise ServiceError('Enter a weekday activity date.')
    for field, too_early in (('start_date', True), ('end_date', False)):
        if owner.get(field):
            boundary = str(owner[field])[:10]
            if (too_early and activity_date.isoformat() < boundary) or (not too_early and activity_date.isoformat() > boundary):
                raise ServiceError('The activity must be within the learner programme dates.')
    if activity_date > datetime.now(UK).date():
        raise ServiceError('Completed activity date cannot be in the future.')


def require_open_month(owner, month):
    # Reuse the canonical policy through this module's connection/table names.
    return open_month.require_open_month(owner, month, read=query, name=table)
