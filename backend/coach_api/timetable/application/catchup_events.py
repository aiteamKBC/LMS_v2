"""Catch-up and other coach-booked sessions as calendar events, and the scheduler list that
offers a catch-up for every learner without an open one.
"""

from coach_api.meetings.domain.sync_status import public_graph_sync_warning
from coach_api.models import CoachCalendarEvent
from coach_api.reviews.domain.types import (
    CURRICULUM_REVIEW_EVENT_TYPES,
    review_event_type_for_type_code,
    review_type_event_fields,
)
from coach_api.reviews.infrastructure.templates import (
    resolve_review_display_title,
    review_type_fields_by_template,
)
from coach_api.shared.domain.dates import format_date, format_time_value
from coach_api.shared.domain.values import clean_text
from coach_api.timetable.domain.events import (
    BOOKED_EVENT_TITLES,
    CATCH_UP_EVENT_TYPE,
    LEARNER_BOOKED_EVENT_TYPES,
    TIMETABLE_DEFAULT_DURATION_MINUTES,
    build_catchup_template_event_key,
    schedule_status_label,
)
from datetime import date

from coach_api.timetable.application.event_people import learner_detail_identity
from coach_api.timetable.application.timetable_layout import generated_event_priority
from learner_api.models import LearnerProfile


def build_catchup_note_lines(record: CoachCalendarEvent, target_date: date) -> list[str]:
    lines = [f"Catch-up session managed by the coach. Target date: {format_date(target_date)}."]
    if record.scheduled_date and record.scheduled_time:
        lines.append(
            f"Scheduled for {format_date(record.scheduled_date)} at {record.scheduled_time.strftime('%H:%M')}."
        )
    if clean_text(record.notes):
        lines.append(clean_text(record.notes))
    sync_warning = public_graph_sync_warning(record.last_graph_sync_error)
    if sync_warning:
        lines.append(f"Microsoft sync warning: {sync_warning}")
    return lines


def build_catchup_template_event(
    learner: LearnerProfile,
    *,
    owner_email: str,
    owner_name: str,
) -> dict:
    target_date = date.today()
    learner_name = clean_text(getattr(learner, "username", None)) or "Unknown learner"
    learner_email = clean_text(getattr(learner, "email", None)) or None
    programme = clean_text(getattr(learner, "programme", None)) or "--"
    cohort = clean_text(getattr(learner, "cohort", None)) or "--"

    return {
        "eventKey": build_catchup_template_event_key(owner_email, int(learner.id)),
        "id": build_catchup_template_event_key(owner_email, int(learner.id)),
        "ownerEmail": owner_email,
        "ownerName": owner_name,
        "learnerId": str(learner.id),
        **learner_detail_identity(learner),
        "learner": learner_name,
        "email": learner_email,
        "programme": programme,
        "cohort": cohort,
        "source": CATCH_UP_EVENT_TYPE,
        "sequence": 1,
        "title": "Catch-up Session",
        "type": "coaching",
        "targetDate": target_date.isoformat(),
        "date": target_date.isoformat(),
        "year": target_date.year,
        "month": target_date.month - 1,
        "dayOfMonth": target_date.day,
        "dayOfWeek": target_date.weekday(),
        "startHour": 9,
        "endHour": 10,
        "durationMinutes": TIMETABLE_DEFAULT_DURATION_MINUTES,
        "timeLabel": "Time TBC",
        "isTimeEstimated": True,
        "priority": "normal",
        "status": CoachCalendarEvent.STATUS_NOT_SCHEDULED,
        "sourceStatus": schedule_status_label(CoachCalendarEvent.STATUS_NOT_SCHEDULED),
        "rawPlanned": target_date.isoformat(),
        "rawStatus": schedule_status_label(CoachCalendarEvent.STATUS_NOT_SCHEDULED),
        "notes": "Coach can create a catch-up session for this learner.",
        "scheduledDate": None,
        "scheduledTime": None,
        "meetingProvider": "",
        "meetingLink": "",
        "graphWebLink": "",
        "platform": "--",
        "location": "--",
        "syncWarning": "",
        "schedulerOnly": True,
    }


