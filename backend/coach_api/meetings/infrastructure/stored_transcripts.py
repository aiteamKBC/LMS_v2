"""Stored Teams transcripts of a coach calendar event: one transcript's VTT (falling back
to the blob archive), which transcripts a summary should use, and the combined
transcript text a summary is generated from.
"""

from coach_api.meetings.domain.transcripts import combine_coach_meeting_transcript_rows
from coach_api.meetings.infrastructure.graph_records import COACH_MEETING_ARTIFACTS_RELATION
from coach_api.meetings.infrastructure.snapshot_tables import (
    coach_meeting_artifact_transcript_columns_ready,
    coach_meeting_snapshot_tables_ready,
)
from coach_api.meetings.infrastructure.stored_snapshot_reads import stored_coach_meeting_snapshot
from coach_api.models import CoachCalendarEvent
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from django.db import connections, router


def stored_coach_meeting_transcript(record: CoachCalendarEvent, artifact_id: str) -> dict | None:
    database = router.db_for_read(CoachCalendarEvent) or "default"
    if (
        not coach_meeting_snapshot_tables_ready(database)
        or not coach_meeting_artifact_transcript_columns_ready(database)
    ):
        return None
    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                SELECT transcript_vtt, transcript_content_type
                FROM {COACH_MEETING_ARTIFACTS_RELATION}
                WHERE event_key = %s AND coach_id = %s
                  AND calendar_event_id IS NOT DISTINCT FROM %s
                  AND artifact_type = 'transcript'
                  AND graph_artifact_id = %s
                  AND transcript_vtt <> ''
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                [record.event_key, clean_text(artifact_id)],
            )
            row = cursor.fetchone()
    except Exception:
        logger.exception("Unable to read stored coach Teams transcript for event_key=%s", record.event_key)
        return None
    if not row:
        # Offloaded to blob storage: the column is cleared once the VTT is
        # archived, so an empty column is not the same as no transcript.
        from coach_api.recording_archive import archived_transcript_vtt

        archived = archived_transcript_vtt(record.event_key, clean_text(artifact_id), database)
        if archived:
            return {"transcript_vtt": archived, "transcript_content_type": "text/vtt"}
        return None
    return {
        "transcript_vtt": row[0],
        "transcript_content_type": row[1] or "text/vtt",
    }


def coach_meeting_transcript_selection(record: CoachCalendarEvent) -> dict:
    from coach_api.migrated_session_scope import stored_transcript_selection
    return stored_transcript_selection(record, stored_coach_meeting_snapshot(record))


def native_review_summary_transcript_ids(record: CoachCalendarEvent) -> list[str] | None:
    """Select all transcripts from a native review's current Teams event.

    None delegates to the existing session-based selection (including imported
    reviews); an empty list means the native event has no usable transcripts.
    """
    if (not clean_text(getattr(record, 'review_instance_id', ''))
            or not clean_text(getattr(record, 'event_key', '')).startswith('review:')
            or clean_text(getattr(record, 'event_type', '')).lower() not in {'mcr', 'progress-review'}):
        return None
    from coach_api.reconciliation_links import for_calendar
    if for_calendar(record):
        return None
    graph_event_id = clean_text(getattr(record, 'graph_event_id', ''))
    if not graph_event_id:
        return []
    from coach_api.review_rescheduling import current_evidence
    snapshot = current_evidence(record, stored_coach_meeting_snapshot(record))
    transcripts = {}
    conflicts = set()
    for artifact in snapshot.get('artifacts') or []:
        if not isinstance(artifact, dict) or artifact.get('artifact_type') != 'transcript':
            continue
        metadata = artifact.get('metadata')
        if not isinstance(metadata, dict) or metadata.get('_lms_graph_event_id') != graph_event_id:
            continue
        artifact_id = clean_text(artifact.get('graph_artifact_id'))
        if not artifact_id:
            continue
        identity = (artifact.get('call_id'), artifact.get('created_datetime'), artifact.get('end_datetime'))
        if artifact_id in transcripts and transcripts[artifact_id] != identity:
            conflicts.add(artifact_id)
        transcripts[artifact_id] = identity
    return [] if conflicts else sorted(transcripts)


def stored_coach_meeting_transcript_for_summary(record: CoachCalendarEvent, *, artifact_ids=None) -> dict | None:
    require_all_native_transcripts = False
    if artifact_ids is None:
        artifact_ids = native_review_summary_transcript_ids(record)
        require_all_native_transcripts = artifact_ids is not None
        if artifact_ids is None:
            artifact_ids = coach_meeting_transcript_selection(record)['artifactIds']
    if not artifact_ids:
        return None
    artifact_filter = (" AND graph_artifact_id IN (" + ",".join(["%s"] * len(artifact_ids)) + ")") if artifact_ids is not None else ""
    database = router.db_for_read(CoachCalendarEvent) or "default"
    if (
        not coach_meeting_snapshot_tables_ready(database)
        or not coach_meeting_artifact_transcript_columns_ready(database)
    ):
        return None
    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                SELECT graph_artifact_id, transcript_text
                FROM {COACH_MEETING_ARTIFACTS_RELATION}
                WHERE event_key = %s
                  AND artifact_type = 'transcript'
                  AND transcript_text <> ''
                  AND graph_event_id = %s
                  {artifact_filter}
                ORDER BY COALESCE(created_datetime, end_datetime) ASC NULLS LAST,
                         graph_artifact_id ASC
                """,
                [record.event_key, record.graph_event_id, *(artifact_ids or [])],
            )
            rows = cursor.fetchall()
    except Exception:
        logger.exception("Unable to read stored coach Teams transcript text for event_key=%s", record.event_key)
        return None
    if require_all_native_transcripts and {clean_text(row[0]) for row in rows} != set(artifact_ids):
        return None
    return combine_coach_meeting_transcript_rows(rows)
