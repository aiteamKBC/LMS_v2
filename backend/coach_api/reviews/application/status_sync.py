"""Carry a calendar booking's status onto its review instance."""

from coach_api.models import CoachCalendarEvent
from coach_api.shared.infrastructure.log import logger
from datetime import datetime
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules


def _sync_calendar_record_to_review_instance_status(instance_row: dict) -> None:
    """Mirrors a Review instance's status onto its linked CoachCalendarEvent
    row -- the existing calendar/status-filter UI reads CoachCalendarEvent,
    not review_instances, so this is not a second competing status source,
    only a projection of the one this instance already owns."""
    calendar_event_id = instance_row.get("calendar_event_id")
    if not calendar_event_id:
        return
    status = instance_row.get("status")
    if status == review_domain_instance_rules.STATUS_COMPLETED:
        updated = CoachCalendarEvent.objects.filter(
            pk=calendar_event_id,
            status__in={
                CoachCalendarEvent.STATUS_IN_PROGRESS,
                CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
                CoachCalendarEvent.STATUS_COMPLETED,
            },
        ).update(
            status=CoachCalendarEvent.STATUS_COMPLETED, review_completed_at=instance_row.get("completed_at") or datetime.utcnow(),
        )
        if not updated:
            logger.warning(
                "review_calendar_status_mirror_rejected",
                extra={"calendar_event_id": calendar_event_id,
                       "review_instance_id": instance_row.get("id"),
                       "requested_status": status,
                       "reason": "incompatible_calendar_status_or_missing_row"},
            )
    elif status == review_domain_instance_rules.STATUS_AWAITING_SIGNATURE:
        updated = CoachCalendarEvent.objects.filter(
            pk=calendar_event_id,
            status__in={
                CoachCalendarEvent.STATUS_SCHEDULED,
                CoachCalendarEvent.STATUS_IN_PROGRESS,
                CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
            },
        ).update(status=CoachCalendarEvent.STATUS_AWAITING_SIGNATURE)
        if not updated:
            logger.warning(
                "review_calendar_status_mirror_rejected",
                extra={"calendar_event_id": calendar_event_id,
                       "review_instance_id": instance_row.get("id"),
                       "requested_status": status,
                       "reason": "incompatible_calendar_status_or_missing_row"},
            )
    elif status == review_domain_instance_rules.STATUS_IN_PROGRESS:
        # Only ever reached via apply_teams_attendance_status_transition (a
        # real Teams join), never by this instance simply being opened/
        # edited. Guarded to the calendar row's own current status so this
        # mirror is monotonic on that side too -- it can never regress a
        # calendar row that has already moved on (e.g. completed through some
        # other path) back down to in-progress.
        updated = CoachCalendarEvent.objects.filter(
            pk=calendar_event_id, status=CoachCalendarEvent.STATUS_SCHEDULED,
        ).update(status=CoachCalendarEvent.STATUS_IN_PROGRESS)
        if not updated:
            logger.warning(
                "review_calendar_status_mirror_rejected",
                extra={"calendar_event_id": calendar_event_id,
                       "review_instance_id": instance_row.get("id"),
                       "requested_status": status,
                       "reason": "calendar_not_scheduled_or_missing_row"},
            )
