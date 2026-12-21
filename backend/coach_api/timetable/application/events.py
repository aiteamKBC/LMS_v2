"""Build the timetable's generated, catch-up and booked events."""

from coach_api.meetings.domain.sync_status import public_graph_sync_warning
from coach_api.models import CoachCalendarEvent
from coach_api.review_categories import review_event_category
from coach_api.reviews.domain.types import CURRICULUM_REVIEW_EVENT_TYPES
from coach_api.reviews.domain.types import EVENT_TYPE_FALLBACK_TITLES
from coach_api.reviews.domain.types import GENERIC_REVIEW_EVENT_TYPE
from coach_api.reviews.domain.types import review_event_type_for_type_code
from coach_api.reviews.domain.types import review_type_event_fields
from coach_api.reviews.infrastructure.templates import resolve_review_display_title
from coach_api.reviews.infrastructure.templates import review_type_fields_by_template
from coach_api.shared.domain.dates import format_date
from coach_api.shared.domain.dates import format_time_value
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.dates import parse_time_value
from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import contact_value
from coach_api.shared.domain.values import iter_contact_dicts
from coach_api.shared.domain.values import row_value
from coach_api.timetable.domain.events import BOOKED_EVENT_JSON_TYPES
from coach_api.timetable.domain.events import BOOKED_EVENT_TITLES
from coach_api.timetable.domain.events import CATCH_UP_EVENT_TYPE
from coach_api.timetable.domain.events import LEARNER_BOOKED_EVENT_TYPES
from coach_api.timetable.domain.events import TIMETABLE_DEFAULT_DURATION_MINUTES
from coach_api.timetable.domain.events import TIMETABLE_SCHEDULE_SLOTS
from coach_api.timetable.domain.events import build_catchup_template_event_key
from coach_api.timetable.domain.events import schedule_status_label
from coach_api.timetable.domain.events import summarize_timetable_events
from coach_api.timetable.infrastructure.calendar_records import calendar_record_has_launch_url
from datetime import date
from datetime import datetime
from datetime import timedelta
from django.db import DatabaseError
from learner_api.models import CommercialUser
from learner_api.models import Employer
from learner_api.models import EnrolmentUser
from learner_api.models import LearnerProfile
from types import SimpleNamespace
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.domain.occurrence_identity as review_domain_occurrence_identity
import re


def build_timetable_event_key(learner_id: int, event_type: str, sequence: int, target_date: date) -> str:
    return f"{event_type}:{learner_id}:{sequence}:{target_date.isoformat()}"


