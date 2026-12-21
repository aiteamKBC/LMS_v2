"""Whether an imported Review's confirmed meeting may be rescheduled."""
from coach_api.models import CoachCalendarEvent, ImportedReviewInstance


def can_reschedule(overlay, calendar, *, family=None, source_status=None):
    from coach_api.reviews.domain.migrated_reviews import bookable_source_status

    started = bool(overlay and (overlay.status == 'in-progress'
                               or bookable_source_status(source_status) == 'in-progress'))
    if overlay and calendar and started:
        if overlay.status not in {'scheduled', 'in-progress'}:
            return False
        if family not in {'MCM', 'PR', 'PR_SKILLS_RADAR'} or getattr(overlay, 'completed_at', None):
            return False
        allowed_sync = {CoachCalendarEvent.SYNC_SYNCED, CoachCalendarEvent.SYNC_FAILED}
        if calendar.status == CoachCalendarEvent.STATUS_IN_PROGRESS:
            allowed_sync.add(CoachCalendarEvent.SYNC_PENDING)
        if (not calendar.graph_event_id or not (calendar.meeting_link or calendar.graph_web_link)
                or not calendar.scheduled_date or not calendar.scheduled_time
                or calendar.sync_state not in allowed_sync
                or calendar.review_completed_at or calendar.manager_signed_at):
            return False
        from django.db import DatabaseError
        from coach_api.review_rescheduling import require_imported_in_progress_reschedule
        from coach_api.calendar_booking.application.reservations import LearnerCalendarConflict
        try:
            require_imported_in_progress_reschedule(calendar, overlay=overlay)
            return True
        except (LearnerCalendarConflict, DatabaseError):
            return False
    return bool(
        overlay and overlay.status == ImportedReviewInstance.STATUS_SCHEDULED
        and calendar and calendar.status == CoachCalendarEvent.STATUS_SCHEDULED
        and calendar.graph_event_id and (calendar.meeting_link or calendar.graph_web_link)
        and calendar.scheduled_date and calendar.scheduled_time
        and calendar.sync_state in {CoachCalendarEvent.SYNC_SYNCED, CoachCalendarEvent.SYNC_FAILED}
    )
