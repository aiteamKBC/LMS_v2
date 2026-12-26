"""The last saved status-check snapshot of a calendar."""
from __future__ import annotations

from curriculum_api.calendar_integrity.domain.meeting_values import as_utc, parse_json
from django.db import DatabaseError, connection


def load_snapshot(live_session_id):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('curriculum.teams_calendar_sync_state')")
            if not cursor.fetchone()[0]:
                return {}, None
            cursor.execute('SELECT snapshot, checked_at FROM curriculum.teams_calendar_sync_state WHERE live_session_id = %s',
                           [live_session_id])
            row = cursor.fetchone()
    except DatabaseError:
        return {}, None
    if not row:
        return {}, None
    return parse_json(row[0], {}), as_utc(row[1])
