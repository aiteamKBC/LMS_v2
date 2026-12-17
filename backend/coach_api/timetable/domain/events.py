"""Timetable events: booked event types and titles, schedule status labels, and turning a schedule row into a timetable event. Pure: no Django, DB or Graph."""

from coach_api.shared.domain.dates import parse_schedule_date
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import normalize_person_name
from coach_api.shared.domain.values import percentage
import re


TIMETABLE_SCHEDULE_SLOTS = (9, 10, 11, 13, 14, 15, 16)


TIMETABLE_DEFAULT_DURATION_MINUTES = 60


CATCH_UP_EVENT_TYPE = "catch-up"


def normalize_schedule_status(value: str | None) -> str:
    text = str(value or "").strip()
    if not text or text.lower() in {"null", "not yet", "()"}:
        return "--"

    bracket_match = re.search(r"\(([^)]+)\)", text)
    if bracket_match:
        text = bracket_match.group(1).strip()

    normalized = re.sub(r"\s+", " ", text).strip().lower()
    if "completed" in normalized:
        return "Completed"
    if "not scheduled" in normalized:
        return "Not Scheduled"
    if "scheduled" in normalized:
        return "Scheduled"
    if "in progress" in normalized:
        return "In Progress"
    return text


def normalize_schedule_label(value: str | None, fallback: str) -> str:
    text = str(value or "").strip()
    text = re.sub(r"\d{1,2}[-/]\d{1,2}[-/]\d{4}", "", text)
    text = re.sub(r"\([^)]*\)", "", text)
    text = text.strip(" -")
    return text or fallback


def schedule_status_label(value: str | None) -> str:
    normalized = clean_text(value).lower()
    labels = {
        "not-scheduled": "Not Scheduled",
        "scheduled": "Scheduled",
        "in-progress": "In Progress",
        "awaiting-signature": "Awaiting Signature",
        "completed": "Completed",
        "cancelled": "Not Scheduled",
    }
    return labels.get(normalized, clean_text(value) or "Not Scheduled")


def build_catchup_template_event_key(owner_email: str, learner_id: int) -> str:
    return f"{CATCH_UP_EVENT_TYPE}:{normalize_email(owner_email)}:{learner_id}:template"


# Titles for coach-calendar session types. The historical name is kept because
# it is referenced in a few serializers, but it is no longer the source of truth
# for "learner booked this" behaviour.
BOOKED_EVENT_TITLES = {
    "first-session": "First Session",
    "catch-up": "Catch-up Session",
    "student-support": "Student Support",
    "mcr": "Monthly Coaching",
    "progress-review": "Progress Review",
    "review": "Review",
    "gateway": "Gateway",
    "other": "Other",
    "eligibility-review": "Eligibility Review & FS Discussion",
    "workspace": "RPL And Experience",
    "training-plan": "Workplace Health & Safety Declaration",
    "uln-privacy": "ULN Privacy Notice & Learner Acknowledgement",
    "lms-introduction": "LMS Introduction",
}


# A newly invited learner's request for a one-to-one platform walkthrough with
# their case owner (login.lms_introduction). Saved as not-scheduled; the case
# owner places it from the timetable like a student-support request.
LMS_INTRODUCTION_EVENT_TYPE = "lms-introduction"


# Types whose copy should still say the learner booked the slot. Graph ownership
# is deliberately separate: coach-calendar meetings are always created on the
# coach/owner mailbox, with the learner as an attendee.
LEARNER_BOOKED_EVENT_TYPES = {
    CATCH_UP_EVENT_TYPE,
    "student-support",
    "gateway",
    "other",
    "eligibility-review",
    "workspace",
    "training-plan",
    "uln-privacy",
    LMS_INTRODUCTION_EVENT_TYPE,
}


# Session types the coach can book from their own timetable page.
COACH_BOOKABLE_EVENT_TYPES = ("catch-up", "student-support", "first-session")


# Calendar colour/type vocabulary for the booked types above.
BOOKED_EVENT_JSON_TYPES = {
    "student-support": "welfare",
    "gateway": "review",
    "other": "coaching",
    "eligibility-review": "review",
    "workspace": "review",
    "training-plan": "review",
    "uln-privacy": "review",
}


def timetable_row_matches_caseload(
    row: dict,
    learner_emails: set[str],
    learner_names: set[str],
) -> bool:
    email = normalize_email(row.get("Email"))
    if email and email in learner_emails:
        return True

    name = normalize_person_name(row.get("FullName"))
    if name and name in learner_names:
        return True

    return False


