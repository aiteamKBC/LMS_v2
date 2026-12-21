"""Move a review booking's status from Teams attendance."""

from coach_api.meetings.domain.attendance import coach_attendance_record_confirms_expected
from coach_api.meetings.infrastructure.graph_snapshot import coach_meeting_expected_attendees
from coach_api.models import CoachCalendarEvent
from coach_api.reviews.application.status_sync import _sync_calendar_record_to_review_instance_status
from coach_api.shared.domain.values import clean_text
from curriculum_api.meetings.domain.instants import parse_graph_datetime
from curriculum_api.catalogue.domain.values import parse_int
from datetime import datetime
from django.utils import timezone
import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle


def _review_instance_confirmed_join_at(record: CoachCalendarEvent, attendance_records: list[dict]) -> datetime | None:
    """Earliest verified-email join time among this row's expected coach/
    learner with positive attendance duration, from already-fetched Graph
    attendance records -- or None. A zero-length interval is not evidence
    that somebody actually entered the meeting.

    Only the coach and learner roles count as "expected participants" for
    this transition (an employer/referrer joining a Progress Review does not,
    on its own, mean the coach/learner's meeting has started). Reuses
    coach_meeting_expected_attendees, the same attendee resolution the
    attendance-tracker UI already relies on.
    """
    expected_roles = {"coach", "learner"}
    expected_attendees = [
        attendee for attendee in coach_meeting_expected_attendees(record)
        if attendee.get("role") in expected_roles
    ]
    if not expected_attendees:
        return None

    earliest: datetime | None = None
    for attendee in expected_attendees:
        for attendance_record in attendance_records or []:
            if not isinstance(attendance_record, dict):
                continue
            if not coach_attendance_record_confirms_expected(attendance_record, attendee):
                continue
            record_has_positive_duration = parse_int(
                attendance_record.get("totalAttendanceSeconds"), 0,
            ) > 0
            for interval in attendance_record.get("intervals") or []:
                if not isinstance(interval, dict):
                    continue
                join_at = parse_graph_datetime(interval.get("joinDateTime"))
                if join_at is None:
                    continue
                leave_at = parse_graph_datetime(interval.get("leaveDateTime"))
                interval_has_positive_duration = bool(
                    leave_at is not None and leave_at > join_at
                )
                if not record_has_positive_duration and not interval_has_positive_duration:
                    continue
                if join_at.tzinfo is not None:
                    join_at = join_at.astimezone(timezone.UTC).replace(tzinfo=None)
                if earliest is None or join_at < earliest:
                    earliest = join_at
    return earliest


def apply_teams_attendance_status_transition(record: CoachCalendarEvent, attendance_records: list[dict]) -> bool:
    """The only path by which a linked MCM/Progress Review's canonical status
    (review_instances.status) can move scheduled -> in-progress. Reflects a
    real Microsoft Teams join by the expected coach or learner -- never that
    a form was opened, an answer was saved, "Start" was clicked, or the
    scheduled time passed.

    Deliberately takes already-fetched attendance records rather than calling
    Microsoft Graph itself: every caller (coach_timetable_event_artifacts,
    learner_calendar_event_artifacts, the sync_coach_meeting_snapshots
    management command) already resolved this exact linked Teams meeting via
    coach_meeting_graph_target/fetch_coach_meeting_graph_snapshot and fetched
    its attendanceReports for its own reasons (the artifacts panel, the
    snapshot sync) -- this reuses that result rather than issuing a second
    Graph call or a second meeting-identity resolution.

    A no-op for any row that is not linked to a review_instances row (catch-
    up/student-support, or a historical mcr/progress-review row scheduled
    before Curriculum templates existed) -- Live Sessions are never routed
    through this function at all, since they are not CoachCalendarEvent rows.

    Returns True if a transition actually happened.
    """
    if not clean_text(getattr(record, "review_instance_id", "")):
        return False
    joined_at = _review_instance_confirmed_join_at(record, attendance_records)
    if joined_at is None:
        return False
    from coach_api.reconciliation_links import for_calendar
    # Imported continuation has its own explicit start/submit/sign lifecycle.
    # Attendance remains stored against this same meeting, never the Native form.
    if for_calendar(record):
        return False
    updated = review_application_instance_lifecycle.mark_review_instance_in_progress_from_attendance(
        record.review_instance_id, started_at=joined_at, actor="teams-attendance-sync",
    )
    if not updated:
        return False
    _sync_calendar_record_to_review_instance_status(updated)
    return True
