"""Stored coach meeting snapshots, transcripts and summaries."""

from coach_api.meetings.application.summary_payload import normalize_meeting_summary_payload
from coach_api.meetings.domain.artifacts import coach_meeting_snapshot_json
from coach_api.meetings.domain.attendance import coach_attendance_participant_key
from coach_api.meetings.domain.attendance import normalise_coach_attendance_status
from coach_api.meetings.domain.transcripts import combine_coach_meeting_transcript_rows
from coach_api.meetings.infrastructure.graph_records import COACH_MEETING_ARTIFACTS_RELATION
from coach_api.meetings.infrastructure.graph_records import COACH_MEETING_ARTIFACT_ENDPOINTS
from coach_api.meetings.infrastructure.graph_records import COACH_MEETING_ATTENDANCE_RELATION
from coach_api.meetings.infrastructure.graph_records import COACH_MEETING_ATTENDANCE_REPORTS_RELATION
from coach_api.meetings.infrastructure.graph_records import COACH_MEETING_SUMMARIES_RELATION
from coach_api.meetings.infrastructure.graph_records import coach_meeting_snapshot_datetime
from coach_api.meetings.infrastructure.graph_snapshot import build_coach_meeting_attendance_tracker
from coach_api.meetings.infrastructure.graph_snapshot import coach_meeting_expected_attendees
from coach_api.models import CoachCalendarEvent
from coach_api.review_attendance_policy import is_review_event
from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import parse_jsonish
from coach_api.shared.infrastructure.log import logger
from curriculum_api.catalogue.domain.values import parse_int
from django.db import connections
from django.db import router
from django.db import transaction
from django.utils import timezone
import hashlib


def coach_meeting_snapshot_tables_ready(database: str) -> bool:
    try:
        connection = connections[database]
        with connection.cursor() as cursor:
            cursor.execute(
                "select to_regclass(%s), to_regclass(%s), to_regclass(%s)",
                [
                    COACH_MEETING_ARTIFACTS_RELATION,
                    COACH_MEETING_ATTENDANCE_REPORTS_RELATION,
                    COACH_MEETING_ATTENDANCE_RELATION,
                ],
            )
            result = cursor.fetchone()
        return bool(result and all(result))
    except Exception:
        return False


def coach_meeting_artifact_transcript_columns_ready(database: str) -> bool:
    try:
        connection = connections[database]
        with connection.cursor() as cursor:
            cursor.execute(
                """
                select count(*)
                from information_schema.columns
                where table_schema = 'Coach'
                  and table_name = 'coach_meeting_artifacts'
                  and column_name in (
                    'transcript_vtt',
                    'transcript_text',
                    'transcript_content_type',
                    'transcript_fetched_at',
                    'transcript_fetch_error'
                  )
                """
            )
            result = cursor.fetchone()
        return bool(result and result[0] == 5)
    except Exception:
        return False


def coach_meeting_summaries_table_ready(database: str) -> bool:
    try:
        connection = connections[database]
        with connection.cursor() as cursor:
            cursor.execute("select to_regclass(%s)", [COACH_MEETING_SUMMARIES_RELATION])
            result = cursor.fetchone()
        return bool(result and result[0])
    except Exception:
        return False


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