def timetable_event_status(source_status: str) -> str | None:
    normalized = source_status.lower()
    if normalized == "completed":
        return "completed"
    if normalized == "scheduled":
        return "scheduled"
    if normalized == "in progress":
        return "in-progress"
    if normalized == "not scheduled":
        return "not-scheduled"
    return None


def timetable_priority(event_status: str, event_type: str) -> str:
    if event_status == "in-progress":
        return "high"
    if event_type == "welfare":
        return "high"
    return "normal"


def build_timetable_event(
    *,
    source: str,
    source_row: dict,
    sequence: int,
    planned_value: str | None,
    status_value: str | None,
    fallback_title: str,
) -> tuple[dict | None, bool]:
    event_date = parse_schedule_date(planned_value) or parse_schedule_date(status_value)
    source_status = normalize_schedule_status(status_value)
    needs_scheduling = source_status == "Not Scheduled"
    event_status = timetable_event_status(source_status)
    if event_date is None or event_status is None:
        return None, needs_scheduling

    label = normalize_schedule_label(planned_value, fallback_title)
    label_lower = label.lower()
    if source == "mcr":
        event_type = "coaching"
        title = "Monthly Coaching"
    elif "personal support" in label_lower:
        event_type = "welfare"
        title = "Personal Support Plan"
    else:
        event_type = "review"
        title = "Progress Review"

    if event_status == "not-scheduled":
        title = "Not Scheduled"

    learner = source_row.get("FullName") or "Unknown learner"
    event = {
        "id": f"{source}-{source_row.get('ID') or normalize_email(source_row.get('Email'))}-{sequence}",
        "source": source,
        "sourceStatus": source_status,
        "sequence": sequence,
        "title": title,
        "type": event_type,
        "date": event_date.isoformat(),
        "year": event_date.year,
        "month": event_date.month - 1,
        "dayOfMonth": event_date.day,
        "dayOfWeek": event_date.weekday(),
        "startHour": 9,
        "endHour": 10,
        "timeLabel": "Time TBC",
        "isTimeEstimated": True,
        "learner": learner,
        "email": source_row.get("Email"),
        "programme": source_row.get("programme") or source_row.get("Status") or "--",
        "cohort": source_row.get("Group") or "--",
        "employer": source_row.get("Manager Name") or None,
        "managerEmail": source_row.get("Manager Email") or None,
        "platform": "--",
        "location": "--",
        "priority": timetable_priority(event_status, event_type),
        "status": event_status,
        "notes": f"{label} - {source_status}",
        "rawPlanned": planned_value or "--",
        "rawStatus": status_value or "--",
    }
    return event, needs_scheduling


def extract_progress_review_events(row: dict) -> tuple[list[dict], int]:
    events = []
    needs_scheduling = 0
    for sequence in range(1, 17):
        event, is_unscheduled = build_timetable_event(
            source="progress-review",
            source_row=row,
            sequence=sequence,
            planned_value=row.get(f"Review Planned Date{sequence}"),
            status_value=row.get(f"Review Status{sequence}"),
            fallback_title="Progress Review",
        )
        if is_unscheduled:
            needs_scheduling += 1
        if event:
            events.append(event)
    return events, needs_scheduling


def extract_mcr_events(row: dict) -> tuple[list[dict], int]:
    events = []
    needs_scheduling = 0
    for sequence in range(1, 23):
        event, is_unscheduled = build_timetable_event(
            source="mcr",
            source_row=row,
            sequence=sequence,
            planned_value=row.get(f"MCM{sequence}"),
            status_value=row.get(f"Status{sequence}"),
            fallback_title="Monthly Coaching",
        )
        if is_unscheduled:
            needs_scheduling += 1
        if event:
            events.append(event)
    return events, needs_scheduling


def summarize_timetable_events(events: list[dict], needs_scheduling: int) -> dict:
    completed_events = sum(1 for event in events if event["status"] == "completed")
    scheduled_events = sum(1 for event in events if event["status"] == "scheduled")
    in_progress_events = sum(1 for event in events if event["status"] == "in-progress")
    total_events = len(events)

    return {
        "totalEvents": total_events,
        "completedEvents": completed_events,
        "scheduledEvents": scheduled_events,
        "inProgressEvents": in_progress_events,
        "needsScheduling": needs_scheduling,
        "completionRate": percentage(completed_events, total_events),
        "coachingEvents": sum(1 for event in events if event["type"] == "coaching"),
        "reviewEvents": sum(1 for event in events if event["type"] == "review"),
        "supportEvents": sum(1 for event in events if event["type"] == "welfare"),
    }
