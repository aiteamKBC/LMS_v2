"""One review occurrence generated from the Curriculum review schedule, as a calendar event
that is not scheduled yet.
"""

from coach_api.models import CoachCalendarEvent
from coach_api.reviews.domain.types import (
    EVENT_TYPE_FALLBACK_TITLES,
    GENERIC_REVIEW_EVENT_TYPE,
    review_type_event_fields,
)
from coach_api.shared.domain.dates import format_date
from coach_api.shared.domain.values import clean_email, clean_text
from coach_api.timetable.domain.events import TIMETABLE_DEFAULT_DURATION_MINUTES
from datetime import date
from types import SimpleNamespace

import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.domain.occurrence_identity as review_domain_occurrence_identity
from coach_api.timetable.application.event_people import (
    learner_detail_identity,
    learner_employer_attendee,
)
from coach_api.timetable.application.timetable_layout import build_timetable_event_key
from learner_api.models import CommercialUser, EnrolmentUser, LearnerProfile


def build_generated_calendar_event(
    *,
    learner: LearnerProfile,
    owner_email: str,
    owner_name: str,
    event_type: str,
    sequence: int,
    target_date: date,
    source_row: CommercialUser | EnrolmentUser | SimpleNamespace | dict | None = None,
    employer_attendee: dict[str, str] | None = None,
    review_template_id: str | None = None,
    review_title: str | None = None,
    review_type: dict | None = None,
    occurrence_source: str = review_domain_instance_rules.OCCURRENCE_SOURCE_GENERATED,
    manual_addition_id: str | None = None,
) -> dict:
    source = clean_text(event_type) or GENERIC_REVIEW_EVENT_TYPE
    # The display title always comes from the Curriculum Review template that
    # produced this occurrence (review_templates.name, read live) -- never a
    # hard-coded "Monthly Coaching"/"Progress Review" string. The fallback
    # only fires for an occurrence with no resolvable template at all.
    title = clean_text(review_title) or EVENT_TYPE_FALLBACK_TITLES.get(source, "Review")
    employer_attendee = employer_attendee if employer_attendee is not None else (
        learner_employer_attendee(learner, source_row) if source == "progress-review" else {}
    )
    employer_name = clean_text((employer_attendee or {}).get("name"))
    employer_email = clean_email((employer_attendee or {}).get("email"))
    is_manual = occurrence_source == review_domain_instance_rules.OCCURRENCE_SOURCE_MANUAL
    if is_manual:
        # Identity-based, date-independent -- never rebuilt from target_date,
        # so editing/rescheduling a learner-specific addition never changes
        # this row's identity. See review_calendar_event_key_manual.
        event_key = review_domain_occurrence_identity.review_calendar_event_key_manual(
            learner.id, review_template_id, manual_addition_id,
        )
    elif review_template_id:
        event_key = review_domain_occurrence_identity.review_calendar_event_key(learner.id, review_template_id, sequence)
    else:
        event_key = build_timetable_event_key(learner.id, event_type, sequence, target_date)
    event = {
        "eventKey": event_key,
        "id": event_key,
        "ownerEmail": owner_email,
        "ownerName": owner_name,
        "learnerId": str(learner.id),
        **learner_detail_identity(learner),
        "learner": clean_text(learner.username) or "Unknown learner",
        "email": clean_text(learner.email) or None,
        "programme": clean_text(learner.programme) or "--",
        "cohort": clean_text(learner.cohort) or "--",
        "source": source,
        "sequence": sequence,
        "title": title,
        "reviewTemplateId": review_template_id,
        "occurrenceNumber": None if is_manual else sequence,
        "occurrenceSource": occurrence_source,
        "occurrenceRef": (review_type or {}).get("occurrenceRef") or (
            f"manual:{manual_addition_id}" if is_manual else f"generated:{sequence}"
        ),
        "additionId": manual_addition_id,
        "reasonCode": (review_type or {}).get("reasonCode") or "",
        "reason": (review_type or {}).get("reason") or "",
        # Classification, carried alongside `source` rather than replacing it.
        # `source` stays the routing bucket every scheduling, Teams, artifact
        # and theming path is keyed on; these say which Curriculum Review Type
        # the occurrence actually is, so the calendar can offer one filter per
        # type instead of collapsing every custom type into "review".
        **review_type_event_fields(review_type),
        "type": "coaching" if source == "mcr" else "review",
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
        "sourceStatus": "Not Scheduled",
        "meetingProvider": "",
        "meetingLink": "",
        "graphWebLink": "",
        "platform": "--",
        "location": "--",
        "notes": (
            f"Added for this learner only. Target date: {format_date(target_date)}."
            if is_manual else
            f"Generated from the Curriculum review schedule using the learner start date. Target date: {format_date(target_date)}."
        ),
        "rawPlanned": target_date.isoformat(),
        "rawStatus": "Not Scheduled",
    }
    if source == "progress-review":
        event["employer"] = employer_name or None
        event["employerName"] = employer_name or None
        event["employerEmail"] = employer_email or None
    return event
