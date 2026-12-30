"""Read the latest persisted Teams snapshot of a coach calendar event (artifacts,
attendance reports, attendance records and the attendance tracker) without contacting
Graph.
"""

from coach_api.meetings.domain.attendance import normalise_coach_attendance_status
from coach_api.meetings.infrastructure.graph_records import (
    COACH_MEETING_ARTIFACTS_RELATION,
    COACH_MEETING_ATTENDANCE_RELATION,
    COACH_MEETING_ATTENDANCE_REPORTS_RELATION,
)
from coach_api.meetings.infrastructure.graph_snapshot import (
    build_coach_meeting_attendance_tracker,
    coach_meeting_expected_attendees,
)
from coach_api.meetings.infrastructure.snapshot_tables import coach_meeting_snapshot_tables_ready
from coach_api.models import CoachCalendarEvent
from coach_api.review_attendance_policy import is_review_event
from coach_api.shared.domain.values import clean_email, clean_text, parse_jsonish
from coach_api.shared.infrastructure.log import logger
from curriculum_api.catalogue.domain.values import parse_int
from django.db import connections, router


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
