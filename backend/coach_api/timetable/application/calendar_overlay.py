"""Lay a stored calendar record over a base event: the booked date and time, status,
meeting link, notes and sync state, with Aptem reviews keeping their imported status
unless an LMS meeting is verified.
"""

from coach_api.meetings.domain.sync_status import public_graph_sync_warning
from coach_api.models import CoachCalendarEvent
from coach_api.shared.domain.dates import (
    format_date,
    format_time_value,
    parse_date_value,
    parse_time_value,
)
from coach_api.shared.domain.values import clean_text
from coach_api.timetable.domain.events import (
    LEARNER_BOOKED_EVENT_TYPES,
    TIMETABLE_DEFAULT_DURATION_MINUTES,
    schedule_status_label,
)
from coach_api.timetable.infrastructure.calendar_records import calendar_record_has_launch_url
from datetime import date, datetime

from coach_api.timetable.application.timetable_layout import generated_event_priority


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
