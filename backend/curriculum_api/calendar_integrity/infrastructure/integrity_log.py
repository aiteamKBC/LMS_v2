"""The integrity event log table: availability probe, event rows, writes and reads. Never fails a caller's save."""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone

from curriculum_api.calendar_integrity.domain.meeting_values import clean, parse_json
from curriculum_api.calendar_integrity.infrastructure.request_attribution import current_attribution
from django.db import connection, transaction

logger = logging.getLogger('curriculum_api.teams_calendar_integrity')


EVENTS_TABLE = 'curriculum.teams_calendar_integrity_events'
_AVAILABLE = {}


def events_available():
    """Whether the integrity log table exists. Probed once per process, never raises."""
    if 'events' in _AVAILABLE:
        return _AVAILABLE['events']
    available = False
    try:
        if connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                cursor.execute("SELECT to_regclass('curriculum.teams_calendar_integrity_events')")
                available = bool(cursor.fetchone()[0])
    except Exception:
        # Any failure to probe means "not available": a save never fails for it.
        available = False
    if available:
        _AVAILABLE['events'] = True
    return available


def reset_availability():
    _AVAILABLE.clear()


def build_event(live_session_id, event_type, *, session_number=None, module_catalogue_id='', outcome='success',
                before=None, after=None, detail=None, correlation_id='', job_id='', trigger='', attribution=None):
    """The row one integrity event is stored as. Pure; tested without a database."""
    who = attribution or current_attribution(job_id=job_id, trigger=trigger)
    return {
        'id': f'TCI-{uuid.uuid4().hex.upper()}',
        'live_session_id': clean(live_session_id),
        'module_catalogue_id': clean(module_catalogue_id),
        'session_number': int(session_number) if session_number not in (None, '') else None,
        'event_type': clean(event_type)[:64],
        'origin': who['origin'],
        'initiated_by_email': clean(who['initiatedBy'].get('email'))[:320],
        'initiated_by_name': clean(who['initiatedBy'].get('name'))[:500],
        'executed_by': 'LMS service account',
        'trigger': clean(who.get('trigger'))[:200],
        'job_id': clean(who.get('jobId') or job_id)[:128],
        'correlation_id': clean(correlation_id)[:64],
        'meeting_before': before or {},
        'meeting_after': after or {},
        'outcome': clean(outcome)[:32] or 'success',
        'detail': detail or {},
        'created_at': datetime.now(timezone.utc),
    }


def record_event(live_session_id, event_type, **kwargs):
    """Write one integrity event. Never raises and never fails the caller's save."""
    try:
        event = build_event(live_session_id, event_type, **kwargs)
    except Exception:
        logger.warning('Could not build a Teams integrity event.', exc_info=True)
        return None
    if not events_available():
        logger.warning('Teams integrity log is not provisioned; %s for %s was not recorded. '
                       'Apply backend/sql/2026-10-08_teams_calendar_integrity_events.sql.', event_type, live_session_id)
        return None
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                f'''INSERT INTO {EVENTS_TABLE} (id, live_session_id, module_catalogue_id, session_number, event_type,
                    origin, initiated_by_email, initiated_by_name, executed_by, trigger, job_id, correlation_id,
                    meeting_before, meeting_after, outcome, detail, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s::jsonb, %s)''',
                [event['id'], event['live_session_id'], event['module_catalogue_id'], event['session_number'],
                 event['event_type'], event['origin'], event['initiated_by_email'], event['initiated_by_name'],
                 event['executed_by'], event['trigger'], event['job_id'], event['correlation_id'],
                 json.dumps(event['meeting_before'], default=str), json.dumps(event['meeting_after'], default=str),
                 event['outcome'], json.dumps(event['detail'], default=str), event['created_at']],
            )
    except Exception:
        logger.warning('Could not record Teams integrity event %s.', event_type, exc_info=True)
        return None
    return event


def read_events(live_session_ids, limit=500):
    """Events for these calendars, oldest first. Empty when the log is not provisioned."""
    ids = [clean(value) for value in live_session_ids if clean(value)]
    if not ids or not events_available():
        return []
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f'''SELECT id, live_session_id, module_catalogue_id, session_number, event_type, origin,
                    initiated_by_email, initiated_by_name, executed_by, trigger, job_id, correlation_id,
                    meeting_before, meeting_after, outcome, detail, created_at
                    FROM {EVENTS_TABLE} WHERE live_session_id = ANY(%s)
                    ORDER BY created_at DESC LIMIT %s''',
                [ids, int(limit)],
            )
            columns = [column[0] for column in cursor.description]
            rows = [dict(zip(columns, values)) for values in cursor.fetchall()]
    except Exception:
        logger.warning('Could not read the Teams integrity log.', exc_info=True)
        return []
    for row in rows:
        for key in ('meeting_before', 'meeting_after', 'detail'):
            row[key] = parse_json(row.get(key), {})
    rows.reverse()
    return rows
