"""The base event for a session the learner booked or requested; the stored record is its
only source.
"""

from coach_api.models import CoachCalendarEvent
from coach_api.reviews.infrastructure.templates import resolve_review_display_title
from coach_api.shared.domain.values import clean_text
from coach_api.timetable.domain.events import (
    BOOKED_EVENT_JSON_TYPES,
    BOOKED_EVENT_TITLES,
    TIMETABLE_DEFAULT_DURATION_MINUTES,
    schedule_status_label,
)
from datetime import date


def build_booked_calendar_event(record: CoachCalendarEvent) -> dict:
    """Base event dict for a learner-booked session (catch-up / student-support).

    Unlike mcr / progress-review events these have no generated source row — the
    stored record IS the source, so the base event is rebuilt from it and then
    passed through overlay_calendar_record like any generated event.
    """
    title = BOOKED_EVENT_TITLES.get(record.event_type, "Coaching Session")
    template_id = clean_text(getattr(record, 'review_template_id', ''))
    if template_id:
        title = resolve_review_display_title(record.event_type, template_id)
    target_date = record.target_date or date.today()
    is_request = clean_text(record.status).lower() == CoachCalendarEvent.STATUS_NOT_SCHEDULED
    return {
        "eventKey": record.event_key,
        "id": record.event_key,
        "ownerEmail": record.owner_email,
        "ownerName": record.owner_name,
        "learnerId": str(record.learner_profile_id),
        "learnerType": None,
        "enrolmentId": None,
        "learner": clean_text(record.learner_name) or "Unknown learner",
        "email": clean_text(record.learner_email) or None,
        "programme": "--",
        "cohort": "--",
        "source": record.event_type,
        "sequence": record.sequence,
        "title": title,
        "type": BOOKED_EVENT_JSON_TYPES.get(record.event_type, "coaching"),
        "reviewTemplateId": template_id or None,
        "occurrenceNumber": getattr(record, 'occurrence_number', None) or record.sequence,
        "targetDate": target_date.isoformat(),
        "date": target_date.isoformat(),
        "year": target_date.year,
        "month": target_date.month - 1,
        "dayOfMonth": target_date.day,
        "dayOfWeek": target_date.weekday(),
        "startHour": 9,
        "endHour": 10,
        "durationMinutes": record.duration_minutes or TIMETABLE_DEFAULT_DURATION_MINUTES,
        "timeLabel": "Time TBC",
        "isTimeEstimated": True,
        "priority": "normal",
        "status": record.status,
        "sourceStatus": schedule_status_label(record.status),
        "meetingProvider": "",
        "meetingLink": "",
        "graphWebLink": "",
        "platform": "--",
        "location": "--",
        "notes": f"{title} requested by the learner." if is_request else f"{title} booked by the learner.",
        "rawPlanned": target_date.isoformat(),
        "rawStatus": schedule_status_label(record.status),
    }
