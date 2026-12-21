"""Teams meeting records as Graph returns them: endpoints and tables for artifacts, attendance and summaries, and turning Graph payloads into our shape."""

from coach_api.shared.domain.values import clean_text
from curriculum_api.meetings.domain.attendance_policy import attendance_display_name
from curriculum_api.meetings.domain.attendance_policy import attendance_identity
from curriculum_api.meetings.infrastructure.session_runtime import attendance_interval_seconds
from curriculum_api.meetings.domain.instants import parse_graph_datetime
from curriculum_api.catalogue.domain.values import parse_int


COACH_MEETING_ARTIFACT_ENDPOINTS = {
    "transcript": "transcripts",
    "recording": "recordings",
}


COACH_MEETING_ARTIFACTS_RELATION = '"Coach".coach_meeting_artifacts'


COACH_MEETING_ATTENDANCE_REPORTS_RELATION = '"Coach".coach_meeting_attendance_reports'


COACH_MEETING_ATTENDANCE_RELATION = '"Coach".coach_meeting_attendance'


COACH_MEETING_SUMMARIES_RELATION = '"Coach".coach_meeting_summaries'


def graph_datetime_iso(value) -> str:
    parsed = parse_graph_datetime(value)
    if parsed:
        return parsed.isoformat()
    return clean_text(value)


def serialize_coach_meeting_artifact(artifact_type: str, artifact: dict) -> dict:
    graph_artifact_id = clean_text(artifact.get("id"))
    return {
        "id": graph_artifact_id,
        "artifact_type": artifact_type,
        "graph_artifact_id": graph_artifact_id,
        "call_id": clean_text(artifact.get("callId")),
        "content_correlation_id": clean_text(artifact.get("contentCorrelationId")),
        "created_datetime": graph_datetime_iso(artifact.get("createdDateTime")),
        "end_datetime": graph_datetime_iso(artifact.get("endDateTime")),
        "metadata": artifact,
    }


def coach_meeting_attendance_seconds(record: dict) -> int:
    if not isinstance(record, dict):
        return 0
    total = parse_int(record.get("totalAttendanceInSeconds"), 0)
    if total:
        return max(total, 0)
    return max(attendance_interval_seconds(record.get("attendanceIntervals")), 0)


def serialize_coach_meeting_attendance_record(report_id: str, record: dict, index: int) -> dict:
    if not isinstance(record, dict):
        record = {}
    display_name, identity_id = attendance_identity(record)
    display_name = display_name or attendance_display_name(record)
    intervals = record.get("attendanceIntervals")
    if not isinstance(intervals, list):
        intervals = []
    total_seconds = coach_meeting_attendance_seconds(record)
    email = clean_text(record.get("emailAddress") or record.get("email")).lower()
    graph_record_id = clean_text(record.get("id") or identity_id or email)
    return {
        "id": graph_record_id or f"{report_id}:{index}",
        "reportId": report_id,
        "graphRecordId": graph_record_id,
        "email": email,
        "displayName": display_name or email or "Unknown attendee",
        "role": clean_text(record.get("role")),
        "totalAttendanceSeconds": total_seconds,
        "attended": total_seconds > 0,
        "intervals": intervals,
    }


def serialize_coach_meeting_attendance_report(report: dict, detail: dict) -> dict:
    report_id = clean_text((detail or {}).get("id") or (report or {}).get("id"))
    records = (detail or {}).get("attendanceRecords") or []
    if not isinstance(records, list):
        records = []
    serialized_records = [
        serialize_coach_meeting_attendance_record(report_id, record, index)
        for index, record in enumerate(records, start=1)
    ]
    attended = sum(1 for record in serialized_records if record["attended"])
    return {
        "id": report_id,
        "meetingStartDateTime": graph_datetime_iso(
            (detail or {}).get("meetingStartDateTime") or (report or {}).get("meetingStartDateTime")
        ),
        "meetingEndDateTime": graph_datetime_iso(
            (detail or {}).get("meetingEndDateTime") or (report or {}).get("meetingEndDateTime")
        ),
        "totalParticipantCount": parse_int(
            (detail or {}).get("totalParticipantCount") or (report or {}).get("totalParticipantCount"),
            len(serialized_records),
        ),
        "records": serialized_records,
        "attendedCount": attended,
        "absentCount": max(len(serialized_records) - attended, 0),
    }


def coach_meeting_snapshot_datetime(value):
    return parse_graph_datetime(value) if value else None