def learner_employer_attendee(
    learner: LearnerProfile | SimpleNamespace,
    source_row: CommercialUser | EnrolmentUser | SimpleNamespace | dict | None = None,
    *, employers_by_id: dict | None = None, employers=None,
) -> dict[str, str]:
    """Best effort employer contact for Progress Review invites.

    The active LearnerProfile mirror intentionally stays lean, so employer
    contact details are resolved from the learner's source row when available.
    """

    source = source_row or getattr(learner, "_caseload_source", None)
    fallback_name = (
        clean_text(row_value(source, "line_manager", "Line_manager", "manager_name", "ManagerName", "Manager Name"))
        or clean_text(row_value(source, "employer", "Employer", "organization", "OrganizationName", "OrganisationName"))
    )

    employer_id = row_value(source, "employer_id", "Employer_id", "employerId", "EmployerId")
    if employer_id not in (None, ""):
        try:
            if employers_by_id is not None:
                employer = employers_by_id.get(int(employer_id))
            elif employers is not None:
                employer = employers.get(str(int(employer_id)))
            else:
                employer = Employer.objects.filter(pk=employer_id).only("first_name", "surname", "email").first()
        except (DatabaseError, ValueError, TypeError):
            employer = None
        if employer is not None:
            employer_email = clean_email(getattr(employer, "email", None))
            employer_name = clean_text(getattr(employer, "full_name", None)) or fallback_name
            if employer_email:
                return {"name": employer_name or employer_email, "email": employer_email}
            fallback_name = employer_name or fallback_name

    direct_candidates = [
        (
            row_value(source, "employer_email", "Employer Email", "EmployerEmail"),
            fallback_name,
        ),
        (
            row_value(source, "manager_email", "ManagerEmail", "Manager Email"),
            clean_text(row_value(source, "manager_name", "ManagerName", "Manager Name")) or fallback_name,
        ),
    ]
    for email_value, name_value in direct_candidates:
        email = clean_email(email_value)
        if email:
            name = clean_text(name_value) or email
            return {"name": name, "email": email}

    contacts = row_value(source, "contacts", "Contacts")
    contact_candidates = []
    for contact in iter_contact_dicts(contacts):
        email = clean_email(
            contact_value(
                contact,
                "email",
                "Email",
                "contactEmail",
                "contact_email",
                "Contact_email",
                "Contact Email",
                "lineManagerEmail",
                "line_manager_email",
                "Line manager email",
            )
        )
        if not email:
            continue
        name = clean_text(
            contact_value(
                contact,
                "name",
                "Name",
                "fullName",
                "full_name",
                "Contact_name",
                "Contact Name",
                "lineManagerName",
                "Line manager name",
            )
        )
        role = clean_text(contact_value(contact, "type", "role", "Contact_role", "Contact Role"))
        priority = 0 if re.search(r"employer|manager", role, re.IGNORECASE) else 1
        contact_candidates.append((priority, name or fallback_name or email, email))

    if contact_candidates:
        _priority, name, email = sorted(contact_candidates, key=lambda item: item[0])[0]
        return {"name": name, "email": email}

    return {}


def assign_timetable_slots(events: list[dict]) -> list[dict]:
    day_taken_slots: dict[str, set[int]] = {}
    for event in events:
        if event.get("isTimeEstimated"):
            continue
        day_taken_slots.setdefault(event["date"], set()).add(int(event["startHour"]))

    for event in sorted(events, key=lambda item: (item["date"], item["type"], item["learner"])):
        if not event.get("isTimeEstimated"):
            continue
        taken_slots = day_taken_slots.setdefault(event["date"], set())
        slot = next(
            (candidate for candidate in TIMETABLE_SCHEDULE_SLOTS if candidate not in taken_slots),
            TIMETABLE_SCHEDULE_SLOTS[len(taken_slots) % len(TIMETABLE_SCHEDULE_SLOTS)],
        )
        event["startHour"] = slot
        event["endHour"] = slot + max(1, round((event.get("durationMinutes") or TIMETABLE_DEFAULT_DURATION_MINUTES) / 60))
        taken_slots.add(int(slot))
    return events


def build_timetable_summary(
    events: list[dict],
    needs_scheduling: int,
    source_counts: dict,
    source_needs_scheduling: dict[str, int],
) -> dict:
    summary = summarize_timetable_events(events, needs_scheduling)
    summary.update(
        {
            "sourceBreakdown": {
                "mcr": summarize_timetable_events(
                    [event for event in events if event["source"] == "mcr"],
                    source_needs_scheduling.get("mcr", 0),
                ),
                "progressReview": summarize_timetable_events(
                    [event for event in events if review_event_category(event) == "progress-review"],
                    source_needs_scheduling.get("progress-review", 0),
                ),
                "catchUp": summarize_timetable_events(
                    [event for event in events if event["source"] == CATCH_UP_EVENT_TYPE],
                    source_needs_scheduling.get(CATCH_UP_EVENT_TYPE, 0),
                ),
                "support": summarize_timetable_events(
                    [event for event in events if event["source"] == "student-support"],
                    source_needs_scheduling.get("student-support", 0),
                ),
            },
            "timeAvailability": "Times are not available in MCR/progress_review; events are shown as Time TBC.",
            "sourceCounts": source_counts,
        }
    )
    return summary


