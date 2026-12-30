"""Persist a latest-known Teams snapshot (artifacts, attendance reports and attendance
records) of a coach calendar event when the manual SQL tables exist.
"""

from coach_api.meetings.domain.artifacts import coach_meeting_snapshot_json
from coach_api.meetings.domain.attendance import (
    coach_attendance_participant_key,
    normalise_coach_attendance_status,
)
from coach_api.meetings.infrastructure.graph_records import (
    COACH_MEETING_ARTIFACTS_RELATION,
    COACH_MEETING_ARTIFACT_ENDPOINTS,
    COACH_MEETING_ATTENDANCE_RELATION,
    COACH_MEETING_ATTENDANCE_REPORTS_RELATION,
    coach_meeting_snapshot_datetime,
)
from coach_api.meetings.infrastructure.snapshot_tables import (
    coach_meeting_artifact_transcript_columns_ready,
    coach_meeting_snapshot_tables_ready,
)
from coach_api.models import CoachCalendarEvent
from coach_api.shared.domain.values import clean_email, clean_text
from coach_api.shared.infrastructure.log import logger
from curriculum_api.catalogue.domain.values import parse_int
from django.db import connections, router, transaction
from django.utils import timezone


def persist_coach_meeting_snapshots(
    record: CoachCalendarEvent,
    *,
    artifacts: list[dict],
    attendance_reports: list[dict],
    attendance_tracker: dict,
    imported_refresh: dict | None = None,
    safe_diagnostics=False,
    calendar_locked=False,
) -> dict:
    """Persist a latest-known Teams snapshot when the manual SQL tables exist."""

    if imported_refresh is not None:
        from coach_api.migrated_session_scope import persist_imported_snapshot
        snapshot = {**imported_refresh['snapshot'], 'artifacts': artifacts,
                    'attendanceReports': attendance_reports, 'attendanceTracker': attendance_tracker}
        return persist_imported_snapshot(record, snapshot,
            expected_version=imported_refresh['expected_version'], revalidate=imported_refresh.get('revalidate'),
            preserve_existing=imported_refresh.get('preserve_existing', False),
            context=imported_refresh.get('context'), start_review=imported_refresh.get('start_review'),
            session=imported_refresh.get('session'), meeting_id=imported_refresh.get('meeting_id'))

    database = router.db_for_write(CoachCalendarEvent) or "default"
    if not coach_meeting_snapshot_tables_ready(database):
        return {"stored": False, "reason": "snapshot_tables_missing"}

    synced_at = timezone.now()
    calendar_event_id = getattr(record, "id", None)
    coach_id = getattr(record, "owner_coach_id", None)
    if not coach_id:
        from learner_api.models import PlacementCoach
        coach_ids = list(
            PlacementCoach.objects.using(database)
            .filter(email__iexact=record.owner_email)
            .values_list("id", flat=True)[:2]
        )
        if len(coach_ids) != 1:
            return {"stored": False, "reason": "canonical_coach_identity_unavailable"}
        coach_id = coach_ids[0]
    graph_organizer_email = clean_email(record.graph_organizer_email or record.owner_email)
    graph_event_id = clean_text(record.graph_event_id)
    event_type = clean_text(record.event_type).lower()
    learner_profile_id = getattr(record, "learner_profile_id", None)
    transcript_columns_ready = coach_meeting_artifact_transcript_columns_ready(database)

    try:
        with transaction.atomic(using=database), connections[database].cursor() as cursor:
            if not calendar_locked and record.event_type in {'mcr', 'progress-review'}:
                # Reschedule and evidence writes serialize on the same parent.
                # A refresh overtaken during Graph I/O cannot publish a stale slot.
                from coach_api.migrated_session_scope import refresh_basis
                current = CoachCalendarEvent.objects.using(database).select_for_update().get(pk=record.pk)
                if refresh_basis(current) != refresh_basis(record):
                    return {'stored': False, 'reason': 'snapshot_context_changed'}
            for artifact in artifacts:
                artifact_type = clean_text(artifact.get("artifact_type")).lower()
                graph_artifact_id = clean_text(artifact.get("graph_artifact_id") or artifact.get("id"))
                if artifact_type not in COACH_MEETING_ARTIFACT_ENDPOINTS or not graph_artifact_id:
                    continue
                transcript_columns = ""
                transcript_placeholders = ""
                transcript_update = ""
                transcript_values = []
                if transcript_columns_ready:
                    transcript_columns = """
                        transcript_vtt,
                        transcript_text,
                        transcript_content_type,
                        transcript_fetched_at,
                        transcript_fetch_error,
                    """
                    transcript_placeholders = "%s, %s, %s, %s, %s,"
                    transcript_update = """
                        transcript_vtt = coalesce(nullif(EXCLUDED.transcript_vtt,''),coach_meeting_artifacts.transcript_vtt),
                        transcript_text = coalesce(nullif(EXCLUDED.transcript_text,''),coach_meeting_artifacts.transcript_text),
                        transcript_content_type = coalesce(nullif(EXCLUDED.transcript_content_type,''),coach_meeting_artifacts.transcript_content_type),
                        transcript_fetched_at = coalesce(EXCLUDED.transcript_fetched_at,coach_meeting_artifacts.transcript_fetched_at),
                        transcript_fetch_error = CASE
                            WHEN coalesce(nullif(EXCLUDED.transcript_vtt,''),nullif(EXCLUDED.transcript_text,'')) IS NOT NULL
                                THEN EXCLUDED.transcript_fetch_error
                            ELSE coalesce(nullif(EXCLUDED.transcript_fetch_error,''),coach_meeting_artifacts.transcript_fetch_error)
                            END,
                    """
                    transcript_values = [
                        clean_text(artifact.get("transcript_vtt")),
                        clean_text(artifact.get("transcript_text")),
                        clean_text(artifact.get("transcript_content_type")),
                        coach_meeting_snapshot_datetime(artifact.get("transcript_fetched_at")),
                        clean_text(artifact.get("transcript_fetch_error")),
                    ]
                cursor.execute(
                    f"""
                    INSERT INTO {COACH_MEETING_ARTIFACTS_RELATION} (
                        calendar_event_id,
                        event_key,
                        coach_id,
                        graph_organizer_email,
                        graph_event_id,
                        artifact_type,
                        graph_artifact_id,
                        call_id,
                        content_correlation_id,
                        created_datetime,
                        end_datetime,
                        {transcript_columns}
                        metadata,
                        last_seen_at,
                        updated_at
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        {transcript_placeholders}
                        %s::jsonb, %s, %s
                    )
                    ON CONFLICT (event_key, artifact_type, graph_artifact_id)
                    DO UPDATE SET
                        calendar_event_id = EXCLUDED.calendar_event_id,
                        coach_id = EXCLUDED.coach_id,
                        graph_organizer_email = EXCLUDED.graph_organizer_email,
                        graph_event_id = EXCLUDED.graph_event_id,
                        call_id = EXCLUDED.call_id,
                        content_correlation_id = EXCLUDED.content_correlation_id,
                        created_datetime = EXCLUDED.created_datetime,
                        end_datetime = EXCLUDED.end_datetime,
                        {transcript_update}
                        metadata = EXCLUDED.metadata,
                        last_seen_at = EXCLUDED.last_seen_at,
                        updated_at = EXCLUDED.updated_at
                    """,
                    [
                        calendar_event_id,
                        record.event_key,
                        coach_id,
                        graph_organizer_email,
                        graph_event_id,
                        artifact_type,
                        graph_artifact_id,
                        clean_text(artifact.get("call_id")),
                        clean_text(artifact.get("content_correlation_id")),
                        coach_meeting_snapshot_datetime(artifact.get("created_datetime")),
                        coach_meeting_snapshot_datetime(artifact.get("end_datetime")),
                        *transcript_values,
                        coach_meeting_snapshot_json(artifact.get("metadata"), {}),
                        synced_at,
                        synced_at,
                    ],
                )

            for report in attendance_reports:
                graph_report_id = clean_text(report.get("id"))
                if not graph_report_id:
                    continue
                cursor.execute(
                    f"""
                    INSERT INTO {COACH_MEETING_ATTENDANCE_REPORTS_RELATION} (
                        calendar_event_id,
                        event_key,
                        coach_id,
                        graph_organizer_email,
                        graph_event_id,
                        graph_report_id,
                        meeting_start_datetime,
                        meeting_end_datetime,
                        total_participant_count,
                        attended_count,
                        absent_count,
                        metadata,
                        last_seen_at,
                        updated_at
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s
                    )
                    ON CONFLICT (event_key, graph_report_id)
                    DO UPDATE SET
                        calendar_event_id = EXCLUDED.calendar_event_id,
                        coach_id = EXCLUDED.coach_id,
                        graph_organizer_email = EXCLUDED.graph_organizer_email,
                        graph_event_id = EXCLUDED.graph_event_id,
                        meeting_start_datetime = EXCLUDED.meeting_start_datetime,
                        meeting_end_datetime = EXCLUDED.meeting_end_datetime,
                        total_participant_count = EXCLUDED.total_participant_count,
                        attended_count = EXCLUDED.attended_count,
                        absent_count = EXCLUDED.absent_count,
                        metadata = EXCLUDED.metadata,
                        last_seen_at = EXCLUDED.last_seen_at,
                        updated_at = EXCLUDED.updated_at
                    """,
                    [
                        calendar_event_id,
                        record.event_key,
                        coach_id,
                        graph_organizer_email,
                        graph_event_id,
                        graph_report_id,
                        coach_meeting_snapshot_datetime(report.get("meetingStartDateTime")),
                        coach_meeting_snapshot_datetime(report.get("meetingEndDateTime")),
                        max(parse_int(report.get("totalParticipantCount"), 0), 0),
                        max(parse_int(report.get("attendedCount"), 0), 0),
                        max(parse_int(report.get("absentCount"), 0), 0),
                        coach_meeting_snapshot_json(report, {}),
                        synced_at,
                        synced_at,
                    ],
                )

            cursor.execute(
                f"""
                UPDATE {COACH_MEETING_ATTENDANCE_RELATION}
                SET is_current = false,
                    updated_at = %s
                WHERE event_key = %s
                  AND coach_id = %s
                  AND calendar_event_id IS NOT DISTINCT FROM %s
                  AND is_current = true
                """,
                [synced_at, record.event_key, coach_id, calendar_event_id],
            )

            for index, row in enumerate(attendance_tracker.get("tracker") or [], start=1):
                if not isinstance(row, dict):
                    continue
                participant_key = coach_attendance_participant_key(row, index)
                status = normalise_coach_attendance_status(row)
                cursor.execute(
                    f"""
                    INSERT INTO {COACH_MEETING_ATTENDANCE_RELATION} (
                        calendar_event_id,
                        event_key,
                        participant_key,
                        coach_id,
                        graph_organizer_email,
                        graph_event_id,
                        event_type,
                        learner_id,
                        role,
                        display_name,
                        email,
                        expected,
                        required,
                        attended,
                        status,
                        total_attendance_seconds,
                        actual_display_name,
                        actual_record_ids,
                        report_ids,
                        raw_data,
                        is_current,
                        synced_at,
                        updated_at
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb,
                        true, %s, %s
                    )
                    ON CONFLICT (event_key, participant_key)
                    DO UPDATE SET
                        calendar_event_id = EXCLUDED.calendar_event_id,
                        coach_id = EXCLUDED.coach_id,
                        graph_organizer_email = EXCLUDED.graph_organizer_email,
                        graph_event_id = EXCLUDED.graph_event_id,
                        event_type = EXCLUDED.event_type,
                        learner_id = EXCLUDED.learner_id,
                        role = EXCLUDED.role,
                        display_name = EXCLUDED.display_name,
                        email = EXCLUDED.email,
                        expected = EXCLUDED.expected,
                        required = EXCLUDED.required,
                        attended = EXCLUDED.attended,
                        status = EXCLUDED.status,
                        total_attendance_seconds = EXCLUDED.total_attendance_seconds,
                        actual_display_name = EXCLUDED.actual_display_name,
                        actual_record_ids = EXCLUDED.actual_record_ids,
                        report_ids = EXCLUDED.report_ids,
                        raw_data = EXCLUDED.raw_data,
                        is_current = true,
                        synced_at = EXCLUDED.synced_at,
                        updated_at = EXCLUDED.updated_at
                    """,
                    [
                        calendar_event_id,
                        record.event_key,
                        participant_key,
                        coach_id,
                        graph_organizer_email,
                        graph_event_id,
                        event_type,
                        learner_profile_id,
                        clean_text(row.get("role")).lower() or "attendee",
                        clean_text(row.get("displayName") or row.get("name")),
                        clean_email(row.get("email")),
                        bool(row.get("expected")),
                        bool(row.get("required")),
                        bool(row.get("attended")),
                        status,
                        max(parse_int(row.get("totalAttendanceSeconds"), 0), 0),
                        clean_text(row.get("actualDisplayName")),
                        coach_meeting_snapshot_json(row.get("actualRecordIds"), []),
                        coach_meeting_snapshot_json(row.get("reportIds"), []),
                        coach_meeting_snapshot_json(row, {}),
                        synced_at,
                        synced_at,
                    ],
                )
    except Exception:
        if safe_diagnostics:
            logger.warning("APTEM resource refresh: snapshot persistence failed.")
        else:
            logger.exception("Unable to persist coach Teams meeting snapshots for event_key=%s", record.event_key)
        return {"stored": False, "reason": "snapshot_persist_failed"}

    return {"stored": True, "syncedAt": synced_at.isoformat()}