def build_catchup_calendar_event(
    record: CoachCalendarEvent,
    *,
    owner_name: str | None = None,
    learner: LearnerProfile | None = None,
    review_type_fields: dict | None = None,
    review_titles: dict[str, str] | None = None,
) -> dict:
    """``review_type_fields`` is review_type_fields_by_template()'s batch,
    passed by callers shaping a whole list. A single-event caller can omit it
    and pay for one lookup."""
    event_type = clean_text(record.event_type).lower() or CATCH_UP_EVENT_TYPE
    review_template_id = clean_text(getattr(record, "review_template_id", ""))
    is_curriculum_review = event_type in CURRICULUM_REVIEW_EVENT_TYPES and bool(review_template_id)
    if review_type_fields is None and is_curriculum_review:
        review_type_fields = review_type_fields_by_template([review_template_id])
    record_review_type = (
        (review_type_fields or {}).get(review_template_id) or review_type_event_fields(None)
        if is_curriculum_review else review_type_event_fields(None)
    )
    if is_curriculum_review:
        event_type = review_event_type_for_type_code(record_review_type.get('reviewTypeCode'))
    else:
        # Do not leak malformed linkage from a non-Curriculum booking into the
        # client payload. The stored row remains untouched for reconciliation.
        review_template_id = ""
    event_title = {
        **BOOKED_EVENT_TITLES,
        "live-session": "Live Session",
        "employer-meeting": "Employer Meeting",
        "welfare": "Welfare Session",
        "review": "Review",
    }.get(event_type, event_type.replace("-", " ").title())
    if is_curriculum_review:
        event_title = (
            (review_titles.get(review_template_id) or resolve_review_display_title(event_type, None))
            if review_titles is not None else resolve_review_display_title(event_type, review_template_id)
        )
    target_date = record.target_date or record.scheduled_date or date.today()
    display_date = record.scheduled_date or target_date
    duration_minutes = record.duration_minutes or TIMETABLE_DEFAULT_DURATION_MINUTES
    meeting_provider = clean_text(record.meeting_provider)
    meeting_link = clean_text(record.meeting_link)
    graph_web_link = clean_text(record.graph_web_link)

    start_time = record.scheduled_time
    start_hour = 9
    end_hour = 10
    time_label = "Time TBC"
    is_time_estimated = True
    if start_time:
        start_hour = start_time.hour + (start_time.minute / 60)
        end_hour = start_hour + (duration_minutes / 60)
        time_label = f"{start_time.strftime('%H:%M')} - {duration_minutes} min"
        is_time_estimated = False

    learner_name = clean_text(record.learner_name) or clean_text(getattr(learner, "username", None)) or "Unknown learner"
    learner_email = clean_text(record.learner_email) or clean_text(getattr(learner, "email", None)) or None
    programme = clean_text(getattr(learner, "programme", None)) or "--"
    cohort = clean_text(getattr(learner, "cohort", None)) or "--"
    event_kind = "welfare" if event_type == "student-support" else ("live-session" if event_type == "live-session" else "coaching")
    if event_type in ('review', 'progress-review'):
        event_kind = 'review'
    note_text = (
        " ".join(build_catchup_note_lines(record, target_date))
        if event_type == CATCH_UP_EVENT_TYPE
        else (
            clean_text(record.notes)
            or ("Support session managed by the coach." if event_type == "student-support" else (f"{event_title} booked by the learner." if event_type in LEARNER_BOOKED_EVENT_TYPES else ""))
        )
    )

    from coach_api.booking_reservations import booking_version, review_occupies_slot
    return {
        "eventKey": record.event_key,
        "id": record.event_key,
        "ownerEmail": clean_text(record.owner_email),
        "ownerName": clean_text(record.owner_name) or "Coach",
        "learnerId": str(record.learner_profile_id),
        **learner_detail_identity(learner),
        "learner": learner_name,
        "email": learner_email,
        "programme": programme,
        "cohort": cohort,
        "source": event_type,
        "sequence": int(record.sequence or 1),
        "title": event_title,
        "reviewTemplateId": review_template_id or None,
        "reviewInstanceId": clean_text(getattr(record, 'review_instance_id', '')) if is_curriculum_review else None,
        "occurrenceNumber": getattr(record, 'occurrence_number', None) or record.sequence,
        # A booked Review keeps its template's classification, so it filters
        # with the unbooked occurrences around it rather than dropping into
        # the generic bucket the moment somebody schedules it.
        **record_review_type,
        "type": event_kind,
        "targetDate": target_date.isoformat(),
        "date": display_date.isoformat(),
        "year": display_date.year,
        "month": display_date.month - 1,
        "dayOfMonth": display_date.day,
        "dayOfWeek": display_date.weekday(),
        "startHour": start_hour,
        "endHour": end_hour,
        "durationMinutes": duration_minutes,
        "timeLabel": time_label,
        "isTimeEstimated": is_time_estimated,
        "priority": generated_event_priority(record.status, target_date, display_date),
        "bookingReserved": review_occupies_slot(record),
        "bookingVersion": booking_version(record),
        "status": record.status,
        "sourceStatus": schedule_status_label(record.status),
        "rawPlanned": target_date.isoformat(),
        "rawStatus": schedule_status_label(record.status),
        "notes": note_text,
        "scheduledDate": record.scheduled_date.isoformat() if record.scheduled_date else None,
        "scheduledTime": format_time_value(record.scheduled_time),
        "meetingProvider": meeting_provider,
        "meetingLink": meeting_link,
        "graphWebLink": graph_web_link,
        "platform": meeting_provider or ("Microsoft Teams" if meeting_link else "--"),
        "location": "Online" if meeting_link else "--",
        "syncWarning": public_graph_sync_warning(record.last_graph_sync_error),
        "operationId": str(record.operation_id),
        "syncState": record.sync_state,
        "syncAttemptCount": record.sync_attempt_count,
    }


def build_catchup_scheduler_events(
    owner_email: str,
    owner_name: str,
    active_rows: list[LearnerProfile],
    learner_profile_map: dict[int, LearnerProfile],
    persisted_records: list[CoachCalendarEvent],
) -> list[dict]:
    scheduler_events = [
        build_catchup_calendar_event(
            record,
            owner_name=owner_name,
            learner=learner_profile_map.get(record.learner_profile_id),
        )
        for record in persisted_records
    ]

    selectable_record_ids: dict[int, bool] = {}
    for record in persisted_records:
        status = clean_text(record.status).lower()
        if status in {CoachCalendarEvent.STATUS_COMPLETED, CoachCalendarEvent.STATUS_IN_PROGRESS, "confirmed"}:
            continue
        selectable_record_ids[record.learner_profile_id] = True

    for learner in active_rows:
        learner_id = int(getattr(learner, "id", 0) or 0)
        if learner_id <= 0 or selectable_record_ids.get(learner_id):
            continue
        scheduler_events.append(
            build_catchup_template_event(
                learner,
                owner_email=owner_email,
                owner_name=owner_name,
            )
        )

    return scheduler_events