def iterate_generated_schedule_dates(
    start_date: date,
    end_date: date,
    interval: timedelta,
    *,
    range_start: date | None = None,
    range_end: date | None = None,
):
    current = start_date + interval
    sequence = 1
    if range_start and current < range_start:
        interval_days = max(int(interval.days), 1)
        skipped_steps = max((range_start - current).days // interval_days, 0)
        if skipped_steps:
            current += interval * skipped_steps
            sequence += skipped_steps
        while current < range_start:
            current += interval
            sequence += 1
    while current <= end_date:
        if range_end and current > range_end:
            break
        yield sequence, current
        current += interval
        sequence += 1


def generated_event_priority(status: str, target_date: date, display_date: date) -> str:
    today = datetime.utcnow().date()
    if status == CoachCalendarEvent.STATUS_NOT_SCHEDULED and target_date < today:
        return "high"
    if status in {CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS} and display_date <= today:
        return "high"
    return "normal"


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


def learner_detail_identity(learner: LearnerProfile | None) -> dict[str, str | None]:
    if learner is None:
        return {"learnerType": None, "enrolmentId": None}

    learner_type = (
        "commercial"
        if clean_text(getattr(learner, "learner_type", None)).casefold() == "commercial"
        else "apprenticeship"
    )
    enrolment_id = clean_text(getattr(learner, "enrolment_id", None))
    return {
        "learnerType": learner_type,
        "enrolmentId": enrolment_id or None,
    }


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


def event_note_lines(base_event: dict, record: CoachCalendarEvent | None) -> list[str]:
    if base_event.get("source") in LEARNER_BOOKED_EVENT_TYPES:
        is_request = bool(record and clean_text(record.status).lower() == CoachCalendarEvent.STATUS_NOT_SCHEDULED)
        verb = "requested" if is_request else "booked"
        lines = [f"{base_event.get('title') or 'Session'} {verb} by the learner."]
    else:
        lines = [f"Generated from learner start date. Target date: {format_date(parse_date_value(base_event.get('targetDate')))}."]
    if record and record.scheduled_date and record.scheduled_time:
        lines.append(
            f"Scheduled for {format_date(record.scheduled_date)} at {record.scheduled_time.strftime('%H:%M')}."
        )
    if record and clean_text(record.notes):
        lines.append(clean_text(record.notes))
    sync_warning = public_graph_sync_warning(record.last_graph_sync_error) if record else ""
    if sync_warning:
        lines.append(f"Microsoft sync warning: {sync_warning}")
    return lines


def overlay_calendar_record(base_event: dict, record: CoachCalendarEvent | None, imported_overlay=None, *, compact=False) -> dict:
    from coach_api.reviews.domain.outlook_occurrence import guest_booking
    event = dict(base_event)
    if guest_booking(record):
        event["organizerManaged"] = True
    # Aptem's status remains provenance. A verified LMS meeting controls the
    # calendar display status, while sourceStatus keeps the imported value.
    aptem_review = clean_text(base_event.get("reviewSource")).casefold() == "aptem"
    target_date = parse_date_value(base_event.get("targetDate"))
    if isinstance(target_date, datetime):
        target_date = target_date.date()
    if target_date is None:
        target_date = date.today()

    if record and record.scheduled_date:
        display_date = record.scheduled_date
    elif (aptem_review and base_event.get("source") == "mcr"
          and clean_text(base_event.get("status")) in {
              CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS
          }):
        display_date = parse_date_value(base_event.get("scheduledDate")) or target_date
        if isinstance(display_date, datetime):
            display_date = display_date.date()
    else:
        display_date = target_date

    start_time = record.scheduled_time if record and record.scheduled_time else (
        parse_time_value(base_event.get("scheduledTime")) if aptem_review else None
    )
    duration_minutes = record.duration_minutes if record and record.duration_minutes else TIMETABLE_DEFAULT_DURATION_MINUTES
    start_hour = 9
    end_hour = 10
    time_label = "Time TBC"
    is_time_estimated = True
    if start_time:
        start_hour = start_time.hour + (start_time.minute / 60)
        end_hour = start_hour + (duration_minutes / 60)
        time_label = f"{start_time.strftime('%H:%M')} - {duration_minutes} min"
        is_time_estimated = False

    if aptem_review:
        source_status = clean_text(base_event.get("status")) or CoachCalendarEvent.STATUS_NOT_SCHEDULED
        historical_completed = source_status.casefold() == CoachCalendarEvent.STATUS_COMPLETED
        verified_local_booking = bool(
            not historical_completed and record and record.sync_state == CoachCalendarEvent.SYNC_SYNCED
            and record.graph_event_id and calendar_record_has_launch_url(record)
            and record.status in {CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS}
        )
        status = record.status if verified_local_booking else source_status
    else:
        status = record.status if record else CoachCalendarEvent.STATUS_NOT_SCHEDULED
    meeting_visible = bool(record and (not aptem_review or historical_completed or verified_local_booking))
    meeting_link = clean_text(record.meeting_link) if meeting_visible else ""
    graph_web_link = clean_text(record.graph_web_link) if meeting_visible else ""
    meeting_provider = clean_text(record.meeting_provider) if meeting_visible else ""

    from coach_api.booking_reservations import booking_version, review_occupies_slot
    event.update(
        {
            "bookingReserved": review_occupies_slot(record),
            "bookingVersion": booking_version(record),
            "id": base_event["eventKey"],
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
            "status": status,
            "sourceStatus": (base_event.get("sourceStatus") or schedule_status_label(source_status)) if aptem_review else schedule_status_label(status),
            "rawStatus": base_event.get("rawStatus") if aptem_review else schedule_status_label(status),
            "scheduledDate": (
                record.scheduled_date.isoformat() if record and record.scheduled_date
                else base_event.get("scheduledDate") if aptem_review else None
            ),
            "scheduledTime": (
                format_time_value(record.scheduled_time) if record and record.scheduled_time
                else base_event.get("scheduledTime") if aptem_review else None
            ),
            "meetingProvider": meeting_provider,
            "meetingLink": meeting_link,
            "graphWebLink": graph_web_link,
            "platform": meeting_provider or ("Microsoft Teams" if meeting_link else "--"),
            "location": "Online" if meeting_link else "--",
            "notes": "" if compact else " ".join(event_note_lines(base_event, record)),
            "reviewResponses": {} if compact else record.review_responses if record and isinstance(record.review_responses, dict) else {},
            "reviewCompletedAt": (
                base_event.get("reviewCompletedAt") if aptem_review
                else record.review_completed_at.isoformat() if record and record.review_completed_at else None
            ),
            # Set once this occurrence is first scheduled (see
            # ensure_review_instance_for_calendar_record) -- the frontend uses
            # its presence to route "open review" to the dynamic
            # Curriculum-driven form instead of any hard-coded one.
            "reviewInstanceId": clean_text(record.review_instance_id) if record else None,
            "managerSignedAt": record.manager_signed_at.isoformat() if record and record.manager_signed_at else None,
            "managerSignedBy": clean_text(record.manager_signed_by) if record else "",
            "priority": generated_event_priority(status, target_date, display_date),
            "syncWarning": public_graph_sync_warning(record.last_graph_sync_error) if record else "",
            "operationId": str(record.operation_id) if record else "",
            "syncState": record.sync_state if record else CoachCalendarEvent.SYNC_PENDING,
            "syncAttemptCount": record.sync_attempt_count if record else 0,
        }
    )
    if aptem_review:
        from coach_api.review_sources import apply_imported_state
        event = (apply_imported_state(event, record, imported_overlay, compact=True)
                 if compact else apply_imported_state(event, record, imported_overlay))
        event["priority"] = generated_event_priority(event["status"], target_date, display_date)
        event["platform"] = event.get("meetingProvider") or ("Microsoft Teams" if event.get("meetingLink") else "--")
        event["location"] = "Online" if event.get("meetingLink") else "--"
    return event
