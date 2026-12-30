"""Read the saved meeting summary of a coach calendar event, only while it still matches
the event's current Teams meeting, session and transcript.
"""

import hashlib

from coach_api.meetings.application.summary_payload import normalize_meeting_summary_payload
from coach_api.meetings.infrastructure.graph_records import COACH_MEETING_SUMMARIES_RELATION
from coach_api.meetings.infrastructure.snapshot_tables import coach_meeting_summaries_table_ready
from coach_api.meetings.infrastructure.stored_transcripts import (
    stored_coach_meeting_transcript_for_summary,
)
from coach_api.models import CoachCalendarEvent
from coach_api.shared.domain.values import clean_text, parse_jsonish
from coach_api.shared.infrastructure.log import logger
from django.db import connections, router


def stored_coach_meeting_summary(record: CoachCalendarEvent) -> dict | None:
    database = router.db_for_read(CoachCalendarEvent) or "default"
    if not coach_meeting_summaries_table_ready(database):
        return None
    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                SELECT current_summary, status, generated_at, edited_at, edited_by, model, error,
                       graph_event_id, transcript_artifact_id, transcript_hash
                FROM {COACH_MEETING_SUMMARIES_RELATION}
                WHERE event_key = %s AND calendar_event_id = %s AND coach_id = %s
                  AND learner_id IS NOT DISTINCT FROM %s
                LIMIT 1
                """,
                [record.event_key, record.pk, record.owner_coach_id, record.learner_profile_id],
            )
            row = cursor.fetchone()
    except Exception:
        logger.exception("Unable to read coach meeting summary for event_key=%s", record.event_key)
        return None
    if not row:
        return None
    summary = parse_jsonish(row[0], {})
    from coach_api.migrated_session_scope import session_provenance
    if clean_text(row[7]) != clean_text(record.graph_event_id):
        return None
    if summary.get('_lmsSession') and summary['_lmsSession'] != session_provenance(record):
        return None
    transcript = stored_coach_meeting_transcript_for_summary(record)
    if (not transcript or clean_text(row[8]) != transcript['artifactId']
            or clean_text(row[9]) != hashlib.sha256(transcript['text'].encode('utf-8')).hexdigest()):
        return None
    return {
        "summary": normalize_meeting_summary_payload(summary, record.event_type),
        "contextFingerprint": summary.get('_reviewContextHash'),
        "status": clean_text(row[1]) or "ready",
        "generatedAt": row[2].isoformat() if row[2] else None,
        "editedAt": row[3].isoformat() if row[3] else None,
        "editedBy": clean_text(row[4]),
        "model": clean_text(row[5]),
        "error": clean_text(row[6]),
    }
