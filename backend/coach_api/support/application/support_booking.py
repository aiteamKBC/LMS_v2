"""Whether a Personal Support Plan can be booked or rescheduled; reads only."""
from datetime import datetime
from zoneinfo import ZoneInfo

from django.utils import timezone

from coach_api.models import CoachCalendarEvent
from coach_api.reviews.domain.migrated_reviews import initial_local_status
from coach_api.reviews.infrastructure.review_sources import booking_for_imported_review, ReviewIdentityConflict
from coach_api.support.domain.personal_support_plan import is_personal_support_plan
from learner_api.aptem_review_visibility import ABSENT


def _active_support_status(status):
    return bool(initial_local_status(status) or
                str(status or "").strip().casefold().replace(" ", "-") == "in-progress")


def _future_unstarted_meeting(record):
    if not record or record.status != CoachCalendarEvent.STATUS_SCHEDULED:
        return False
    if (not record.scheduled_date or not record.scheduled_time
            or record.review_completed_at or record.manager_signed_at):
        return False
    start = datetime.combine(record.scheduled_date, record.scheduled_time,
                             ZoneInfo("Europe/London"))
    return start > timezone.now()


def _released_placeholder(record):
    return bool(record and record.status == CoachCalendarEvent.STATUS_NOT_SCHEDULED
                and record.sync_state == CoachCalendarEvent.SYNC_CANCELLED
                and not record.scheduled_date and not record.scheduled_time)


def booking_state(owner, learner, review, overlay=None, *, preview_only=False, lock=False, find=None):
    """(calendar row, booking state) for one Aptem Personal Support Plan; find reads the row."""
    from coach_api.timetable.infrastructure import calendar_records
    from coach_api.shared.domain import dates as shared_dates

    conflict = False
    try:
        record = (find or booking_for_imported_review)(learner, review, overlay, lock=lock)
    except ReviewIdentityConflict:
        record, conflict = None, True
    valid = bool(record and record.owner_email.casefold() == owner.casefold()
                 and record.learner_id == learner.id and record.event_type == "progress-review"
                 and not record.review_instance_id and not record.review_template_id)
    conflict = conflict or bool(record and not valid)
    active = bool(review.get("modernVisibility") != ABSENT
                  and is_personal_support_plan(review.get("type"))
                  and _active_support_status(review.get("status")) and not review.get("completedDate")
                  and (not overlay or (_active_support_status(overlay.status) and not overlay.completed_at)))
    verified = bool(valid and record.graph_event_id and calendar_records.calendar_record_has_launch_url(record)
                    and record.sync_state == CoachCalendarEvent.SYNC_SYNCED)
    existing_meeting = bool(valid and record.graph_event_id
                            and record.sync_state != CoachCalendarEvent.SYNC_CANCELLED)
    # The Aptem plan can be in progress while its future appointment has not
    # started. Plan status must not lock that appointment's Schedule/Reschedule.
    mutable = bool(active and not preview_only and not conflict
                   and (not record or _released_placeholder(record)
                        or (record.status == CoachCalendarEvent.STATUS_SCHEDULED
                        and record.sync_state in {CoachCalendarEvent.SYNC_PENDING,
                                                  CoachCalendarEvent.SYNC_SYNCED,
                                                  CoachCalendarEvent.SYNC_FAILED}
                        and (not existing_meeting or _future_unstarted_meeting(record)))))
    status = (overlay.status if overlay else review.get("status")) or "not-scheduled"
    if verified and active and str(status).strip().casefold().replace(" ", "-") != "in-progress":
        status = record.status
    from coach_api.booking_reservations import review_occupies_slot
    return record, {
        "reserved": bool(valid and review_occupies_slot(record)),
        "formRequired": False,
        "status": status,
        "booked": bool(verified and record.status in {"scheduled", "in-progress"}),
        "conflict": conflict,
        "canBook": bool(mutable and not existing_meeting),
        "canReschedule": bool(mutable and existing_meeting),
        "canAttach": False,
        "eventKey": record.event_key if valid else None,
        "scheduledDate": record.scheduled_date.isoformat() if valid and record.scheduled_date else None,
        "scheduledTime": shared_dates.format_time_value(record.scheduled_time) if valid and record.scheduled_time else None,
        "durationMinutes": record.duration_minutes if valid else None,
        "meetingLink": (record.meeting_link or record.graph_web_link) if verified else None,
        "syncState": record.sync_state if valid else None,
    }