def stored_coach_meeting_snapshot(record: CoachCalendarEvent, *, database=None, safe_diagnostics=False) -> dict:
    """Return the latest persisted Teams snapshot without contacting Graph."""

    database = database or router.db_for_read(CoachCalendarEvent) or "default"
    expected_attendees = coach_meeting_expected_attendees(record)
    empty_tracker = build_coach_meeting_attendance_tracker(
        expected_attendees,
        [],
        has_report=False,
        review=is_review_event(record),
    )
    empty_attendance = {
        "reports": [],
        "records": [],
        "expectedAttendees": expected_attendees,
        "reportCount": 0,
        "attendedCount": 0,
        "absentCount": 0,
        "participantCount": 0,
        **empty_tracker,
    }
    empty_snapshot = {
        "attendance": empty_attendance,
        "artifacts": [],
        "attendanceReports": [],
        "attendanceTracker": empty_tracker,
        "errors": [],
        "partial": False,
        "storage": {"stored": False, "reason": "snapshot_tables_missing"},
    }
    if not coach_meeting_snapshot_tables_ready(database):
        return empty_snapshot

    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                SELECT
                    artifact_type,
                    graph_artifact_id,
                    call_id,
                    content_correlation_id,
                    created_datetime,
                    end_datetime,
                    metadata,
                    last_seen_at,
                    graph_event_id
                FROM {COACH_MEETING_ARTIFACTS_RELATION}
                WHERE event_key = %s AND coach_id = %s
                  AND calendar_event_id IS NOT DISTINCT FROM %s
                ORDER BY COALESCE(end_datetime, created_datetime) DESC NULLS LAST, updated_at DESC
                """,
                [record.event_key, record.owner_coach_id, record.pk],
            )
            artifact_rows = cursor.fetchall()

            cursor.execute(
                f"""
                SELECT
                    graph_report_id,
                    meeting_start_datetime,
                    meeting_end_datetime,
                    total_participant_count,
                    attended_count,
                    absent_count,
                    metadata,
                    last_seen_at
                FROM {COACH_MEETING_ATTENDANCE_REPORTS_RELATION}
                WHERE event_key = %s AND graph_event_id = %s AND coach_id = %s
                  AND calendar_event_id IS NOT DISTINCT FROM %s
                ORDER BY COALESCE(meeting_end_datetime, meeting_start_datetime) DESC NULLS LAST, updated_at DESC
                """,
                [record.event_key, record.graph_event_id, record.owner_coach_id, record.pk],
            )
            report_rows = cursor.fetchall()

            cursor.execute(
                f"""
                SELECT
                    participant_key,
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
                    synced_at
                FROM {COACH_MEETING_ATTENDANCE_RELATION}
                WHERE event_key = %s AND coach_id = %s
                  AND calendar_event_id IS NOT DISTINCT FROM %s
                  AND is_current = true
                ORDER BY expected DESC, role ASC, display_name ASC, id ASC
                """,
                [record.event_key, record.owner_coach_id, record.pk],
            )
            attendance_rows = cursor.fetchall()
    except Exception:
        if safe_diagnostics:
            logger.warning("APTEM resource refresh: stored snapshot unavailable.")
        else:
            logger.exception("Unable to read stored coach Teams snapshot for event_key=%s", record.event_key)
        snapshot = dict(empty_snapshot)
        snapshot["errors"] = ["Stored Teams artifacts could not be loaded."]
        snapshot["partial"] = True
        return snapshot

    artifacts = []
    latest_sync = None
    for row in artifact_rows:
        if row[7] and (latest_sync is None or row[7] > latest_sync):
            latest_sync = row[7]
        artifact_id = clean_text(row[1])
        artifacts.append(
            {
                "id": artifact_id,
                "artifact_type": clean_text(row[0]),
                "graph_artifact_id": artifact_id,
                "call_id": clean_text(row[2]),
                "content_correlation_id": clean_text(row[3]),
                "created_datetime": row[4].isoformat() if row[4] else "",
                "end_datetime": row[5].isoformat() if row[5] else "",
                "metadata": {**parse_jsonish(row[6], {}), '_lms_graph_event_id': clean_text(row[8])},
            }
        )

    attendance_reports = []
    records = []
    for row in report_rows:
        if row[7] and (latest_sync is None or row[7] > latest_sync):
            latest_sync = row[7]
        metadata = parse_jsonish(row[6], {})
        report_id = clean_text(row[0])
        report_records = metadata.get("records") if isinstance(metadata, dict) else []
        if not isinstance(report_records, list):
            report_records = []
        for record_row in report_records:
            if isinstance(record_row, dict):
                records.append(record_row)
        attendance_reports.append(
            {
                "id": report_id,
                "meetingStartDateTime": row[1].isoformat() if row[1] else "",
                "meetingEndDateTime": row[2].isoformat() if row[2] else "",
                "totalParticipantCount": max(parse_int(row[3], 0), 0),
                "attendedCount": max(parse_int(row[4], 0), 0),
                "absentCount": max(parse_int(row[5], 0), 0),
                "records": report_records,
                **({'_lms_verified_online_meeting_id': metadata['_lms_verified_online_meeting_id'],
                    '_lms_graph_event_id': record.graph_event_id,
                    **({'_lms_booking_fingerprint': metadata['_lms_booking_fingerprint']}
                       if metadata.get('_lms_booking_fingerprint') else {})}
                   if isinstance(metadata, dict) and metadata.get('_lms_verified_online_meeting_id') else {}),
            }
        )

    tracker_rows = []
    for row in attendance_rows:
        if row[13] and (latest_sync is None or row[13] > latest_sync):
            latest_sync = row[13]
        raw_data = parse_jsonish(row[12], {})
        if isinstance(raw_data, dict):
            tracker_row = dict(raw_data)
        else:
            tracker_row = {}
        tracker_row.update(
            {
                "id": clean_text(tracker_row.get("id")) or clean_text(row[0]),
                "role": clean_text(row[1]) or "attendee",
                "name": clean_text(tracker_row.get("name")) or clean_text(row[2]),
                "displayName": clean_text(row[2]),
                "email": clean_email(row[3]),
                "expected": bool(row[4]),
                "required": bool(row[5]),
                "attended": bool(row[6]),
                "status": normalise_coach_attendance_status(
                    {"status": row[7], "expected": row[4], "attended": row[6]},
                ),
                "totalAttendanceSeconds": max(parse_int(row[8], 0), 0),
                "actualDisplayName": clean_text(row[9]),
                "actualRecordIds": parse_jsonish(row[10], []),
                "reportIds": parse_jsonish(row[11], []),
            }
        )
        tracker_rows.append(tracker_row)

    if is_review_event(record):
        from coach_api.review_attendance_policy import attended_seconds, qualifies
        for row in tracker_rows:
            if row.get('expected'):
                ids = set(row.get('actualRecordIds') or [])
                reports = set(row.get('reportIds') or [])
                matched = [actual for actual in records if actual.get('id') in ids
                           and (not reports or actual.get('reportId') in reports)]
                if ids and ids.issubset({actual.get('id') for actual in matched}):
                    row['totalAttendanceSeconds'] = attended_seconds(matched)
                row['attended'] = qualifies(row['totalAttendanceSeconds'])
                row['status'] = 'attended' if row['attended'] else 'absent' if attendance_reports else 'pending'

    extra_rows = [row for row in tracker_rows if not row.get("expected")]
    expected_rows = [row for row in tracker_rows if row.get("expected")]
    attendance_tracker = {
        "tracker": tracker_rows,
        "extraAttendees": extra_rows,
        "expectedCount": len(expected_rows) or len(expected_attendees),
        "expectedAttendedCount": sum(1 for row in expected_rows if row.get("status") == "attended"),
        "expectedAbsentCount": sum(1 for row in expected_rows if row.get("status") == "absent"),
        "expectedPendingCount": sum(1 for row in expected_rows if row.get("status") == "pending"),
        "extraCount": len(extra_rows),
    }
    if not tracker_rows:
        attendance_tracker = empty_tracker

    attendance = {
        "reports": attendance_reports,
        "records": records,
        "expectedAttendees": expected_attendees,
        "reportCount": len(attendance_reports),
        "attendedCount": sum(max(parse_int(report.get("attendedCount"), 0), 0) for report in attendance_reports),
        "absentCount": sum(max(parse_int(report.get("absentCount"), 0), 0) for report in attendance_reports),
        "participantCount": sum(max(parse_int(report.get("totalParticipantCount"), 0), 0) for report in attendance_reports),
        **attendance_tracker,
    }
    storage = {"stored": True}
    if latest_sync:
        storage["syncedAt"] = latest_sync.isoformat()
    return {
        "attendance": attendance,
        "artifacts": artifacts,
        "attendanceReports": attendance_reports,
        "attendanceTracker": attendance_tracker,
        "errors": [],
        "partial": False,
        "storage": storage,
    }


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
